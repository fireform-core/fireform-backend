from unittest.mock import MagicMock

import pytest
import requests

from app.services.llm.errors import (
    LLMModelNotFoundError,
    LLMNotAvailableError,
    LLMResponseError,
    LLMUnavailableError,
)
from app.services.llm.ollama import OllamaLLM


def provider():
    return OllamaLLM(
        host="http://ollama:11434/",
        model="llama3",
        timeout=120,
    )


def response(status=200, body=None):
    mock = MagicMock()
    mock.status_code = status
    mock.json.return_value = body or {}
    return mock


def test_embed_sends_correct_request(monkeypatch):
    calls = []

    def fake_request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        return response(body={"embeddings": [[0.1, 0.2, 0.3]]})

    monkeypatch.setattr(
        "app.services.llm.ollama.requests.request",
        fake_request,
    )

    result = provider().embed(
        "Equipment failure",
        model="custom-embedding-model",
    )

    assert result == [0.1, 0.2, 0.3]

    method, url, kwargs = calls[0]
    assert method == "post"
    assert url == "http://ollama:11434/api/embed"
    assert kwargs["json"]["model"] == "custom-embedding-model"
    assert kwargs["json"]["input"] == "Equipment failure"
    assert kwargs["timeout"] == 120


def test_embed_rejects_empty_text():
    with pytest.raises(ValueError):
        provider().embed("  ", model="custom-embedding-model")


def test_embed_requires_explicit_embedding_model():
    with pytest.raises(LLMNotAvailableError):
        provider().embed("Equipment failure")


def test_embed_handles_connection_failure(monkeypatch):
    def fail(*args, **kwargs):
        raise requests.ConnectionError("Ollama unavailable")

    monkeypatch.setattr(
        "app.services.llm.ollama.requests.request",
        fail,
    )

    with pytest.raises(LLMUnavailableError):
        provider().embed("Equipment failure", model="custom-embedding-model")


def test_embed_handles_timeout(monkeypatch):
    def fail(*args, **kwargs):
        raise requests.Timeout("Request timed out")

    monkeypatch.setattr(
        "app.services.llm.ollama.requests.request",
        fail,
    )

    with pytest.raises(LLMUnavailableError):
        provider().embed("Equipment failure", model="custom-embedding-model")


def test_embed_handles_missing_model(monkeypatch):
    monkeypatch.setattr(
        "app.services.llm.ollama.requests.request",
        lambda *args, **kwargs: response(404),
    )

    with pytest.raises(LLMModelNotFoundError):
        provider().embed("Equipment failure", model="custom-embedding-model")


def test_embed_rejects_invalid_vector(monkeypatch):
    monkeypatch.setattr(
        "app.services.llm.ollama.requests.request",
        lambda *args, **kwargs: response(body={"embeddings": []}),
    )

    with pytest.raises(LLMResponseError):
        provider().embed("Equipment failure", model="custom-embedding-model")


def test_embed_rejects_non_finite_values(monkeypatch):
    monkeypatch.setattr(
        "app.services.llm.ollama.requests.request",
        lambda *args, **kwargs: response(
            body={"embeddings": [[0.1, float("nan")]]}
        ),
    )

    with pytest.raises(LLMResponseError):
        provider().embed("Equipment failure", model="custom-embedding-model")
