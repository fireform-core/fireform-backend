from datetime import date, datetime, timezone
from uuid import UUID

from sqlmodel import Session, select

from app.models import (
    Extraction,
    FormSubmission,
    Incident,
    IncidentEmbedding,
    Input,
    Job,
    Report,
    Template,
)

# Templates
def create_template(session: Session, template: Template) -> Template:
    session.add(template)
    session.commit()
    session.refresh(template)
    return template

def get_template(session: Session, template_id: int) -> Template | None:
    return session.get(Template, template_id)


def list_templates(session: Session) -> list[Template]:
    statement = select(Template).order_by(Template.created_at.desc(), Template.id.desc())
    return list(session.exec(statement))


def update_template(session: Session, template: Template) -> Template:
    session.add(template)
    session.commit()
    session.refresh(template)
    return template

# Forms
def create_form(session: Session, form: FormSubmission) -> FormSubmission:
    session.add(form)
    session.commit()
    session.refresh(form)
    return form


def get_submissions(session: Session) -> list[tuple[FormSubmission, str | None]]:
    statement = (
        select(FormSubmission, Template.name)
        .join(Template, FormSubmission.template_id == Template.id, isouter=True)
        .order_by(FormSubmission.created_at.desc(), FormSubmission.id.desc())
    )
    return list(session.exec(statement).all())


def get_submissions_with_template(session: Session) -> list[tuple[FormSubmission, str | None]]:
    statement = select(FormSubmission, Template.name).join(
        Template, FormSubmission.template_id == Template.id, isouter=True
    )
    return list(session.exec(statement).all())


def get_submissions_before(session: Session, cutoff: datetime) -> list[FormSubmission]:
    statement = select(FormSubmission).where(FormSubmission.created_at < cutoff)
    return list(session.exec(statement))


# Jobs
def create_job(session: Session, job: Job) -> Job:
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


def get_job(session: Session, job_id: int) -> Job | None:
    return session.get(Job, job_id)


def get_job_by_uuid(session: Session, job_uuid: str) -> Job | None:
    statement = select(Job).where(Job.job_id == job_uuid)
    return session.exec(statement).first()


def get_job_by_celery_id(session: Session, celery_task_id: str) -> Job | None:
    statement = select(Job).where(Job.celery_task_id == celery_task_id)
    return session.exec(statement).first()


def update_job(session: Session, job: Job) -> Job:
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


def delete_template(session: Session, template: Template) -> None:
    session.delete(template)
    session.commit()


def get_submissions_by_template(session: Session, template_id: int) -> list[FormSubmission]:
    statement = select(FormSubmission).where(FormSubmission.template_id == template_id)
    return list(session.exec(statement))


def get_jobs_by_template(session: Session, template_id: int) -> list[Job]:
    statement = select(Job).where(Job.template_id == template_id)
    return list(session.exec(statement))


def get_form_submission(session: Session, submission_id: int) -> FormSubmission | None:
    return session.get(FormSubmission, submission_id)


def delete_form_submission(session: Session, submission: FormSubmission) -> None:
    session.delete(submission)
    session.commit()


# Inputs
def create_input(session: Session, input_obj: Input) -> Input:
    session.add(input_obj)
    session.commit()
    session.refresh(input_obj)
    return input_obj


def get_input(session: Session, input_id: UUID) -> Input | None:
    return session.get(Input, input_id)


def update_input(session: Session, input_obj: Input) -> Input:
    session.add(input_obj)
    session.commit()
    session.refresh(input_obj)
    return input_obj


# Reports
def create_report(session: Session, report: Report) -> Report:
    session.add(report)
    session.commit()
    session.refresh(report)
    return report


def get_report(session: Session, report_id: UUID) -> Report | None:
    return session.get(Report, report_id)


def update_report(session: Session, report: Report) -> Report:
    session.add(report)
    session.commit()
    session.refresh(report)
    return report


# Submissions for Reporting
def get_submissions_in_date_range(
    session: Session, start_date: date, end_date: date
) -> list[tuple[FormSubmission, str | None]]:
    start_dt = datetime.combine(start_date, datetime.min.time(), tzinfo=timezone.utc)
    end_dt = datetime.combine(end_date, datetime.max.time(), tzinfo=timezone.utc)
    statement = (
        select(FormSubmission, Template.name)
        .join(Template, FormSubmission.template_id == Template.id, isouter=True)
        .where(
            FormSubmission.created_at >= start_dt,
            FormSubmission.created_at <= end_dt,
        )
        .order_by(FormSubmission.created_at.asc(), FormSubmission.id.asc())
    )
    return list(session.exec(statement).all())

# Incidents
def get_incident_with_context(
    session: Session,
    incident_id: UUID,
) -> tuple[Incident, Extraction, Input] | None:
    """Retrieve a non-deleted incident with its extraction and input."""
    statement = (
        select(Incident, Extraction, Input)
        .join(Extraction, Incident.extract_id == Extraction.extract_id)
        .join(Input, Extraction.input_id == Input.input_id)
        .where(
            Incident.incident_id == incident_id,
            Incident.deleted_at.is_(None),
        )
    )
    return session.exec(statement).first()


# Incident Embeddings
def save_incident_embedding(
    session: Session,
    embedding: IncidentEmbedding,
) -> IncidentEmbedding:
    """Create or replace the active embedding for an incident."""
    existing = session.exec(
        select(IncidentEmbedding).where(
            IncidentEmbedding.incident_id == embedding.incident_id
        )
    ).first()

    if existing:
        existing.embedding = embedding.embedding
        existing.model_name = embedding.model_name
        existing.model_version = embedding.model_version
        existing.updated_at = datetime.now(timezone.utc)
        session.add(existing)
        result = existing
    else:
        session.add(embedding)
        result = embedding

    session.commit()
    session.refresh(result)
    return result


def get_incident_embedding(
    session: Session,
    incident_id: UUID,
) -> IncidentEmbedding | None:
    return session.exec(
        select(IncidentEmbedding).where(
            IncidentEmbedding.incident_id == incident_id
        )
    ).first()


def list_incident_embeddings(
    session: Session,
) -> list[IncidentEmbedding]:
    statement = (
        select(IncidentEmbedding)
        .join(Incident, Incident.incident_id == IncidentEmbedding.incident_id)
        .where(Incident.deleted_at.is_(None))
    )
    return list(session.exec(statement))

def list_incident_embeddings_with_incidents(session: Session):
    """Return active incident embeddings with their incident records."""
    statement = (
        select(IncidentEmbedding, Incident)
        .join(
            Incident,
            Incident.incident_id == IncidentEmbedding.incident_id,
        )
        .where(Incident.deleted_at.is_(None))
    )
    return list(session.exec(statement).all())


