"""Portable ZIP bundle export/import helpers for FireForm templates.

Archive layout:
    manifest.json
    pdfs/<safe-slug>-<index>.pdf
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import stat
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.core.config import APP_VERSION
from app.core.errors.base import AppError

BUNDLE_FORMAT = "fireform-template-bundle"
BUNDLE_VERSION = 1
MANIFEST_NAME = "manifest.json"
PDFS_DIR = "pdfs"

MAX_ARCHIVE_BYTES = 50 * 1024 * 1024  # 50 MB compressed upload cap
MAX_SINGLE_PDF_BYTES = 10 * 1024 * 1024  # 10 MB per PDF (matches /templates/upload)
MAX_TOTAL_UNCOMPRESSED_BYTES = 60 * 1024 * 1024  # Zip-bomb safeguard
MAX_MANIFEST_BYTES = 5 * 1024 * 1024  # 5 MB manifest cap
MAX_PDF_FILENAME_BYTES = 200

_SLUG_RE = re.compile(r"[^a-zA-Z0-9._-]+")


class BundleTemplateEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    description: str = ""
    pdf_file: str = Field(min_length=1)
    pdf_sha256: str = Field(min_length=64, max_length=64)
    fields: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Template name cannot be empty.")
        return cleaned

    @field_validator("pdf_file")
    @classmethod
    def _validate_pdf_member_path(cls, value: str) -> str:
        normalized = _validate_safe_member_path(value)
        if not normalized.lower().endswith(".pdf"):
            raise ValueError(f"Template PDF entry must end in .pdf: {value!r}")
        if PurePosixPath(normalized).parent != PurePosixPath(PDFS_DIR):
            raise ValueError(f"Template PDF entry must live under '{PDFS_DIR}/': {value!r}")
        return normalized

    @field_validator("pdf_sha256")
    @classmethod
    def _validate_sha256(cls, value: str) -> str:
        lowered = value.lower()
        if not all(ch in "0123456789abcdef" for ch in lowered):
            raise ValueError("pdf_sha256 must be a valid 64-character hex string.")
        return lowered

    @field_validator("fields")
    @classmethod
    def _validate_fields_shape(cls, value: dict[str, Any]) -> dict[str, Any]:
        if "schema" in value:
            schema = value["schema"]
            if not isinstance(schema, dict):
                raise ValueError("'fields.schema' must be a JSON object.")
            props = schema.get("properties")
            if props is not None and not isinstance(props, dict):
                raise ValueError("'fields.schema.properties' must be a JSON object.")
            if "tables" in value and not isinstance(value["tables"], list):
                raise ValueError("'fields.tables' must be a list.")
            if "groups" in value and not isinstance(value["groups"], (dict, list)):
                raise ValueError("'fields.groups' must be a JSON object or list.")
        else:
            for k, v in value.items():
                if not isinstance(k, str) or not isinstance(v, str):
                    raise ValueError(
                        "Flat 'fields' maps must have string keys and string type values."
                    )
        return value


class BundleManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: str
    version: int
    exported_at: str
    fireform_version: str = APP_VERSION
    templates: list[BundleTemplateEntry] = Field(min_length=1)

    @field_validator("format")
    @classmethod
    def _check_format(cls, value: str) -> str:
        if value != BUNDLE_FORMAT:
            raise ValueError(
                f"Unsupported bundle format {value!r}. Expected {BUNDLE_FORMAT!r}."
            )
        return value

    @field_validator("version", mode="before")
    @classmethod
    def _check_version(cls, value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value != BUNDLE_VERSION:
            raise ValueError(
                f"Unsupported bundle version {value!r}. This server supports version {BUNDLE_VERSION}."
            )
        return value


def _validate_safe_member_path(name: str) -> str:
    """Reject empty, absolute, backslash, or path-traversal ZIP member names."""
    if not name or "\\" in name or "\x00" in name:
        raise ValueError(f"Unsafe archive entry path: {name!r}")
    p = PurePosixPath(name)
    if p.is_absolute() or ".." in p.parts:
        raise ValueError(f"Unsafe archive entry path: {name!r}")
    return p.as_posix()


def slugify_filename(name: str, fallback: str = "template") -> str:
    cleaned = _SLUG_RE.sub("_", name.strip()).strip("._-")
    if not cleaned:
        cleaned = fallback
    # Keep stem well under MAX_PDF_FILENAME_BYTES even with suffix/timestamp
    return cleaned[:80]


def build_template_bundle(items: list[tuple[Any, Path]]) -> tuple[bytes, str]:
    """Build an in-memory ZIP archive for one or more (Template, resolved_pdf_path) pairs."""
    if not items:
        raise HTTPException(status_code=404, detail="No templates available to export.")

    entries: list[BundleTemplateEntry] = []
    buffer = io.BytesIO()

    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, (tpl, pdf_path) in enumerate(items, start=1):
            if not pdf_path.exists() or not pdf_path.is_file():
                raise HTTPException(
                    status_code=404,
                    detail=f"PDF file not found for template '{tpl.name}'.",
                )
            pdf_bytes = pdf_path.read_bytes()
            sha256 = hashlib.sha256(pdf_bytes).hexdigest()
            stem = slugify_filename(Path(pdf_path.name).stem or tpl.name)
            member_path = f"{PDFS_DIR}/{stem}_{idx}.pdf"

            zf.writestr(member_path, pdf_bytes)
            entries.append(
                BundleTemplateEntry(
                    name=tpl.name,
                    description=tpl.description or "",
                    pdf_file=member_path,
                    pdf_sha256=sha256,
                    fields=tpl.fields if isinstance(tpl.fields, dict) else {},
                )
            )

        manifest = BundleManifest(
            format=BUNDLE_FORMAT,
            version=BUNDLE_VERSION,
            exported_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            fireform_version=APP_VERSION,
            templates=entries,
        )
        zf.writestr(
            MANIFEST_NAME,
            json.dumps(manifest.model_dump(), indent=2, ensure_ascii=False),
        )

    if len(items) == 1:
        filename = f"{slugify_filename(items[0][0].name)}.fireform.zip"
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        filename = f"fireform_templates_{stamp}.fireform.zip"

    return buffer.getvalue(), filename


def _read_member_bounded(zf: zipfile.ZipFile, info: zipfile.ZipInfo, max_bytes: int) -> bytes:
    with zf.open(info, "r") as stream:
        data = stream.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise AppError(
            f"Archive entry '{info.filename}' exceeds maximum allowed size ({max_bytes} bytes).",
            status_code=413,
            error_code="ARCHIVE_ENTRY_TOO_LARGE",
        )
    return data


def parse_template_bundle(
    archive_bytes: bytes,
) -> tuple[BundleManifest, dict[str, bytes]]:
    """Validate and extract a portable template ZIP bundle into memory.

    Raises HTTPException (400/422) or AppError (413) on any invalid or unsafe input.
    """
    if len(archive_bytes) > MAX_ARCHIVE_BYTES:
        raise AppError(
            f"Template bundle exceeds maximum size of {MAX_ARCHIVE_BYTES // (1024 * 1024)}MB.",
            status_code=413,
            error_code="FILE_TOO_LARGE",
        )

    try:
        zf = zipfile.ZipFile(io.BytesIO(archive_bytes), mode="r")
    except zipfile.BadZipFile as exc:
        raise HTTPException(
            status_code=400, detail="Uploaded file is not a valid ZIP archive."
        ) from exc

    with zf:
        infos_by_name: dict[str, zipfile.ZipInfo] = {}
        total_uncompressed = 0

        for info in zf.infolist():
            # Reject encrypted entries
            if info.flag_bits & 0x1:
                raise HTTPException(
                    status_code=400,
                    detail=f"Archive contains unsupported encrypted entry: {info.filename!r}",
                )
            # Reject symlinks
            if stat.S_ISLNK(info.external_attr >> 16):
                raise HTTPException(
                    status_code=400,
                    detail=f"Archive contains unsupported symlink entry: {info.filename!r}",
                )
            if info.is_dir():
                continue

            try:
                safe_name = _validate_safe_member_path(info.filename)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            if safe_name in infos_by_name:
                raise HTTPException(
                    status_code=400,
                    detail=f"Duplicate entry in archive: {safe_name!r}",
                )

            total_uncompressed += info.file_size
            if total_uncompressed > MAX_TOTAL_UNCOMPRESSED_BYTES:
                raise AppError(
                    "Archive uncompressed contents exceed the maximum allowed size.",
                    status_code=413,
                    error_code="ARCHIVE_TOO_LARGE",
                )

            infos_by_name[safe_name] = info

        if MANIFEST_NAME not in infos_by_name:
            raise HTTPException(
                status_code=400,
                detail=f"Archive is missing required '{MANIFEST_NAME}'.",
            )

        manifest_raw = _read_member_bounded(zf, infos_by_name[MANIFEST_NAME], MAX_MANIFEST_BYTES)
        try:
            manifest_data = json.loads(manifest_raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HTTPException(
                status_code=400,
                detail=f"'{MANIFEST_NAME}' is not valid UTF-8 JSON.",
            ) from exc

        try:
            manifest = BundleManifest.model_validate(manifest_data)
        except ValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail=json.loads(exc.json(include_url=False)),
            ) from exc

        expected_members = {MANIFEST_NAME} | {t.pdf_file for t in manifest.templates}
        unexpected = set(infos_by_name.keys()) - expected_members
        if unexpected:
            raise HTTPException(
                status_code=400,
                detail=f"Archive contains unexpected files: {sorted(unexpected)}",
            )

        pdfs: dict[str, bytes] = {}
        cumulative = 0
        for entry in manifest.templates:
            if entry.pdf_file not in infos_by_name:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Archive is missing PDF '{entry.pdf_file}' "
                        f"referenced by template '{entry.name}'."
                    ),
                )
            if entry.pdf_file in pdfs:
                continue

            pdf_bytes = _read_member_bounded(
                zf, infos_by_name[entry.pdf_file], MAX_SINGLE_PDF_BYTES
            )
            cumulative += len(pdf_bytes)
            if cumulative > MAX_TOTAL_UNCOMPRESSED_BYTES:
                raise AppError(
                    "Archive uncompressed PDF contents exceed the maximum allowed size.",
                    status_code=413,
                    error_code="ARCHIVE_TOO_LARGE",
                )

            if not pdf_bytes.startswith(b"%PDF-"):
                raise HTTPException(
                    status_code=400,
                    detail=f"File '{entry.pdf_file}' is not a valid PDF (missing %PDF- header).",
                )

            actual_sha256 = hashlib.sha256(pdf_bytes).hexdigest()
            if actual_sha256 != entry.pdf_sha256:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Checksum mismatch for '{entry.pdf_file}' "
                        f"(expected {entry.pdf_sha256}, got {actual_sha256})."
                    ),
                )

            pdfs[entry.pdf_file] = pdf_bytes

    return manifest, pdfs
