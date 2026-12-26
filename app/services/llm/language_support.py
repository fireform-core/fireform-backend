"""Language-to-model compatibility rules for form filling.

Audit #826 established that Qwen 2.5 1.5B and 3B fail reliably on Devanagari
Hindi extraction, and that Qwen 2.5 1.5B fails on Simplified Chinese while 3B
remains provisional. No local model is pre-verified for Hindi or Simplified
Chinese without explicit operator opt-in.
"""

from dataclasses import dataclass

from app.api.schemas.enums import LLMProvider, SupportedLanguage
from app.core import config
from app.core.errors.base import AppError
from app.services.llm.selection import WILDCARD, ModelSelection

KNOWN_UNSUPPORTED_HINDI_MODELS: tuple[str, ...] = (
    "qwen2.5:0.5b",
    "qwen2.5:1.5b",
    "qwen2.5:3b",
)

KNOWN_UNSUPPORTED_MANDARIN_MODELS: tuple[str, ...] = (
    "qwen2.5:0.5b",
    "qwen2.5:1.5b",
)

LOCAL_PROVIDERS: frozenset[LLMProvider] = frozenset({
    LLMProvider.ollama,
    LLMProvider.llama_cpp,
    LLMProvider.custom,
})


@dataclass(frozen=True)
class LLMLanguagePolicy:
    label: str
    strict_schema: bool = False
    requires_verified_local: bool = False
    known_unsupported_models: tuple[str, ...] = ()
    legacy_env_attr: str | None = None
    audit_note: str | None = None


_LLM_POLICIES: dict[SupportedLanguage, LLMLanguagePolicy] = {
    SupportedLanguage.hi: LLMLanguagePolicy(
        label="Hindi (hi)",
        strict_schema=True,
        requires_verified_local=True,
        known_unsupported_models=KNOWN_UNSUPPORTED_HINDI_MODELS,
        legacy_env_attr="LLM_HINDI_MODELS",
        audit_note="Qwen 2.5 <=3B weights failed Devanagari form extraction in audit #826.",
    ),
    SupportedLanguage.zh_hans: LLMLanguagePolicy(
        label="Simplified Chinese (zh-Hans)",
        strict_schema=True,
        requires_verified_local=True,
        known_unsupported_models=KNOWN_UNSUPPORTED_MANDARIN_MODELS,
        audit_note=(
            "Qwen 2.5 <=1.5B weights failed Simplified Chinese form extraction in audit #826 "
            "(and 3B remains provisional without full multi-form verification)."
        ),
    ),
    SupportedLanguage.fr: LLMLanguagePolicy(
        label="French (fr)",
        strict_schema=True,
        requires_verified_local=True,
        audit_note=(
            "qwen2.5:1.5b and qwen2.5:3b showed Limited accuracy in audit #826 "
            "(time/page or DD/MM date swaps); llama3.2:3b, qwen2.5:7b, and other local weights remain untested."
        ),
    ),
    SupportedLanguage.pt_br: LLMLanguagePolicy(
        label="Brazilian Portuguese (pt-BR)",
        strict_schema=True,
        requires_verified_local=True,
        audit_note=(
            "qwen2.5:1.5b (64.07%) and qwen2.5:3b (84.07%) showed Limited accuracy in audit #826 "
            "(prep-time/page/org-tag errors or misextracted PositionTitle_8/radio channels); "
            "qwen2.5:7b, llama3.2:3b, and other local weights remain untested."
        ),
    ),
}


def matches_model_spec(model: str, specs: tuple[str, ...]) -> bool:
    """Return True if ``model`` matches an exact name or tag/variant prefix in ``specs``."""
    norm_model = model.strip().lower()
    for spec in specs:
        norm_spec = spec.strip().lower()
        if (
            norm_model == norm_spec
            or (":" not in norm_spec and norm_model.startswith(f"{norm_spec}:"))
            or norm_model.startswith((f"{norm_spec}-", f"{norm_spec}_"))
        ):
            return bool(norm_model and norm_spec)
    return False


