"""Tests for app.services.form_filler without a real LLM.

Uses the real ICS 205A from the benchmark data: the template is built from the
PDF itself, the model call is patched, and the filled PDF is read back. None of
the benchmark PDFs has a radio group, so those tests write a small form instead.
"""

import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest
from pypdf import PdfReader

from app.core.errors.base import AppError
from app.models import Profile
from app.services.form_filler import filler, geometry, template
from app.services.llm import ModelInfo
from app.services.llm.errors import LLMResponseError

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
    assert "FEMA ICS" in en_prompt
    assert "motor de llenado" in es_prompt
    assert "motor d'emplenament" in ca_prompt
    assert "देवनागरी" in hi_prompt and "अंग्रेज़ी में अनुवाद न करें" in hi_prompt
    assert "简体中文" in zh_prompt and "MM/DD/YYYY" in zh_prompt
    assert filler.get_base_prompt("zh-hans") == zh_prompt
    assert filler.PROMPT_CA == ca_prompt
    assert filler.PROMPT_HI == hi_prompt
    assert filler.PROMPT_ZH_HANS == zh_prompt
    # Default fallback to en
    assert filler.get_base_prompt("unsupported") == en_prompt


def test_build_prompt_multilingual():
    profile = Profile(name="Chief Smith", profession="Firefighter", role="IC")
    schema = {"properties": {"Incident_Name": {"type": "string"}}}
    prompt_en = filler.build_prompt("Narrative", schema, "Desc", profile, language="en")
    assert "<template_description>\nDesc\n</template_description>" in prompt_en
    assert "<incident_narrative>\nNarrative\n</incident_narrative>" in prompt_en
    assert "<form_preparer>\nName: Chief Smith\nPosition/Title: IC\n</form_preparer>\n\n<incident_narrative>" in prompt_en
    assert "13. The <form_preparer> block" in prompt_en
    assert prompt_en.startswith(filler.PROMPT_EN.split("<rules>")[0])

    prompt_es = filler.build_prompt("Narrativa", schema, "Desc", profile, language="es")
    assert "<template_description>\nDesc\n</template_description>" in prompt_es
    assert "<incident_narrative>\nNarrativa\n</incident_narrative>" in prompt_es
    assert "<form_preparer>\nNombre: Chief Smith\nCargo/Título: IC\n</form_preparer>\n\n<incident_narrative>" in prompt_es
    assert "13. El bloque <form_preparer>" in prompt_es
    assert prompt_es.startswith(filler.PROMPT_ES.split("<rules>")[0])

    prompt_ca = filler.build_prompt("Narrativa", schema, "Desc", profile, language="ca")
    assert "<template_description>\nDesc\n</template_description>" in prompt_ca
    assert "<incident_narrative>\nNarrativa\n</incident_narrative>" in prompt_ca
    assert "<form_preparer>\nNom: Chief Smith\nCàrrec/Títol: IC\n</form_preparer>\n\n<incident_narrative>" in prompt_ca
    assert "13. El bloc <form_preparer>" in prompt_ca
    assert prompt_ca.startswith(filler.PROMPT_CA.split("<rules>")[0])

    hi_profile = Profile(name="राजेश शर्मा", profession="Firefighter", role="संचार इकाई प्रमुख")
    prompt_hi = filler.build_prompt(
        "यमुना डिपो आग (US-EPA-R4-2026-0707) VHF Ch 1",
        schema,
        "आपातकालीन योजना",
        hi_profile,
        language="hi",
    )
    assert "<form_preparer>\nनाम: राजेश शर्मा\nपद/शीर्षक: संचार इकाई प्रमुख\n</form_preparer>\n\n<incident_narrative>" in prompt_hi
    assert "13. <form_preparer> ब्लॉक" in prompt_hi
    assert prompt_hi.startswith(filler.PROMPT_HI.split("<rules>")[0])

    zh_profile = Profile(name="李明", profession="Firefighter", role="通信部门负责人")
    prompt_zh = filler.build_prompt(
        "主街火灾 (US-EPA-R4-2026-0707) VHF Ch 1",
        schema,
        "应急通信计划",
        zh_profile,
        language="zh-hans",
    )
    assert "<form_preparer>\n姓名: 李明\n职务/头衔: 通信部门负责人\n</form_preparer>\n\n<incident_narrative>" in prompt_zh
    assert "13. <form_preparer> 模块" in prompt_zh
    assert prompt_zh.startswith(filler.PROMPT_ZH_HANS.split("<rules>")[0])


