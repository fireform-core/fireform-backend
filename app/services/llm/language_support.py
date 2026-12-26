"""Language-to-model compatibility rules for form filling.

Audit #826 established that Qwen 2.5 1.5B and 3B fail reliably on Devanagari
Hindi extraction, and no local model is pre-verified without operator opt-in.
"""

from app.api.schemas.enums import LLMProvider, SupportedLanguage
from app.core import config
from app.core.errors.base import AppError
from app.services.llm.selection import ModelSelection

KNOWN_UNSUPPORTED_HINDI_MODELS: tuple[str, ...] = (
    "qwen2.5:0.5b",
    "qwen2.5:1.5b",
    "qwen2.5:3b",
)

LOCAL_PROVIDERS: frozenset[LLMProvider] = frozenset({
    LLMProvider.ollama,
    LLMProvider.llama_cpp,
    LLMProvider.custom,
})


def _matches_any(model: str, specs: tuple[str, ...]) -> bool:
    norm_model = model.strip().lower()
    for spec in specs:
        norm_spec = spec.strip().lower()
        if norm_model == norm_spec or (":" not in norm_spec and norm_model.startswith(f"{norm_spec}:")) or norm_model.startswith((f"{norm_spec}-", f"{norm_spec}_")):
            return bool(norm_model and norm_spec)
    return False


def normalize_supported_language(language: str | SupportedLanguage | None) -> SupportedLanguage:
    """Parse a language code strictly, raising 422 without falling back to English."""
    if isinstance(language, SupportedLanguage):
        return language
    raw = (language or "").strip().lower()
    try:
        return SupportedLanguage(raw)
    except ValueError as exc:
        supported = ", ".join(lang.value for lang in SupportedLanguage)
        raise AppError(
            f"Unsupported language {language!r}. Supported languages: {supported}.",
            status_code=422,
            error_code="UNSUPPORTED_LANGUAGE",
            detail={"language": language, "supported_languages": [lang.value for lang in SupportedLanguage]},
        ) from exc


def check_model_language_support(
    provider: LLMProvider,
    model: str,
    language: str | SupportedLanguage,
) -> tuple[bool, str | None]:
    """Return ``(compatible, reason)`` for running ``model`` on ``language``."""
    lang = normalize_supported_language(language)
    if lang is not SupportedLanguage.hi:
        return True, None

    if _matches_any(model, KNOWN_UNSUPPORTED_HINDI_MODELS):
        return (
            False,
            f"Model '{model}' on provider '{provider.value}' is not supported for Hindi (hi): "
            "Qwen 2.5 <=3B weights failed Devanagari form extraction in audit #826. "
            "Configure LLM_HINDI_MODELS with a validated Hindi-capable model or use a compatible provider.",
        )

    if provider in LOCAL_PROVIDERS:
        allowed = ModelSelection.parse(config.LLM_HINDI_MODELS)
        if not allowed.wildcard and not _matches_any(model, allowed.names):
            return (
                False,
                f"Local model '{model}' on provider '{provider.value}' is not verified for Hindi (hi) "
                f"extraction. Set LLM_HINDI_MODELS={model} after validating Hindi accuracy, "
                "or select a Hindi-compatible provider.",
            )

    return True, None


def validate_model_for_language(
    provider: LLMProvider,
    model: str,
    language: str | SupportedLanguage,
) -> SupportedLanguage:
    """Validate requested language and reject incompatible model pairings with 422."""
    lang = normalize_supported_language(language)
    compatible, reason = check_model_language_support(provider, model, lang)
    if not compatible:
        raise AppError(
            reason or f"Model '{model}' does not support language '{lang.value}'.",
            status_code=422,
            error_code="UNSUPPORTED_LANGUAGE_MODEL",
            detail={"provider": provider.value, "model": model, "language": lang.value},
        )
    return lang
