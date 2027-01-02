from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException
from sqlmodel import Session

from app.api.schemas.templates import (
    ExtractedField,
    ImportConflictStrategy,
    MakeFillableResponse,
    TemplateCreate,
    TemplateImportResponse,
    TemplateImportSkipped,
    TemplateResponse,
    TemplateUpdate,
    TemplateUploadResponse,
)
from app.core import paths
from app.core.config import DEFAULT_TEMPLATE_DIR, FIREFORM_DESKTOP, SEED_TEMPLATE_PDF_PATH
from app.core.errors.base import AppError
from app.core.pdf_utils import _count_pdf_widgets, _extract_pdf_fields, _needs_password
from app.db.repositories import (
    create_template,
    delete_template,
    get_jobs_by_template,
    get_submissions_by_template,
    list_templates as repo_list_templates,
    update_template,
)
from app.models import Template
from app.services.commonforms_compat import patch_commonforms_detector
from app.services.form_filler.template import create_template as extract_pdf_template
from app.services.template_bundle import (
    build_template_bundle,
    parse_template_bundle,
    slugify_filename,
)


class TemplateService:
    def __init__(self):
        pass

    def _calculate_field_count(self, fields: dict | None, pdf_path: str = "") -> int | None:

        if not fields:
            if pdf_path:
                return _count_pdf_widgets(pdf_path)
            return 0
        if isinstance(fields, dict) and "schema" in fields and isinstance(fields["schema"], dict):
            props = fields["schema"].get("properties", {})
            count = 0
            for prop in props.values():
                if isinstance(prop, dict) and prop.get("type") == "array":
                    count += len(prop.get("items", {}).get("properties", {}))
                else:
                    count += 1
            return count
        if isinstance(fields, dict):
            return len(fields)
        return _count_pdf_widgets(pdf_path) if pdf_path else 0

    def list_templates(self, session: Session) -> list[TemplateResponse]:
        templates = repo_list_templates(session)
        return [
            TemplateResponse(
                id=t.id,
                name=t.name,
                description=t.description,
                pdf_path=t.pdf_path,
                fields=t.fields,
                field_count=self._calculate_field_count(t.fields, t.pdf_path),
            )
            for t in templates
        ]

    def resolve_pdf_path(self, path: str) -> Path:
        return paths._resolve_project_file(path)

    def save_uploaded_pdf(self, directory: str, filename: str, content: bytes) -> TemplateUploadResponse:
        if _needs_password(content):
            raise AppError(
                "This PDF is password-protected. Remove the password and upload it again.",
                status_code=422,
                error_code="PDF_PASSWORD_PROTECTED",
            )

        target_dir = paths._resolve_target_directory(directory)
        target_dir.mkdir(parents=True, exist_ok=True)

        target_path = target_dir / filename
        if target_path.exists():
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            target_path = target_dir / f"{target_path.stem}_{timestamp}{target_path.suffix}"

        with target_path.open("wb") as output_file:
            output_file.write(content)

        relative_path = paths.make_storable_path(target_path)

        try:
            schema, tables, groups = extract_pdf_template(str(target_path))
            fields_list: list[ExtractedField] = []
            for name, prop in schema.get("properties", {}).items():
                if prop.get("type") == "array":
                    sub_props = prop.get("items", {}).get("properties", {})
                    for col_name, col_prop in sub_props.items():
                        fields_list.append(
                            ExtractedField(
                                name=f"{name}.{col_name}",
                                description=col_prop.get("description", "") or col_name,
                                type=col_prop.get("type", "string"),
                            )
                        )
                else:
                    fields_list.append(
                        ExtractedField(
                            name=name,
                            description=prop.get("description", "") or name,
                            type=prop.get("type", "string"),
                        )
                    )
            field_count = len(fields_list)
            schema_data = schema
            tables_data = tables
        except Exception:
            extracted = _extract_pdf_fields(relative_path)
            fields_list = [
                ExtractedField(
                    name=f["name"],
                    description=f.get("description", ""),
                    type=f.get("type", "string"),
                )
                for f in (extracted or [])
            ]
            field_count = len(fields_list) if extracted is not None else None
            schema_data = None
            tables_data = None

        return TemplateUploadResponse(
            filename=target_path.name,
            pdf_path=relative_path,
            field_count=field_count,
            fields=fields_list,
            schema_data=schema_data,
            tables=tables_data,
        )

    def create_template(self, session: Session, template: TemplateCreate) -> TemplateResponse:
        fields = template.fields
        resolved_pdf = self.resolve_pdf_path(template.pdf_path)

        if not fields and resolved_pdf.exists():
            try:
                schema, tables, groups = extract_pdf_template(str(resolved_pdf))
                fields = {"schema": schema, "tables": tables, "groups": groups}
            except Exception:
                fields = {}

        tpl = Template(
            name=template.name,
            description=template.description,
            pdf_path=template.pdf_path,
            fields=fields,
        )
        created = create_template(session, tpl)
        return TemplateResponse(
            id=created.id,
            name=created.name,
            description=created.description,
            pdf_path=created.pdf_path,
            fields=created.fields,
            field_count=self._calculate_field_count(created.fields, created.pdf_path),
        )


    def make_fillable(self, resolved_pdf_path: str) -> MakeFillableResponse:
        if FIREFORM_DESKTOP:
            raise AppError(
                "AI Schema extraction is not available in the desktop build — "
                "it requires ultralytics/YOLO which is not bundled. "
                "Use the full Docker deployment for this feature.",
                status_code=503,
                error_code="MAKE_FILLABLE_UNAVAILABLE_IN_DESKTOP",
            )
        template_path = resolved_pdf_path[:-4] + "_template.pdf"
        try:
            import os
            os.environ["CUDA_VISIBLE_DEVICES"] = ""
            from commonforms import prepare_form
            patch_commonforms_detector()
            prepare_form(resolved_pdf_path, template_path)
        except Exception as e:
            raise AppError(
                f"Could not make the PDF fillable: {str(e) or type(e).__name__}",
                status_code=500,
                error_code="MAKE_FILLABLE_FAILED",
            ) from e

        new_path = Path(template_path)
        if not new_path.is_absolute():
            new_path = (paths.PROJECT_ROOT / new_path).resolve()
        relative_path = paths.make_storable_path(new_path)

        return MakeFillableResponse(
            pdf_path=relative_path,
            field_count=_count_pdf_widgets(relative_path),
        )


    def delete_template(self, session: Session, template: Template) -> None:
        # Batched like the original route: only session.delete() per row here,
        # single commit at the end (via the delete_template repo call) so the
        # cascade stays atomic instead of partially committing on failure.
        submissions = get_submissions_by_template(session, template.id)
        for sub in submissions:
            if sub.output_pdf_path:
                try:
                    resolved_out = paths._resolve_project_file(sub.output_pdf_path)
                    if resolved_out.exists() and resolved_out.is_file():
                        resolved_out.unlink()
                except Exception:
                    pass
            session.delete(sub)

        jobs = get_jobs_by_template(session, template.id)
        for job in jobs:
            session.delete(job)

        if template.pdf_path:
            try:
                resolved_pdf = paths._resolve_project_file(template.pdf_path)
                if (
                    resolved_pdf.exists()
                    and resolved_pdf.is_file()
                    and not self._pdf_still_needed(session, template, resolved_pdf)
                ):
                    resolved_pdf.unlink()
            except Exception:
                pass

        delete_template(session, template)

    def _pdf_still_needed(self, session: Session, template: Template, resolved_pdf: Path) -> bool:
        # The seed PDF ships with the repo, and other templates may point at the same file.
        if resolved_pdf == paths._resolve_project_file(SEED_TEMPLATE_PDF_PATH):
            return True
        for other in repo_list_templates(session):
            if other.id == template.id or not other.pdf_path:
                continue
            try:
                if paths._resolve_project_file(other.pdf_path) == resolved_pdf:
                    return True
            except Exception:
                continue
        return False

    def update_template(
        self, session: Session, template: Template, changes: TemplateUpdate
    ) -> TemplateResponse:
        # Only the fields sent are changed; pdf_path stays as it was.
        if changes.name is not None:
            template.name = changes.name
        if changes.description is not None:
            template.description = changes.description
        if changes.fields is not None:
            template.fields = changes.fields
        updated = update_template(session, template)
        response = TemplateResponse.model_validate(updated)
        response.field_count = self._calculate_field_count(updated.fields, updated.pdf_path)
        return response

    def export_templates_bundle(
        self, session: Session, template_ids: list[int] | None = None
    ) -> tuple[bytes, str]:
        all_templates = repo_list_templates(session)
        by_id = {t.id: t for t in all_templates if t.id is not None}

        if template_ids:
            # Preserve caller order and deduplicate
            selected: list[Template] = []
            seen: set[int] = set()
            missing: list[int] = []
            for tid in template_ids:
                if tid in seen:
                    continue
                seen.add(tid)
                tpl = by_id.get(tid)
                if tpl is None:
                    missing.append(tid)
                else:
                    selected.append(tpl)
            if missing:
                raise HTTPException(
                    status_code=404,
                    detail=f"Template(s) not found: {missing}",
                )
        else:
            selected = all_templates

        items = [(t, self.resolve_pdf_path(t.pdf_path)) for t in selected]
        return build_template_bundle(items)

    def _next_available_name(self, base_name: str, existing_names: set[str]) -> str:
        if base_name not in existing_names:
            return base_name
        candidate = f"{base_name} (imported)"
        if candidate not in existing_names:
            return candidate
        counter = 2
        while f"{base_name} (imported {counter})" in existing_names:
            counter += 1
        return f"{base_name} (imported {counter})"

    def _write_pdf_unique(self, target_dir: Path, slug: str, pdf_bytes: bytes) -> Path:
        target_dir.mkdir(parents=True, exist_ok=True)
        target_path = target_dir / f"{slug}.pdf"
        if target_path.exists():
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            target_path = target_dir / f"{slug}_{timestamp}.pdf"
            counter = 1
            while target_path.exists():
                target_path = target_dir / f"{slug}_{timestamp}_{counter}.pdf"
                counter += 1
        target_path.write_bytes(pdf_bytes)
        return target_path

    def import_templates_bundle(
        self,
        session: Session,
        archive_bytes: bytes,
        on_conflict: ImportConflictStrategy = ImportConflictStrategy.rename,
        directory: str = DEFAULT_TEMPLATE_DIR,
    ) -> TemplateImportResponse:
        manifest, pdfs = parse_template_bundle(archive_bytes)
        target_dir = paths._resolve_target_directory(directory)

        existing_templates = repo_list_templates(session)
        by_name: dict[str, Template] = {}
        for t in existing_templates:
            # Keep the newest if duplicates already exist
            by_name.setdefault(t.name, t)
        existing_names = set(by_name.keys())

        written_files: list[Path] = []
        old_pdfs_to_cleanup: list[tuple[Template, Path]] = []
        imported_models: list[Template] = []
        updated_models: list[Template] = []
        skipped: list[TemplateImportSkipped] = []

        try:
            for entry in manifest.templates:
                existing = by_name.get(entry.name)

                if existing is not None and on_conflict is ImportConflictStrategy.skip:
                    skipped.append(
                        TemplateImportSkipped(
                            name=entry.name,
                            reason="A template with this name already exists.",
                        )
                    )
                    continue

                pdf_bytes = pdfs[entry.pdf_file]
                new_pdf_path = self._write_pdf_unique(
                    target_dir, slugify_filename(entry.name), pdf_bytes
                )
                written_files.append(new_pdf_path)
                storable_path = paths.make_storable_path(new_pdf_path)

                if existing is not None and on_conflict is ImportConflictStrategy.overwrite:
                    if existing.pdf_path:
                        try:
                            old_pdf = self.resolve_pdf_path(existing.pdf_path)
                            if old_pdf != new_pdf_path:
                                old_pdfs_to_cleanup.append((existing, old_pdf))
                        except Exception:
                            pass
                    existing.description = entry.description
                    existing.fields = entry.fields
                    existing.pdf_path = storable_path
                    session.add(existing)
                    session.flush()
                    updated_models.append(existing)
                else:
                    final_name = self._next_available_name(entry.name, existing_names)
                    existing_names.add(final_name)
                    new_tpl = Template(
                        name=final_name,
                        description=entry.description,
                        fields=entry.fields,
                        pdf_path=storable_path,
                    )
                    session.add(new_tpl)
                    session.flush()
                    by_name[final_name] = new_tpl
                    imported_models.append(new_tpl)

            session.commit()
        except Exception:
            session.rollback()
            for path in written_files:
                try:
                    if path.exists():
                        path.unlink()
                except OSError:
                    pass
            raise

        # Clean up replaced PDFs only after commit succeeded
        for tpl, old_pdf in old_pdfs_to_cleanup:
            try:
                if (
                    old_pdf.exists()
                    and old_pdf.is_file()
                    and not self._pdf_still_needed(session, tpl, old_pdf)
                ):
                    old_pdf.unlink()
            except Exception:
                pass

        for tpl in (*imported_models, *updated_models):
            session.refresh(tpl)

        return TemplateImportResponse(
            imported=[
                TemplateResponse(
                    id=t.id,
                    name=t.name,
                    description=t.description,
                    pdf_path=t.pdf_path,
                    fields=t.fields,
                    field_count=self._calculate_field_count(t.fields, t.pdf_path),
                )
                for t in imported_models
            ],
            updated=[
                TemplateResponse(
                    id=t.id,
                    name=t.name,
                    description=t.description,
                    pdf_path=t.pdf_path,
                    fields=t.fields,
                    field_count=self._calculate_field_count(t.fields, t.pdf_path),
                )
                for t in updated_models
            ],
            skipped=skipped,
        )