def test_build_prompt_without_profile_is_unchanged():
    schema = {"properties": {"Incident_Name": {"type": "string"}}}
    prompt = filler.build_prompt("Narrative", schema, "Desc", None)

    assert "form_preparer" not in prompt
    assert prompt.startswith(filler.PROMPT_EN.rstrip())


def test_preparer_rule_follows_the_last_base_rule():
    # The preparer rule is numbered 13; a new base rule must renumber it
    for language in ("en", "es", "ca", "hi", "zh-Hans"):
        rules = filler.get_base_prompt(language).split("<rules>")[1].split("</rules>")[0]
        last = [line for line in rules.splitlines() if line.strip()][-1]
        assert last.startswith("12. "), language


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


def test_every_supported_language_has_a_prompt_and_preparer_text():
    # Adding a language to SupportedLanguage needs its prompt file and preparer wording
    from app.api.schemas.enums import SupportedLanguage

    for language in SupportedLanguage:
        prompt_file = os.path.join(filler._PROMPT_DIR, f"prompt_{language.value}.txt")
        assert os.path.isfile(prompt_file), language.value
        assert language.value in filler._PREPARER_TEXT, language.value
        assert set(filler._PREPARER_TEXT[language.value]) == set(filler._PREPARER_TEXT["en"]), language.value


@pytest.mark.parametrize("bad_lang", ["fr", "zh", "zh-Hant"])
def test_build_prompt_and_fill_reject_unsupported_language_without_english_fallback(tmp_path, bad_lang):
    with pytest.raises(AppError) as prompt_exc:
        filler.build_prompt("Narrative", {"properties": {"Name": {"type": "string"}}}, language=bad_lang)
    assert prompt_exc.value.status_code == 422
    assert prompt_exc.value.error_code == "UNSUPPORTED_LANGUAGE"

    pdf_path = _radio_form(tmp_path / "radio.pdf")
    with patch.object(filler, "call_model") as call, pytest.raises(AppError) as fill_exc:
        filler.fill(pdf_path, "Narrative", str(tmp_path / "out.pdf"), language=bad_lang)
    assert fill_exc.value.status_code == 422
    assert fill_exc.value.error_code == "UNSUPPORTED_LANGUAGE"
    call.assert_not_called()


def test_fill_hindi_devanagari_and_mixed_english_terms_writes_pdf(tmp_path):
    schema, _, _ = template.create_template(ICS_205A)
    answer = {k: ([] if v.get("type") == "array" else "") for k, v in schema["properties"].items()}
    answer.update({
        "1 Incident Name_9": "विस्परिंग पाइंस रेल हादसा (US-EPA-R4-2026-0707)",
        "Date From": "07/07/2026",
        "Date To": "07/08/2026",
        "Time From": "18:00",
        "Time To": "06:00",
        "4 Prepared by Name": "आर. ली",
        "PositionTitle_8": "संचार इकाई प्रमुख (COML)",
        "IAP Page_5": "6",
        "DateTime_9": "07/07/2026 16:30",
        TABLE: [
            {
                "Incident_Assigned_Position": "घटना कमांडर (County Fire)",
                "Name_Alphabetized": "चीफ जे. थॉमस",
                "Method_s_of_Contact_phone_pager_cell_etc": "मोबाइल: 555-0101 / रेडियो VHF Ch 1 / वाहन: FIRE-CMD-1",
            },
            {
                "Incident_Assigned_Position": "हैज़मैट शाखा निदेशक (Hazmat)",
                "Name_Alphabetized": "लेफ्टिनेंट टी. किनकैड",
                "Method_s_of_Contact_phone_pager_cell_etc": "पता: 42 इंडस्ट्रियल रोड, सेक्टर 5 / वाहन: HZM-01 / 555-0144",
            },
        ],
    })
    out_path = tmp_path / "hindi_ics205a.pdf"
    narrative = (
        "विस्परिंग पाइंस रेल हादसा (US-EPA-R4-2026-0707) 07/07/2026 18:00 से 07/08/2026 06:00। "
        "County Fire कमांडर चीफ जे. थॉमस (555-0101, FIRE-CMD-1, VHF Ch 1) और Hazmat निदेशक "
        "लेफ्टिनेंट टी. किनकैड (42 इंडस्ट्रियल रोड, सेक्टर 5, HZM-01) तैनात हैं।"
    )

    with patch.object(filler, "call_model", return_value=json.dumps(answer, ensure_ascii=False)) as call:
        result = filler.fill(
            ICS_205A, narrative, str(out_path), model="qwen2.5:7b", description="संचार सूची", language="hi"
        )

    assert call.call_args.kwargs["language"] == "hi"
    assert result["values"]["Incident Assigned PositionRow1"] == "घटना कमांडर (County Fire)"
    fields = PdfReader(str(out_path)).get_fields()
    assert fields["1 Incident Name_9"]["/V"] == "विस्परिंग पाइंस रेल हादसा (US-EPA-R4-2026-0707)"
    assert fields["4 Prepared by Name"]["/V"] == "आर. ली"
    assert "HZM-01" in fields["Methods of Contact phone pager cell etcRow2"]["/V"]


