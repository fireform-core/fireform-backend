from typing import TypedDict

import requests

from app.api.schemas.enums import SupportedLanguage
from app.core.config import WHISPER_ENABLED, WHISPER_HOST, WHISPER_LOCAL, WHISPER_MODEL
from app.core.errors.base import AppError
from app.services import whisper_local

_whisper_api_mode: str | None = None

_WHISPER_LANGUAGE_CODES: dict[str, str] = {
    SupportedLanguage.zh_hans.value: "zh",
    SupportedLanguage.pt_br.value: "pt",
}


def _unsupported_language_error(language: object) -> AppError:
    supported = ", ".join(lang.value for lang in SupportedLanguage)
    return AppError(
        f"Unsupported language {language!r}. Supported languages: {supported}.",
        status_code=422,
        error_code="UNSUPPORTED_LANGUAGE",
        detail={"language": language, "supported_languages": [lang.value for lang in SupportedLanguage]},
    )


def normalize_transcription_language(language: object) -> SupportedLanguage | None:
    """Normalize optional transcription language ('auto'/blank -> None, else SupportedLanguage)."""
    if language is None:
        return None
    if isinstance(language, SupportedLanguage):
        return language
    if not isinstance(language, str):
        raise _unsupported_language_error(language)
    cleaned = language.strip()
    if not cleaned or cleaned.casefold() == "auto":
        return None
    try:
        return SupportedLanguage(cleaned)
    except ValueError as exc:
        raise _unsupported_language_error(language) from exc


def whisper_engine_language(language: object) -> str | None:
    """Map an application locale code to the ISO language code expected by Whisper."""
    norm_lang = language if isinstance(language, SupportedLanguage) else normalize_transcription_language(language)
    if norm_lang is None:
        return None
    return _WHISPER_LANGUAGE_CODES.get(norm_lang.value, norm_lang.value)


class _LanguageKwargs(TypedDict, total=False):
    language: str


def whisper_lang_kwargs(language: SupportedLanguage | str | None) -> _LanguageKwargs:
    """Return {'language': code} only when an explicit language is set."""
    if not language:
        return {}
    return {"language": language.value if isinstance(language, SupportedLanguage) else language}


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

    engine_lang = whisper_engine_language(language)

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
