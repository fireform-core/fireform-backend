
"""Local incident embeddings using Ollama's native embedding API."""

import math

import requests

from app.services.llm.errors import (
    LLMModelNotFoundError,
    LLMResponseError,
    LLMUnavailableError,
)


class OllamaEmbeddingProvider:
    """Generate embeddings using a locally hosted Ollama model."""

    def __init__(self, host: str, model: str, timeout: int = 120):
        if not host.strip():
            raise ValueError("Ollama host cannot be empty.")
        if not model.strip():
            raise ValueError("Embedding model cannot be empty.")

        self.host = host.rstrip("/")
        self.model = model
        self.timeout = timeout

    def embed(self, text: str) -> list[float]:
        """Generate one embedding vector for the supplied text."""

        if not isinstance(text, str) or not text.strip():
            raise ValueError("Text to embed cannot be empty.")

        try:
            response = requests.request(
                "post",
                f"{self.host}/api/embed",
                json={"model": self.model, "input": text},
                timeout=self.timeout,
            )
        except requests.Timeout as exc:
            raise LLMUnavailableError(
                f"Ollama at {self.host} timed out while generating embeddings."
            ) from exc
        except requests.RequestException as exc:
            raise LLMUnavailableError(
                f"Could not reach Ollama at {self.host}: {exc}"
            ) from exc

        if response.status_code == 404:
            raise LLMModelNotFoundError(
                f"Ollama does not have embedding model {self.model} installed. "
                f"Pull it with: ollama pull {self.model}"
            )

        if response.status_code >= 500:
            raise LLMUnavailableError(
                f"Ollama embedding server error {response.status_code}."
            )

        if response.status_code >= 400:
            raise LLMResponseError(
                f"Ollama refused the embedding request with {response.status_code}."
            )

        try:
            body = response.json()
        except (ValueError, AttributeError) as exc:
            raise LLMResponseError(
                "Ollama returned an invalid JSON embedding response."
            ) from exc

        embeddings = body.get("embeddings") if isinstance(body, dict) else None

        if (
            not isinstance(embeddings, list)
            or len(embeddings) != 1
            or not isinstance(embeddings[0], list)
            or not embeddings[0]
        ):
            raise LLMResponseError("Ollama returned an invalid embedding vector.")

        vector = embeddings[0]

        if any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            for value in vector
        ):
            raise LLMResponseError(
                "Ollama returned non-numeric or non-finite embedding values."
            )

        return [float(value) for value in vector]
