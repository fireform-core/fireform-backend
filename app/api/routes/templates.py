from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlmodel import Session

from app.api.deps import get_db, verify_api_key
from app.api.schemas.templates import (
    ImportConflictStrategy,
    MakeFillableRequest,
    MakeFillableResponse,
    TemplateCreate,
    TemplateExportRequest,
    TemplateImportResponse,
    TemplateResponse,
    TemplateUpdate,
    TemplateUploadResponse,
)
from app.core.config import DEFAULT_TEMPLATE_DIR
from app.core.errors.base import AppError
from app.db.repositories import get_template
from app.services.template import TemplateService
from app.services.template_bundle import MAX_ARCHIVE_BYTES
from app.api.middleware.rate_limiter import limiter

router = APIRouter(prefix="/templates", tags=["templates"])

_MAX_TEMPLATE_BYTES = 10 * 1024 * 1024  # 10 MB
# File names are capped at 255 bytes, and FireForm adds up to 43 bytes later
# (a duplicate upload's timestamp, then the filled copy's suffix).
_MAX_TEMPLATE_NAME_BYTES = 200


@router.post("/upload", response_model=TemplateUploadResponse)
@limiter.limit("10/minute")
async def upload_template_pdf(request: Request,
    file: UploadFile = File(...),
    directory: str = Form(DEFAULT_TEMPLATE_DIR),
):
    filename = Path(file.filename or "").name
    if not filename:
        raise HTTPException(status_code=400, detail="A PDF filename is required.")

    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")

    if len(filename.encode("utf-8")) > _MAX_TEMPLATE_NAME_BYTES:
        raise HTTPException(
            status_code=400,
            detail=f"File name is too long (max {_MAX_TEMPLATE_NAME_BYTES} bytes).",
        )

    # 413 — size check: fast path via Content-Length (no read), fallback via len(bytes)
    if file.size is not None and file.size > _MAX_TEMPLATE_BYTES:
        raise AppError(
            "PDF template exceeds maximum size of 10MB",
            status_code=413,
            error_code="FILE_TOO_LARGE",
            detail={"max_size_bytes": _MAX_TEMPLATE_BYTES, "received_size_bytes": file.size},
        )
    content = await file.read()
    if len(content) > _MAX_TEMPLATE_BYTES:
        raise AppError(
            "PDF template exceeds maximum size of 10MB",
            status_code=413,
            error_code="FILE_TOO_LARGE",
            detail={"max_size_bytes": _MAX_TEMPLATE_BYTES, "received_size_bytes": len(content)},
        )
    return TemplateService().save_uploaded_pdf(directory, filename, content)


@router.get("", response_model=list[TemplateResponse])
@limiter.limit("10/minute")
def get_templates(request: Request, db: Session = Depends(get_db)):
    return TemplateService().list_templates(db)


@router.get("/preview")
def preview_template_pdf(path: str = Query(..., description="Project-relative PDF path")):
    resolved_path = TemplateService().resolve_pdf_path(path)

    if not resolved_path.exists() or not resolved_path.is_file():
        raise HTTPException(status_code=404, detail="PDF file not found.")

    if resolved_path.suffix.lower() != ".pdf":
        raise HTTPException(status_code=400, detail="Only PDF files can be previewed.")

    return FileResponse(
        resolved_path,
        media_type="application/pdf",
        filename=resolved_path.name,
        content_disposition_type="inline",
        # A new PDF can get the name of a deleted one, so the browser has to ask every time
        headers={"Cache-Control": "no-cache"},
    )


@router.post("/create", response_model=TemplateResponse)
def create(template: TemplateCreate, db: Session = Depends(get_db)):
    return TemplateService().create_template(db, template)


@router.post("/make-fillable", response_model=MakeFillableResponse)
def make_fillable(req: MakeFillableRequest):
    svc = TemplateService()
    resolved = svc.resolve_pdf_path(req.pdf_path)
    if not resolved.exists() or not resolved.is_file():
        raise HTTPException(status_code=404, detail="PDF file not found.")

    return svc.make_fillable(str(resolved))


@router.post("/export")
@limiter.limit("10/minute")
def export_templates(
    request: Request,
    req: TemplateExportRequest | None = None,
    db: Session = Depends(get_db),
):
    template_ids = req.template_ids if req else None
    archive_bytes, filename = TemplateService().export_templates_bundle(db, template_ids)
    return Response(
        content=archive_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/import", response_model=TemplateImportResponse)
@limiter.limit("10/minute")
async def import_templates(
    request: Request,
    file: UploadFile = File(...),
    on_conflict: ImportConflictStrategy = Form(ImportConflictStrategy.rename),
    directory: str = Form(DEFAULT_TEMPLATE_DIR),
    db: Session = Depends(get_db),
):
    if file.size is not None and file.size > MAX_ARCHIVE_BYTES:
        raise AppError(
            f"Template bundle exceeds maximum size of {MAX_ARCHIVE_BYTES // (1024 * 1024)}MB.",
            status_code=413,
            error_code="FILE_TOO_LARGE",
            detail={"max_size_bytes": MAX_ARCHIVE_BYTES, "received_size_bytes": file.size},
        )
    content = await file.read()
    return TemplateService().import_templates_bundle(
        db,
        content,
        on_conflict=on_conflict,
        directory=directory,
    )


@router.get("/{template_id}/export")
@limiter.limit("10/minute")
def export_single_template(
    request: Request,
    template_id: int,
    db: Session = Depends(get_db),
):
    archive_bytes, filename = TemplateService().export_templates_bundle(db, [template_id])
    return Response(
        content=archive_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.put("/{template_id}", response_model=TemplateResponse)
def update_template_endpoint(
    template_id: int, changes: TemplateUpdate, db: Session = Depends(get_db)
):
    template = get_template(db, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="Template not found")

    return TemplateService().update_template(db, template, changes)


@router.delete("/{template_id}", dependencies=[Depends(verify_api_key)])
def delete_template_endpoint(template_id: int, db: Session = Depends(get_db)):
    template = get_template(db, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="Template not found")

    TemplateService().delete_template(db, template)
    return {"status": "success", "message": "Template and all associated data deleted"}
