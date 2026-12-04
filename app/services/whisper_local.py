"""In-process speech-to-text for the desktop build — backed by openform-core."""

from openform.audio.local import (
    SAMPLE_RATE,  # noqa: F401 (re-exported for callers/tests)
    LocalWhisperProvider,
    StreamingTranscriber as _CoreStreamingTranscriber,
    _clean,
    decode_audio_bytes as _decode,
)

from app.core.config import BASE_DIR

MODEL_NAME = "small"
# Fetched by scripts/fetch_whisper_model.py and bundled by fireform-backend.spec.
MODEL_DIR = BASE_DIR / "models" / f"faster-whisper-{MODEL_NAME}"

_provider = LocalWhisperProvider(MODEL_DIR, device="cpu", compute_type="int8")


def is_available() -> bool:
    """True if the engine is installed and its model is in the bundle."""
    _provider.model_path_or_name = str(MODEL_DIR)
    return _provider.is_available()


def _get_model():
    _provider.model_path_or_name = str(MODEL_DIR)
    return _provider._get_model()


def _segments(samples) -> list[tuple[float, str]]:
    _provider.model_path_or_name = str(MODEL_DIR)
    return _provider._segments(samples)


def transcribe_bytes(audio_bytes: bytes) -> str:
    """Transcribe an uploaded audio file."""
    try:
        return _clean(" ".join(text for _end, text in _segments(_decode(audio_bytes))))
    except Exception as exc:
        raise RuntimeError(f"Transcription failed: {exc}") from exc


class StreamingTranscriber(_CoreStreamingTranscriber):
    """Streaming transcriber bound to the module's _segments hook."""

    def __init__(self):
        super().__init__(lambda samples: _segments(samples))
