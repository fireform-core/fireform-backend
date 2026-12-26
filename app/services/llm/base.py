"""The LLM base class every provider implements, plus the small types it returns."""

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.api.schemas.enums import HealthState, LLMProvider
from app.services.llm.errors import LLMResponseError

# Health and model list calls should answer fast. A fill can take minutes, these can't.
PROBE_TIMEOUT_SECONDS = 5


@dataclass(frozen=True)
class ModelInfo:
    name: str
    size_gb: float | None = None
    quantization: str | None = None
    loaded: bool | None = None
    installed: bool | None = None
    manual: bool | None = None
    language_compatible: bool | None = None
    language_note: str | None = None


@dataclass(frozen=True)
class DownloadableModelInfo:
    name: str
    installed: bool = False


@dataclass(frozen=True)
class LLMHealth:
    status: HealthState
    provider: LLMProvider
    response_time_ms: int | None = None
    detail: str | None = None
    provider_version: str | None = None
    model_loaded: str | None = None
    models_available: list[ModelInfo] | None = None


class LLM(ABC):
    def __init__(self, provider: LLMProvider, model: str | None, timeout: int):
        self.provider = provider
        self.model = model
        self.timeout = timeout

    def generate_json(self, prompt: str, schema: dict, model: str | None = None) -> str:
        """Send the prompt and return the answer as JSON object text.

        schema is the JSON schema the answer should follow. model overrides the
        provider's default for this call only.
        """
        model = model or self.model
        raw = self._generate(prompt, schema, model)
        try:
            cleaned = parse_json_object(raw)
            if schema:
                validate_json_schema(json.loads(cleaned), schema, require_required=False)
            return cleaned
        except LLMResponseError as exc:
            raise LLMResponseError(f"{self.provider.value} model {model}: {exc.message}") from None

    @abstractmethod
    def _generate(self, prompt: str, schema: dict, model: str) -> str:
        """Return the raw text the model produced."""

    @abstractmethod
    def list_models(self) -> list[ModelInfo]:
        """Models the server offers. Raises an LLMError when it can't be reached."""

    @abstractmethod
    def health(self) -> LLMHealth:
        """Probe the server. Never raises."""


def parse_json_object(text: str) -> str:
    """Return text as clean JSON, or raise LLMResponseError.

    Providers that don't enforce a schema sometimes wrap the JSON in a code fence
    or a sentence, so fall back to the outermost braces.
    """
    for candidate in (text.strip(), text[text.find("{"): text.rfind("}") + 1]):
        try:
            value = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(value, dict):
            return candidate
    raise LLMResponseError(f"Model did not return a JSON object: {text[:200]!r}")


_JSON_TYPES = {
    "string": str,
    "boolean": bool,
    "integer": int,
    "number": (int, float),
    "array": list,
    "object": dict,
}


def _matches_json_type(value: object, expected_type: str) -> bool:
    expected = _JSON_TYPES.get(expected_type)
    if expected is None:
        return True
    if expected_type in ("integer", "number") and isinstance(value, bool):
        return False
    return isinstance(value, expected)


def validate_json_schema(
    data: object,
    schema: dict,
    path: str = "$",
    *,
    require_required: bool = True,
    forbid_extra: bool = False,
) -> None:
    """Validate parsed JSON data against the active JSON Schema subset."""
    if not isinstance(schema, dict) or not schema:
        return

    if "enum" in schema and data not in schema["enum"]:
        raise LLMResponseError(
            f"Field {path} value {data!r} is not in allowed enum {schema['enum']!r}."
        )

    expected_type = schema.get("type")
    if expected_type and not _matches_json_type(data, expected_type):
        raise LLMResponseError(
            f"Field {path} expected type '{expected_type}', got {type(data).__name__}."
        )

    if isinstance(data, dict):
        props = schema.get("properties") or {}
        if require_required:
            missing = [req for req in schema.get("required", ()) if req not in data]
            if missing:
                raise LLMResponseError(
                    f"Object {path} is missing required schema field(s): {', '.join(missing)}."
                )
        if (forbid_extra or schema.get("additionalProperties") is False) and props:
            extras = [k for k in data if k not in props]
            if extras:
                raise LLMResponseError(
                    f"Object {path} contains unexpected field(s): {', '.join(extras)}."
                )
        for key, value in data.items():
            if key in props:
                validate_json_schema(
                    value,
                    props[key],
                    f"{path}.{key}",
                    require_required=require_required,
                    forbid_extra=forbid_extra,
                )

    elif isinstance(data, list):
        max_items = schema.get("maxItems")
        if max_items is not None and len(data) > max_items:
            raise LLMResponseError(
                f"Array {path} has {len(data)} items, exceeding maxItems={max_items}."
            )
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(data):
                validate_json_schema(
                    item,
                    item_schema,
                    f"{path}[{idx}]",
                    require_required=require_required,
                    forbid_extra=forbid_extra,
                )