def configured_language_models(
    language: SupportedLanguage,
    map_attr: str,
    legacy_attr: str | None = None,
) -> ModelSelection:
    """Parse per-language opt-in models from ``config.<map_attr>`` and ``config.<legacy_attr>``."""
    raw_chunks: list[str] = []
    if legacy_attr:
        legacy_val = (getattr(config, legacy_attr, "") or "").strip()
        if legacy_val:
            raw_chunks.append(legacy_val)

    raw_map = (getattr(config, map_attr, "") or "").strip()
    if raw_map:
        target = language.value.casefold()
        for entry in raw_map.split(";"):
            lang_key, sep, models_part = entry.partition("=")
            if sep and lang_key.strip().casefold() == target and models_part.strip():
                raw_chunks.append(models_part.strip())

    if not raw_chunks:
        return ModelSelection()

    names: list[str] = []
    for chunk in raw_chunks:
        sel = ModelSelection.parse(chunk)
        if sel.wildcard:
            return ModelSelection(wildcard=True)
        for name in sel.names:
            if name != WILDCARD and name not in names:
                names.append(name)
    return ModelSelection(names=tuple(names))


def normalize_supported_language(language: str | SupportedLanguage | None) -> SupportedLanguage:
    """Parse a language code strictly, preserving canonical casing and raising 422 on unknown codes."""
    if isinstance(language, SupportedLanguage):
        return language
    raw = (language or "").strip()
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


def strict_schema_for_language(language: str | SupportedLanguage) -> bool:
    """Return True when form filling should enforce strict JSON Schema validation by default."""
    lang = normalize_supported_language(language)
    policy = _LLM_POLICIES.get(lang)
    return bool(policy and policy.strict_schema)


def requires_language_check(language: str | SupportedLanguage) -> bool:
    """Return True when direct form persistence must enforce language/model compatibility."""
    lang = normalize_supported_language(language)
    policy = _LLM_POLICIES.get(lang)
    return bool(policy and (policy.requires_verified_local or policy.known_unsupported_models))


def check_model_language_support(
    provider: LLMProvider,
    model: str,
    language: str | SupportedLanguage,
) -> tuple[bool, str | None]:
    """Return ``(compatible, reason)`` for running ``model`` on ``language``."""
    lang = normalize_supported_language(language)
    policy = _LLM_POLICIES.get(lang)
    if policy is None:
        return True, None

    env_hint = (
        f"{policy.legacy_env_attr} or LLM_LANGUAGE_MODELS"
        if policy.legacy_env_attr
        else f'LLM_LANGUAGE_MODELS="{lang.value}=<model>"'
    )

    if matches_model_spec(model, policy.known_unsupported_models):
        audit_detail = f"{policy.audit_note} " if policy.audit_note else ""
        return (
            False,
            f"Model '{model}' on provider '{provider.value}' is not supported for {policy.label}: "
            f"{audit_detail}Configure {env_hint} with a validated compatible model or use a compatible provider.",
        )

    if policy.requires_verified_local and provider in LOCAL_PROVIDERS:
        allowed = configured_language_models(lang, "LLM_LANGUAGE_MODELS", policy.legacy_env_attr)
        if not allowed.wildcard and not matches_model_spec(model, allowed.names):
            audit_detail = f"{policy.audit_note} " if policy.audit_note else ""
            opt_in = (
                f"{policy.legacy_env_attr}={model}"
                if policy.legacy_env_attr
                else f'LLM_LANGUAGE_MODELS="{lang.value}={model}"'
            )
            return (
                False,
                f"Local model '{model}' on provider '{provider.value}' is not verified for {policy.label} "
                f"extraction. {audit_detail}Set {opt_in} after validating accuracy, or select a compatible provider.",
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
