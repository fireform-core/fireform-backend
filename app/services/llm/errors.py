"""Errors raised by the LLM package — backed by openform-core."""

from openform.ai.errors import (
    LLMAuthError,
    LLMConfigError,
    LLMError,
    LLMExternalConsentError,
    LLMModelInUseError,
    LLMModelNotFoundError,
    LLMModelNotInstalledError,
    LLMNotAvailableError,
    LLMRateLimitError,
    LLMResponseError,
    LLMSecretKeyError,
    LLMUnavailableError,
)

__all__ = [
    "LLMAuthError",
    "LLMConfigError",
    "LLMError",
    "LLMExternalConsentError",
    "LLMModelInUseError",
    "LLMModelNotFoundError",
    "LLMModelNotInstalledError",
    "LLMNotAvailableError",
    "LLMRateLimitError",
    "LLMResponseError",
    "LLMSecretKeyError",
    "LLMUnavailableError",
]
