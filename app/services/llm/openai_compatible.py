"""OpenAI-compatible LLM client — backed by openform-core."""

import openai  # noqa: F401
import requests  # noqa: F401 (kept for test monkeypatching)

from openform.ai.openai_compatible import (
    OpenAICompatibleLLM as _CoreOpenAICompatibleLLM,
    _has_excluded_id_marker,
    _native_error_reason,
    _reason,
    _redact_secret,
)

from app.api.schemas.enums import LLMProvider
from app.services.llm.specs import SPECS


class OpenAICompatibleLLM(_CoreOpenAICompatibleLLM):
    def __init__(
        self,
        provider: LLMProvider,
        base_url: str,
        api_key: str,
        model: str | None,
        timeout: int,
        max_retries: int = 3,
        structured_output: bool = True,
        max_tokens: int | None = None,
        temperature: float | None = None,
        headers: dict[str, str] | None = None,
        listed_id_prefix: str = "",
    ):
        super().__init__(
            provider=provider,
            base_url=base_url,
            api_key=api_key,
            model=model,
            timeout=timeout,
            max_retries=max_retries,
            structured_output=structured_output,
            max_tokens=max_tokens,
            temperature=temperature,
            headers=headers,
            listed_id_prefix=listed_id_prefix,
            spec=SPECS[provider],
        )


__all__ = [
    "OpenAICompatibleLLM",
    "_has_excluded_id_marker",
    "_native_error_reason",
    "_reason",
    "_redact_secret",
    "openai",
    "requests",
]
