import io
import logging
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

from sqlmodel import Session

from app.api.schemas.enums import LLMProvider
from app.core import paths
from app.core.config import DATA_DIR, FIREFORM_DESKTOP
from app.core.errors.base import AppError
from app.db.repositories import (
    create_form,
    delete_form_submission,
    get_current_profile,
    get_submissions,
    get_submissions_before,
    get_submissions_with_template,
)
from app.models import FormSubmission, Template
from app.models.models import Profile
from app.services import llm
from app.services.form_filler import filler
from app.services.input import InputService
from app.services.pdf_signer import sign_pdf_if_configured

logger = logging.getLogger(__name__)

_STOPWORDS = {
    "the", "and", "a", "of", "to", "in", "is", "that", "it", "was", "for", "on",
    "as", "with", "by", "at", "an", "be", "this", "are", "from", "or", "have",
    "has", "had", "but", "not", "he", "she", "they", "we", "i", "you", "my", "his",
    "her", "their", "our", "me", "him", "them", "us", "about", "there", "their",
    "were", "been", "would", "could", "should", "will", "can", "no", "yes", "any",
    "so", "very", "patient", "presents", "with", "reported", "history", "shows",
    "left", "right", "pain", "due", "after", "before", "emergency", "department",
    "medical", "clinical"
}


