from dataclasses import dataclass

import requests

from app.api.schemas.enums import SupportedLanguage
from app.core.config import WHISPER_ENABLED, WHISPER_HOST, WHISPER_LOCAL, WHISPER_MODEL
from app.core.errors.base import AppError
from app.services import whisper_local
from app.services.llm.language_support import (
    configured_language_models,
    matches_model_spec,
    normalize_supported_language,
)

_whisper_api_mode: str | None = None


@dataclass(frozen=True)
class WhisperLanguagePolicy:
    whisper_code: str
    label: str
    reject_unsuitable: bool = False
    legacy_env_attr: str | None = None
    unavailable_error_code: str | None = None


_WHISPER_POLICIES: dict[SupportedLanguage, WhisperLanguagePolicy] = {
    SupportedLanguage.hi: WhisperLanguagePolicy(
        whisper_code="hi",
        label="Hindi (hi)",
        reject_unsuitable=True,
        legacy_env_attr="WHISPER_HINDI_MODELS",
        unavailable_error_code="HINDI_STT_UNAVAILABLE",
    ),
    SupportedLanguage.zh_hans: WhisperLanguagePolicy(
        whisper_code="zh",
        label="Simplified Chinese (zh-Hans)",
        reject_unsuitable=True,
    ),
    SupportedLanguage.fr: WhisperLanguagePolicy(
        whisper_code="fr",
        label="French (fr)",
        reject_unsuitable=True,
    ),
    SupportedLanguage.pt_br: WhisperLanguagePolicy(
        whisper_code="pt",
        label="Brazilian Portuguese (pt-BR)",
        reject_unsuitable=True,
    ),
}


def whisper_lang_kwargs(language: str | None) -> dict[str, str]:
    """Return optional ``language`` kwarg only when explicitly specified."""
    return {"language": language} if language else {}


def whisper_engine_language(language: str | SupportedLanguage | None) -> str | None:
    """Map canonical language codes (e.g. ``zh-Hans`` -> ``zh``) for the Whisper engine."""
    norm_lang = normalize_transcription_language(language)
    if norm_lang is None:
        return None
    policy = _WHISPER_POLICIES.get(SupportedLanguage(norm_lang))
    return policy.whisper_code if policy else norm_lang


def normalize_transcription_language(language: str | SupportedLanguage | None) -> str | None:
    """Normalize an optional transcription language ('auto'/empty -> None, else canonical SupportedLanguage)."""
    if language is None:
        return None
    if isinstance(language, SupportedLanguage):
        return language.value
    cleaned = language.strip()
    if not cleaned or cleaned.lower() == "auto":
        return None
    return normalize_supported_language(cleaned).value


def _is_unsuitable_multilingual_whisper_model(model: str) -> bool:
    norm = (model or "").strip().lower()
    if not norm or norm == "tiny" or "distil" in norm or "whisper-tiny" in norm:
        return True
    return norm.endswith((".en", "/tiny", "-tiny", "_tiny")) or any(
        tag in norm for tag in (".en-", ".en_", ".en/")
    )


def validate_whisper_for_language(language: str | SupportedLanguage | None) -> str | None:
    """Validate transcription language and ensure the configured Whisper engine supports it."""
    norm_lang = normalize_transcription_language(language)
    if norm_lang is None:
        return None
    policy = _WHISPER_POLICIES.get(SupportedLanguage(norm_lang))
    if policy is None or not policy.reject_unsuitable:
        return norm_lang

    unavailable_code = policy.unavailable_error_code or "STT_UNAVAILABLE"
    if not WHISPER_ENABLED:
        raise AppError(
            f"Speech transcription service is disabled and unavailable for {policy.label}.",
            status_code=503,
            error_code=unavailable_code,
            detail={"language": norm_lang},
        )

    if WHISPER_LOCAL:
        if not whisper_local.is_available():
            raise AppError(
                f"Local desktop Whisper model '{whisper_local.MODEL_NAME}' for {policy.label} "
                "is unavailable because the bundled model weights are not installed.",
                status_code=503,
                error_code=unavailable_code,
                detail={"language": norm_lang, "model": whisper_local.MODEL_NAME, "local": True},
            )
        active_model = whisper_local.MODEL_NAME
    else:
        active_model = WHISPER_MODEL

    allowed = configured_language_models(
        SupportedLanguage(norm_lang),
        "WHISPER_LANGUAGE_MODELS",
        policy.legacy_env_attr,
    )
    if allowed.wildcard or matches_model_spec(active_model, allowed.names):
        return norm_lang

    if _is_unsuitable_multilingual_whisper_model(active_model):
        override_hint = (
            f"{policy.legacy_env_attr} or WHISPER_LANGUAGE_MODELS"
            if policy.legacy_env_attr
            else f'WHISPER_LANGUAGE_MODELS="{norm_lang}={active_model}"'
        )
        raise AppError(
            f"Whisper model '{active_model}' is not suitable for {policy.label} transcription "
            "(tiny, English-only '.en', and distil models failed or lack multilingual support). "
            f"Configure a multilingual model (for example WHISPER_MODEL=Systran/faster-whisper-small "
            f"or medium), or explicitly override via {override_hint}.",
            status_code=422,
            error_code="UNSUPPORTED_LANGUAGE_MODEL",
            detail={"language": norm_lang, "model": active_model},
        )

    return norm_lang


