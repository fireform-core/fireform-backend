"""Tests for FormService that verify the template description reaches the filler."""

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from app.api.schemas.enums import SupportedLanguage
from app.models import FormSubmission, Template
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
            "मुख्य सड़क पर इमारत में आग लगी और दो दमकल गाड़ियाँ घटनास्थल पर पहुँचीं।",
            {"मुख्य", "सड़क", "इमारत", "लगी", "दमकल", "गाड़ियाँ", "घटनास्थल", "पहुँचीं"},
        ),
        (
            "主街发生建筑火灾，两辆消防车到达现场进行灭火。",
            {"主街", "建筑火灾", "两辆消防车到达现场", "灭火"},
        ),
        (
            "Les pompiers sont arrivés sur les lieux pour éteindre l'incendie dans le bâtiment.",
            {"pompiers", "arrivés", "lieux", "éteindre", "incendie", "bâtiment"},
        ),
        (
            "O caminhão dos bombeiros respondeu a um incêndio estrutural na Rua Principal.",
            {"caminhão", "bombeiros", "respondeu", "incêndio", "estrutural", "rua", "principal"},
        ),
    ],
    ids=["en", "es", "ca", "hi", "zh-Hans", "fr", "pt-BR"],
)
def test_common_terms_in_every_language(db, narrative, terms):
    """Words with accents count, and each language has its own stop words: "van" is
    a vehicle in English, but only part of the past tense in Catalan."""
    db.add(FormSubmission(template_id=1, input_text=narrative, output_pdf_path="filled.pdf"))
    db.commit()

    common_terms = FormService().get_analytics(db)["common_terms"]

    assert {term["word"] for term in common_terms} == terms


def test_analytics_numbers(db):
    db.add(Template(id=1, name="ICS 201", fields={}, pdf_path="ics_201.pdf"))
    db.add(Template(id=2, name="ICS 213", fields={}, pdf_path="ics_213.pdf"))
    for day, template_id in [(1, 1), (1, 1), (1, 2), (4, 1)]:
        db.add(FormSubmission(
            template_id=template_id,
            input_text="Fire on Ridge Road.",
            output_pdf_path="filled.pdf",
            created_at=datetime(2026, 12, day, 12, tzinfo=timezone.utc),
        ))
    db.commit()

    analytics = FormService().get_analytics(db)

    assert analytics["active_days"] == 2
    assert analytics["average_per_active_day"] == 2
    assert analytics["busiest_day"] == {"date": "2026-12-01", "count": 3}
    assert [day["count"] for day in analytics["by_date"]] == [3, 0, 0, 1]
    assert [t["percentage"] for t in analytics["by_template"]] == [75, 25]


def test_analytics_without_submissions(db):
    analytics = FormService().get_analytics(db)

    assert analytics["active_days"] == 0
    assert analytics["average_per_active_day"] == 0
    assert analytics["busiest_day"] is None
    assert analytics["by_date"] == []


def test_every_supported_language_has_stopwords():
    assert set(_STOPWORDS) == {language.value for language in SupportedLanguage}