@pytest.mark.parametrize("language", ["hi", "zh-Hans"])
@pytest.mark.parametrize(
    "bad_payload",
    [
        "not valid json at all",
        '{"Name": "रमेश कुमार"}',  # missing required Gender and ER
        '{"Name": "रमेश कुमार", "Gender": "Male", "ER": "Yes", "Extra": "hallucinated"}',
        '{"Name": "रमेश कुमार", "Gender": "InvalidOption", "ER": "Yes"}',
        '{"Name": 12345, "Gender": "Male", "ER": "Yes"}',
    ],
    ids=["malformed-json", "missing-required", "extra-key", "invalid-enum", "wrong-type"],
)
def test_fill_strict_schema_rejects_invalid_model_output_before_write_pdf(tmp_path, language, bad_payload):
    pdf_path = _radio_form(tmp_path / "radio.pdf")
    out_path = tmp_path / "should_not_exist.pdf"
    with (
        patch.object(filler, "call_model", return_value=bad_payload),
        patch.object(filler, "write_pdf") as write_mock,
        pytest.raises(LLMResponseError),
    ):
        filler.fill(pdf_path, "Narrative", str(out_path), language=language)
    write_mock.assert_not_called()
    assert not out_path.exists()


def test_fill_mandarin_simplified_chinese_and_mixed_english_terms_writes_pdf(tmp_path):
    schema, _, _ = template.create_template(ICS_205A)
    answer = {k: ([] if v.get("type") == "array" else "") for k, v in schema["properties"].items()}
    answer.update({
        "1 Incident Name_9": "微风松林脱轨事故 (US-EPA-R4-2026-0707)",
        "Date From": "07/07/2026",
        "Date To": "07/08/2026",
        "Time From": "18:00",
        "Time To": "06:00",
        "4 Prepared by Name": "R. Lee",
        "PositionTitle_8": "通信部门负责人",
        "IAP Page_5": "6",
        "DateTime_9": "07/07/2026 16:30",
        TABLE: [
            {
                "Incident_Assigned_Position": "事故总指挥 (County Fire)",
                "Name_Alphabetized": "Chief J. Thomas",
                "Method_s_of_Contact_phone_pager_cell_etc": "手机: 555-0101 / 无线电频道 1 / 车辆: FIRE-CMD-1",
            }
        ],
    })
    out_path = tmp_path / "zh_hans_ics205a.pdf"
    narrative = "2026年7月7日 18:00 微风松林脱轨事故 (US-EPA-R4-2026-0707)，FIRE-CMD-1。"

    with patch.object(filler, "call_model", return_value=json.dumps(answer, ensure_ascii=False)) as call:
        result = filler.fill(
            ICS_205A, narrative, str(out_path), model="qwen2.5:3b", description="通信名单", language="zh-hans"
        )

    assert call.call_args.kwargs["language"] == "zh-Hans"
    assert result["values"]["Incident Assigned PositionRow1"] == "事故总指挥 (County Fire)"
    fields = PdfReader(str(out_path)).get_fields()
    assert fields["1 Incident Name_9"]["/V"] == "微风松林脱轨事故 (US-EPA-R4-2026-0707)"
    assert "FIRE-CMD-1" in fields["Methods of Contact phone pager cell etcRow1"]["/V"]