def ensure_whisper_for_language(
    language: str | SupportedLanguage | None,
    *,
    available_fn=None,
    unavailable_code: str = "STT_UNAVAILABLE",
) -> str | None:
    """Normalize language, verify Whisper availability, and check language compatibility."""
    norm_lang = normalize_transcription_language(language)
    if available_fn is not None and not available_fn():
        policy = _WHISPER_POLICIES.get(SupportedLanguage(norm_lang)) if norm_lang else None
        code = (policy.unavailable_error_code if policy else None) or unavailable_code
        raise AppError(
            "Whisper transcription service is not available",
            status_code=503,
            error_code=code,
        )
    return validate_whisper_for_language(norm_lang)


def call_whisper_asr(
    audio_bytes: bytes,
    filename: str,
    content_type: str,
    vad_filter: bool = False,
    language: str | None = None,
) -> str:
    """Transcribe audio and return the text.

    With WHISPER_LOCAL the audio is transcribed in this process. Otherwise it is posted
    to the Whisper ASR sidecar.

    Supports both legacy /asr endpoints (onerahmet) and OpenAI-compatible
    endpoints (/v1/audio/transcriptions) for faster-whisper-server.

    vad_filter makes faster-whisper-server skip silences, where Whisper can repeat or
    invent text. It fails if the audio has no speech at all.

    Raises ConnectionError if the service is unreachable, RuntimeError for any
    other HTTP failure. Callers map these to their own error codes.
    """
    global _whisper_api_mode

    norm_lang = validate_whisper_for_language(language)
    engine_lang = whisper_engine_language(norm_lang)

    if WHISPER_LOCAL:
        return whisper_local.transcribe_bytes(audio_bytes, **whisper_lang_kwargs(engine_lang))

    # If known to be v1, skip legacy attempt
    if _whisper_api_mode != "v1":
        legacy_url = f"{WHISPER_HOST}/asr"
        legacy_files = {"audio_file": (filename, audio_bytes, content_type)}
        legacy_params = {"task": "transcribe", "output": "json", "encode": "true"}
        if engine_lang:
            legacy_params["language"] = engine_lang

        try:
            response = requests.post(legacy_url, params=legacy_params, files=legacy_files, timeout=120)
            if response.status_code == 404:
                _whisper_api_mode = "v1"
            else:
                response.raise_for_status()
                _whisper_api_mode = "legacy"
                try:
                    return (response.json().get("text") or "").strip()
                except ValueError:
                    return response.text.strip()
        except requests.exceptions.ConnectionError as exc:
            try:
                requests.get(f"{WHISPER_HOST}/docs", timeout=2)
            except requests.exceptions.RequestException:
                raise ConnectionError(
                    f"Could not connect to the speech-to-text service at {WHISPER_HOST}. "
                    "Please ensure the whisper service is running."
                ) from exc
        except requests.exceptions.RequestException as exc:
            raise RuntimeError(f"Transcription failed: {exc}") from exc

    # 2. Try OpenAI-compatible endpoint (faster-whisper-server)
    v1_url = f"{WHISPER_HOST}/v1/audio/transcriptions"
    v1_files = {"file": (filename, audio_bytes, content_type)}
    v1_data = {"model": WHISPER_MODEL, "response_format": "json"}
    if vad_filter:
        v1_data["vad_filter"] = "true"
    if engine_lang:
        v1_data["language"] = engine_lang

    try:
        response = requests.post(v1_url, files=v1_files, data=v1_data, timeout=120)
        response.raise_for_status()
        _whisper_api_mode = "v1"
        try:
            return (response.json().get("text") or "").strip()
        except ValueError:
            return response.text.strip()
    except requests.exceptions.ConnectionError as exc:
        raise ConnectionError(
            f"Could not connect to the speech-to-text service at {WHISPER_HOST}. "
            "Please ensure the whisper service is running."
        ) from exc
    except requests.exceptions.RequestException as exc:
        raise RuntimeError(f"Transcription failed: {exc}") from exc


def check_whisper_available() -> bool:
    """Return True if Whisper is enabled and its engine (local or sidecar) can be used."""
    if not WHISPER_ENABLED:
        return False
    if WHISPER_LOCAL:
        return whisper_local.is_available()
    for path in ("/docs", "/health", "/v1/models", ""):
        try:
            resp = requests.get(f"{WHISPER_HOST}{path}", timeout=2)
            if resp.ok:
                return True
        except requests.exceptions.RequestException:
            continue
    return False
