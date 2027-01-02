from datetime import date, datetime, timezone
from uuid import UUID

from sqlmodel import Session

from app.api.schemas.enums import InputStatus, InputType, JobStatus, JobType
from app.core.config import AUDIO_DIR
from app.core.errors.base import AppError
from app.db.repositories import create_input, create_job, get_input, update_input, update_job
from app.models import Input, Job
from app.tasks.transcribe import transcribe_audio_task
from app.services.whisper import whisper_lang_kwargs


class InputService:
    def build_voice_input(
        self,
        original_filename: str,
        station_id: str | None = None,
        responder_badge: str | None = None,
        incident_date_hint: date | None = None,
    ) -> Input:
        now = datetime.now(timezone.utc)
        return Input(
            input_type=InputType.voice,
            status=InputStatus.queued,
            original_filename=original_filename,
            station_id=station_id,
            responder_badge=responder_badge,
            incident_date_hint=incident_date_hint,
            created_at=now,
            updated_at=now,
        )

    def process_voice_upload(
        self,
        session: Session,
        audio_content: bytes,
        ext: str,
        filename: str,
        station_id: str | None,
        responder_badge: str | None,
        incident_date_hint: date | None,
        language: str | None = None,
    ) -> tuple[Input, Job]:
        record = self.build_voice_input(
            original_filename=filename,
            station_id=station_id,
            responder_badge=responder_badge,
            incident_date_hint=incident_date_hint,
        )
        record = create_input(session, record)

        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        audio_path = AUDIO_DIR / f"{record.input_id}.{ext}"

        # Write audio, create Job, dispatch, and backfill celery_task_id.
        # On any failure, remove the orphaned audio file and mark DB rows failed
        # so polling clients do not stay stuck in "queued" indefinitely.
        job: Job | None = None
        try:
            audio_path.write_bytes(audio_content)
            job = Job(celery_task_id="", job_type=JobType.transcription, status=JobStatus.queued)
            job = create_job(session, job)
            result = transcribe_audio_task.delay(
                str(record.input_id),
                str(audio_path),
                job.job_id,
                **whisper_lang_kwargs(language),
            )
            job.celery_task_id = result.id
            job = update_job(session, job)
        except Exception as exc:
            if audio_path.exists():
                audio_path.unlink()
            now = datetime.now(timezone.utc)
            if job is not None and job.id is not None:
                job.status = JobStatus.failed
                job.error = {"error_code": "QUEUE_UNAVAILABLE", "message": str(exc)}
                job.updated_at = now
                update_job(session, job)
            record.status = InputStatus.failed
            record.error_detail = str(exc)
            record.updated_at = now
            update_input(session, record)
            raise

        return record, job

    def resolve_transcript(self, session: Session, input_id: UUID) -> str:
        """Look up a stored Input and return its transcript, for form-fill callers.

        Shared by the sync and async fill paths so the input_id -> transcript
        resolution (and its 404/409 rules) live in exactly one place.
        """
        record = get_input(session, input_id)
        if record is None:
            raise AppError(
                f"Input with ID {input_id} not found",
                status_code=404,
                error_code="INPUT_NOT_FOUND",
            )
        if record.status != InputStatus.ready:
            raise AppError(
                f"Input {input_id} is not ready (status: {record.status})",
                status_code=409,
                error_code="INPUT_NOT_READY",
                detail={"status": record.status},
            )
        return record.transcript

    def build_text_input(
        self,
        narrative: str,
        station_id: str | None = None,
        responder_badge: str | None = None,
        incident_date_hint: date | None = None,
    ) -> Input:
        words = narrative.split()
        if len(words) < 10:
            raise ValueError("Must contain at least 10 words")
        now = datetime.now(timezone.utc)
        return Input(
            input_type=InputType.text,
            status=InputStatus.ready,
            transcript=narrative,
            character_count=len(narrative),
            word_count=len(words),
            station_id=station_id,
            responder_badge=responder_badge,
            incident_date_hint=incident_date_hint,
            created_at=now,
            updated_at=now,
        )
