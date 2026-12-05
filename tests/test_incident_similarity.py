from types import SimpleNamespace

from app.services.incident_similarity.similarity import (
    cosine_similarity,
    rank_similar_incidents,
)
import pytest


def test_identical_vectors():
    assert cosine_similarity([1, 2, 3], [1, 2, 3]) == pytest.approx(1.0)


def test_opposite_vectors():
    assert cosine_similarity([1, 2], [-1, -2]) == pytest.approx(-1.0)


def test_orthogonal_vectors():
    assert cosine_similarity([1, 0], [0, 1]) == pytest.approx(0.0)


def test_zero_vector_returns_zero():
    assert cosine_similarity([0, 0], [1, 2]) == 0.0


def test_empty_vector_raises_error():
    with pytest.raises(ValueError):
        cosine_similarity([], [])


def test_mismatched_dimensions_raise_error():
    with pytest.raises(ValueError):
        cosine_similarity([1, 2], [1, 2, 3])


def test_non_finite_values_raise_error():
    with pytest.raises(ValueError):
        cosine_similarity([1, float("nan")], [1, 2])

def test_rank_similar_incidents_sorts_descending():
    candidates = [
        SimpleNamespace(incident_id="A", embedding=[0.8, 0.6]),
        SimpleNamespace(incident_id="B", embedding=[1, 0]),
        SimpleNamespace(incident_id="C", embedding=[0, 1]),
    ]

    results = rank_similar_incidents(
        query_embedding=[1, 0],
        candidates=candidates,
    )

    assert [item.incident_id for item, _ in results] == ["B", "A", "C"]


def test_rank_similar_incidents_respects_limit():
    candidates = [
        SimpleNamespace(embedding=[1, 0]),
        SimpleNamespace(embedding=[0.8, 0.6]),
        SimpleNamespace(embedding=[0, 1]),
    ]

    results = rank_similar_incidents(
        query_embedding=[1, 0],
        candidates=candidates,
        limit=2,
    )

    assert len(results) == 2


def test_rank_similar_incidents_respects_min_similarity():
    candidates = [
        SimpleNamespace(embedding=[1, 0]),
        SimpleNamespace(embedding=[0, 1]),
        SimpleNamespace(embedding=[-1, 0]),
    ]

    results = rank_similar_incidents(
        query_embedding=[1, 0],
        candidates=candidates,
        min_similarity=0.5,
    )

    assert len(results) == 1
    assert results[0][1] == pytest.approx(1.0)


def test_rank_similar_incidents_rejects_invalid_limit():
    with pytest.raises(ValueError):
        rank_similar_incidents([1, 0], [], limit=0)


def test_rank_similar_incidents_rejects_invalid_threshold():
    with pytest.raises(ValueError):
        rank_similar_incidents([1, 0], [], min_similarity=1.5)