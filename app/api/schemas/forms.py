from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from app.api.schemas.enums import JobStatus, JobType, LLMProvider, SupportedLanguage


class FormFill(BaseModel):
    template_id: int
    input_text: str | None = None
    input_id: UUID | None = None
    provider: LLMProvider | None = None
    model: str | None = None
    language: SupportedLanguage = SupportedLanguage.en
    include_profile_context: bool = False

    @field_validator("input_text")
    @classmethod
    def validate_input_text(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("input_text cannot be empty or whitespace-only")
        return value

    @model_validator(mode="after")
    def validate_input_source(self):
        if self.input_id is None and self.input_text is None:
            raise ValueError("Either input_id or input_text is required")
        return self


class FormFillResponse(BaseModel):
    id: int
    template_id: int
    input_text: str
    output_pdf_path: str
    values: dict | None = None
    signing_warning: str | None = None

    model_config = ConfigDict(from_attributes=True)


class TranscriptionResponse(BaseModel):
    text: str


class ModelsResponse(BaseModel):
    models: list[str]
    default: str


class AsyncFormFill(BaseModel):
    template_ids: list[int]
    input_id: UUID
    provider: LLMProvider | None = None
    model: str | None = None
    language: SupportedLanguage = SupportedLanguage.en
    include_profile_context: bool = False

    @field_validator("template_ids")
    def validate_template_ids(cls, value):
        if not value:
            raise ValueError("template_ids cannot be empty")
        return value


class JobResponse(BaseModel):
    job_id: str
    job_type: JobType
    status: JobStatus
    progress_percent: int = 0
    result_url: str | None = None
    error: dict | None = None
    created_at: str | None = None
    updated_at: str | None = None

    class Config:
        from_attributes = True


class AsyncJobSubmitResponse(BaseModel):
    job_id: str
    status: JobStatus
    poll_url: str

    class Config:
        from_attributes = True


class AsyncFormFillResponse(BaseModel):
    jobs: list[AsyncJobSubmitResponse]
    # Present only on a partial failure (HTTP 207): lists the job IDs that were
    # successfully queued before the broker became unreachable.
    error: str | None = None
