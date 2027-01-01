import logging
from typing import Annotated

from fastapi import APIRouter, Depends, File, UploadFile, Query, Request
from sqlmodel import Session

from app.api.deps import check_audio_format, get_db, verify_api_key
from app.api.schemas.forms import (
    FormFill,
    FormFillResponse,
    ModelsResponse,
    PurgeResponse,
    TranscriptionResponse,
)
from app.core.config import AUDIO_CONTENT_TYPES, RETENTION_PERIOD_DAYS
from app.services import llm
from app.services.whisper import call_whisper_asr, normalize_transcription_language, whisper_lang_kwargs
from app.core.errors.base import AppError
from app.db.repositories import get_template
from app.services.form import FormService
from app.api.middleware.rate_limiter import limiter

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/forms", tags=["forms"])

_MAX_AUDIO_BYTES = 500 * 1024 * 1024  # 500 MB, same as /input/voice


@router.post("/fill", response_model=FormFillResponse)
@limiter.limit("20/minute")
def fill_form(request: Request, form: FormFill, db: Session = Depends(get_db)):
    fetched_template = get_template(db, form.template_id)
    if not fetched_template:
        raise AppError("Template not found", status_code=404, error_code="TEMPLATE_NOT_FOUND")

    svc = FormService()
    try:
        submission = svc.fill_form(
            db,
            template=fetched_template,
            input_id=form.input_id,
            input_text=form.input_text,
            provider=form.provider,
            model=form.model,
            language=form.language.value if hasattr(form.language, "value") else str(form.language),
            include_profile_context=form.include_profile_context,
        )
        return FormFillResponse(
            id=submission.id,
            template_id=submission.template_id,
            input_text=submission.input_text,
            output_pdf_path=submission.output_pdf_path,
            signing_warning=getattr(submission, "_signing_warning", None),
        )
    except AppError:
        raise
    except Exception as e:
        # Not an error we know, so keep the traceback
        logger.exception("Form fill for template %s failed", form.template_id)
        raise AppError(str(e), status_code=500, error_code="FORM_FILL_ERROR") from e



@router.get("/models", response_model=ModelsResponse, deprecated=True)
def list_models():
    """The default provider's models. Kept until the frontend moves to
    GET /system/llm/models, which lists every enabled provider."""
    registry = llm.get_registry()
    default = registry.default
    models = [m.name for m in registry.provider_catalog(default.provider).models]

    # Always surface the default, even if the server is down or doesn't list it.
    if default.model not in models:
        models.insert(0, default.model)

    return ModelsResponse(models=models, default=default.model)


@router.post("/transcribe", response_model=TranscriptionResponse)
def transcribe(
    audio: UploadFile = File(...),
    language: str | None = Query(
        default=None,
        description="Optional language code (en, es, ca, hi, zh-Hans, fr, pt-BR, or auto). zh-Hans->zh, pt-BR->pt at Whisper.",
    ),
):
    """Forward recorded audio to the local Whisper ASR sidecar and return text.

    Mirrors the Ollama wiring: WHISPER_HOST points at the whisper service
    (http://whisper:9000 inside Docker, http://localhost:9000 otherwise). The
    audio is streamed straight through to the local STT service and never
    persisted — no PII leaves the machine.
    """
    norm_lang = normalize_transcription_language(language)

    # Reject non-audio files here, otherwise Whisper fails to decode them and
    # the client gets a 502 for what is its own mistake.
    ext = check_audio_format(audio.filename)
    if audio.size is not None and audio.size > _MAX_AUDIO_BYTES:
        raise AppError(
            "Audio file exceeds maximum size of 500MB",
            status_code=413,
            error_code="FILE_TOO_LARGE",
            detail={"max_size_bytes": _MAX_AUDIO_BYTES, "received_size_bytes": audio.size},
        )
    content = audio.file.read()
    if len(content) > _MAX_AUDIO_BYTES:
        raise AppError(
            "Audio file exceeds maximum size of 500MB",
            status_code=413,
            error_code="FILE_TOO_LARGE",
            detail={"max_size_bytes": _MAX_AUDIO_BYTES, "received_size_bytes": len(content)},
        )
    try:
        text = call_whisper_asr(
            content,
            audio.filename,
            audio.content_type or AUDIO_CONTENT_TYPES[ext],
            **whisper_lang_kwargs(norm_lang),
        )
    except ConnectionError as exc:
        raise AppError(str(exc), status_code=503, error_code="STT_UNAVAILABLE")
    except RuntimeError as exc:
        raise AppError(str(exc), status_code=502, error_code="TRANSCRIPTION_FAILED")

    return TranscriptionResponse(text=text)


# DELETE /forms/{id} and POST /forms/purge work on every submission and are meant for
# whoever runs FireForm. The /forms/submissions versions only reach the current
# profile's submissions and are the ones the app uses.
@router.delete("/{submission_id}", dependencies=[Depends(verify_api_key)])
def delete_submission_endpoint(submission_id: int, db: Session = Depends(get_db)):
    FormService().delete_submission(db, submission_id)
    return {"status": "success", "message": "Submission and associated output file deleted"}


@router.delete("/submissions/{submission_id}", dependencies=[Depends(verify_api_key)])
def delete_own_submission_endpoint(submission_id: int, db: Session = Depends(get_db)):
    FormService().delete_submission(db, submission_id, own_only=True)
    return {"status": "success", "message": "Submission and associated output file deleted"}


Days = Annotated[int | None, Query(ge=1, le=3650, description="Delete what is older than this many days")]
DryRun = Annotated[bool, Query(description="Only count what would be deleted")]


def _purge(db: Session, days: int | None, dry_run: bool, own_only: bool = False) -> PurgeResponse:
    result = FormService().purge_submissions(db, days, own_only=own_only, dry_run=dry_run)
    return PurgeResponse(
        status="partial" if result.failed else "success",
        dry_run=dry_run,
        retention_days_used=days,
        purged_count=result.submissions,
        recordings_deleted=result.recordings,
        reports_updated=result.reports,
        failed_count=result.failed,
        in_progress_count=result.in_progress,
    )


@router.post("/purge", response_model=PurgeResponse, dependencies=[Depends(verify_api_key)])
def purge_submissions_endpoint(days: Days = None, dry_run: DryRun = False, db: Session = Depends(get_db)):
    return _purge(db, days if days is not None else RETENTION_PERIOD_DAYS, dry_run)


@router.post("/submissions/purge", response_model=PurgeResponse, dependencies=[Depends(verify_api_key)])
def purge_own_submissions_endpoint(
    days: Days = None,
    delete_all: Annotated[bool, Query(alias="all", description="Delete all of them, whatever their age")] = False,
    dry_run: DryRun = False,
    db: Session = Depends(get_db),
):
    # Leaving out days must never mean everything, so that has to be asked for
    if delete_all == (days is not None):
        raise AppError("Send either days or all=true", status_code=422, error_code="VALIDATION_ERROR")
    return _purge(db, days, dry_run, own_only=True)


@router.get("/submissions")
def get_submissions(db: Session = Depends(get_db)):
    return FormService().list_submissions(db)


@router.get("/submissions/analytics")
def get_submissions_analytics(db: Session = Depends(get_db)):
    return FormService().get_analytics(db)
