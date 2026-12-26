"""Tests for FormService that verify the template description reaches the filler."""

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from app.api.schemas.enums import SupportedLanguage
from app.core.errors.base import AppError
from app.models import FormSubmission, Profile, Template
from app.services.form import _STOPWORDS, FormService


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


def test_fills_in_the_same_second_do_not_share_an_output_file(tmp_path, db):
    """Two fills of one PDF can run in the same second, and each submission must
    still serve its own narrative."""
    (tmp_path / "template.pdf").touch()
    template = Template(id=1, name="Test Template", fields={}, pdf_path="template.pdf")

    def write_narrative(**kwargs):
        Path(kwargs["out_path"]).write_text(kwargs["narrative"], encoding="utf-8")

    with (
        patch("app.services.form.filler.fill", side_effect=write_narrative),
        patch("app.services.form.paths.PROJECT_ROOT", tmp_path),
        patch("app.services.form.datetime") as clock,
    ):
        clock.now.return_value = datetime(2026, 7, 4, 10, 15, tzinfo=timezone.utc)
        submissions = [
            FormService().fill_and_persist(db, template, narrative, uuid4())
            for narrative in ("Fire on Ridge Road.", "Flood on Mill Lane.")
        ]

    contents = [(tmp_path / s.output_pdf_path).read_text(encoding="utf-8") for s in submissions]
    assert contents == ["Fire on Ridge Road.", "Flood on Mill Lane."]


@pytest.mark.parametrize(
    "narrative, terms",
    [
        (
            "Van hit a hay truck, ALS requested.",
            {"van", "hit", "hay", "truck", "als", "requested"},
        ),
        (
            "La explosión dañó el almacén y no hay víctimas.",
            {"explosión", "dañó", "almacén", "víctimas"},
        ),
        (
            "Els bombers van atendre els il·lesos de la col·lisió.",
            {"bombers", "atendre", "il·lesos", "col·lisió"},
        ),
        (
            "संचार सूची और घटना कमांडर अग्निशमन सुरक्षा अधिकारी के लिए है।",
            {"संचार", "सूची", "घटना", "कमांडर", "अग्निशमन", "सुरक्षा", "अधिकारी"},
        ),
        (
            "在主街的火灾和消防人员已经控制了现场。",
            {"主街", "火灾", "消防人员", "控制", "现场"},
        ),
        (
            "火灾、消防、现场。",
            {"火灾", "消防", "现场"},
        ),
        (
            "到达Hazmat现场，控制了人为纵火。",
            {"hazmat", "到达", "现场", "控制", "人为纵火"},
        ),
    ],
    ids=["en", "es", "ca", "hi", "zh-Hans", "zh-Hans-two-char", "zh-Hans-mixed-latin"],
)
def test_common_terms_in_every_language(db, narrative, terms):
    """Words with accents count, and each language has its own stop words: "van" is
    a vehicle in English, but only part of the past tense in Catalan."""
    db.add(FormSubmission(template_id=1, input_text=narrative, output_pdf_path="filled.pdf"))
    db.commit()

    common_terms = FormService().get_analytics(db)["common_terms"]

    assert {term["word"] for term in common_terms} == terms


def test_every_supported_language_has_stopwords():
    assert set(_STOPWORDS) == {language.value for language in SupportedLanguage}


def test_fill_form_hindi_with_configured_model_forwards_language_and_profile(
    db, test_llm, tmp_path, monkeypatch
):
    from app.services.llm import ModelInfo

    (tmp_path / "template.pdf").write_bytes(b"%PDF-1.4 fake")
    template = Template(
        id=1, name="ICS 205A", description="आपातकालीन संचार योजना", fields={}, pdf_path="template.pdf"
    )
    db.add(Profile(name="मीरा पटेल", profession="Firefighter", role="संचार प्रमुख"))
    db.commit()

    monkeypatch.setattr(test_llm, "list_models", lambda: [ModelInfo(name="qwen2.5:7b")])
    monkeypatch.setattr("app.core.config.LLM_HINDI_MODELS", "qwen2.5:7b")

    with (
        patch("app.services.form.filler.fill") as mock_fill,
        patch("app.services.form.paths.PROJECT_ROOT", tmp_path),
    ):
        sub = FormService().fill_form(
            db,
            template=template,
            input_text="सेक्टर 12 में आग लगने की सूचना, टीम Bravo-2 रवाना।",
            model="qwen2.5:7b",
            language="hi",
            include_profile_context=True,
        )

    assert sub.input_text == "सेक्टर 12 में आग लगने की सूचना, टीम Bravo-2 रवाना।"
    kwargs = mock_fill.call_args.kwargs
    assert kwargs["language"] == "hi"
    assert kwargs["model"] == "qwen2.5:7b"
    assert kwargs["profile"].name == "मीरा पटेल"
    assert kwargs["profile"].role == "संचार प्रमुख"


@pytest.mark.parametrize(
    "language, error_code",
    [
        ("xx", "UNSUPPORTED_LANGUAGE"),
        ("zh", "UNSUPPORTED_LANGUAGE"),
        ("zh-Hant", "UNSUPPORTED_LANGUAGE"),
        ("hi", "UNSUPPORTED_LANGUAGE_MODEL"),
        ("zh-Hans", "UNSUPPORTED_LANGUAGE_MODEL"),
    ],
)
def test_fill_and_persist_rejects_invalid_language_or_hindi_default(db, language, error_code):
    template = Template(id=1, name="T", description="", fields={}, pdf_path="template.pdf")
    with pytest.raises(AppError) as exc:
        FormService().fill_and_persist(db, template, "Narrative", uuid4(), language=language)
    assert exc.value.status_code == 422
    assert exc.value.error_code == error_code


def test_fill_form_mandarin_with_configured_model_normalizes_locale_and_profile(
    db, test_llm, tmp_path, monkeypatch
):
    from app.services.llm import ModelInfo

    (tmp_path / "template.pdf").write_bytes(b"%PDF-1.4 fake")
    template = Template(id=1, name="ICS 205A", description="通信名单", fields={}, pdf_path="template.pdf")
    db.add(Profile(name="王芳", profession="Firefighter", role="通信部门负责人"))
    db.commit()

    monkeypatch.setattr(test_llm, "list_models", lambda: [ModelInfo(name="qwen2.5:3b")])
    monkeypatch.setattr("app.core.config.LLM_LANGUAGE_MODELS", "zh-Hans=qwen2.5:3b")

    with (
        patch("app.services.form.filler.fill") as mock_fill,
        patch("app.services.form.paths.PROJECT_ROOT", tmp_path),
    ):
        sub = FormService().fill_form(
            db,
            template=template,
            input_text="12区发生建筑火灾，FIRE-CMD-1 抵达现场。",
            model="qwen2.5:3b",
            language="zh-hans",
            include_profile_context=True,
        )

    assert sub.input_text == "12区发生建筑火灾，FIRE-CMD-1 抵达现场。"
    kwargs = mock_fill.call_args.kwargs
    assert kwargs["language"] == "zh-Hans"
    assert kwargs["model"] == "qwen2.5:3b"
    assert kwargs["profile"].name == "王芳"
