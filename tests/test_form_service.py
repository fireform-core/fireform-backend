"""Tests for FormService and form submission persistence guarantees."""

from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from sqlalchemy import event
from sqlmodel import Session, SQLModel, create_engine, select

from app.api.schemas.enums import LLMProvider
from app.core.errors.base import AppError
from app.db.repositories import create_form
from app.models import FormSubmission, Input, Template
from app.services.form import FormService


def test_fill_and_persist_passes_template_description_to_filler(tmp_path):
    service = FormService()

    pdf_path = tmp_path / "template.pdf"
    pdf_path.touch()
    relative_pdf_path = "template.pdf"

    template = Template(
        id=1,
        name="Test Template",
        description="Wildfire incident communications plan",
        fields={},
        pdf_path=relative_pdf_path,
    )

    session = MagicMock()
    input_id = uuid4()

    with (
        patch("app.services.form.filler.fill") as fill,
        patch(
            "app.services.form.create_form",
            side_effect=lambda session, submission: submission,
        ),
        patch("app.services.form.paths.PROJECT_ROOT", tmp_path),
    ):
        result = service.fill_and_persist(
            session=session,
            template=template,
            transcript="Wildfire reported near Blackwood Canyon.",
            input_id=input_id,
            model="test-model",
        )

    fill.assert_called_once()
    call_kwargs = fill.call_args.kwargs

    assert call_kwargs["pdf_path"] == str(pdf_path.resolve())
    assert call_kwargs["narrative"] == "Wildfire reported near Blackwood Canyon."
    assert call_kwargs["model"] == "test-model"
    assert call_kwargs["description"] == "Wildfire incident communications plan"
    assert call_kwargs["out_path"].endswith("_filled.pdf")

    assert result.template_id == 1
    assert result.input_id == input_id
    assert result.input_text == "Wildfire reported near Blackwood Canyon."
    assert result.output_pdf_path.endswith("_filled.pdf")


def test_fill_and_persist_removes_partial_pdf_when_filler_fails(tmp_path):
    service = FormService()

    pdf_path = tmp_path / "template.pdf"
    pdf_path.touch()

    template = Template(
        id=1,
        name="Test Template",
        description="Test description",
        fields={},
        pdf_path="template.pdf",
    )

    session = MagicMock()
    input_id = uuid4()
    generated_paths = []

    def failing_filler(**kwargs):
        output_path = kwargs["out_path"]
        generated_paths.append(output_path)

        # Simulate partial PDF creation before failure.
        Path(output_path).write_bytes(b"partial PDF content")

        raise RuntimeError("Simulated PDF generation failure")

    with (
        patch(
            "app.services.form.filler.fill",
            side_effect=failing_filler,
        ),
        patch("app.services.form.paths.PROJECT_ROOT", tmp_path),
    ):
        with pytest.raises(RuntimeError, match="Simulated PDF generation failure"):
            service.fill_and_persist(
                session=session,
                template=template,
                transcript="Test incident narrative.",
                input_id=input_id,
                model="test-model",
            )

    assert len(generated_paths) == 1
    assert not Path(generated_paths[0]).exists()


def test_fill_and_persist_removes_pdf_when_database_persistence_fails(tmp_path):
    service = FormService()

    pdf_path = tmp_path / "template.pdf"
    pdf_path.touch()

    template = Template(
        id=1,
        name="Test Template",
        description="Test description",
        fields={},
        pdf_path="template.pdf",
    )

    session = MagicMock()
    input_id = uuid4()
    generated_paths = []

    def successful_filler(**kwargs):
        output_path = kwargs["out_path"]
        generated_paths.append(output_path)
        Path(output_path).write_bytes(b"generated PDF content")

    with (
        patch(
            "app.services.form.filler.fill",
            side_effect=successful_filler,
        ),
        patch(
            "app.services.form.create_form",
            side_effect=RuntimeError("Simulated database failure"),
        ),
        patch("app.services.form.paths.PROJECT_ROOT", tmp_path),
    ):
        with pytest.raises(RuntimeError, match="Simulated database failure"):
            service.fill_and_persist(
                session=session,
                template=template,
                transcript="Test incident narrative.",
                input_id=input_id,
                model="test-model",
            )

    assert len(generated_paths) == 1
    assert not Path(generated_paths[0]).exists()


