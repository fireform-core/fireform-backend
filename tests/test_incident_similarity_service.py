from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.api.schemas.enums import ExtractionStatus
from app.core.errors.base import AppError
from app.models import IncidentEmbedding
from app.services.incident_similarity.service import (
    IncidentSimilarityService,
)


def test_generate_incident_embedding(db, monkeypatch):
    incident = SimpleNamespace(
        incident_id="incident-1",
        incident_name="Chemical leakage",
    )
    extraction = SimpleNamespace(
        status=ExtractionStatus.completed,
        incident_contract={"description": "Leak near storage tank"},
    )
    input_record = SimpleNamespace(transcript="Chemical leakage reported.")

    monkeypatch.setattr(
        "app.services.incident_similarity.service.get_incident_with_context",
        lambda session, incident_id: (incident, extraction, input_record),
    )

    saved = {}

    def fake_save(session, embedding):
        saved["embedding"] = embedding
        return embedding

    monkeypatch.setattr(
        "app.services.incident_similarity.service.save_incident_embedding",
        fake_save,
    )

    provider = Mock()
    provider.model = "nomic-embed-text"
    provider.embed.return_value = [0.1, 0.2, 0.3]

    service = IncidentSimilarityService(provider)

    result = service.generate_incident_embedding(db, incident.incident_id)

    assert isinstance(result, IncidentEmbedding)
    assert result.embedding == [0.1, 0.2, 0.3]
    assert result.model_name == "nomic-embed-text"
    provider.embed.assert_called_once()


def test_rejects_incomplete_extraction(db, monkeypatch):
    incident = SimpleNamespace(incident_id="incident-2")
    extraction = SimpleNamespace(status=ExtractionStatus.processing)
    input_record = SimpleNamespace(transcript="Some transcript")

    monkeypatch.setattr(
        "app.services.incident_similarity.service.get_incident_with_context",
        lambda session, incident_id: (incident, extraction, input_record),
    )

    provider = Mock()
    service = IncidentSimilarityService(provider)

    with pytest.raises(AppError) as exc:
        service.generate_incident_embedding(db, incident.incident_id)

    assert exc.value.error_code == "EXTRACTION_NOT_READY"
    provider.embed.assert_not_called()


def test_search_similar_incidents(db, monkeypatch):
    candidates = [
        IncidentEmbedding(
            incident_id="00000000-0000-0000-0000-000000000001",
            embedding=[1.0, 0.0],
            model_name="test-model",
        ),
        IncidentEmbedding(
            incident_id="00000000-0000-0000-0000-000000000002",
            embedding=[0.0, 1.0],
            model_name="test-model",
        ),
    ]

    incidents = [
    SimpleNamespace(
        incident_id=candidates[0].incident_id,
        incident_number="INC-001",
        incident_name="Chemical leakage",
        incident_type="Leakage",
        incident_date=None,
        tags=[],
        notes=None,
    ),
    SimpleNamespace(
        incident_id=candidates[1].incident_id,
        incident_number="INC-002",
        incident_name="Equipment failure",
        incident_type="Mechanical",
        incident_date=None,
        tags=[],
        notes=None,
    ),
]

    monkeypatch.setattr(
    "app.services.incident_similarity.service.list_incident_embeddings_with_incidents",
    lambda session: list(zip(candidates, incidents)),
)

    provider = Mock()
    provider.model = "test-model"
    provider.embed.return_value = [1.0, 0.0]

    service = IncidentSimilarityService(provider)

    results = service.search_similar_incidents(
        db,
        query_text="Chemical leakage",
    )

    assert len(results) == 2
    assert results[0][0].incident.incident_name == "Chemical leakage"
    assert results[0][1] > results[1][1]


def test_embedding_provider_requires_model_configuration(monkeypatch):
    from app.services.llm.errors import LLMNotAvailableError
    from app.services.incident_similarity import service as similarity_service

    monkeypatch.setattr(
        similarity_service,
        "INCIDENT_EMBEDDING_MODEL",
        None,
    )

    with pytest.raises(LLMNotAvailableError, match="not configured"):
        similarity_service.get_embedding_provider()


def test_embedding_provider_uses_ollama_registry_client_and_configured_model(
    monkeypatch,
):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from app.api.schemas.enums import LLMProvider
    from app.services.incident_similarity import service as similarity_service

    client = Mock()
    client.embed.return_value = [0.1, 0.2, 0.3]

    registry = Mock()
    registry.default = SimpleNamespace(provider=LLMProvider.gemini)
    registry.client.return_value = client

    monkeypatch.setattr(
        similarity_service,
        "INCIDENT_EMBEDDING_MODEL",
        "custom-embedding-model",
    )
    monkeypatch.setattr(
        similarity_service,
        "get_registry",
        lambda: registry,
    )

    provider = similarity_service.get_embedding_provider()
    result = provider.embed("Equipment failure")

    assert provider.model == "custom-embedding-model"
    assert result == [0.1, 0.2, 0.3]

    registry.client.assert_called_once_with(LLMProvider.ollama)
    client.embed.assert_called_once_with(
        "Equipment failure",
        model="custom-embedding-model",
    )

def test_embedding_provider_propagates_unsupported_provider_error(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from app.services.incident_similarity import service as similarity_service
    from app.services.llm.errors import LLMNotAvailableError

    client = Mock()
    client.embed.side_effect = LLMNotAvailableError(
        "This provider does not support embeddings."
    )

    registry = Mock()
    registry.default = SimpleNamespace(provider="openai")
    registry.client.return_value = client

    monkeypatch.setattr(
        similarity_service,
        "INCIDENT_EMBEDDING_MODEL",
        "custom-embedding-model",
    )
    monkeypatch.setattr(
        similarity_service,
        "get_registry",
        lambda: registry,
    )

    provider = similarity_service.get_embedding_provider()

    with pytest.raises(LLMNotAvailableError, match="does not support embeddings"):
        provider.embed("Equipment failure")
