"""Narrative + fillable PDF -> filled PDF, backed by openform-core."""

import json
import os

from openform.pdf import filler as _core_filler
from openform.pdf.filler import strip_empty_descriptions, write_pdf
from openform.prompts import PromptPack, append_profile_context as _core_append_profile_context, build_prompt as _core_build_prompt
from openform.schemas import ProfileContext

from app.models.models import Profile
from app.services import llm

from . import template

_PROMPT_DIR = os.path.join(os.path.dirname(__file__), "prompts")


def get_base_prompt(language: str = "en") -> str:
    lang = language.lower() if language else "en"
    prompt_file = os.path.join(_PROMPT_DIR, f"prompt_{lang}.txt")
    if os.path.isfile(prompt_file):
        with open(prompt_file, "r", encoding="utf-8") as f:
            return f.read()
    default_prompt_file = os.path.join(os.path.dirname(__file__), "prompt.txt")
    if os.path.isfile(default_prompt_file):
        with open(default_prompt_file, "r", encoding="utf-8") as f:
            return f.read()
    return ""


PROMPT_EN = get_base_prompt("en")
PROMPT_ES = get_base_prompt("es")
PROMPT = PROMPT_EN

FIREFORM_PROMPT_PACK = PromptPack(
    prompts_by_lang={"en": PROMPT_EN, "es": PROMPT_ES},
    input_tag="incident_narrative",
)


def _to_profile_context(profile: Profile | ProfileContext | None) -> ProfileContext | None:
    if profile is None or isinstance(profile, ProfileContext):
        return profile
    return ProfileContext(
        name=profile.name,
        profession=profile.profession,
        role=profile.role,
        description=profile.description,
        custom_fields=profile.custom_fields,
    )


def append_profile_context(base_prompt: str, profile: Profile = None, language: str = "en") -> str:
    return _core_append_profile_context(base_prompt, _to_profile_context(profile), language=language)


def build_prompt(narrative, schema, description="", profile: Profile = None, language: str = "en"):
    base_prompt = get_base_prompt(language)
    return _core_build_prompt(
        narrative=narrative,
        schema=schema,
        description=description,
        profile=_to_profile_context(profile),
        language=language,
        prompt_pack=FIREFORM_PROMPT_PACK,
        base_prompt=base_prompt,
    )


def call_model(prompt, schema, model=None, provider=None, registry=None):
    """The answer as JSON text shaped by the schema. None falls back to the defaults."""
    active_registry = registry or llm.get_registry()
    return active_registry.generate_json(prompt, schema, provider, model)


def fill(
    pdf_path,
    narrative,
    out_path=None,
    model=None,
    description="",
    provider=None,
    registry=None,
    profile: Profile = None,
    language: str = "en",
):
    """Fill pdf_path from the narrative using openform-core PDF & prompt engines."""
    schema, tables, groups = template.create_template(pdf_path)
    strip_empty_descriptions(schema["properties"])

    prompt = build_prompt(narrative, schema, description, profile, language=language)
    if registry is not None:
        response_text = call_model(prompt, schema, model, provider, registry=registry)
    else:
        response_text = call_model(prompt, schema, model, provider)

    values = template.expand_output(json.loads(response_text), tables, groups)

    if out_path:
        write_pdf(pdf_path, values, out_path)

    return {
        "schema": schema,
        "tables": tables,
        "groups": groups,
        "prompt": prompt,
        "response_text": response_text,
        "values": values,
    }


__all__ = [
    "FIREFORM_PROMPT_PACK",
    "PROMPT",
    "PROMPT_EN",
    "PROMPT_ES",
    "_core_filler",
    "append_profile_context",
    "build_prompt",
    "call_model",
    "fill",
    "get_base_prompt",
    "strip_empty_descriptions",
    "write_pdf",
]
