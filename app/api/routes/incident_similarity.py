
"""API endpoints for incident similarity search."""

from uuid import UUID

from fastapi import APIRouter, Depends
from sqlmodel import Session

from app.api.deps import get_db
from app.api.schemas.incident_similarity import (
    IncidentEmbeddingResponse,
    SimilarIncidentSearchRequest,
    SimilarIncidentSearchResponse,
    SimilarIncidentResult,
)
from app.core.config import INCIDENT_EMBEDDING_MODEL
from app.core.errors.base import AppError
from app.services.incident_similarity.ollama_embeddings import (
    OllamaEmbeddingProvider,
)
from app.services.incident_similarity.service import IncidentSimilarityService
from app.services.llm.errors import LLMNotAvailableError
from app.services.llm.settings import load_settings
from app.api.schemas.enums import LLMProvider

router = APIRouter(prefix="/incidents", tags=["incident similarity"])


def get_embedding_provider():
    settings = load_settings()
    ollama = settings.providers.get(LLMProvider.ollama)

    if ollama is None or not INCIDENT_EMBEDDING_MODEL:
        raise LLMNotAvailableError(
            "Ollama incident embedding model is not configured."
        )

    return OllamaEmbeddingProvider(
        host=ollama.base_url,
        model=INCIDENT_EMBEDDING_MODEL,
        timeout=ollama.timeout,
    )


@router.post(
    "/{incident_id}/embedding",
    response_model=IncidentEmbeddingResponse,
)
def generate_incident_embedding(
    incident_id: UUID,
    db: Session = Depends(get_db),
):
    service = IncidentSimilarityService(get_embedding_provider())
    embedding = service.generate_incident_embedding(db, incident_id)

    return IncidentEmbeddingResponse(
        incident_id=embedding.incident_id,
        model_name=embedding.model_name,
        model_version=embedding.model_version,
        updated_at=embedding.updated_at,
    )


@router.post(
    "/search-similar",
    response_model=SimilarIncidentSearchResponse,
)
def search_similar_incidents(
    body: SimilarIncidentSearchRequest,
    db: Session = Depends(get_db),
):
    service = IncidentSimilarityService(get_embedding_provider())

    results = service.search_similar_incidents(
        session=db,
        query_text=body.query_text,
        limit=body.limit,
        min_similarity=body.min_similarity,
        exclude_incident_id=body.exclude_incident_id,
    )

    # The service currently returns embedding records. Incident details
    # will be joined into the results in the next integration change.
    formatted_results = [
    SimilarIncidentResult(
        incident_id=candidate.incident.incident_id,
        incident_number=candidate.incident.incident_number,
        incident_name=candidate.incident.incident_name,
        incident_type=candidate.incident.incident_type,
        incident_date=candidate.incident.incident_date,
        tags=candidate.incident.tags,
        notes=candidate.incident.notes,
        similarity_score=score,
    )
    for candidate, score in results
]

    return SimilarIncidentSearchResponse(
        query_text=body.query_text,
        results=formatted_results,
        total=len(formatted_results),
)
