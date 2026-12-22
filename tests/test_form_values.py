"""The Fill Forms page endpoints: list a template's fields, extract values with
the LLM, preview them, and export the corrected values without the LLM."""

import io
from unittest.mock import patch

import pytest
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas
from sqlmodel import select

from app.core.config import API_PREFIX
from app.models import FormSubmission
from app.services.form_filler import fields, geometry


def _incident_form(path):
    """A fictional two-page form: text, required text, checkbox, radio group,
    multiline text, and a case number repeated on the second page."""
    pdf = canvas.Canvas(str(path), pagesize=(400, 300))
    form = pdf.acroForm
    form.textfield(name="CaseNumber", tooltip="Case number", x=20, y=250, width=120, height=18, fieldFlags="required")
    form.textfield(name="OfficerName", x=200, y=250, width=120, height=18)
    form.checkbox(name="Injuries", tooltip="Injuries reported", x=20, y=200, size=12)
    form.radio(name="Shift", value="Day", x=20, y=150, size=12)
    form.radio(name="Shift", value="Night", x=60, y=150, size=12)
    pdf.showPage()
    pdf.drawString(20, 280, "Page 2")  # reportlab drops a page with nothing drawn on it
    form.textfield(name="CaseNumber", tooltip="Case number", x=20, y=250, width=120, height=18, fieldFlags="required")
    form.textfield(name="Statement", x=20, y=100, width=300, height=80, fieldFlags="multiline")
    pdf.save()
    return path


@pytest.fixture
def template_id(client, tmp_path, monkeypatch):
    monkeypatch.setattr("app.core.paths.PROJECT_ROOT", tmp_path)
    _incident_form(tmp_path / "incident.pdf")
    resp = client.post(
        f"{API_PREFIX}/templates/create",
        json={"name": "Incident report", "pdf_path": "incident.pdf", "fields": {"CaseNumber": "string"}},
    )
    return resp.json()["id"]


def _values(pdf_bytes_or_path):
    """{field name: value} read back from a PDF, with checkbox/radio states."""
    reader = PdfReader(pdf_bytes_or_path)
    found = {}
    for page in reader.pages:
        for widget in geometry.page_widgets(page):
            if widget.field_type in (geometry.CHECKBOX, geometry.RADIOBUTTON):
                if widget.annotation.get("/AS", "/Off") != "/Off":
                    found[widget.field_name] = str(widget.annotation["/AS"])[1:]
            else:
                value = geometry._inherited(widget.annotation, "/V")
                if value:
                    found[widget.field_name] = str(value)
    return found


# ------------------------------------------------------------------ fields

def test_fields_are_listed_once_in_reading_order(client, template_id):
    resp = client.get(f"{API_PREFIX}/templates/{template_id}/fields")
    assert resp.status_code == 200
    listed = {field["name"]: field for field in resp.json()["fields"]}

    assert list(listed) == ["CaseNumber", "OfficerName", "Injuries", "Shift", "Statement"]
    assert listed["CaseNumber"]["label"] == "Case number"  # tooltip
    assert listed["OfficerName"]["label"] == "Officer Name"  # readable name
    assert listed["CaseNumber"]["required"] and not listed["OfficerName"]["required"]
    assert [box["page"] for box in listed["CaseNumber"]["boxes"]] == [0, 1]
    assert listed["Injuries"]["type"] == "checkbox" and not listed["Injuries"]["required"]
    assert listed["Shift"]["type"] == "radio" and listed["Shift"]["options"] == ["Day", "Night"]
    assert listed["Statement"]["multiline"] and listed["Statement"]["boxes"][0]["page"] == 1


def test_boxes_are_fractions_of_the_displayed_page(tmp_path):
    path = _incident_form(tmp_path / "incident.pdf")
    box = next(f for f in fields.list_fields(str(path)) if f["name"] == "OfficerName")["boxes"][0]
    # Drawn at x=200..320 of 400 and 250..268 points up a 300 point page
    assert box == pytest.approx({"page": 0, "x": 0.5, "y": 0.1067, "w": 0.3, "h": 0.06}, abs=0.002)

    # Rotated a quarter turn clockwise, the page's top edge becomes its right edge
    writer = PdfWriter(clone_from=str(path))
    writer.pages[0].rotate(90)
    rotated = tmp_path / "rotated.pdf"
    writer.write(str(rotated))
    turned = next(f for f in fields.list_fields(str(rotated)) if f["name"] == "OfficerName")["boxes"][0]
    assert turned == pytest.approx({"page": 0, "x": 0.8333, "y": 0.5, "w": 0.06, "h": 0.3}, abs=0.002)


def test_fields_of_a_missing_template(client):
    assert client.get(f"{API_PREFIX}/templates/999/fields").status_code == 404


# ----------------------------------------------------------------- extract

