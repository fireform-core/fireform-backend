from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from app.core.config import API_PREFIX


BASE_URL = f"{API_PREFIX}/incidents"


def test_generate_incident_embedding_api(client, monkeypatch):
    incident_id = uuid4()

    expected = SimpleNamespace(
        incident_id=incident_id,
        model_name="nomic-embed-text",
        model_version=None,
        updated_at=datetime.now(timezone.utc),
    )

    class FakeService:
        def __init__(self, provider):
            pass

        def generate_incident_embedding(self, session, requested_id):
            assert requested_id == incident_id
            return expected

    monkeypatch.setattr(
        "app.api.routes.incident_similarity.get_embedding_provider",
        lambda: object(),
    )
    monkeypatch.setattr(
        "app.api.routes.incident_similarity.IncidentSimilarityService",
        FakeService,
    )

    response = client.post(
        f"{BASE_URL}/{incident_id}/embedding"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["incident_id"] == str(incident_id)
    assert body["model_name"] == "nomic-embed-text"


def test_search_similar_incidents_api(client, monkeypatch):
    incident_id = uuid4()

    incident = SimpleNamespace(
        incident_id=incident_id,
        incident_number="INC-001",
        incident_name="Chemical leakage",
        incident_type="Leakage",
        incident_date=date(2026, 11, 20),
        tags=["chemical", "leakage"],
        notes="Leak detected near storage tank",
    )

    candidate = SimpleNamespace(
        embedding=[1.0, 0.0],
        incident=incident,
    )

    class FakeService:
        def __init__(self, provider):
            pass

        def search_similar_incidents(self, **kwargs):
            assert kwargs["query_text"] == "Chemical leakage"
            return [(candidate, 0.95)]

    monkeypatch.setattr(
        "app.api.routes.incident_similarity.get_embedding_provider",
        lambda: object(),
    )
    monkeypatch.setattr(
        "app.api.routes.incident_similarity.IncidentSimilarityService",
        FakeService,
    )

    response = client.post(
        f"{BASE_URL}/search-similar",
        json={
            "query_text": "Chemical leakage",
            "limit": 5,
            "min_similarity": 0.5,
        },
    )

    assert response.status_code == 200

    body = response.json()
    assert body["total"] == 1
    assert body["results"][0]["incident_id"] == str(incident_id)
    assert body["results"][0]["incident_name"] == "Chemical leakage"
    assert body["results"][0]["similarity_score"] == 0.95


def test_search_similar_incidents_rejects_empty_query(client):
    response = client.post(
        f"{BASE_URL}/search-similar",
        json={"query_text": ""},
    )

    assert response.status_code == 422
