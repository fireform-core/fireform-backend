from uuid import uuid4
from sqlmodel import select
from app.api.schemas.enums import InputType
from app.db.repositories import (
    get_incident_embedding,
    list_incident_embeddings,
    save_incident_embedding,
)
from app.models import Extraction, Incident, IncidentEmbedding, Input


def create_test_incident(db, deleted=False):
    """Create the Input → Extraction → Incident relationship."""
    input_record = Input(
        input_type=InputType.text,
        transcript="Test incident involving equipment failure.",
    )
    db.add(input_record)
    db.commit()
    db.refresh(input_record)

    extraction = Extraction(input_id=input_record.input_id)
    db.add(extraction)
    db.commit()
    db.refresh(extraction)

    incident = Incident(
        extract_id=extraction.extract_id,
        incident_name="Test equipment failure",
    )

    if deleted:
        from datetime import datetime, timezone
        incident.deleted_at = datetime.now(timezone.utc)

    db.add(incident)
    db.commit()
    db.refresh(incident)

    return incident


def test_save_incident_embedding(db):
    incident = create_test_incident(db)

    embedding = IncidentEmbedding(
        incident_id=incident.incident_id,
        embedding=[0.1, 0.2, 0.3],
        model_name="test-model",
        model_version="1",
    )

    saved = save_incident_embedding(db, embedding)

    assert saved.incident_id == incident.incident_id
    assert saved.embedding == [0.1, 0.2, 0.3]


def test_update_existing_incident_embedding(db):
    incident = create_test_incident(db)

    first = IncidentEmbedding(
        incident_id=incident.incident_id,
        embedding=[0.1, 0.2, 0.3],
        model_name="test-model",
    )
    save_incident_embedding(db, first)

    updated = IncidentEmbedding(
        incident_id=incident.incident_id,
        embedding=[0.4, 0.5, 0.6],
        model_name="test-model-v2",
    )
    save_incident_embedding(db, updated)

    result = get_incident_embedding(db, incident.incident_id)

    assert result is not None
    assert result.embedding == [0.4, 0.5, 0.6]
    assert result.model_name == "test-model-v2"

    all_embeddings = db.exec(select(IncidentEmbedding)).all()
    assert len(all_embeddings) == 1


def test_get_incident_embedding(db):
    incident = create_test_incident(db)

    embedding = IncidentEmbedding(
        incident_id=incident.incident_id,
        embedding=[0.1, 0.2, 0.3],
        model_name="test-model",
    )
    save_incident_embedding(db, embedding)

    result = get_incident_embedding(db, incident.incident_id)

    assert result is not None
    assert result.incident_id == incident.incident_id


def test_list_incident_embeddings_excludes_deleted_incidents(db):
    active_incident = create_test_incident(db)
    deleted_incident = create_test_incident(db, deleted=True)

    for incident in (active_incident, deleted_incident):
        save_incident_embedding(
            db,
            IncidentEmbedding(
                incident_id=incident.incident_id,
                embedding=[0.1, 0.2, 0.3],
                model_name="test-model",
            ),
        )

    results = list_incident_embeddings(db)

    assert len(results) == 1
    assert results[0].incident_id == active_incident.incident_id

def test_get_incident_with_context(db):
    from app.db.repositories import get_incident_with_context

    incident = create_test_incident(db)

    result = get_incident_with_context(db, incident.incident_id)

    assert result is not None

    retrieved_incident, extraction, input_record = result

    assert retrieved_incident.incident_id == incident.incident_id
    assert extraction.extract_id == incident.extract_id
    assert input_record.input_id == extraction.input_id