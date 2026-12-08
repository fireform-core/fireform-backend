"""Utilities for comparing incident embeddings."""

import math
from collections.abc import Sequence


def cosine_similarity(
    vector_a: Sequence[float],
    vector_b: Sequence[float],
) -> float:
    """
    Calculate cosine similarity between two embedding vectors.

    Returns a value between -1.0 and 1.0.
    Returns 0.0 if either vector has zero magnitude.
    """

    if not vector_a or not vector_b:
        raise ValueError("Embedding vectors cannot be empty.")

    if len(vector_a) != len(vector_b):
        raise ValueError("Embedding vectors must have equal dimensions.")

    for value in (*vector_a, *vector_b):
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            raise ValueError("Embedding vectors must contain finite numbers.")

    dot_product = sum(a * b for a, b in zip(vector_a, vector_b))

    magnitude_a = math.sqrt(sum(a * a for a in vector_a))
    magnitude_b = math.sqrt(sum(b * b for b in vector_b))

    if magnitude_a == 0 or magnitude_b == 0:
        return 0.0

    similarity = dot_product / (magnitude_a * magnitude_b)

    # Avoid floating-point precision errors outside the valid range.
    return max(-1.0, min(1.0, similarity))


def rank_similar_incidents(
    query_embedding: Sequence[float],
    candidates: Sequence,
    limit: int = 5,
    min_similarity: float = 0.0,
) -> list[tuple[object, float]]:
    """
    Rank incident embeddings by cosine similarity.

    Returns (candidate, similarity_score) pairs in descending order.
    """

    if limit < 1:
        raise ValueError("Limit must be at least 1.")

    if not math.isfinite(min_similarity) or not -1 <= min_similarity <= 1:
        raise ValueError("Minimum similarity must be between -1 and 1.")

    results = []

    for candidate in candidates:
        score = cosine_similarity(
            query_embedding,
            candidate.embedding,
        )

        if score >= min_similarity:
            results.append((candidate, score))

    results.sort(key=lambda item: item[1], reverse=True)

    return results[:limit]
