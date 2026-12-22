from pydantic import BaseModel, ConfigDict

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


class FieldBox(BaseModel):
    """Where a field is drawn, as fractions of the displayed page (top-left origin)."""
    page: int
    x: float
    y: float
    w: float
    h: float


class FormField(BaseModel):
    name: str
    label: str
    type: str  # text | checkbox | radio | choice
    required: bool = False
    multiline: bool = False
    options: list[str] = []
    boxes: list[FieldBox] = []


class TemplateFieldsResponse(BaseModel):
    template_id: int
    fields: list[FormField]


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
