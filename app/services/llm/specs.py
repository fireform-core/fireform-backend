"""FireForm provider specs backed by openform.ai.specs."""

from dataclasses import replace

from openform.ai.specs import (
    DEFAULT_OLLAMA_INSTALLABLE_MODELS,
    SPECS as _CORE_SPECS,
    ProviderSpec,
)

from app.api.schemas.enums import LLMProvider

SPECS: dict[LLMProvider, ProviderSpec] = {
    provider: replace(_CORE_SPECS[provider.value], provider=provider)
    for provider in LLMProvider
}

__all__ = ["DEFAULT_OLLAMA_INSTALLABLE_MODELS", "ProviderSpec", "SPECS"]
