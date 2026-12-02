"""Request and response schemas for incident similarity search."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field


class IncidentEmbeddingResponse(BaseModel):
    incident_id: UUID
    model_name: str
    model_version: str | None = None
    updated_at: datetime


class SimilarIncidentSearchRequest(BaseModel):
    query_text: str = Field(min_length=1, max_length=10000)
    limit: int = Field(default=5, ge=1, le=100)
    min_similarity: float = Field(default=0.0, ge=-1.0, le=1.0)
    exclude_incident_id: UUID | None = None


class SimilarIncidentResult(BaseModel):
    incident_id: UUID
    incident_number: str | None = None
    incident_name: str | None = None
    incident_type: str | None = None
    incident_date: date | None = None
    tags: list | None = None
    notes: str | None = None
    similarity_score: float


class SimilarIncidentSearchResponse(BaseModel):
    query_text: str
    results: list[SimilarIncidentResult]
    total: int
