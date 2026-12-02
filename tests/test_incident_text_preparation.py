from types import SimpleNamespace

import pytest

from app.services.incident_similarity.text_preparation import (
    prepare_incident_text,
)


def test_prepare_incident_text_with_all_fields():
    incident = SimpleNamespace(
        incident_name="Chemical leakage",
        incident_type="Hazardous Material",
        incident_date="2026-12-02",
        tags=["leakage", "chemical"],
        notes="Leak detected near storage tank.",
    )

    result = prepare_incident_text(incident)

    assert "Chemical leakage" in result
    assert "Hazardous Material" in result
    assert "leakage, chemical" in result
    assert "Leak detected near storage tank." in result


def test_prepare_incident_text_with_contract():
    incident = SimpleNamespace(
        incident_name="Fire incident",
        incident_type="Fire",
        incident_date=None,
        tags=None,
        notes=None,
    )

    contract = {
        "description": "Fire in the processing unit.",
        "location": "Processing unit",
        "cause": "Electrical fault",
    }

    result = prepare_incident_text(incident, incident_contract=contract)

    assert "Fire in the processing unit." in result
    assert "Processing unit" in result
    assert "Electrical fault" in result


def test_transcript_used_as_fallback():
    incident = SimpleNamespace(
        incident_name=None,
        incident_type=None,
        incident_date=None,
        tags=None,
        notes=None,
    )

    result = prepare_incident_text(
        incident,
        transcript="A worker reported a chemical spill.",
    )

    assert "A worker reported a chemical spill." in result


def test_empty_incident_returns_empty_string():
    incident = SimpleNamespace(
        incident_name=None,
        incident_type=None,
        incident_date=None,
        tags=None,
        notes=None,
    )

    assert prepare_incident_text(incident) == ""


def test_transcript_not_added_when_structured_fields_exist():
    incident = SimpleNamespace(
        incident_name="Chemical leakage",
        incident_type="Leakage",
        incident_date=None,
        tags=None,
        notes=None,
    )

    result = prepare_incident_text(
        incident,
        transcript="Original transcript.",
    )

    assert "Chemical leakage" in result
    assert "Original transcript." not in result