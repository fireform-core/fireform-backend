"""Deleting a submission must remove every copy of the incident (#811), and people
can delete their own submissions without touching anyone else's (#747).
"""

import importlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from pypdf import PdfReader
from sqlalchemy import delete, event
from sqlmodel import Session, select

from app.api.schemas.enums import InputStatus, InputType, JobStatus, JobType, OutputFormat, PeriodType
from app.core.config import API_PREFIX
from app.models import FormSubmission, Input, Job, Report, Template
from app.models.models import Profile
from app.services.form import FormService
from app.services.reporting import ReportingService

FORMS = f"{API_PREFIX}/forms"
OWN = f"{FORMS}/submissions"
NARRATIVE = "Smoke at 12 Oak Street, Jane Roe injured"


@pytest.fixture(autouse=True)
def _enforce_foreign_keys(test_engine, _reset_tables):
    """The real database does, and it makes the order of the deletes matter."""
    connection = test_engine.raw_connection()
    connection.execute("PRAGMA foreign_keys=ON")
    yield
    connection.rollback()
    connection.execute("PRAGMA foreign_keys=OFF")
    connection.close()


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    """Keep every file these tests create or delete inside tmp_path."""
    monkeypatch.setattr("app.core.paths.PROJECT_ROOT", tmp_path)
    monkeypatch.setattr("app.core.paths.DATA_DIR", tmp_path)
    monkeypatch.setattr("app.services.reporting.REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr("app.services.deletion.AUDIO_DIR", tmp_path / "audio")
    (tmp_path / "audio").mkdir()
    return tmp_path


def _days_ago(days):
    return datetime.now(timezone.utc) - timedelta(days=days)


def _save(db, row):
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _template(db):
    return _save(db, Template(name="ICS", fields={}, pdf_path="template.pdf"))


def _profile(db, name="Ana", updated_days_ago=0):
    # The current profile is the one updated last
    return _save(db, Profile(name=name, profession="Fire", role="Chief", updated_at=_days_ago(updated_days_ago)))


def _input(db, data_dir, text=NARRATIVE, days=0, audio=False, **kwargs):
    kwargs.setdefault("status", InputStatus.ready)
    record = _save(db, Input(
        input_type=InputType.voice, transcript=text, created_at=_days_ago(days), updated_at=_days_ago(days), **kwargs,
    ))
    if audio:
        (data_dir / "audio" / f"{record.input_id}.wav").write_bytes(b"audio")
    return record


def _submission(db, data_dir, template, record=None, days=0, text=NARRATIVE, profile=None):
    pdf = data_dir / f"{uuid4().hex}_filled.pdf"
    pdf.write_bytes(b"%PDF")
    return _save(db, FormSubmission(
        template_id=template.id,
        input_id=record.input_id if record else None,
        input_text=text,
        output_pdf_path=pdf.name,
        created_at=_days_ago(days),
        profile_id=profile.profile_id if profile else None,
    ))


def _job(db, template, status=JobStatus.completed, text=NARRATIVE):
    return _save(db, Job(
        celery_task_id=uuid4().hex, job_type=JobType.form_generation, template_id=template.id,
        input_text=text, status=status,
    ))


def _report(db, submission):
    report = _save(db, Report(
        period_type=PeriodType.monthly, year=submission.created_at.year, month=submission.created_at.month,
        output_format=OutputFormat.both,
    ))
    ReportingService().generate_report(db, report.report_id)
    return report


def _run_nightly_task(db, monkeypatch, days):
    task = importlib.import_module("app.tasks.purge")
    monkeypatch.setattr(task, "get_session", lambda: iter([db]))
    return task.purge_old_submissions(days)


def _lock(monkeypatch, *names):
    """Make these files impossible to delete or move, like a PDF that is open in a viewer on Windows."""
    for method in ("unlink", "replace"):
        original = getattr(Path, method)

        def fail_if_locked(self, *args, _original=original, **kwargs):
            if self.name in names:
                raise PermissionError(f"{self.name} is open")
            return _original(self, *args, **kwargs)

        monkeypatch.setattr(Path, method, fail_if_locked)


def _files(data_dir):
    return {path.relative_to(data_dir): path.read_bytes() for path in data_dir.rglob("*") if path.is_file()}


def _pdf_text(path):
    return PdfReader(path).pages[0].extract_text()


# --- Every copy goes ---------------------------------------------------------


@pytest.mark.parametrize("how", ["one", "own", "purge", "own_purge", "own_all", "nightly", "template"])
def test_no_copy_of_the_incident_is_left(client, db, data_dir, monkeypatch, how):
    template = _template(db)
    record = _input(db, data_dir, days=40, audio=True)
    sub = _submission(db, data_dir, template, record, days=40)
    pdf = data_dir / sub.output_pdf_path
    _job(db, template)
    report = _report(db, sub)
    report_pdf = Path(report.pdf_path)
    assert "Oak Street" in PdfReader(report_pdf).pages[0].extract_text()

    if how == "nightly":
        _run_nightly_task(db, monkeypatch, 30)
    else:
        method, url = {
            "one": ("DELETE", f"{FORMS}/{sub.id}"),
            "own": ("DELETE", f"{OWN}/{sub.id}"),
            "purge": ("POST", f"{FORMS}/purge?days=30"),
            "own_purge": ("POST", f"{OWN}/purge?days=30"),
            "own_all": ("POST", f"{OWN}/purge?all=true"),
            "template": ("DELETE", f"{API_PREFIX}/templates/{template.id}"),
        }[how]
        resp = client.request(method, url)
        assert resp.status_code == 200, resp.json()

    db.expire_all()
    report = db.exec(select(Report)).one()  # the nightly task closes the session it was given
    assert db.exec(select(FormSubmission)).all() == []
    assert not pdf.exists()
    assert db.exec(select(Input)).all() == []
    assert list((data_dir / "audio").iterdir()) == []
    assert all(job.input_text is None for job in db.exec(select(Job)))
    assert NARRATIVE not in str(report.json_data)
    assert "Oak Street" not in PdfReader(report_pdf).pages[0].extract_text()


def test_a_report_still_opens_and_keeps_its_totals(client, db, data_dir):
    template = _template(db)
    gone = _submission(db, data_dir, template, days=40)
    kept = _submission(db, data_dir, template, days=40, text="Kitchen fire on Elm Road")
    report = _report(db, gone)

    client.delete(f"{FORMS}/{gone.id}")

    body = client.get(f"{API_PREFIX}/reports/{report.report_id}").json()
    assert body["summary"]["total_submissions"] == 2
    items = {item["id"]: item for item in body["submissions"]}
    assert items[gone.id]["input_text"] is None
    assert items[gone.id]["pdf_url"] is None
    assert items[kept.id]["input_text"] == "Kitchen fire on Elm Road"


def test_an_input_goes_with_the_last_submission_that_uses_it(client, db, data_dir):
    template = _template(db)
    record = _input(db, data_dir, audio=True)
    first = _submission(db, data_dir, template, record)
    second = _submission(db, data_dir, template, record)

    client.delete(f"{FORMS}/{first.id}")
    db.expire_all()
    assert db.get(Input, record.input_id) is not None
    assert len(list((data_dir / "audio").iterdir())) == 1

    client.delete(f"{FORMS}/{second.id}")
    db.expire_all()
    assert db.exec(select(Input)).all() == []
    assert list((data_dir / "audio").iterdir()) == []


def test_deleting_a_submission_removes_the_dictation_it_was_typed_from(client, db, data_dir):
    # Live dictation saves its own input, and the app then fills with the text only
    template = _template(db)
    _input(db, data_dir)
    other = _input(db, data_dir, text="A different incident")
    sub = _submission(db, data_dir, template, _input(db, data_dir))

    client.delete(f"{FORMS}/{sub.id}")

    db.expire_all()
    assert [r.input_id for r in db.exec(select(Input))] == [other.input_id]


def test_a_pdf_another_submission_uses_is_kept(client, db, data_dir):
    template = _template(db)
    first = _submission(db, data_dir, template)
    second = _submission(db, data_dir, template)
    second.output_pdf_path = first.output_pdf_path
    _save(db, second)

    client.delete(f"{FORMS}/{first.id}")

    assert (data_dir / second.output_pdf_path).exists()


def test_a_pdf_that_is_also_a_template_is_kept(client, db, data_dir):
    template = _template(db)
    sub = _submission(db, data_dir, template)
    _save(db, Template(name="Made from a filled form", fields={}, pdf_path=sub.output_pdf_path))
    pdf = data_dir / sub.output_pdf_path

    client.delete(f"{FORMS}/{sub.id}")

    assert pdf.exists()


def test_deleting_a_template_keeps_a_submission_pdf_it_was_made_from(client, db, data_dir):
    sub = _submission(db, data_dir, _template(db))
    copy = _save(db, Template(name="Made from a filled form", fields={}, pdf_path=sub.output_pdf_path))

    assert client.delete(f"{API_PREFIX}/templates/{copy.id}").status_code == 200

    assert (data_dir / sub.output_pdf_path).exists()


def test_a_job_whose_worker_died_loses_its_narrative(client, db, data_dir):
    job = _job(db, _template(db), status=JobStatus.processing)
    job.updated_at = _days_ago(3)
    _save(db, job)

    client.post(f"{FORMS}/purge?days=30")

    db.refresh(job)
    assert job.input_text is None


def test_a_running_job_keeps_its_narrative(client, db, data_dir):
    template = _template(db)
    job = _job(db, template, status=JobStatus.processing)
    sub = _submission(db, data_dir, template)

    client.delete(f"{FORMS}/{sub.id}")

    db.refresh(job)
    assert job.input_text == NARRATIVE


# --- What a purge covers -----------------------------------------------------


def test_purge_removes_old_inputs_that_never_became_a_submission(client, db, data_dir):
    _input(db, data_dir, days=40, audio=True)
    new = _input(db, data_dir, days=1, audio=True)

    body = client.post(f"{FORMS}/purge?days=30").json()

    assert body["purged_count"] == 0
    assert body["recordings_deleted"] == 1
    db.expire_all()
    assert [r.input_id for r in db.exec(select(Input))] == [new.input_id]


def test_purge_leaves_a_recording_that_is_being_transcribed(client, db, data_dir):
    running = _input(db, data_dir, text=None, audio=True, status=InputStatus.transcribing)
    _input(db, data_dir, text=None, days=3, audio=True, status=InputStatus.transcribing)  # its worker died

    body = client.post(f"{OWN}/purge?all=true").json()

    assert body["in_progress_count"] == 1
    db.expire_all()
    assert [r.input_id for r in db.exec(select(Input))] == [running.input_id]


def test_delete_everything_keeps_templates_and_the_profile(client, db, data_dir):
    template = _template(db)
    profile = _profile(db)
    _submission(db, data_dir, template, profile=profile)
    _submission(db, data_dir, template, days=400, profile=profile)

    assert client.post(f"{OWN}/purge?all=true").json()["purged_count"] == 2

    db.expire_all()
    assert db.exec(select(FormSubmission)).all() == []
    assert db.exec(select(Template)).one()
    assert db.exec(select(Profile)).one()


@pytest.mark.parametrize("url", [f"{FORMS}/purge?days=30", f"{OWN}/purge?days=30", f"{OWN}/purge?all=true"])
def test_dry_run_counts_what_a_purge_deletes_and_changes_nothing(client, db, data_dir, url):
    template = _template(db)
    record = _input(db, data_dir, days=40, audio=True)
    old = _submission(db, data_dir, template, record, days=40)
    _submission(db, data_dir, template, record, days=40)
    _submission(db, data_dir, template, _input(db, data_dir, audio=True))
    _input(db, data_dir, text="Never used", days=50, audio=True)
    report = _report(db, old)
    report_pdf = Path(report.pdf_path).read_bytes()
    files = sorted(data_dir.rglob("*"))

    preview = client.post(f"{url}&dry_run=true").json()

    db.expire_all()
    assert sorted(data_dir.rglob("*")) == files
    assert Path(report.pdf_path).read_bytes() == report_pdf
    assert len(db.exec(select(FormSubmission)).all()) == 3
    assert len(db.exec(select(Input)).all()) == 3
    assert NARRATIVE in str(report.json_data)

    db.rollback()
    result = client.post(url).json()
    assert preview.pop("dry_run") is True
    assert result.pop("dry_run") is False
    assert preview == result
    assert result["purged_count"] == (3 if "all=true" in url else 2)
    assert result["recordings_deleted"] == (3 if "all=true" in url else 2)
    assert result["reports_updated"] == 1


def test_dry_run_does_not_write_to_the_database(client, db, data_dir, test_engine):
    # A write would lock SQLite, and forms could not be filled while the count loads
    template = _template(db)
    _report(db, _submission(db, data_dir, template, _input(db, data_dir), days=40))
    statements = []
    event.listen(test_engine, "before_cursor_execute", lambda *args: statements.append(args[2]))

    client.post(f"{OWN}/purge?all=true&dry_run=true")

    assert statements
    assert all(sql.lstrip().upper().startswith(("SELECT", "PRAGMA")) for sql in statements)


# --- Files that can't be deleted ---------------------------------------------


def test_a_submission_is_kept_when_its_pdf_cannot_be_deleted(client, db, data_dir, monkeypatch):
    sub = _submission(db, data_dir, _template(db), _input(db, data_dir))
    with monkeypatch.context() as patch:
        _lock(patch, sub.output_pdf_path)
        resp = client.delete(f"{FORMS}/{sub.id}")
    assert resp.status_code == 409
    assert resp.json()["error_code"] == "FILE_DELETE_FAILED"
    db.expire_all()
    assert db.get(FormSubmission, sub.id) is not None

    assert client.delete(f"{FORMS}/{sub.id}").status_code == 200


def test_purge_reports_what_it_could_not_delete(client, db, data_dir, monkeypatch):
    template = _template(db)
    locked = _submission(db, data_dir, template, days=40)
    _submission(db, data_dir, template, days=40)
    with monkeypatch.context() as patch:
        _lock(patch, locked.output_pdf_path)
        body = client.post(f"{FORMS}/purge?days=30").json()
    assert (body["status"], body["purged_count"], body["failed_count"]) == ("partial", 1, 1)
    db.expire_all()
    assert [s.id for s in db.exec(select(FormSubmission))] == [locked.id]

    assert client.post(f"{FORMS}/purge?days=30").json()["status"] == "success"


def test_a_template_is_kept_when_a_submission_pdf_cannot_be_deleted(client, db, data_dir, monkeypatch):
    template = _template(db)
    _submission(db, data_dir, template, _input(db, data_dir, audio=True))
    locked = _submission(db, data_dir, template)
    files = _files(data_dir)
    _lock(monkeypatch, locked.output_pdf_path)

    resp = client.delete(f"{API_PREFIX}/templates/{template.id}")

    assert resp.status_code == 409
    assert _files(data_dir) == files  # the other submission was kept too, so it needs its files
    db.expire_all()
    assert db.get(Template, template.id) is not None
    assert db.get(FormSubmission, locked.id) is not None


def test_a_report_that_cannot_be_rewritten_is_retried(client, db, data_dir, monkeypatch):
    sub = _submission(db, data_dir, _template(db), days=40)
    report = _report(db, sub)

    def fail(*_args):
        raise PermissionError("report is open")

    with monkeypatch.context() as patch:
        patch.setattr(ReportingService, "_generate_pdf", fail)
        body = client.post(f"{FORMS}/purge?days=30").json()
    assert (body["status"], body["purged_count"], body["failed_count"]) == ("partial", 1, 1)

    assert client.post(f"{FORMS}/purge?days=30").json()["reports_updated"] == 1
    db.expire_all()
    assert NARRATIVE not in str(report.json_data)


def test_a_locked_report_leaves_the_submission_whole(client, db, data_dir, monkeypatch):
    sub = _submission(db, data_dir, _template(db), _input(db, data_dir, audio=True))
    report = _report(db, sub)
    files = _files(data_dir)
    _lock(monkeypatch, Path(report.pdf_path).name)

    assert client.delete(f"{FORMS}/{sub.id}").status_code == 409

    assert _files(data_dir) == files
    db.expire_all()
    assert db.get(FormSubmission, sub.id) is not None
    assert NARRATIVE in str(report.json_data)


def test_a_locked_report_does_not_block_other_submissions(client, db, data_dir, monkeypatch):
    template = _template(db)
    old = _submission(db, data_dir, template, days=40)
    report = _report(db, old)
    other = _submission(db, data_dir, template, text="Kitchen fire on Elm Road")
    _lock(monkeypatch, Path(report.pdf_path).name)
    assert client.post(f"{FORMS}/purge?days=30").json()["failed_count"] == 1

    assert client.delete(f"{FORMS}/{other.id}").status_code == 200


def test_a_report_is_cleaned_after_its_submission_id_is_reused(client, db, data_dir, monkeypatch):
    # SQLite gives the next submission the id of the last one if that was deleted
    template = _template(db)
    old = _submission(db, data_dir, template, days=40)
    old_id = old.id
    report = _report(db, old)
    with monkeypatch.context() as patch:
        _lock(patch, Path(report.pdf_path).name)
        client.post(f"{FORMS}/purge?days=30")
    db.expire_all()
    assert _submission(db, data_dir, template, text="Kitchen fire on Elm Road").id == old_id

    assert client.post(f"{FORMS}/purge?days=30").json()["reports_updated"] == 1
    db.expire_all()
    assert NARRATIVE not in str(report.json_data)


def test_cleaning_an_old_report_keeps_the_newer_one_with_the_same_file(client, db, data_dir):
    # Reports of the same period share a file, which holds the one generated last
    template = _template(db)
    gone = _submission(db, data_dir, template, days=40)
    old = _report(db, gone)
    added = _submission(db, data_dir, template, days=40, text="Kitchen fire on Elm Road")
    new = _report(db, added)
    _save(db, Report(  # the oldest row, whatever order the database returns them in
        period_type=old.period_type, year=old.year, month=old.month, output_format=old.output_format,
        json_data=old.json_data, pdf_path=old.pdf_path, generated_at=_days_ago(2),
    ))
    assert old.pdf_path == new.pdf_path

    client.delete(f"{FORMS}/{gone.id}")

    db.expire_all()
    text = _pdf_text(new.pdf_path)
    assert "Elm Road" in text
    assert "Oak Street" not in text
    assert all(NARRATIVE not in str(r.json_data) for r in db.exec(select(Report)))


def test_an_unexpected_error_puts_the_files_back(client, db, data_dir, monkeypatch):
    sub = _submission(db, data_dir, _template(db), _input(db, data_dir, audio=True))
    _report(db, sub)
    files = _files(data_dir)

    def fail(*_args):
        raise ValueError("bad report")

    monkeypatch.setattr(ReportingService, "_generate_pdf", fail)
    with pytest.raises(ValueError):
        FormService().delete_submission(db, sub.id)

    assert _files(data_dir) == files
    db.expire_all()
    assert db.get(FormSubmission, sub.id) is not None


def test_purge_skips_a_submission_someone_else_just_deleted(db, data_dir, test_engine, monkeypatch):
    template = _template(db)
    _submission(db, data_dir, template, days=40)
    second_id = _submission(db, data_dir, template, days=40).id

    @event.listens_for(db, "after_commit", once=True)
    def delete_the_second(_session):
        with test_engine.begin() as connection:
            connection.execute(delete(FormSubmission).where(FormSubmission.id == second_id))

    result = FormService().purge_submissions(db, 30)

    assert (result.submissions, result.failed) == (1, 0)


def test_a_form_filled_and_reported_during_a_purge_stays_in_the_report(db, data_dir):
    template = _template(db)
    _submission(db, data_dir, template, days=40)
    created = {}

    @event.listens_for(db, "after_commit", once=True)
    def fill_and_report(_session):
        with Session(db.get_bind()) as other:
            sub = _submission(other, data_dir, template, days=1, text="Kitchen fire on Elm Road")
            created["report"] = _report(other, sub).report_id

    FormService().purge_submissions(db, 30)

    report = db.get(Report, created["report"])
    db.refresh(report)
    assert "Kitchen fire on Elm Road" in str(report.json_data)


def test_a_locked_recording_does_not_keep_other_copies(client, db, data_dir, monkeypatch):
    # Two dictations of the same text: one can be deleted, the other's recording is open
    free = _input(db, data_dir, days=41, audio=True).input_id
    locked = _input(db, data_dir, days=40, audio=True).input_id
    _submission(db, data_dir, _template(db), days=40)
    _lock(monkeypatch, f"{locked}.wav")

    body = client.post(f"{FORMS}/purge?days=30").json()

    assert body["failed_count"] == 2  # the submission and the open recording
    db.expire_all()
    assert [r.input_id for r in db.exec(select(Input))] == [locked]
    assert not (data_dir / "audio" / f"{free}.wav").exists()


# --- Ownership ---------------------------------------------------------------


def test_own_purge_never_touches_another_profile(client, db, data_dir):
    template = _template(db)
    other = _profile(db, "Bo", updated_days_ago=5)
    me = _profile(db, "Ana")
    theirs = _submission(db, data_dir, template, days=40, profile=other)
    their_input = _input(db, data_dir, text="Bo's draft", days=40, profile_id=other.profile_id)
    _submission(db, data_dir, template, days=40, profile=me)
    _submission(db, data_dir, template, days=40)  # saved before submissions had an owner
    _input(db, data_dir, text="Ana's draft", days=40, profile_id=me.profile_id)

    assert client.post(f"{OWN}/purge?all=true").json()["purged_count"] == 2

    db.expire_all()
    assert [s.id for s in db.exec(select(FormSubmission))] == [theirs.id]
    assert [r.input_id for r in db.exec(select(Input))] == [their_input.input_id]
    assert (data_dir / theirs.output_pdf_path).exists()


def test_the_service_itself_enforces_ownership(db, data_dir):
    template = _template(db)
    other = _profile(db, "Bo", updated_days_ago=5)
    _profile(db, "Ana")
    theirs = _submission(db, data_dir, template, profile=other)

    from app.core.errors.base import AppError

    with pytest.raises(AppError) as error:
        FormService().delete_submission(db, theirs.id, own_only=True)
    assert error.value.status_code == 403


def test_deleting_someone_elses_submission_is_refused(client, db, data_dir):
    template = _template(db)
    other = _profile(db, "Bo", updated_days_ago=5)
    _profile(db, "Ana")
    theirs = _submission(db, data_dir, template, profile=other)

    resp = client.delete(f"{OWN}/{theirs.id}")

    assert resp.status_code == 403
    assert resp.json()["error_code"] == "SUBMISSION_NOT_OWNED"
    db.expire_all()
    assert db.get(FormSubmission, theirs.id) is not None
    assert client.delete(f"{OWN}/9999").status_code == 404


def test_the_list_says_which_submissions_can_be_deleted(client, db, data_dir):
    template = _template(db)
    other = _profile(db, "Bo", updated_days_ago=5)
    me = _profile(db, "Ana")
    theirs = _submission(db, data_dir, template, profile=other)
    mine = _submission(db, data_dir, template, profile=me)

    can_delete = {s["id"]: s["can_delete"] for s in client.get(OWN).json()}

    assert can_delete == {theirs.id: False, mine.id: True}


def test_analytics_forget_deleted_submissions(client, db, data_dir):
    _submission(db, data_dir, _template(db))
    assert client.get(f"{OWN}/analytics").json()["total_submissions"] == 1

    client.post(f"{OWN}/purge?all=true")

    assert client.get(f"{OWN}/analytics").json() == {
        "total_submissions": 0, "active_days": 0, "average_per_active_day": 0, "busiest_day": None,
        "by_template": [], "by_date": [], "common_terms": [],
    }


@pytest.mark.parametrize("query", ["", "?all=false", "?all=true&days=30", "?days=0", "?days=-1", "?days=3651", "?days=x"])
def test_own_purge_needs_a_valid_and_explicit_scope(client, db, data_dir, query):
    sub = _submission(db, data_dir, _template(db), days=5000)

    assert client.post(f"{OWN}/purge{query}").status_code == 422

    db.expire_all()
    assert db.get(FormSubmission, sub.id) is not None


def test_own_delete_and_purge_need_the_api_key_when_set(client, db, data_dir, monkeypatch):
    monkeypatch.setattr("app.api.deps.FIREFORM_API_KEY", "secret-test-key")
    sub = _submission(db, data_dir, _template(db))
    assert client.delete(f"{OWN}/{sub.id}").status_code == 401
    assert client.post(f"{OWN}/purge?all=true").status_code == 401

    headers = {"X-API-Key": "secret-test-key"}
    assert client.post(f"{OWN}/purge?all=true", headers=headers).json()["purged_count"] == 1


# --- Saving the owner --------------------------------------------------------


def _fill(client, template, **body):
    resp = client.post(f"{FORMS}/fill", json={"template_id": template.id, **body})
    assert resp.status_code == 200, resp.json()
    return resp.json()["id"]


def test_a_new_submission_and_its_input_belong_to_the_current_profile(client, db, data_dir, mock_controller):
    (data_dir / "template.pdf").write_bytes(b"%PDF")
    template = _template(db)
    me = _profile(db)

    sub = db.get(FormSubmission, _fill(client, template, input_text=NARRATIVE))

    assert sub.profile_id == me.profile_id
    assert db.get(Input, sub.input_id).profile_id == me.profile_id


def test_a_fill_finishes_when_its_input_is_deleted_meanwhile(client, db, data_dir, mock_controller):
    (data_dir / "template.pdf").write_bytes(b"%PDF")
    template = _template(db)
    record = _input(db, data_dir)
    mock_controller["mock_fill"].side_effect = lambda **_kwargs: client.post(f"{OWN}/purge?all=true")

    sub = db.get(FormSubmission, _fill(client, template, input_id=str(record.input_id)))

    assert sub.input_id is None
    assert sub.input_text == NARRATIVE
