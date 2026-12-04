"""Every enabled provider and its models — backed by openform-core."""

from collections.abc import Callable, Mapping
import time

from openform.ai.registry import (
    CACHE_SECONDS,
    FAILURE_CACHE_SECONDS,
    LLMRegistry as _CoreLLMRegistry,
    ModelChoice,
    ProviderCatalog,
)

from app.api.schemas.enums import LLMProvider
from app.services.llm.base import LLM
from app.services.llm.factory import create_llm
from app.services.llm.settings import LLMSettings, ProviderSettings


class LLMRegistry(_CoreLLMRegistry):
    def __init__(
        self,
        settings: LLMSettings,
        clients: Mapping[LLMProvider, LLM],
        clock: Callable[[], float] = time.monotonic,
    ):
        super().__init__(
            settings=settings,
            clients=clients,
            clock=clock,
            provider_parser=LLMProvider,
        )

    @classmethod
    def from_settings(
        cls,
        settings: LLMSettings,
        build: Callable[[ProviderSettings], LLM] = create_llm,
    ) -> "LLMRegistry":
        return cls(settings, {p: build(s) for p, s in settings.providers.items()})


__all__ = [
    "CACHE_SECONDS",
    "FAILURE_CACHE_SECONDS",
    "LLMRegistry",
    "ModelChoice",
    "ProviderCatalog",
]
