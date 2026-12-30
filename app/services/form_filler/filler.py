"""Narrative + fillable PDF -> filled PDF.

    result = filler.fill("ics_201.pdf", narrative, "ics_201_filled.pdf")

Which LLM answers is picked per call (provider, model), defaulting to
LLM_PROVIDER and LLM_MODEL. See app/services/llm.

fill() builds the schema (template.py), sends prompt.txt + narrative + schema
to the LLM, maps the answer back to widget names and writes the filled PDF.
It returns every intermediate step so callers (the benchmark) can save them.
"""

import json
import os

from pypdf import PdfWriter

from app.models.models import Profile
from app.services import llm

from . import template
from .geometry import (
    CHECKBOX,
    RADIOBUTTON,
    SIGNATURE,
    TEXT,
    drop_null_parents,
    fit_text,
    on_state,
    page_widgets,
)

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
PROMPT_CA = get_base_prompt("ca")
PROMPT = PROMPT_EN


# The profile is the person filling out the form, so it only answers the
# "Prepared by" fields. Placed at the top as general context, the model put it
# into contact tables and assignments instead (see #770).
_PREPARER_TEXT = {
    "en": {
        "rule": (
            "13. The <form_preparer> block is the person filling out this form. Use it only for "
            "'Prepared by' name and position/title fields, and only when the narrative does not name who "
            "prepared the form. Never put this person in any table, contact list, assignment or other field. "
            "All other fields still come only from the narrative."
        ),
        "name": "Name",
        "position": "Position/Title",
    },
    "es": {
        "rule": (
            "13. El bloque <form_preparer> es la persona que está llenando este formulario. Úsalo solo para "
            "los campos de nombre y cargo/título de 'Preparado por', y solo cuando la narrativa no indique "
            "quién preparó el formulario. Nunca pongas a esta persona en ninguna tabla, lista de contactos, "
            "asignación u otro campo. Todos los demás campos siguen saliendo únicamente de la narrativa."
        ),
        "name": "Nombre",
        "position": "Cargo/Título",
    },
    "ca": {
        "rule": (
            "13. El bloc <form_preparer> és la persona que està emplenant aquest formulari. Fes-lo servir només "
            "per als camps de nom i càrrec/títol de 'Preparat per', i només quan la narrativa no indiqui qui ha "
            "preparat el formulari. No posis mai aquesta persona en cap taula, llista de contactes, assignació "
            "ni cap altre camp. Tots els altres camps continuen sortint únicament de la narrativa."
        ),
        "name": "Nom",
        "position": "Càrrec/Títol",
    },
}


def append_profile_context(prompt: str, profile: Profile = None, language: str = "en") -> str:
    """Add the profile as the form's preparer: a rule after the others and a
    block right before the narrative. Only the name and role are sent."""
    if not profile:
        return prompt

    text = _PREPARER_TEXT.get((language or "en").lower(), _PREPARER_TEXT["en"])
    block = (
        "<form_preparer>\n"
        f"{text['name']}: {profile.name}\n"
        f"{text['position']}: {profile.role}\n"
        "</form_preparer>\n\n"
    )
    prompt = prompt.replace("</rules>", f"{text['rule']}\n</rules>", 1)
    return prompt.replace("<incident_narrative>", block + "<incident_narrative>", 1)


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
    """Fill pdf_path from the narrative. Writes the PDF when out_path is given.

    Returns {schema, tables, groups, prompt, response_text, values}: the
    schema sent to the LLM, the exact prompt, the raw model output,
    and the flat {widget name: value} dict used to fill the PDF.
    """
    schema, tables, groups = template.create_template(pdf_path)
    strip_empty_descriptions(schema["properties"])

    prompt = build_prompt(narrative, schema, description, profile, language=language)
    response_text = call_model(prompt, schema, model, provider, registry=registry)

    # Tables come back as arrays of rows; map them to widget names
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


def strip_empty_descriptions(props):
    for prop in props.values():
        if prop.get("description") == "":
            del prop["description"]
        if "items" in prop:
            strip_empty_descriptions(prop["items"]["properties"])
    return props


def build_prompt(narrative, schema, description="", profile: Profile = None, language: str = "en"):
    # Omitted entirely when blank so the model is not handed an empty block.
    context = f"<template_description>\n{description}\n</template_description>\n\n" if description else ""
    user_content = (
        context
        + "<incident_narrative>\n"
        + narrative
        + "\n</incident_narrative>\n\n<target_json_schema>\n"
        + json.dumps(schema["properties"], indent=2, ensure_ascii=False)
        + "\n</target_json_schema>"
    )
    base_prompt = get_base_prompt(language).rstrip() + "\n\n" + user_content
    return append_profile_context(base_prompt, profile, language=language)


def call_model(prompt, schema, model=None, provider=None, registry=None):
    """The answer as JSON text shaped by the schema. None falls back to the defaults."""
    active_registry = registry or llm.get_registry()
    return active_registry.generate_json(prompt, schema, provider, model)


def write_pdf(pdf_path, values, out_path):
    new_doc = PdfWriter(clone_from=pdf_path)

    # pypdf sets checkboxes and radio buttons by appearance-state name ("/Yes"), not "Yes"
    for page in new_doc.pages:
        drop_null_parents(page)
        page_values = {}
        for widget in page_widgets(page):
            if widget.field_type == SIGNATURE:
                continue
            value = values.get(widget.field_name, "")
            if widget.field_type == CHECKBOX:
                value = on_state(widget) if value == "Yes" else "/Off"
            elif widget.field_type == RADIOBUTTON:
                # The buttons of a group share its name, so all of them get the
                # chosen option's state and pypdf turns on the one that has it
                value = f"/{value}" if value and value != "Off" else "/Off"
            elif widget.field_type == TEXT and value:
                fit_text(widget, str(value))
            page_values[widget.field_name] = "" if value is None else str(value)
        if page_values:
            new_doc.update_page_form_field_values(page, page_values)

    new_doc.write(out_path)
