"""Tests for TemplateService upload naming."""

from datetime import datetime, timezone
from unittest.mock import patch

from app.services.template import TemplateService


def test_same_name_uploads_in_the_same_second_do_not_overwrite(tmp_path):
    """Three uploads of one filename in one second must keep three files.

    The duplicate fallback has one-second resolution, so uploads two and
    three used to compute the same path and the third overwrote the second.
    """
    with (
        patch("app.services.template.paths.PROJECT_ROOT", tmp_path),
        patch("app.services.template.paths.DATA_DIR", tmp_path),
        patch("app.services.template.extract_pdf_template", side_effect=ValueError),
        patch("app.services.template._extract_pdf_fields", return_value=[]),
        patch("app.services.template.datetime") as clock,
    ):
        clock.now.return_value = datetime(2026, 7, 4, 10, 15, tzinfo=timezone.utc)
        results = [
            TemplateService().save_uploaded_pdf("data/inputs", "form.pdf", content)
            for content in (b"FIRST", b"SECOND", b"THIRD")
        ]

    paths = [r.pdf_path for r in results]
    assert len(set(paths)) == 3
    contents = [(tmp_path / p).read_bytes() for p in paths]
    assert contents == [b"FIRST", b"SECOND", b"THIRD"]
