import hmac
from pathlib import Path

from fastapi import Header, Request

from app.core.config import ALLOWED_AUDIO_EXTENSIONS, AUDIO_CONTENT_TYPES, FIREFORM_API_KEY
from app.core.errors.base import AppError
from app.db.database import get_session


def get_db():
    yield from get_session()

def verify_api_key(request: Request, x_api_key: str | None = Header(None)):
    if not FIREFORM_API_KEY:
        return
    
    provided_key = x_api_key
    if not provided_key:
        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            provided_key = auth_header[len("Bearer "):]
            
    if not provided_key or not hmac.compare_digest(
        provided_key.encode("utf-8"), FIREFORM_API_KEY.encode("utf-8")
    ):
        raise AppError("Unauthorized", status_code=401, error_code="UNAUTHORIZED")


def check_audio_format(filename: str | None) -> str:
    """Return the upload's audio extension, or raise 415 if it isn't one we accept.

    Shared by POST /input/voice and POST /forms/transcribe so both reject the
    same files the same way, before reading the body or calling Whisper.
    """
    ext = Path(filename or "").suffix.lstrip(".").lower()
    if not ext or ext not in ALLOWED_AUDIO_EXTENSIONS:
        raise AppError(
            "Audio format not supported. Accepted formats: wav, mp3, m4a, ogg, webm",
            status_code=415,
            error_code="UNSUPPORTED_FORMAT",
            detail={"accepted_formats": list(AUDIO_CONTENT_TYPES)},
        )
    return ext
