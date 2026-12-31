"""Uploaded templates must survive a restart of the desktop app.

In the desktop build PROJECT_ROOT is PyInstaller's temporary unpack folder,
which is deleted when the app exits, and DATA_DIR is the user's application-data
folder. The UI uploads to the relative directory "data/inputs", so that has to
mean DATA_DIR/inputs there, not PROJECT_ROOT/data/inputs.
"""

from pathlib import Path

import pytest

from app.core import paths

API_PREFIX = "/api/v1"
PDF_BYTES = b"%PDF-1.4 fake"


@pytest.fixture
def desktop_layout(tmp_path, monkeypatch):
    """A bundle folder (temporary) and a separate, persistent data folder."""
    bundle = tmp_path / "_MEI123"
    data = tmp_path / "userdata" / "data"
    (bundle / "data" / "inputs").mkdir(parents=True)
    data.mkdir(parents=True)
    monkeypatch.setattr(paths, "PROJECT_ROOT", bundle)
    monkeypatch.setattr(paths, "DATA_DIR", data)
    monkeypatch.setattr(paths, "DATA_PATHS_USE_DATA_DIR", True)
    return bundle, data


class TestResolveRelativePath:
    def test_data_paths_go_to_the_data_dir_for_writes(self, desktop_layout):
        _, data = desktop_layout
        assert paths._resolve_target_directory("data/inputs") == data / "inputs"

    def test_reads_prefer_the_data_dir(self, desktop_layout):
        bundle, data = desktop_layout
        (data / "inputs").mkdir()
        (data / "inputs" / "form.pdf").write_bytes(PDF_BYTES)
        (bundle / "data" / "inputs" / "form.pdf").write_bytes(PDF_BYTES)
        assert paths._resolve_project_file("data/inputs/form.pdf") == data / "inputs" / "form.pdf"

    def test_reads_fall_back_to_the_bundled_copy(self, desktop_layout):
        """The seed template PDF ships inside the bundle, not the data dir."""
        bundle, _ = desktop_layout
        seed = bundle / "data" / "inputs" / "file_template_manual.pdf"
        seed.write_bytes(PDF_BYTES)
        assert paths._resolve_project_file("data/inputs/file_template_manual.pdf") == seed

    def test_missing_file_resolves_inside_the_data_dir(self, desktop_layout):
        _, data = desktop_layout
        assert paths._resolve_project_file("data/inputs/gone.pdf") == data / "inputs" / "gone.pdf"

    def test_other_relative_paths_still_use_the_project_root(self, desktop_layout):
        bundle, _ = desktop_layout
        assert paths.resolve_relative_path(Path("alembic/env.py")) == bundle / "alembic" / "env.py"

    def test_traversal_out_of_the_data_dir_is_rejected(self, desktop_layout):
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc:
            paths._resolve_project_file("data/../../outside.pdf")
        assert exc.value.status_code == 400
        with pytest.raises(HTTPException):
            paths._resolve_target_directory("data/../../outside")

    def test_unchanged_outside_the_desktop_build(self, tmp_path, monkeypatch):
        """Docker sets FIREFORM_DATA_DIR to a volume outside the project and still
        expects "data/inputs" to be the repo's mounted data/inputs folder."""
        project = tmp_path / "app"
        volume = tmp_path / "volume"
        (project / "data" / "inputs").mkdir(parents=True)
        volume.mkdir()
        monkeypatch.setattr(paths, "PROJECT_ROOT", project)
        monkeypatch.setattr(paths, "DATA_DIR", volume)
        monkeypatch.setattr(paths, "DATA_PATHS_USE_DATA_DIR", False)
        assert paths._resolve_target_directory("data/inputs") == project / "data" / "inputs"
        assert paths._resolve_project_file("data/inputs/form.pdf") == project / "data" / "inputs" / "form.pdf"


class TestUploadSurvivesRestart:
    def test_upload_lands_in_the_data_dir(self, client, desktop_layout):
        bundle, data = desktop_layout
        resp = client.post(
            f"{API_PREFIX}/templates/upload",
            files={"file": ("form.pdf", PDF_BYTES, "application/pdf")},
            data={"directory": "data/inputs"},
        )
        assert resp.status_code == 200, resp.text

        assert (data / "inputs" / "form.pdf").read_bytes() == PDF_BYTES
        assert not (bundle / "data" / "inputs" / "form.pdf").exists()

    def test_uploaded_pdf_is_still_served_after_the_bundle_is_wiped(self, client, desktop_layout, monkeypatch, tmp_path):
        import shutil

        bundle, _ = desktop_layout
        resp = client.post(
            f"{API_PREFIX}/templates/upload",
            files={"file": ("form.pdf", PDF_BYTES, "application/pdf")},
            data={"directory": "data/inputs"},
        )
        assert resp.status_code == 200, resp.text
        stored_path = resp.json()["pdf_path"]

        # Quit and relaunch: the old unpack folder is deleted, a new one is created.
        shutil.rmtree(bundle)
        new_bundle = tmp_path / "_MEI456"
        new_bundle.mkdir()
        monkeypatch.setattr(paths, "PROJECT_ROOT", new_bundle)

        preview = client.get(f"{API_PREFIX}/templates/preview", params={"path": stored_path})
        assert preview.status_code == 200
        assert preview.content == PDF_BYTES

    def test_preview_is_not_reused_without_asking(self, client, desktop_layout):
        """Otherwise the app can show a deleted PDF when a new one has the same name."""
        _, data = desktop_layout
        (data / "inputs").mkdir()
        (data / "inputs" / "form.pdf").write_bytes(PDF_BYTES)

        preview = client.get(f"{API_PREFIX}/templates/preview", params={"path": "data/inputs/form.pdf"})
        assert preview.headers["cache-control"] == "no-cache"

    def test_rows_stored_as_data_relative_paths_resolve_to_the_data_dir(self, client, desktop_layout):
        """Rows written by 1.1.2 hold "data/inputs/<name>.pdf"."""
        _, data = desktop_layout
        (data / "inputs").mkdir()
        (data / "inputs" / "old.pdf").write_bytes(PDF_BYTES)

        preview = client.get(f"{API_PREFIX}/templates/preview", params={"path": "data/inputs/old.pdf"})
        assert preview.status_code == 200
        assert preview.content == PDF_BYTES