def test_create_form_rolls_back_when_commit_fails():
    session = MagicMock()
    form = MagicMock()

    session.commit.side_effect = RuntimeError("Database commit failed")

    with pytest.raises(RuntimeError, match="Database commit failed"):
        create_form(session, form)

    session.add.assert_called_once_with(form)
    session.flush.assert_called_once()
    session.refresh.assert_called_once_with(form)
    session.commit.assert_called_once()
    session.rollback.assert_called_once()


def test_create_form_rolls_back_when_refresh_fails():
    session = MagicMock()
    form = MagicMock()

    session.refresh.side_effect = RuntimeError("Database refresh failed")

    with pytest.raises(RuntimeError, match="Database refresh failed"):
        create_form(session, form)

    session.add.assert_called_once_with(form)
    session.flush.assert_called_once()
    session.refresh.assert_called_once_with(form)
    session.commit.assert_not_called()
    session.rollback.assert_called_once()


def _fk_session():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    SQLModel.metadata.create_all(engine)
    return Session(engine)


def test_fill_form_direct_input_text_succeeds_with_foreign_keys_enabled(tmp_path):
    pdf_path = tmp_path / "template.pdf"
    pdf_path.touch()

    fake_registry = MagicMock()
    fake_choice = MagicMock(model="qwen2.5:1.5b", provider=LLMProvider.ollama)
    fake_registry.resolve.return_value = fake_choice

    def fake_fill(**kwargs):
        Path(kwargs["out_path"]).write_bytes(b"%PDF-1.4 filled")

    with _fk_session() as session:
        template = Template(
            name="Test Template",
            description="Test description",
            fields={},
            pdf_path="template.pdf",
        )
        session.add(template)
        session.commit()
        session.refresh(template)

        with (
            patch("app.services.form.paths.PROJECT_ROOT", tmp_path),
            patch("app.services.form.llm.effective_registry", return_value=fake_registry),
            patch("app.services.form.filler.fill", side_effect=fake_fill),
        ):
            submission = FormService().fill_form(
                session=session,
                template=template,
                input_text="Direct narrative under FK enforcement.",
            )

        inputs = list(session.exec(select(Input)))
        submissions = list(session.exec(select(FormSubmission)))
        assert len(inputs) == 1
        assert len(submissions) == 1
        assert submission.input_id == inputs[0].input_id
        assert Path(tmp_path / submission.output_pdf_path).is_file()


def test_fill_form_direct_input_text_rolls_back_input_on_commit_failure(tmp_path):
    pdf_path = tmp_path / "template.pdf"
    pdf_path.touch()

    fake_registry = MagicMock()
    fake_registry.resolve.return_value = MagicMock(
        model="qwen2.5:1.5b", provider=LLMProvider.ollama
    )
    generated_paths = []

    def fake_fill(**kwargs):
        out_path = kwargs["out_path"]
        generated_paths.append(out_path)
        Path(out_path).write_bytes(b"%PDF-1.4 filled")

    with _fk_session() as session:
        template = Template(
            name="Test Template",
            description="Test description",
            fields={},
            pdf_path="template.pdf",
        )
        session.add(template)
        session.commit()
        session.refresh(template)

        with (
            patch("app.services.form.paths.PROJECT_ROOT", tmp_path),
            patch("app.services.form.llm.effective_registry", return_value=fake_registry),
            patch("app.services.form.filler.fill", side_effect=fake_fill),
            patch.object(session, "commit", side_effect=RuntimeError("Commit failed")),
        ):
            with pytest.raises(RuntimeError, match="Commit failed"):
                FormService().fill_form(
                    session=session,
                    template=template,
                    input_text="Direct narrative rollback check.",
                )

        assert list(session.exec(select(Input))) == []
        assert list(session.exec(select(FormSubmission))) == []
        assert len(generated_paths) == 1
        assert not Path(generated_paths[0]).exists()


def test_fill_form_rejects_whitespace_only_input_text():
    fake_registry = MagicMock()
    fake_registry.resolve.return_value = MagicMock(
        model="qwen2.5:1.5b", provider=LLMProvider.ollama
    )
    template = Template(id=1, name="T", description="", fields={}, pdf_path="t.pdf")

    with patch("app.services.form.llm.effective_registry", return_value=fake_registry):
        with pytest.raises(AppError) as exc_info:
            FormService().fill_form(
                session=MagicMock(),
                template=template,
                input_text="   \n\t ",
            )

    assert exc_info.value.status_code == 422
    assert exc_info.value.error_code == "VALIDATION_ERROR"