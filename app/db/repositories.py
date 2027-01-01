from datetime import date, datetime, timezone
from uuid import UUID

from sqlalchemy import delete, or_, update
from sqlmodel import Session, select

from app.api.schemas.enums import JobStatus
from app.models import FormSubmission, Input, Job, Report, Template
from app.models.models import Profile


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

# Profiles
def get_current_profile(session: Session) -> Profile | None:
    return session.exec(select(Profile).order_by(Profile.updated_at.desc())).first()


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


def _owned_by(column, profile: Profile | None):
    """Rows of this profile, and rows saved before they had an owner."""
    if profile is None:
        return column.is_(None)
    return or_(column.is_(None), column == profile.profile_id)


def get_submissions_to_purge(
    session: Session, cutoff: datetime | None, owner: Profile | None, own_only: bool
) -> list:
    """Plain rows, not objects, so they stay readable after a commit or rollback."""
    statement = select(
        FormSubmission.id,
        FormSubmission.input_id,
        FormSubmission.profile_id,
        FormSubmission.input_text,
        FormSubmission.output_pdf_path,
    ).order_by(FormSubmission.id)
    if cutoff is not None:
        statement = statement.where(FormSubmission.created_at < cutoff)
    if own_only:
        statement = statement.where(_owned_by(FormSubmission.profile_id, owner))
    return list(session.exec(statement))


def get_submission_links(session: Session) -> list:
    """The id, input and PDF of every submission."""
    return list(session.exec(select(FormSubmission.id, FormSubmission.input_id, FormSubmission.output_pdf_path)))


def is_pdf_of_another_templates_submission(session: Session, template: Template) -> bool:
    statement = select(FormSubmission.id).where(
        FormSubmission.output_pdf_path == template.pdf_path, FormSubmission.template_id != template.id
    )
    return session.exec(statement).first() is not None


def delete_submission_row(session: Session, submission_id: int) -> bool:
    """False if it was already gone. The caller commits."""
    return session.exec(delete(FormSubmission).where(FormSubmission.id == submission_id)).rowcount > 0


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


def get_submissions_by_template(session: Session, template_id: int) -> list[FormSubmission]:
    statement = select(FormSubmission).where(FormSubmission.template_id == template_id)
    return list(session.exec(statement))


def get_jobs_by_template(session: Session, template_id: int) -> list[Job]:
    statement = select(Job).where(Job.template_id == template_id)
    return list(session.exec(statement))


def get_form_submission(session: Session, submission_id: int) -> FormSubmission | None:
    return session.get(FormSubmission, submission_id)


def clear_finished_job_narratives(session: Session, abandoned_before: datetime) -> None:
    """A job only needs its narrative until it ends, or until its worker is gone. The caller commits."""
    finished = Job.status.in_([JobStatus.completed, JobStatus.failed])
    session.exec(
        update(Job)
        .where(Job.input_text.is_not(None), or_(finished, Job.updated_at < abandoned_before))
        .values(input_text=None)
        .execution_options(synchronize_session=False)
    )


# Inputs
def create_input(session: Session, input_obj: Input) -> Input:
    if input_obj.profile_id is None:
        profile = get_current_profile(session)
        input_obj.profile_id = profile.profile_id if profile else None
    session.add(input_obj)
    session.commit()
    session.refresh(input_obj)
    return input_obj


def get_input(session: Session, input_id: UUID) -> Input | None:
    return session.get(Input, input_id)


def input_exists(session: Session, input_id: UUID) -> bool:
    """Ask the database, not the session, which may still hold a deleted row."""
    return session.exec(select(Input.input_id).where(Input.input_id == input_id)).first() is not None


def get_unused_inputs(
    session: Session,
    cutoff: datetime | None = None,
    owner: Profile | None = None,
    own_only: bool = False,
) -> list:
    """Plain rows of the inputs no submission points to."""
    used = select(FormSubmission.input_id).where(FormSubmission.input_id.is_not(None))
    statement = (
        select(Input.input_id, Input.profile_id, Input.status, Input.transcript, Input.updated_at)
        .where(Input.input_id.not_in(used))
        .order_by(Input.created_at)
    )
    if cutoff is not None:
        statement = statement.where(Input.created_at < cutoff)
    if own_only:
        statement = statement.where(_owned_by(Input.profile_id, owner))
    return list(session.exec(statement))


def delete_input_row(session: Session, input_id: UUID) -> None:
    """The caller commits."""
    session.exec(delete(Input).where(Input.input_id == input_id))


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


def list_reports(session: Session) -> list[Report]:
    return list(session.exec(select(Report)))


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


