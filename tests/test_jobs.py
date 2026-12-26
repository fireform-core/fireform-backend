"""Tests for async job submission and status endpoints."""

from unittest.mock import ANY, patch
from uuid import uuid4

import pytest
from sqlmodel import select

from app.api.schemas.enums import InputStatus, InputType, JobStatus
from app.core.config import API_PREFIX
from app.core.errors.base import AppError
from app.models import Input, Job
from app.services.llm import ModelInfo


class TestJobEndpoints:
    def _seed_template(
        self,
        client,
        name="T1",
        pdf_path="src/inputs/t.pdf",
        description="Template used for job tests",
    ):
        resp = client.post(
            f"{API_PREFIX}/templates/create",
            json={
                "name": name,
                "description": description,
                "pdf_path": pdf_path,
                "fields": {"name": "string"},
            },
        )
        assert resp.status_code == 200
        return resp.json()["id"]

    def _seed_input(
        self,
        db,
        status=InputStatus.ready,
        transcript="John Doe firefighter",
    ):
        record = Input(
            input_type=InputType.text,
            status=status,
            transcript=transcript,
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        return record.input_id

    @patch("app.api.routes.jobs.fill_form_task")
    def test_submit_async_single(self, mock_task, client, db):
        tpl_id = self._seed_template(client)
        input_id = self._seed_input(db)
        resp = client.post(f"{API_PREFIX}/forms/jobs", json={
            "template_ids": [tpl_id],
            "input_id": str(input_id),
        })
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["jobs"]) == 1
        assert data["jobs"][0]["status"] == "queued"
        assert "job_id" in data["jobs"][0]
        assert data["jobs"][0]["poll_url"].startswith(f"{API_PREFIX}/jobs/")
        mock_task.apply_async.assert_called_once_with(
            (tpl_id, "John Doe firefighter", str(input_id), "qwen2.5:1.5b", "ollama", "en", None),
            task_id=data["jobs"][0]["job_id"],
        )
        job = db.exec(select(Job)).one()
        assert (job.provider, job.model) == ("ollama", "qwen2.5:1.5b")

    @patch("app.api.routes.jobs.fill_form_task")
    def test_submit_async_batch(self, mock_task, client, db):
        t1 = self._seed_template(client)
        t2 = self._seed_template(client)
        input_id = self._seed_input(db, transcript="batch input")
        resp = client.post(f"{API_PREFIX}/forms/jobs", json={
            "template_ids": [t1, t2],
            "input_id": str(input_id),
        })
        assert resp.status_code == 200
        jobs = resp.json()["jobs"]
        assert len(jobs) == 2
        assert jobs[0]["job_id"] != jobs[1]["job_id"]
        assert mock_task.apply_async.call_count == 2

    @patch("app.api.routes.jobs.fill_form_task")
    def test_submit_async_missing_template(self, mock_task, client, db):
        input_id = self._seed_input(db, transcript="some text")
        resp = client.post(f"{API_PREFIX}/forms/jobs", json={
            "template_ids": [9999],
            "input_id": str(input_id),
        })
        assert resp.status_code == 404
        mock_task.apply_async.assert_not_called()

    @patch("app.api.routes.jobs.fill_form_task")
    def test_submit_async_missing_input(self, mock_task, client):
        tpl_id = self._seed_template(client)
        resp = client.post(f"{API_PREFIX}/forms/jobs", json={
            "template_ids": [tpl_id],
            "input_id": str(uuid4()),
        })
        assert resp.status_code == 404
        assert resp.json()["error_code"] == "INPUT_NOT_FOUND"
        mock_task.apply_async.assert_not_called()

    @patch("app.api.routes.jobs.fill_form_task")
    def test_submit_async_input_transcribing(self, mock_task, client, db):
        """A not-yet-ready input is rejected up front — no job should be queued."""
        tpl_id = self._seed_template(client)
        input_id = self._seed_input(db, status=InputStatus.transcribing, transcript=None)

        resp = client.post(f"{API_PREFIX}/forms/jobs", json={
            "template_ids": [tpl_id],
            "input_id": str(input_id),
        })
        assert resp.status_code == 409
        body = resp.json()
        assert body["error_code"] == "INPUT_NOT_READY"
        assert body["detail"]["status"] == "transcribing"
        mock_task.apply_async.assert_not_called()

    @patch("app.api.routes.jobs.fill_form_task")
    def test_submit_async_input_failed(self, mock_task, client, db):
        tpl_id = self._seed_template(client)
        input_id = self._seed_input(db, status=InputStatus.failed, transcript=None)

        resp = client.post(f"{API_PREFIX}/forms/jobs", json={
            "template_ids": [tpl_id],
            "input_id": str(input_id),
        })
        assert resp.status_code == 409
        body = resp.json()
        assert body["error_code"] == "INPUT_NOT_READY"
        assert body["detail"]["status"] == "failed"
        mock_task.apply_async.assert_not_called()

    @patch("app.api.routes.jobs.fill_form_task")
    def test_get_job_status(self, mock_task, client, db):
        tpl_id = self._seed_template(client)
        input_id = self._seed_input(db, transcript="test input")
        submit_resp = client.post(f"{API_PREFIX}/forms/jobs", json={
            "template_ids": [tpl_id],
            "input_id": str(input_id),
        })
        job_id = submit_resp.json()["jobs"][0]["job_id"]

        resp = client.get(f"{API_PREFIX}/jobs/{job_id}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["job_id"] == job_id
        assert data["job_type"] == "form_generation"
        assert data["status"] == "queued"
        assert data["progress_percent"] == 0

    def test_get_job_not_found(self, client):
        resp = client.get(f"{API_PREFIX}/jobs/00000000-0000-0000-0000-000000000000")
        assert resp.status_code == 404

    @patch("app.api.routes.jobs.fill_form_task")
    def test_submit_with_model_override(self, mock_task, client, db, test_llm, monkeypatch):
        monkeypatch.setattr(test_llm, "list_models", lambda: [ModelInfo(name="mistral:latest")])
        tpl_id = self._seed_template(client)
        input_id = self._seed_input(db, transcript="test")
        resp = client.post(f"{API_PREFIX}/forms/jobs", json={
            "template_ids": [tpl_id],
            "input_id": str(input_id),
            "model": "mistral:latest",
        })
        assert resp.status_code == 200, resp.json()
        mock_task.apply_async.assert_called_once_with(
            (tpl_id, "test", str(input_id), "mistral:latest", "ollama", "en", None), task_id=ANY
        )

    @patch("app.api.routes.jobs.fill_form_task")
    def test_submit_async_with_language_spanish(self, mock_task, client, db):
        tpl_id = self._seed_template(client)
        input_id = self._seed_input(db, transcript="texto en español")
        resp = client.post(f"{API_PREFIX}/forms/jobs", json={
            "template_ids": [tpl_id],
            "input_id": str(input_id),
            "language": "es",
        })
        assert resp.status_code == 200
        data = resp.json()
        mock_task.apply_async.assert_called_once_with(
            (tpl_id, "texto en español", str(input_id), "qwen2.5:1.5b", "ollama", "es", None),
            task_id=data["jobs"][0]["job_id"],
        )

    @patch("app.api.routes.jobs.fill_form_task")
    def test_submit_async_with_language_catalan(self, mock_task, client, db):
        tpl_id = self._seed_template(client)
        input_id = self._seed_input(db, transcript="text en català")
        resp = client.post(f"{API_PREFIX}/forms/jobs", json={
            "template_ids": [tpl_id],
            "input_id": str(input_id),
            "language": "ca",
        })
        assert resp.status_code == 200
        data = resp.json()
        mock_task.apply_async.assert_called_once_with(
            (tpl_id, "text en català", str(input_id), "qwen2.5:1.5b", "ollama", "ca", None),
            task_id=data["jobs"][0]["job_id"],
        )

    def test_submit_empty_template_ids(self, client, db):
        input_id = self._seed_input(db, transcript="test")
        resp = client.post(f"{API_PREFIX}/forms/jobs", json={
            "template_ids": [],
            "input_id": str(input_id),
        })
        assert resp.status_code == 422

    def test_submit_invalid_input_id(self, client):
        resp = client.post(f"{API_PREFIX}/forms/jobs", json={
            "template_ids": [1],
            "input_id": "not-a-uuid",
        })
        assert resp.status_code == 422

    @patch("app.api.routes.jobs.fill_form_task")
    def test_submit_async_queue_unavailable(self, mock_task, client, db):
        mock_task.apply_async.side_effect = ConnectionError("redis down")

        tpl_id = self._seed_template(client)
        input_id = self._seed_input(db)
        resp = client.post(f"{API_PREFIX}/forms/jobs", json={
            "template_ids": [tpl_id],
            "input_id": str(input_id),
        })
        assert resp.status_code == 503
        assert resp.json()["error_code"] == "QUEUE_UNAVAILABLE"
        job = db.exec(select(Job)).one()
        assert job.status == JobStatus.failed
        assert job.error["error_code"] == "QUEUE_UNAVAILABLE"

    def _run_fill_task(self, client, db, text, **run_kwargs):
        from sqlmodel import Session

        from app.tasks.fill import fill_form_task

        tpl_id = self._seed_template(client)
        input_id = self._seed_input(db, transcript=text)
        job = Job(job_type="form_generation", template_id=tpl_id, input_text=text)
        job.celery_task_id = job.job_id
        db.add(job)
        db.commit()

        fill_form_task.push_request(id=job.celery_task_id)
        try:
            with patch("app.tasks.fill.get_session", lambda: iter([Session(db.get_bind())])):
                with pytest.raises(AppError):
                    fill_form_task.run(tpl_id, text, str(input_id), **run_kwargs)
        finally:
            fill_form_task.pop_request()
        db.refresh(job)
        return job

    def test_task_records_missing_template_pdf(self, client, db):
        """A queued job whose template PDF is gone fails with a code the UI can show."""
        job = self._run_fill_task(client, db, "John Doe firefighter")
        assert (job.status, job.error["error_code"]) == (JobStatus.failed, "TEMPLATE_PDF_NOT_FOUND")

    @patch("app.api.routes.jobs.fill_form_task")
    def test_submit_async_form_fill_hindi(self, mock_task, client, db, test_llm, monkeypatch):
        tpl_id = self._seed_template(client)
        input_id = self._seed_input(db, transcript="सेक्टर 4 में गैस रिसाव की सूचना।")
        rejected = client.post(f"{API_PREFIX}/forms/jobs", json={
            "template_ids": [tpl_id], "input_id": str(input_id), "language": "hi",
        })
        assert rejected.status_code == 422
        assert rejected.json()["error_code"] == "UNSUPPORTED_LANGUAGE_MODEL"
        mock_task.apply_async.assert_not_called()
        assert db.exec(select(Job)).all() == []

        monkeypatch.setattr("app.core.config.LLM_HINDI_MODELS", "qwen2.5:7b")
        monkeypatch.setattr(test_llm, "list_models", lambda: [ModelInfo(name="qwen2.5:7b")])
        ok = client.post(f"{API_PREFIX}/forms/jobs", json={
            "template_ids": [tpl_id], "input_id": str(input_id), "model": "qwen2.5:7b", "language": "hi",
        })
        assert ok.status_code == 200
        mock_task.apply_async.assert_called_once_with(
            (tpl_id, "सेक्टर 4 में गैस रिसाव की सूचना।", str(input_id), "qwen2.5:7b", "ollama", "hi", None),
            task_id=ok.json()["jobs"][0]["job_id"],
        )

    def test_task_records_unsupported_hindi_model(self, client, db):
        job = self._run_fill_task(client, db, "सेक्टर 4 में आग", language="hi")
        assert (job.status, job.error["error_code"]) == (JobStatus.failed, "UNSUPPORTED_LANGUAGE_MODEL")

    @patch("app.api.routes.jobs.fill_form_task")
    def test_submit_async_form_fill_mandarin(self, mock_task, client, db, test_llm, monkeypatch):
        tpl_id = self._seed_template(client)
        input_id = self._seed_input(db, transcript="4区发生火灾。")
        for bad_lang in ("zh", "zh-Hant"):
            bad_resp = client.post(f"{API_PREFIX}/forms/jobs", json={
                "template_ids": [tpl_id], "input_id": str(input_id), "language": bad_lang,
            })
            assert bad_resp.status_code == 422

        rejected = client.post(f"{API_PREFIX}/forms/jobs", json={
            "template_ids": [tpl_id], "input_id": str(input_id), "language": "zh-Hans",
        })
        assert (rejected.status_code, rejected.json()["error_code"]) == (422, "UNSUPPORTED_LANGUAGE_MODEL")
        mock_task.apply_async.assert_not_called()

        monkeypatch.setattr("app.core.config.LLM_LANGUAGE_MODELS", "zh-Hans=qwen2.5:3b")
        monkeypatch.setattr(test_llm, "list_models", lambda: [ModelInfo(name="qwen2.5:3b")])
        ok = client.post(f"{API_PREFIX}/forms/jobs", json={
            "template_ids": [tpl_id], "input_id": str(input_id), "model": "qwen2.5:3b", "language": "zh-hans",
        })
        assert ok.status_code == 200
        mock_task.apply_async.assert_called_once_with(
            (tpl_id, "4区发生火灾。", str(input_id), "qwen2.5:3b", "ollama", "zh-Hans", None),
            task_id=ok.json()["jobs"][0]["job_id"],
        )

    def test_task_records_unsupported_mandarin_model(self, client, db):
        job = self._run_fill_task(client, db, "4区发生火灾", language="zh-Hans")
        assert (job.status, job.error["error_code"]) == (JobStatus.failed, "UNSUPPORTED_LANGUAGE_MODEL")
