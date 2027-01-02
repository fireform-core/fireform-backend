"""Tests for app.services.form_filler without a real LLM.

Uses the real ICS 205A from the benchmark data: the template is built from the
PDF itself, the model call is patched, and the filled PDF is read back. None of
the benchmark PDFs has a radio group, so those tests write a small form instead.
"""

import json
import os
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfReader

from app.models import Profile
from app.services.form_filler import filler, geometry, template
from app.services.llm import ModelInfo

ICS_205A = str(Path(__file__).resolve().parents[1] / "benchmark/data/pdfs/ics_205a.pdf")
TABLE = "resource_summary_0_table"
TEMPLATE_DESCRIPTION = "Wildfire incident communications plan"


def test_template_has_geometry_table_and_tooltip_descriptions():
    schema, tables, groups = template.create_template(ICS_205A)
    props = schema["properties"]

    # The 34-row contact list comes back as one array of rows
    assert props[TABLE]["type"] == "array"
    assert list(props[TABLE]["items"]["properties"]) == [
        "Incident_Assigned_Position",
        "Name_Alphabetized",
        "Method_s_of_Contact_phone_pager_cell_etc",
    ]
    assert tables[0]["row_count"] == 34
    assert groups["Name_Alphabetized"][0] == "Name AlphabetizedRow1"

    # Scalar fields keep their PDF names and use the /TU tooltip as description
    assert props["1 Incident Name_9"]["description"] == "Incident Name:"


def test_fill_maps_rows_back_to_widgets_and_writes_pdf(tmp_path):
    answer = {
        "1 Incident Name_9": "Blackwood Canyon Wildfire",
        TABLE: [
            {"Incident_Assigned_Position": "IC", "Name_Alphabetized": "Ana Diaz",
             "Method_s_of_Contact_phone_pager_cell_etc": "555-0101"},
            {"Incident_Assigned_Position": "Safety", "Name_Alphabetized": "Bo Chen",
             "Method_s_of_Contact_phone_pager_cell_etc": "555-0102"},
        ],
    }
    out_path = tmp_path / "filled.pdf"

    with patch.object(filler, "call_model", return_value=json.dumps(answer)) as call:
        result = filler.fill(
            ICS_205A,
            "Narrative text.",
            str(out_path),
            "test-model",
            TEMPLATE_DESCRIPTION,
        )

    prompt, schema, model, provider = call.call_args.args
    assert (
        f"<template_description>\n{TEMPLATE_DESCRIPTION}\n</template_description>" in prompt
    )
    assert "<incident_narrative>\nNarrative text.\n</incident_narrative>" in prompt
    assert prompt.startswith(filler.PROMPT.rstrip())
    assert model == "test-model"
    assert provider is None

    assert result["values"]["Name AlphabetizedRow2"] == "Bo Chen"

    fields = PdfReader(str(out_path)).get_fields()
    assert fields["1 Incident Name_9"]["/V"] == "Blackwood Canyon Wildfire"
    assert fields["Incident Assigned PositionRow1"]["/V"] == "IC"
    assert fields["Methods of Contact phone pager cell etcRow2"]["/V"] == "555-0102"
    assert fields["Name AlphabetizedRow3"].get("/V", "") == ""


def test_accented_text_keeps_the_font_of_the_form(tmp_path):
    out_path = tmp_path / "filled.pdf"

    filler.write_pdf(ICS_205A, {"1 Incident Name_9": "Peña fire, unit 12"}, str(out_path))

    box = next(
        widget.annotation
        for page in PdfReader(str(out_path)).pages
        for widget in geometry.page_widgets(page)
        if widget.field_name == "1 Incident Name_9"
    )
    # pypdf used to swap the font because of the ñ, and Chrome then showed the 12 as ¹²
    assert box["/DA"].startswith("/Helv ")


def test_fill_without_model_lets_the_llm_pick_its_default():
    with patch.object(filler, "call_model", return_value="{}") as call:
        filler.fill(ICS_205A, "Narrative text.", description=TEMPLATE_DESCRIPTION)

    assert call.call_args.args[2] is None


def test_call_model_goes_through_the_picked_llm(test_llm):
    with (
        patch.object(test_llm, "list_models", return_value=[ModelInfo(name="m")]),
        patch.object(test_llm, "generate_json", return_value="{}") as generate,
    ):
        assert filler.call_model("prompt", {"type": "object"}, "m", "ollama") == "{}"

    generate.assert_called_once_with("prompt", {"type": "object"}, "m")


