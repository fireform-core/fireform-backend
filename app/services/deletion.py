"""Delete submissions together with every other copy of the incident.

A narrative is stored in more places than its submission: the input it came from,
the recording, the background job that filled the form, and the periodic reports.
Everything that deletes submissions goes through here so none of them is missed.
"""

import copy
import logging
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel

from app.api.schemas.enums import InputStatus
from app.api.schemas.reporting import PeriodicReport
from app.core import paths
from app.core.config import AUDIO_DIR
from app.core.errors.base import AppError
from app.db.repositories import (
    clear_finished_job_narratives,
    delete_input_row,
    delete_submission_row,
    get_submission_links,
    get_submissions_to_purge,
    get_unused_inputs,
    list_reports,
    list_templates,
)
from app.models import FormSubmission, Report
from app.models.models import Profile
from app.services.reporting import ReportingService

logger = logging.getLogger(__name__)

# A background job or transcription not updated for this long has lost its worker
_WORKER_LIMIT = timedelta(days=1)


@dataclass
class PurgeResult:
    submissions: int = 0
    recordings: int = 0
    reports: int = 0
    # Kept because a file could not be deleted. The next purge tries again.
    failed: int = 0
    # Recordings that are still being transcribed
    in_progress: int = 0


class _AlreadyDeletedError(Exception):
    """Another request deleted the row first."""


def is_own(submission: FormSubmission, profile: Profile | None) -> bool:
    """Submissions saved before they had an owner count as everyone's."""
    return submission.profile_id is None or (
        profile is not None and submission.profile_id == profile.profile_id
    )


def delete_submissions(
    session: Session, submissions: list[FormSubmission], also_delete: list[SQLModel] | None = None
) -> None:
    """Delete all of these submissions, or none of them if a file can't be deleted.

    ``also_delete`` are other rows to delete in the same transaction, in this order.
    """
    cleaner = _Cleaner(session)
    deleted = {(submission.id, submission.output_pdf_path) for submission in submissions}
    try:
        with _all_or_nothing(session) as files:
            for submission in submissions:
                cleaner.delete_submission(submission, files)
            for report in cleaner.reports_to_clean(deleted):
                cleaner.clean_report(report, files)
            for row in also_delete or []:
                session.delete(row)
                session.flush()
            clear_finished_job_narratives(session, datetime.now(timezone.utc) - _WORKER_LIMIT)
    except OSError as exc:
        logger.warning("Submission not deleted: %s", exc)
        raise AppError(
            "A file could not be deleted. Close it if it is open in another program, then try again.",
            status_code=409,
            error_code="FILE_DELETE_FAILED",
        ) from exc
    except _AlreadyDeletedError as exc:
        raise AppError("Submission not found", status_code=404, error_code="SUBMISSION_NOT_FOUND") from exc


def purge(
    session: Session,
    cutoff: datetime | None = None,
    owner: Profile | None = None,
    own_only: bool = False,
    dry_run: bool = False,
) -> PurgeResult:
    """Delete everything created before ``cutoff``, or everything if there is none.

    ``own_only`` leaves other profiles' data alone. ``dry_run`` goes through the same
    steps without writing, so it counts what a real purge would delete.
    """
    result = PurgeResult()
    cleaner = _Cleaner(session)

    # One transaction per item, so a locked file only keeps the item it belongs to
    def run(step, *args) -> int | None:
        if dry_run:
            return step(*args, None)
        try:
            with _all_or_nothing(session) as files:
                return step(*args, files)
        except _AlreadyDeletedError:
            return None
        except (OSError, IntegrityError) as exc:
            logger.warning("Not purged: %s", exc)
            result.failed += 1
            return None

    for submission in get_submissions_to_purge(session, cutoff, owner, own_only):
        recordings = run(cleaner.delete_submission, submission)
        if recordings is not None:
            result.submissions += 1
            result.recordings += recordings

    # Inputs that never became a submission, such as a dictation nobody used
    for record in get_unused_inputs(session, cutoff, owner, own_only):
        if record.input_id not in cleaner.unused_inputs:
            continue  # it went with a submission above
        if _is_transcribing(record):
            result.in_progress += 1
            continue
        result.recordings += run(cleaner.delete_input, record.input_id) or 0

    for report in cleaner.reports_to_clean():
        if run(cleaner.clean_report, report) is not None:
            result.reports += 1

    if not dry_run:
        clear_finished_job_narratives(session, datetime.now(timezone.utc) - _WORKER_LIMIT)
        session.commit()
    return result


class _Files:
    """Files being deleted. They are only moved aside until the database has the change."""

    def __init__(self) -> None:
        self._moved: list[tuple[Path, Path]] = []

    def delete(self, path: Path) -> None:
        if path.is_file():
            aside = path.with_name(f"{path.name}.deleting")
            path.replace(aside)
            self._moved.append((path, aside))

    def put_back(self) -> None:
        for path, aside in self._moved:
            try:
                aside.replace(path)
            except OSError:
                logger.exception("Could not restore %s from %s", path, aside)

    def finish(self) -> None:
        for _, aside in self._moved:
            try:
                aside.unlink()
            except OSError:
                logger.exception("Could not delete %s", aside)


@contextmanager
def _all_or_nothing(session: Session) -> Iterator[_Files]:
    files = _Files()
    try:
        yield files
        session.commit()
    except BaseException:
        session.rollback()
        files.put_back()
        raise
    files.finish()