class FormService:
    def __init__(self):
        self.input_service = InputService()

    def fill_form(
        self,
        session: Session,
        template: Template,
        input_id: UUID | None = None,
        input_text: str | None = None,
        provider: LLMProvider | None = None,
        model: str | None = None,
        language: str = "en",
        include_profile_context: bool = False,
    ) -> FormSubmission:
        # Before anything is stored, so a bad pick leaves no stray input behind
        registry = llm.effective_registry(session)
        choice = registry.resolve(provider, model)
        if input_id is not None and not input_text:
            transcript = self.input_service.resolve_transcript(session, input_id)
        elif input_text:
            transcript = input_text
            if input_id is None:
                from app.api.schemas.enums import InputStatus, InputType
                from app.models import Input
                input_record = Input(
                    input_type=InputType.text,
                    status=InputStatus.ready,
                    transcript=input_text,
                    character_count=len(input_text),
                    word_count=len(input_text.split()),
                )
                session.add(input_record)
                session.commit()
                session.refresh(input_record)
                input_id = input_record.input_id
        else:
            raise AppError("Either input_id or input_text is required", status_code=422, error_code="VALIDATION_ERROR")
        profile = get_current_profile(session) if include_profile_context else None
        return self.fill_and_persist(
            session,
            template,
            transcript,
            input_id,
            choice.model,
            choice.provider,
            registry=registry,
            language=language,
            profile=profile,
        )

    def fill_and_persist(
        self,
        session: Session,
        template: Template,
        transcript: str,
        input_id: UUID,
        model: str | None = None,
        provider: LLMProvider | None = None,
        registry=None,
        language: str = "en",
        profile: Profile | None = None,
    ) -> FormSubmission:
        registry = registry or llm.effective_registry(session)
        resolved_pdf = self._template_pdf(template)
        out_target = self._output_target(resolved_pdf)

        filler.fill(
            pdf_path=str(resolved_pdf),
            narrative=transcript,
            out_path=str(out_target),
            provider=provider,
            model=model,
            description=template.description,
            registry=registry,
            language=language,
            profile=profile,
        )
        return self._sign_and_record(session, template, out_target, transcript, input_id)

    # --- Fill Forms page: extract, let the user correct, then export ---------

    def extract_values(
        self,
        session: Session,
        template: Template,
        input_id: UUID | None = None,
        input_text: str | None = None,
        provider: LLMProvider | None = None,
        model: str | None = None,
        language: str = "en",
        include_profile_context: bool = False,
    ) -> dict[str, str]:
        """What the LLM reads out of the narrative, as {widget name: value}.
        Nothing is written or stored: the user reviews the values first."""
        registry = llm.effective_registry(session)
        choice = registry.resolve(provider, model)
        if input_text:
            transcript = input_text
        elif input_id is not None:
            transcript = self.input_service.resolve_transcript(session, input_id)
        else:
            raise AppError("Either input_id or input_text is required", status_code=422, error_code="VALIDATION_ERROR")
        result = filler.fill(
            pdf_path=str(self._template_pdf(template)),
            narrative=transcript,
            provider=choice.provider,
            model=choice.model,
            description=template.description,
            registry=registry,
            language=language,
            profile=get_current_profile(session) if include_profile_context else None,
        )
        return {name: "" if value is None else str(value) for name, value in result["values"].items()}

    def render_pdf(self, template: Template, values: dict[str, str]) -> bytes:
        """The template filled with `values`, as PDF bytes for the preview."""
        buffer = io.BytesIO()
        filler.write_pdf(str(self._template_pdf(template)), values, buffer)
        return buffer.getvalue()

    def export_form(
        self, session: Session, template: Template, values: dict[str, str], input_text: str = ""
    ) -> FormSubmission:
        """Write the reviewed values to a new PDF and record the submission. No LLM involved."""
        resolved_pdf = self._template_pdf(template)
        out_target = self._output_target(resolved_pdf)
        filler.write_pdf(str(resolved_pdf), values, str(out_target))
        return self._sign_and_record(session, template, out_target, input_text, input_id=None)

    def _template_pdf(self, template: Template) -> Path:
        resolved_pdf = paths._resolve_project_file(template.pdf_path)
        if not resolved_pdf.is_file():
            # The template row is there but its PDF was moved or deleted on disk
            raise AppError(
                f"PDF for template {template.id} not found at {template.pdf_path}",
                status_code=404,
                error_code="TEMPLATE_PDF_NOT_FOUND",
                detail={"template_id": template.id, "pdf_path": template.pdf_path},
            )
        return resolved_pdf

    def _output_target(self, resolved_pdf: Path) -> Path:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        out_dir = resolved_pdf.parent
        if FIREFORM_DESKTOP:
            # In desktop mode PROJECT_ROOT is the PyInstaller temp dir; write
            # filled PDFs to the persistent DATA_DIR so they survive restarts.
            out_dir = DATA_DIR / "outputs"
            out_dir.mkdir(parents=True, exist_ok=True)
        target = out_dir / f"{resolved_pdf.stem}_{timestamp}_filled.pdf"
        copy = 2
        while target.exists():
            # Two forms saved in the same second must not overwrite each other
            target = out_dir / f"{resolved_pdf.stem}_{timestamp}_{copy}_filled.pdf"
            copy += 1
        return target

    def _sign_and_record(
        self, session: Session, template: Template, out_target: Path, input_text: str, input_id: UUID | None
    ) -> FormSubmission:
        signing_warning: str | None = None
        try:
            sign_pdf_if_configured(out_target)
        except Exception as exc:
            logger.warning(
                "PDF signing failed for %s; keeping unsigned PDF: %s",
                out_target,
                exc,
            )
            signing_warning = f"PDF was filled, but digital signing failed: {exc}"

        submission = FormSubmission(
            template_id=template.id,
            input_id=input_id,
            input_text=input_text,
            output_pdf_path=paths.make_storable_path(out_target),
        )
        created = create_form(session, submission)
        if signing_warning is not None:
            object.__setattr__(created, "_signing_warning", signing_warning)
        return created

    def list_submissions(self, session: Session) -> list[dict]:
        results = get_submissions(session)
        return [
            {
                "id": sub.id,
                "template_id": sub.template_id,
                "template_name": name or "Unknown Template",
                "input_text": sub.input_text,
                "output_pdf_path": sub.output_pdf_path,
                "created_at": sub.created_at.isoformat() if sub.created_at else None,
            }
            for sub, name in results
        ]

    def get_analytics(self, session: Session) -> dict:
        results = get_submissions_with_template(session)

        total_submissions = len(results)

        template_counts = Counter()
        daily_counts = Counter()
        words = []

        for sub, name in results:
            template_name = name or "Unknown Template"
            template_counts[template_name] += 1

            if sub.created_at:
                date_str = sub.created_at.strftime("%Y-%m-%d")
                daily_counts[date_str] += 1

            if sub.input_text:
                found_words = re.findall(r"\b[a-zA-Z]{3,15}\b", sub.input_text.lower())
                for w in found_words:
                    if w not in _STOPWORDS:
                        words.append(w)

        sorted_daily = [{"date": k, "count": v} for k, v in sorted(daily_counts.items())]
        sorted_templates = [{"template_name": k, "count": v} for k, v in template_counts.most_common()]
        common_terms = [{"word": k, "count": v} for k, v in Counter(words).most_common(12)]

        return {
            "total_submissions": total_submissions,
            "by_template": sorted_templates,
            "by_date": sorted_daily,
            "common_terms": common_terms,
        }

    def purge_submissions(self, session: Session, retention_days: int) -> int:
        cutoff_date = datetime.now(timezone.utc) - timedelta(days=retention_days)
        submissions = get_submissions_before(session, cutoff_date)

        purged_count = 0
        for sub in submissions:
            if sub.output_pdf_path:
                try:
                    resolved_out = paths._resolve_project_file(sub.output_pdf_path)
                    if resolved_out.exists() and resolved_out.is_file():
                        resolved_out.unlink()
                except Exception:
                    pass
            delete_form_submission(session, sub)
            purged_count += 1

        return purged_count