def test_call_model_without_a_pick_uses_the_default(test_llm):
    with patch.object(test_llm, "generate_json", return_value="{}") as generate:
        filler.call_model("prompt", {"type": "object"})

    generate.assert_called_once_with("prompt", {"type": "object"}, "qwen2.5:1.5b")


def _radio_form(path):
    """A one-page form with a text field and two radio groups. Each button has
    its own 'on' appearance state (/Male, /Female) next to /Off, as Acrobat
    writes them."""
    def button(parent, state, x, y):
        return (
            f"<< /Type /Annot /Subtype /Widget /Parent {parent} 0 R"
            f" /Rect [{x} {y} {x + 12} {y + 12}] /AS /Off"
            f" /AP << /N << /{state} 11 0 R /Off 11 0 R >> >> >>"
        )

    objects = [
        "<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [4 0 R 5 0 R 8 0 R]"
        " /DA (/Helv 0 Tf 0 g) /DR << /Font << /Helv << /Type /Font /Subtype /Type1"
        " /BaseFont /Helvetica >> >> >> >> >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200]"
        " /Annots [4 0 R 6 0 R 7 0 R 9 0 R 10 0 R] >>",
        "<< /Type /Annot /Subtype /Widget /FT /Tx /T (Name) /Rect [20 160 200 175] >>",
        "<< /FT /Btn /Ff 49152 /T (Gender) /Kids [6 0 R 7 0 R] >>",
        button(5, "Male", 20, 120),
        button(5, "Female", 80, 120),
        "<< /FT /Btn /Ff 49152 /T (ER) /Kids [9 0 R 10 0 R] >>",
        button(8, "Yes", 20, 80),
        button(8, "No", 80, 80),
        "<< /Length 0 >>\nstream\n\nendstream",
    ]
    pdf = bytearray(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf += f"{number} 0 obj\n{body}\nendobj\n".encode()
    xref, size = len(pdf), len(objects) + 1
    pdf += f"xref\n0 {size}\n0000000000 65535 f \n".encode()
    pdf += "".join(f"{offset:010d} 00000 n \n" for offset in offsets).encode()
    pdf += f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(bytes(pdf))
    return str(path)


def _radio_states(pdf_path, group):
    """{state that turns each button of the group on: the button's current /AS}"""
    return {
        geometry.on_state(widget): widget.annotation["/AS"]
        for page in PdfReader(pdf_path).pages
        for widget in geometry.page_widgets(page)
        if widget.field_name == group
    }


def test_radio_groups_offer_their_options(tmp_path):
    schema, _, _ = template.create_template(_radio_form(tmp_path / "radio.pdf"))
    props = schema["properties"]

    assert props["Gender"]["enum"] == ["Male", "Female", "Off"]
    assert props["ER"]["enum"] == ["Yes", "No", "Off"]
    assert "type" not in props["Gender"]
    assert props["Name"]["type"] == "string"


def test_fill_turns_on_the_chosen_radio_button(tmp_path):
    pdf_path = _radio_form(tmp_path / "radio.pdf")
    out_path = tmp_path / "filled.pdf"
    answer = {"Name": "Ana Diaz", "Gender": "Female", "ER": "Yes"}

    with patch.object(filler, "call_model", return_value=json.dumps(answer)) as call:
        filler.fill(pdf_path, "Narrative text.", str(out_path))

    assert call.call_args.args[1]["properties"]["Gender"]["enum"] == ["Male", "Female", "Off"]
    assert _radio_states(out_path, "Gender") == {"/Male": "/Off", "/Female": "/Female"}
    # Every button used to get the last button's state, so "Yes" turned on "No"
    assert _radio_states(out_path, "ER") == {"/Yes": "/Yes", "/No": "/Off"}
    assert PdfReader(str(out_path)).get_fields()["Name"]["/V"] == "Ana Diaz"


def test_radio_group_answered_off_stays_unselected(tmp_path):
    pdf_path = _radio_form(tmp_path / "radio.pdf")
    out_path = tmp_path / "filled.pdf"

    filler.write_pdf(pdf_path, {"Gender": "Off", "ER": ""}, str(out_path))

    assert _radio_states(out_path, "Gender") == {"/Male": "/Off", "/Female": "/Off"}
    assert _radio_states(out_path, "ER") == {"/Yes": "/Off", "/No": "/Off"}


def test_get_base_prompt_languages():
    en_prompt = filler.get_base_prompt("en")
    es_prompt = filler.get_base_prompt("es")
    ca_prompt = filler.get_base_prompt("ca")
    hi_prompt = filler.get_base_prompt("hi")
    zh_prompt = filler.get_base_prompt("zh-Hans")
    fr_prompt = filler.get_base_prompt("fr")
    pt_prompt = filler.get_base_prompt("pt-BR")

    assert "FEMA ICS" in en_prompt
    assert "motor de llenado" in es_prompt
    assert "motor d'emplenament" in ca_prompt
    assert "फ़ॉर्म-भरने" in hi_prompt
    assert "表格填写引擎" in zh_prompt
    assert "moteur de remplissage" in fr_prompt
    assert "mecanismo de preenchimento" in pt_prompt

    assert filler.PROMPT_EN == en_prompt
    assert filler.PROMPT_ES == es_prompt
    assert filler.PROMPT_CA == ca_prompt
    assert filler.PROMPT_HI == hi_prompt
    assert filler.PROMPT_ZH_HANS == zh_prompt
    assert filler.PROMPT_FR == fr_prompt
    assert filler.PROMPT_PT_BR == pt_prompt

    # Case-insensitive normalization for BCP-47 tags
    assert filler.get_base_prompt("zh-hans") == zh_prompt
    assert filler.get_base_prompt("pt-br") == pt_prompt
    assert filler.get_base_prompt(" ES ") == es_prompt

    # Default fallback to en
    assert filler.get_base_prompt("unsupported") == en_prompt


def test_build_prompt_multilingual():
    profile = Profile(name="Chief Smith", profession="Firefighter", role="IC")
    schema = {"properties": {"Incident_Name": {"type": "string"}}}

    cases = [
        ("en", "Narrative", "Name", "Position/Title", "13. The <form_preparer> block", filler.PROMPT_EN),
        ("es", "Narrativa", "Nombre", "Cargo/Título", "13. El bloque <form_preparer>", filler.PROMPT_ES),
        ("ca", "Narrativa", "Nom", "Càrrec/Títol", "13. El bloc <form_preparer>", filler.PROMPT_CA),
        ("hi", "विवरण", "नाम", "पद/शीर्षक", "13. <form_preparer> ब्लॉक", filler.PROMPT_HI),
        ("zh-Hans", "叙述", "姓名", "职务/头衔", "13. <form_preparer> 模块", filler.PROMPT_ZH_HANS),
        ("fr", "Récit", "Nom", "Poste/Titre", "13. Le bloc <form_preparer>", filler.PROMPT_FR),
        ("pt-BR", "Narrativa", "Nome", "Cargo/Título", "13. O bloco <form_preparer>", filler.PROMPT_PT_BR),
    ]
    for lang, narrative, name_label, pos_label, rule_prefix, base_prompt in cases:
        prompt = filler.build_prompt(narrative, schema, "Desc", profile, language=lang)
        assert "<template_description>\nDesc\n</template_description>" in prompt, lang
        assert f"<incident_narrative>\n{narrative}\n</incident_narrative>" in prompt, lang
        assert (
            f"<form_preparer>\n{name_label}: Chief Smith\n{pos_label}: IC\n</form_preparer>\n\n<incident_narrative>"
            in prompt
        ), lang
        assert rule_prefix in prompt, lang
        assert prompt.startswith(base_prompt.split("<rules>")[0]), lang


def test_build_prompt_without_profile_is_unchanged():
    schema = {"properties": {"Incident_Name": {"type": "string"}}}
    prompt = filler.build_prompt("Narrative", schema, "Desc", None)

    assert "form_preparer" not in prompt
    assert prompt.startswith(filler.PROMPT_EN.rstrip())


def test_preparer_rule_follows_the_last_base_rule():
    # The preparer rule is numbered 13; a new base rule must renumber it
    from app.api.schemas.enums import SupportedLanguage

    for language in SupportedLanguage:
        rules = filler.get_base_prompt(language.value).split("<rules>")[1].split("</rules>")[0]
        last = [line for line in rules.splitlines() if line.strip()][-1]
        assert last.startswith("12. "), language.value
        assert "<template_description>" in last, language.value
        preparer_rule = filler._PREPARER_TEXT[language.value]["rule"]
        assert preparer_rule.startswith("13. "), language.value
        assert "<form_preparer>" in preparer_rule, language.value


def test_legacy_prompt_txt_matches_prompt_en():
    legacy = Path(filler.__file__).resolve().parent / "prompt.txt"
    canonical = Path(filler._PROMPT_DIR) / "prompt_en.txt"
    assert legacy.read_text(encoding="utf-8") == canonical.read_text(encoding="utf-8")


def test_fill_passes_language_to_call_model(tmp_path):
    pdf_path = _radio_form(tmp_path / "radio.pdf")
    out_path = tmp_path / "filled.pdf"
    answer = {"Name": "Carlos Mendoza"}

    with patch.object(filler, "call_model", return_value=json.dumps(answer)) as call:
        filler.fill(pdf_path, "Narrativa en español.", str(out_path), language="es")

    prompt, schema, model, provider = call.call_args.args
    assert "<incident_narrative>\nNarrativa en español.\n</incident_narrative>" in prompt
    assert prompt.startswith(filler.PROMPT_ES.rstrip())


def test_fill_passes_catalan_to_call_model(tmp_path):
    pdf_path = _radio_form(tmp_path / "radio.pdf")
    out_path = tmp_path / "filled.pdf"
    answer = {"Name": "Jordi Puig"}

    with patch.object(filler, "call_model", return_value=json.dumps(answer)) as call:
        filler.fill(pdf_path, "Narrativa en català.", str(out_path), language="ca")

    prompt, schema, model, provider = call.call_args.args
    assert "<incident_narrative>\nNarrativa en català.\n</incident_narrative>" in prompt
    assert prompt.startswith(filler.PROMPT_CA.rstrip())


def test_desktop_build_packs_the_prompts():
    # PyInstaller leaves out what the spec doesn't list, and the English fallback hides that
    spec = Path(__file__).resolve().parents[1] / "fireform-backend.spec"
    assert '"app/services/form_filler/prompts"' in spec.read_text(encoding="utf-8")


def test_every_supported_language_has_a_prompt_and_preparer_text():
    # Adding a language to SupportedLanguage needs its prompt file and preparer wording
    from app.api.schemas.enums import SupportedLanguage

    for language in SupportedLanguage:
        prompt_file = os.path.join(filler._PROMPT_DIR, f"prompt_{language.value}.txt")
        assert os.path.isfile(prompt_file), language.value
        assert language.value in filler._PREPARER_TEXT, language.value
        assert set(filler._PREPARER_TEXT[language.value]) == set(filler._PREPARER_TEXT["en"]), language.value


def test_supported_language_contract_matches_enum():
    import yaml
    from app.api.schemas.enums import SupportedLanguage

    enums_yaml = Path(__file__).resolve().parents[1] / "contracts" / "schemas" / "enums.yaml"
    data = yaml.safe_load(enums_yaml.read_text(encoding="utf-8"))
    contract_languages = data["SupportedLanguage"]["enum"]

    assert sorted(contract_languages) == sorted(language.value for language in SupportedLanguage)
    assert data["SupportedLanguage"]["default"] == SupportedLanguage.en.value


def test_supported_language_contracts_list_all_languages():
    import yaml
    from app.api.schemas.enums import SupportedLanguage

    contracts_dir = Path(__file__).resolve().parents[1] / "contracts"
    expected = [language.value for language in SupportedLanguage]

    form_record = yaml.safe_load((contracts_dir / "schemas" / "form-record.yaml").read_text(encoding="utf-8"))
    for schema_name in ("FormFillRequest", "AsyncFormFillRequest"):
        desc = form_record[schema_name]["properties"]["language"]["description"]
        for code in expected:
            assert code in desc, (schema_name, code)

    forms_path = yaml.safe_load((contracts_dir / "path" / "forms.yaml").read_text(encoding="utf-8"))
    transcribe_post = forms_path["transcribe"]["post"]
    transcribe_lang_param = next(p for p in transcribe_post["parameters"] if p["name"] == "language")
    for code in expected:
        assert code in transcribe_lang_param["description"], ("forms.yaml description", code)
    assert sorted(
        transcribe_post["responses"]["422"]["content"]["application/json"]["example"]["detail"]["supported_languages"]
    ) == sorted(expected)

    input_path = yaml.safe_load((contracts_dir / "path" / "input.yaml").read_text(encoding="utf-8"))
    voice_post = input_path["voice"]["post"]
    voice_lang_desc = voice_post["requestBody"]["content"]["multipart/form-data"]["schema"]["properties"]["language"][
        "description"
    ]
    for code in expected:
        assert code in voice_lang_desc, ("input.yaml description", code)
    assert sorted(
        voice_post["responses"]["422"]["content"]["application/json"]["example"]["detail"]["supported_languages"]
    ) == sorted(expected)
