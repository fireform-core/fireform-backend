"""Speech-to-text client — backed by openform-core's AudioProvider."""

import requests  # noqa: F401 (kept for test monkeypatching)

from openform.ai.enums import HealthState
from openform.audio import AutoWhisperProvider

from app.core.config import WHISPER_ENABLED, WHISPER_HOST, WHISPER_LOCAL, WHISPER_MODEL
from app.services import whisper_local

_whisper_api_mode: str | None = None


def _build_http_provider() -> AutoWhisperProvider:
    provider = AutoWhisperProvider(base_url=WHISPER_HOST, model=WHISPER_MODEL)
    provider._mode = _whisper_api_mode
    return provider


def call_whisper_asr(audio_bytes: bytes, filename: str, content_type: str) -> str:
    """Transcribe audio via local faster-whisper or the configured Whisper port."""
    global _whisper_api_mode

    if WHISPER_LOCAL:
        return whisper_local.transcribe_bytes(audio_bytes)

    provider = _build_http_provider()
    try:
        return provider.transcribe(audio_bytes, filename=filename, content_type=content_type)
    finally:
        _whisper_api_mode = provider._mode


def check_whisper_available() -> bool:
    """Return True if Whisper is enabled and its engine (local or sidecar) can be used."""
    if not WHISPER_ENABLED:
        return False
    if WHISPER_LOCAL:
        return whisper_local.is_available()
    return _build_http_provider().health().status is HealthState.healthy