def test_extract_returns_values_and_stores_nothing(client, db, template_id, tmp_path):
    answer = '{"CaseNumber": "26-01482", "OfficerName": "A. Rivera", "Injuries": "Off", "Shift": "Night", "Statement": null}'
    with patch("app.services.form_filler.filler.call_model", return_value=answer) as call_model:
        resp = client.post(
            f"{API_PREFIX}/forms/extract",
            json={"template_id": template_id, "input_text": "Case 26-01482, Officer A. Rivera, night shift."},
        )
    assert resp.status_code == 200
    assert resp.json()["values"] == {
        "CaseNumber": "26-01482", "OfficerName": "A. Rivera", "Injuries": "Off", "Shift": "Night", "Statement": "",
    }
    call_model.assert_called_once()
    assert db.exec(select(FormSubmission)).all() == []
    assert [p.name for p in tmp_path.iterdir()] == ["incident.pdf"]


def test_extract_needs_a_narrative(client, template_id):
    resp = client.post(f"{API_PREFIX}/forms/extract", json={"template_id": template_id})
    assert resp.status_code == 422


# ------------------------------------------------------- preview and export

VALUES = {"CaseNumber": "26-01482", "Injuries": "Yes", "Shift": "Night", "Statement": "Saw a person leave on foot."}


def test_preview_returns_the_filled_pdf_without_saving(client, db, template_id, tmp_path):
    resp = client.post(f"{API_PREFIX}/forms/preview", json={"template_id": template_id, "values": VALUES})
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    assert _values(io.BytesIO(resp.content)) == VALUES
    assert db.exec(select(FormSubmission)).all() == []
    assert [p.name for p in tmp_path.iterdir()] == ["incident.pdf"]


def test_export_writes_the_corrected_values_without_the_llm(client, db, template_id, tmp_path):
    with patch("app.services.form_filler.filler.call_model", side_effect=AssertionError("LLM must not run")):
        resp = client.post(
            f"{API_PREFIX}/forms/export",
            json={"template_id": template_id, "values": VALUES, "input_text": "Typed by hand."},
        )
    assert resp.status_code == 200
    data = resp.json()
    assert data["output_pdf_path"].endswith("_filled.pdf")

    saved = tmp_path / data["output_pdf_path"]
    assert _values(str(saved)) == VALUES
    submission = db.get(FormSubmission, data["id"])
    assert submission.input_text == "Typed by hand." and submission.output_pdf_path == data["output_pdf_path"]


def test_export_ignores_unknown_fields_and_leaves_the_rest_blank(client, template_id, tmp_path):
    resp = client.post(
        f"{API_PREFIX}/forms/export",
        json={"template_id": template_id, "values": {"CaseNumber": "26-7", "NotOnThisForm": "x"}},
    )
    assert resp.status_code == 200
    assert _values(str(tmp_path / resp.json()["output_pdf_path"])) == {"CaseNumber": "26-7"}


def test_export_reports_a_signing_failure_but_keeps_the_pdf(client, template_id, tmp_path):
    with patch("app.services.form.sign_pdf_if_configured", side_effect=RuntimeError("no certificate")):
        resp = client.post(f"{API_PREFIX}/forms/export", json={"template_id": template_id, "values": VALUES})
    assert resp.status_code == 200
    assert "no certificate" in resp.json()["signing_warning"]
    assert (tmp_path / resp.json()["output_pdf_path"]).is_file()


def test_two_exports_in_the_same_second_keep_both_pdfs(client, template_id, tmp_path):
    body = {"template_id": template_id, "values": VALUES}
    with patch("app.services.form.datetime") as clock:
        clock.now.return_value.strftime.return_value = "20260101_120000"
        first = client.post(f"{API_PREFIX}/forms/export", json=body).json()["output_pdf_path"]
        second = client.post(f"{API_PREFIX}/forms/export", json=body).json()["output_pdf_path"]
    assert first != second
    assert (tmp_path / first).is_file() and (tmp_path / second).is_file()


@pytest.mark.parametrize("endpoint", ["preview", "export"])
def test_an_unexpected_failure_is_a_json_error(client, template_id, endpoint):
    with patch("app.services.form.filler.write_pdf", side_effect=RuntimeError("broken PDF")):
        resp = client.post(f"{API_PREFIX}/forms/{endpoint}", json={"template_id": template_id, "values": VALUES})
    assert resp.status_code == 500
    assert resp.json()["error_code"] == "FORM_FILL_ERROR"


@pytest.mark.parametrize("endpoint", ["extract", "preview", "export"])
def test_missing_template_is_404(client, endpoint):
    resp = client.post(f"{API_PREFIX}/forms/{endpoint}", json={"template_id": 999, "input_text": "x"})
    assert resp.status_code == 404
    assert resp.json()["error_code"] == "TEMPLATE_NOT_FOUND"
