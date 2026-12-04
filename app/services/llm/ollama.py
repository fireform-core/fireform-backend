"""Ollama client — backed by openform-core."""

import requests  # noqa: F401 (kept for test monkeypatching)

from openform.ai.ollama import (
    OPTIONS,
    OllamaLLM as _CoreOllamaLLM,
    _ACTIVE_PULL_LOCK,
    _ACTIVE_PULL_MODELS,
    _PullStream,
    _reason,
    _register_active_pull,
    _unregister_active_pull,
)

from app.api.schemas.enums import LLMProvider


class OllamaLLM(_CoreOllamaLLM):
    def __init__(self, host: str, model: str | None, timeout: int, pull_timeout: int = 120):
        super().__init__(
            host=host,
            model=model,
            timeout=timeout,
            pull_timeout=pull_timeout,
            provider=LLMProvider.ollama,
        )


__all__ = [
    "OPTIONS",
    "OllamaLLM",
    "_ACTIVE_PULL_LOCK",
    "_ACTIVE_PULL_MODELS",
    "_PullStream",
    "_reason",
    "_register_active_pull",
    "_unregister_active_pull",
    "requests",
]
