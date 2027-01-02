"""Tests for portable ZIP template export and import (#610)."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlmodel import select

from app.core.config import API_PREFIX
from app.models import Template
from app.services.template_bundle import (
    BUNDLE_FORMAT,
    BUNDLE_VERSION,
    MANIFEST_NAME,
    MAX_SINGLE_PDF_BYTES,
)

MINIMAL_PDF = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n%%EOF\n"
ALT_PDF = b"%PDF-1.4\n1 0 obj << /Type /Catalog /Pages null >> endobj\n%%EOF\n"


def _make_pdf_in_dir(tmp_path: Path, name: str, content: bytes = MINIMAL_PDF) -> Path:
    pdf_dir = tmp_path / "inputs"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    path = pdf_dir / name
    path.write_bytes(content)
    return path


def _build_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for member, data in entries.items():
            zf.writestr(member, data)
    return buf.getvalue()


def _valid_manifest(
    *,
    name: str = "ICS-209",
    pdf_file: str = "pdfs/ics209_1.pdf",
    pdf_bytes: bytes = MINIMAL_PDF,
    fields: dict | None = None,
    version: int = BUNDLE_VERSION,
    fmt: str = BUNDLE_FORMAT,
    sha256_override: str | None = None,
) -> bytes:
    data = {
        "format": fmt,
        "version": version,
        "exported_at": "2026-12-26T15:00:00Z",
        "fireform_version": "1.1.3",
        "templates": [
            {
                "name": name,
                "description": "Test description",
                "pdf_file": pdf_file,
                "pdf_sha256": sha256_override or hashlib.sha256(pdf_bytes).hexdigest(),
                "fields": fields if fields is not None else {"incident_name": "string"},
            }
        ],
    }
    return json.dumps(data).encode("utf-8")


@pytest.fixture
def patched_paths(tmp_path: Path, monkeypatch):
    """Redirect PROJECT_ROOT and DATA_DIR to tmp_path so tests never touch repo data/."""
    from app.core import paths

    monkeypatch.setattr(paths, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path / "data")
    (tmp_path / "data" / "inputs").mkdir(parents=True, exist_ok=True)
    return tmp_path


class TestTemplateExport:
    def test_export_single_template(self, client, db, patched_paths):
        pdf_path = _make_pdf_in_dir(patched_paths, "single.pdf")
        tpl = Template(
            name="Single Form",
            description="Single export test",
            fields={"location": "string"},
            pdf_path=str(pdf_path.relative_to(patched_paths)),
        )
        db.add(tpl)
        db.commit()
        db.refresh(tpl)

        res = client.get(f"{API_PREFIX}/templates/{tpl.id}/export")
        assert res.status_code == 200
        assert res.headers["content-type"] == "application/zip"
        assert "attachment;" in res.headers["content-disposition"]

        with zipfile.ZipFile(io.BytesIO(res.content), "r") as zf:
            names = set(zf.namelist())
            assert MANIFEST_NAME in names
            manifest = json.loads(zf.read(MANIFEST_NAME))
            assert manifest["format"] == BUNDLE_FORMAT
            assert manifest["version"] == BUNDLE_VERSION
            assert len(manifest["templates"]) == 1
            entry = manifest["templates"][0]
            assert "id" not in entry
            assert "pdf_path" not in entry
            assert entry["name"] == "Single Form"
            assert entry["description"] == "Single export test"
            assert entry["fields"] == {"location": "string"}
            pdf_bytes = zf.read(entry["pdf_file"])
            assert pdf_bytes == MINIMAL_PDF
            assert entry["pdf_sha256"] == hashlib.sha256(MINIMAL_PDF).hexdigest()

    def test_export_all_with_dict_groups_schema(self, client, db, patched_paths):
        pdf_path = _make_pdf_in_dir(patched_paths, "grouped.pdf")
        tpl = Template(
            name="Grouped Form",
            description="Form with dict groups from create_template",
            fields={
                "schema": {"type": "object", "properties": {"GroupName": {"type": "array"}}},
                "tables": [],
                "groups": {"GroupName": ["Field 1", "Field 2"]},
            },
            pdf_path=str(pdf_path.relative_to(patched_paths)),
        )
        db.add(tpl)
        db.commit()

        res = client.post(f"{API_PREFIX}/templates/export", json={})
        assert res.status_code == 200
        assert res.headers["content-type"] == "application/zip"
        with zipfile.ZipFile(io.BytesIO(res.content), "r") as zf:
            manifest = json.loads(zf.read(MANIFEST_NAME))
            assert manifest["templates"][0]["fields"]["groups"] == {"GroupName": ["Field 1", "Field 2"]}

    def test_export_multiple_and_all_templates(self, client, db, patched_paths):
        p1 = _make_pdf_in_dir(patched_paths, "a.pdf", MINIMAL_PDF)
        p2 = _make_pdf_in_dir(patched_paths, "b.pdf", ALT_PDF)
        t1 = Template(
            name="Form A",
            description="A",
            fields={"a": "string"},
            pdf_path=str(p1.relative_to(patched_paths)),
        )
        t2 = Template(
            name="Form B",
            description="B",
            fields={"schema": {"type": "object", "properties": {"b": {"type": "string"}}}, "tables": [], "groups": []},
            pdf_path=str(p2.relative_to(patched_paths)),
        )
        db.add(t1)
        db.add(t2)
        db.commit()
        db.refresh(t1)
        db.refresh(t2)

        # Selected export
        res_sel = client.post(f"{API_PREFIX}/templates/export", json={"template_ids": [t1.id]})
        assert res_sel.status_code == 200
        with zipfile.ZipFile(io.BytesIO(res_sel.content), "r") as zf:
            manifest = json.loads(zf.read(MANIFEST_NAME))
            assert [t["name"] for t in manifest["templates"]] == ["Form A"]

        # Export all (empty body)
        res_all = client.post(f"{API_PREFIX}/templates/export", json={})
        assert res_all.status_code == 200
        with zipfile.ZipFile(io.BytesIO(res_all.content), "r") as zf:
            manifest = json.loads(zf.read(MANIFEST_NAME))
            assert {t["name"] for t in manifest["templates"]} == {"Form A", "Form B"}

    def test_export_missing_template_returns_404(self, client, patched_paths):
        res = client.get(f"{API_PREFIX}/templates/99999/export")
        assert res.status_code == 404

    def test_export_missing_pdf_returns_404(self, client, db, patched_paths):
        tpl = Template(
            name="Ghost",
            description="",
            fields={},
            pdf_path="inputs/does_not_exist.pdf",
        )
        db.add(tpl)
        db.commit()
        db.refresh(tpl)

        res = client.get(f"{API_PREFIX}/templates/{tpl.id}/export")
        assert res.status_code == 404


class TestTemplateImport:
    def test_import_valid_bundle_creates_new_template(self, client, db, patched_paths):
        archive = _build_zip(
            {
                MANIFEST_NAME: _valid_manifest(name="Station Report"),
                "pdfs/ics209_1.pdf": MINIMAL_PDF,
            }
        )
        res = client.post(
            f"{API_PREFIX}/templates/import",
            files={"file": ("bundle.fireform.zip", archive, "application/zip")},
        )
        assert res.status_code == 200
        body = res.json()
        assert len(body["imported"]) == 1
        assert body["updated"] == []
        assert body["skipped"] == []

        created = body["imported"][0]
        assert created["name"] == "Station Report"
        assert created["description"] == "Test description"
        assert created["fields"] == {"incident_name": "string"}
        stored_pdf = patched_paths / created["pdf_path"]
        assert stored_pdf.exists()
        assert stored_pdf.read_bytes() == MINIMAL_PDF

    def test_import_conflict_rename_skip_overwrite(self, client, db, patched_paths):
        existing_pdf = _make_pdf_in_dir(patched_paths, "orig.pdf", MINIMAL_PDF)
        existing = Template(
            name="Shared Form",
            description="Original",
            fields={"old_field": "string"},
            pdf_path=str(existing_pdf.relative_to(patched_paths)),
        )
        db.add(existing)
        db.commit()
        db.refresh(existing)
        orig_id = existing.id

        archive = _build_zip(
            {
                MANIFEST_NAME: _valid_manifest(
                    name="Shared Form",
                    pdf_bytes=ALT_PDF,
                    fields={"new_field": "string"},
                ),
                "pdfs/ics209_1.pdf": ALT_PDF,
            }
        )

        # skip
        res_skip = client.post(
            f"{API_PREFIX}/templates/import",
            files={"file": ("b.zip", archive, "application/zip")},
            data={"on_conflict": "skip"},
        )
        assert res_skip.status_code == 200
        assert res_skip.json()["imported"] == []
        assert res_skip.json()["updated"] == []
        assert len(res_skip.json()["skipped"]) == 1

        # rename (default)
        res_rename = client.post(
            f"{API_PREFIX}/templates/import",
            files={"file": ("b.zip", archive, "application/zip")},
            data={"on_conflict": "rename"},
        )
        assert res_rename.status_code == 200
        assert res_rename.json()["imported"][0]["name"] == "Shared Form (imported)"

        # overwrite preserves ID
        res_over = client.post(
            f"{API_PREFIX}/templates/import",
            files={"file": ("b.zip", archive, "application/zip")},
            data={"on_conflict": "overwrite"},
        )
        assert res_over.status_code == 200
        updated = res_over.json()["updated"][0]
        assert updated["id"] == orig_id
        assert updated["fields"] == {"new_field": "string"}
        assert (patched_paths / updated["pdf_path"]).read_bytes() == ALT_PDF

    def test_rejects_bad_zip(self, client, patched_paths):
        res = client.post(
            f"{API_PREFIX}/templates/import",
            files={"file": ("bad.zip", b"not a zip file", "application/zip")},
        )
        assert res.status_code == 400

    def test_rejects_missing_manifest(self, client, patched_paths):
        archive = _build_zip({"pdfs/only.pdf": MINIMAL_PDF})
        res = client.post(
            f"{API_PREFIX}/templates/import",
            files={"file": ("bad.zip", archive, "application/zip")},
        )
        assert res.status_code == 400

    def test_rejects_unsupported_version(self, client, patched_paths):
        archive = _build_zip(
            {
                MANIFEST_NAME: _valid_manifest(version=99),
                "pdfs/ics209_1.pdf": MINIMAL_PDF,
            }
        )
        res = client.post(
            f"{API_PREFIX}/templates/import",
            files={"file": ("bad.zip", archive, "application/zip")},
        )
        assert res.status_code == 422

    def test_rejects_invalid_format(self, client, patched_paths):
        archive = _build_zip(
            {
                MANIFEST_NAME: _valid_manifest(fmt="wrong-format"),
                "pdfs/ics209_1.pdf": MINIMAL_PDF,
            }
        )
        res = client.post(
            f"{API_PREFIX}/templates/import",
            files={"file": ("bad.zip", archive, "application/zip")},
        )
        assert res.status_code == 422

    def test_rejects_missing_pdf_referenced_by_manifest(self, client, patched_paths):
        archive = _build_zip({MANIFEST_NAME: _valid_manifest()})
        res = client.post(
            f"{API_PREFIX}/templates/import",
            files={"file": ("bad.zip", archive, "application/zip")},
        )
        assert res.status_code == 400

    def test_rejects_checksum_mismatch(self, client, patched_paths):
        archive = _build_zip(
            {
                MANIFEST_NAME: _valid_manifest(sha256_override="0" * 64),
                "pdfs/ics209_1.pdf": MINIMAL_PDF,
            }
        )
        res = client.post(
            f"{API_PREFIX}/templates/import",
            files={"file": ("bad.zip", archive, "application/zip")},
        )
        assert res.status_code == 400

    def test_rejects_corrupted_pdf_magic_header(self, client, patched_paths):
        fake = b"not really a pdf"
        archive = _build_zip(
            {
                MANIFEST_NAME: _valid_manifest(pdf_bytes=fake),
                "pdfs/ics209_1.pdf": fake,
            }
        )
        res = client.post(
            f"{API_PREFIX}/templates/import",
            files={"file": ("bad.zip", archive, "application/zip")},
        )
        assert res.status_code == 400

    def test_rejects_zip_path_traversal(self, client, patched_paths):
        archive = _build_zip(
            {
                MANIFEST_NAME: _valid_manifest(),
                "pdfs/ics209_1.pdf": MINIMAL_PDF,
                "../evil.txt": b"pwned",
            }
        )
        res = client.post(
            f"{API_PREFIX}/templates/import",
            files={"file": ("bad.zip", archive, "application/zip")},
        )
        assert res.status_code == 400

    def test_rejects_unexpected_extra_file(self, client, patched_paths):
        archive = _build_zip(
            {
                MANIFEST_NAME: _valid_manifest(),
                "pdfs/ics209_1.pdf": MINIMAL_PDF,
                "extra.txt": b"surprise",
            }
        )
        res = client.post(
            f"{API_PREFIX}/templates/import",
            files={"file": ("bad.zip", archive, "application/zip")},
        )
        assert res.status_code == 400

    def test_rejects_oversized_pdf(self, client, patched_paths):
        huge = b"%PDF-1.4\n" + (b"x" * MAX_SINGLE_PDF_BYTES)
        archive = _build_zip(
            {
                MANIFEST_NAME: _valid_manifest(pdf_bytes=huge),
                "pdfs/ics209_1.pdf": huge,
            }
        )
        res = client.post(
            f"{API_PREFIX}/templates/import",
            files={"file": ("huge.zip", archive, "application/zip")},
        )
        assert res.status_code == 413

    def test_db_failure_rolls_back_and_cleans_up_files(self, db, patched_paths):
        from app.services.template import TemplateService

        archive = _build_zip(
            {
                MANIFEST_NAME: _valid_manifest(name="Atomic Form"),
                "pdfs/ics209_1.pdf": MINIMAL_PDF,
            }
        )
        target_dir = patched_paths / "data" / "inputs"

        with patch.object(db, "commit", side_effect=RuntimeError("boom")):
            with pytest.raises(RuntimeError, match="boom"):
                TemplateService().import_templates_bundle(db, archive)

        assert list(target_dir.glob("*.pdf")) == []
        assert db.exec(select(Template).where(Template.name == "Atomic Form")).all() == []

    def test_rejects_encrypted_zip_entry(self, client, patched_paths):
        archive = bytearray(
            _build_zip(
                {
                    MANIFEST_NAME: _valid_manifest(),
                    "pdfs/ics209_1.pdf": MINIMAL_PDF,
                }
            )
        )
        # Mark first entry (manifest.json) encrypted in both local and central headers.
        archive[6] |= 0x01
        cd_offset = archive.index(b"PK\x01\x02")
        archive[cd_offset + 8] |= 0x01

        res = client.post(
            f"{API_PREFIX}/templates/import",
            files={"file": ("encrypted.zip", bytes(archive), "application/zip")},
        )
        assert res.status_code == 400
        assert "encrypted" in res.json()["detail"].lower()


def test_import_rejects_boolean_bundle_version(client, patched_paths):
    archive = _build_zip(
        {
            MANIFEST_NAME: _valid_manifest(version=True),
            "pdfs/ics209_1.pdf": MINIMAL_PDF,
        }
    )
    res = client.post(
        f"{API_PREFIX}/templates/import",
        files={"file": ("bool_version.zip", archive, "application/zip")},
    )
    assert res.status_code == 422
