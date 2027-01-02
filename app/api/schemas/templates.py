from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class TemplateCreate(BaseModel):
    name: str
    description: str = ""
    pdf_path: str
    fields: dict = {}


class TemplateUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    fields: dict | None = None


class MakeFillableRequest(BaseModel):
    pdf_path: str


class MakeFillableResponse(BaseModel):
    pdf_path: str
    field_count: int | None = None


class TemplateResponse(BaseModel):
    id: int
    name: str
    description: str
    pdf_path: str
    fields: dict
    field_count: int | None = None

    model_config = ConfigDict(from_attributes=True)


class ExtractedField(BaseModel):
    name: str
    description: str = ""
    type: str = "string"


class TemplateUploadResponse(BaseModel):
    filename: str
    pdf_path: str
    field_count: int | None = None
    fields: list[ExtractedField] = []
    schema_data: dict | None = None
    tables: list[dict] | None = None


class ImportConflictStrategy(str, Enum):
    rename = "rename"
    skip = "skip"
    overwrite = "overwrite"


class TemplateExportRequest(BaseModel):
    template_ids: list[int] | None = Field(
        default=None,
        description="Template IDs to export. Omit or leave empty to export all templates.",
    )


class TemplateImportSkipped(BaseModel):
    name: str
    reason: str


class TemplateImportResponse(BaseModel):
    imported: list[TemplateResponse] = []
    updated: list[TemplateResponse] = []
    skipped: list[TemplateImportSkipped] = []
