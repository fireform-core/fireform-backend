"""Coordinate incident embedding generation and similarity search."""

from uuid import UUID

from sqlmodel import Session

from app.api.schemas.enums import ExtractionStatus
from app.core.errors.base import AppError
from app.db.repositories import (
    get_incident_embedding,
    get_incident_with_context,
    list_incident_embeddings,
    save_incident_embedding,
)
from app.models import IncidentEmbedding
from app.services.incident_similarity.similarity import (
    rank_similar_incidents,
)
from app.services.incident_similarity.text_preparation import (
    prepare_incident_text,
)
from app.db.repositories import list_incident_embeddings_with_incidents

from dataclasses import dataclass
from app.models import Incident


@dataclass
class IncidentSearchCandidate:
    embedding: list[float]
    incident: Incident

class IncidentSimilarityService:
    """Generate incident embeddings and search similar historical incidents."""

    def __init__(self, embedding_provider):
        self.embedding_provider = embedding_provider

    def generate_incident_embedding(
        self,
        session: Session,
        incident_id: UUID,
    ) -> IncidentEmbedding:
        """Generate or refresh the embedding for an eligible incident."""

        context = get_incident_with_context(session, incident_id)

        if context is None:
            raise AppError(
                f"Incident {incident_id} not found.",
                status_code=404,
                error_code="INCIDENT_NOT_FOUND",
            )

        incident, extraction, input_record = context

        if extraction.status != ExtractionStatus.completed:
            raise AppError(
                "Incident extraction is not completed.",
                status_code=409,
                error_code="EXTRACTION_NOT_READY",
                detail={"status": str(extraction.status)},
            )

        text = prepare_incident_text(
            incident,
            incident_contract=extraction.incident_contract,
            transcript=input_record.transcript,
        )

        if not text.strip():
            raise AppError(
                "Incident does not contain enough information to generate an embedding.",
                status_code=422,
                error_code="INCIDENT_TEXT_EMPTY",
            )

        vector = self.embedding_provider.embed(text)

        embedding = IncidentEmbedding(
            incident_id=incident.incident_id,
            embedding=vector,
            model_name=self.embedding_provider.model,
        )

        return save_incident_embedding(session, embedding)

    def search_similar_incidents(
        self,
        session: Session,
        query_text: str,
        limit: int = 5,
        min_similarity: float = 0.0,
        exclude_incident_id: UUID | None = None,
    ) -> list[tuple[IncidentEmbedding, float]]:
        """Find historical incidents similar to the supplied text."""

        if not isinstance(query_text, str) or not query_text.strip():
            raise AppError(
                "Search text cannot be empty.",
                status_code=422,
                error_code="INVALID_SEARCH_TEXT",
            )

        if limit < 1 or limit > 100:
            raise AppError(
                "Search limit must be between 1 and 100.",
                status_code=422,
                error_code="INVALID_SEARCH_LIMIT",
            )

        query_embedding = self.embedding_provider.embed(query_text)

        records = list_incident_embeddings_with_incidents(session)

        candidates = []
        for embedding, incident in records:
            if (
                embedding.model_name != self.embedding_provider.model
                or len(embedding.embedding) != len(query_embedding)
            ):
                continue

            if (
                exclude_incident_id is not None
                and incident.incident_id == exclude_incident_id
            ):
                continue

            candidates.append(
                IncidentSearchCandidate(
                    embedding=embedding.embedding,
                    incident=incident,
                )
            )

        if exclude_incident_id is not None:
            candidates = [
                candidate
                for candidate in candidates
                if candidate.incident_id != exclude_incident_id
            ]

        return rank_similar_incidents(
            query_embedding,
            candidates,
            limit=limit,
            min_similarity=min_similarity,
        )