class _Cleaner:
    """Deletes submissions and what only they use.

    Who uses what is read once and then kept up to date here, so a purge doesn't
    query it again for every submission. Passing ``files=None`` only does the counting.
    """

    def __init__(self, session: Session) -> None:
        self._session = session
        links = get_submission_links(session)
        self._deleted: set[tuple[int, str]] = set()
        self._input_users = Counter(link.input_id for link in links if link.input_id)
        # A template can be made from a filled PDF, and then still needs the file
        self._pdf_users = Counter(link.output_pdf_path for link in links)
        self._pdf_users.update(template.pdf_path for template in list_templates(session))

        self.unused_inputs = set()
        self._unused_by_narrative = defaultdict(list)
        for record in get_unused_inputs(session):
            self.unused_inputs.add(record.input_id)
            if record.transcript:
                self._unused_by_narrative[record.transcript].append(record)

        self._recordings = defaultdict(list)
        if AUDIO_DIR.is_dir():
            for path in AUDIO_DIR.iterdir():
                self._recordings[path.name.partition(".")[0]].append(path)

    def delete_submission(self, submission, files: _Files | None) -> int:
        """Delete a submission, its PDF and its narrative. Returns how many recordings went with it."""
        pdf_path = submission.output_pdf_path
        inputs = []
        if submission.input_id and self._input_users[submission.input_id] == 1:
            inputs.append(submission.input_id)
        # Live dictation saves an input of its own, and the form can then be filled from
        # the text alone. In that case only the narrative ties the two together.
        inputs += [
            record.input_id
            for record in self._unused_by_narrative.get(submission.input_text, [])
            if record.input_id in self.unused_inputs and record.profile_id in (None, submission.profile_id)
        ]

        if files is not None:
            # First the submission, then its input: the foreign key points that way
            if not delete_submission_row(self._session, submission.id):
                raise _AlreadyDeletedError
            if pdf_path and self._pdf_users[pdf_path] == 1:
                self._delete_pdf(pdf_path, files)
        recordings = sum(self.delete_input(input_id, files) for input_id in inputs)

        # Last, because a step that failed must leave these as they were
        self._deleted.add((submission.id, pdf_path))
        self.unused_inputs.difference_update(inputs)
        self._pdf_users[pdf_path] -= 1
        if submission.input_id:
            self._input_users[submission.input_id] -= 1
        return recordings

    def delete_input(self, input_id: UUID, files: _Files | None) -> int:
        recordings = self._recordings.get(str(input_id), [])
        if files is not None:
            for recording in recordings:
                files.delete(recording)
            delete_input_row(self._session, input_id)
        return len(recordings)

    def reports_to_clean(self, deleted: set[tuple[int, str]] | None = None) -> list[Report]:
        """Saved reports with narratives of these deleted submissions, or of any if None."""
        reports = list_reports(self._session)
        existing = self._existing_submissions()
        return [
            report
            for report in reports
            if any(
                _is_deleted(item, existing) and (deleted is None or (item["id"], item["output_pdf_path"]) in deleted)
                for item in (report.json_data or {}).get("submissions", [])
            )
        ]

    def clean_report(self, report: Report, files: _Files | None) -> int:
        """Remove deleted submissions' narratives from a saved report. Its totals stay."""
        if files is None:
            return 1
        data = copy.deepcopy(report.json_data)  # a changed copy, or the update isn't noticed
        existing = self._existing_submissions()
        for item in data["submissions"]:
            if _is_deleted(item, existing):
                item.update(input_text=None, output_pdf_path="", pdf_url=None)
        report.json_data = data
        self._session.add(report)

        # The PDF shows the start of each narrative. Reports of the same period share
        # one file, which holds the latest of them, so only that one may write it.
        if report.pdf_path and Path(report.pdf_path).is_file() and self._is_latest(report):
            files.delete(Path(report.pdf_path))
            ReportingService()._generate_pdf(Path(report.pdf_path), PeriodicReport.model_validate(data))
        return 1

    def _existing_submissions(self) -> set[tuple[int, str]]:
        # Read again after the reports are: a form can be filled and reported during a purge
        return {(link.id, link.output_pdf_path) for link in get_submission_links(self._session)} - self._deleted

    def _is_latest(self, report: Report) -> bool:
        same_file = [r for r in list_reports(self._session) if r.pdf_path == report.pdf_path and r.generated_at]
        return report.report_id == max(same_file, key=lambda r: r.generated_at).report_id

    def _delete_pdf(self, stored_path: str, files: _Files) -> None:
        try:
            pdf = paths._resolve_project_file(stored_path)
        except HTTPException:
            logger.warning("Not deleting a file outside the data folder: %s", stored_path)
        else:
            files.delete(pdf)


def _is_deleted(item: dict, existing: set[tuple[int, str]]) -> bool:
    # The path too, because SQLite can give a new submission the id of a deleted one
    return bool(item.get("output_pdf_path")) and (item["id"], item["output_pdf_path"]) not in existing


def _is_transcribing(record) -> bool:
    if record.status not in (InputStatus.queued, InputStatus.transcribing):
        return False
    updated_at = record.updated_at
    if updated_at.tzinfo is None:  # SQLite returns it without one
        updated_at = updated_at.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - updated_at < _WORKER_LIMIT
