# Multilingual Support (English, Spanish, Catalan & Hindi)

FireForm supports multiple languages across the user interface and the underlying AI form-filling pipeline (Issue #744; Catalan added in #782; backend Hindi added in #827). This document details model capabilities, prompt localization architecture, compatibility gates, and developer guidelines.

---

## 1. Local Ollama Model Audit

As part of the multilingual workflow evaluation, the local Ollama models configured in FireForm (`OLLAMA_INSTALLABLE_MODELS`) were audited for multilingual instruction-following and JSON extraction capabilities:

| Model Family | Target Languages Tested | Architecture & Pre-training | Native Support Verdict |
| :--- | :--- | :--- | :--- |
| **Qwen 2.5** (`1.5b`, `3b`, `7b`) | English (`en`), Spanish (`es`) | Pretrained on 18T tokens across 29+ languages including English and Spanish. Specialized in structured JSON generation and strict schema constraints. | **Natively Supported** — Follows Spanish system prompts and outputs valid schema JSON without language bleeding. |
| **Llama 3.2** (`3b`) | English (`en`), Spanish (`es`) | Pretrained and instruction-tuned by Meta on 8 core languages (English, German, French, Italian, Portuguese, Hindi, Spanish, Thai). | **Natively Supported** — Accurately handles Spanish incident narratives and maps extracted values into JSON fields. |

### Conclusion
Both available local model families (`qwen2.5` and `llama3.2`) natively support bilingual English/Spanish extraction. No secondary translation proxy or fine-tuning is required.

### Hindi (`hi`) Compatibility Gates & Limitations (#826 / #827)
- **Local LLMs**: Audit #826 found `qwen2.5:1.5b` and `qwen2.5:3b` semantically unreliable on Devanagari Hindi extraction. Both (plus `qwen2.5:0.5b`) are rejected with `422 UNSUPPORTED_LANGUAGE_MODEL` for `language="hi"`. Larger local models (`qwen2.5:7b`, `llama3.2:3b`, etc.) have not been benchmarked on live Hindi data and require explicit opt-in via `LLM_HINDI_MODELS` (comma-separated). Hosted providers (`openai`, `gemini`, `anthropic`) are allowed when configured.
- **Whisper STT**: Audit #826 found `Systran/faster-whisper-tiny` produced mistranslations for Hindi; `tiny`, `.en`, and `distil` Whisper models are rejected for `hi` unless overridden via `WHISPER_HINDI_MODELS`. Desktop `faster-whisper-small` weights require local installation (`503 HINDI_STT_UNAVAILABLE` if missing) and remain unbenchmarked on live Hindi speech.

---

## 2. Architecture Overview

Multilingual operation spans two integrated dimensions:

```
┌─────────────────────────────────────────────────────────────┐
│                       FireForm Frontend                     │
│  - UI Language Switcher in Settings (EN / ES / CA)          │
│  - Type-safe i18n localization dictionary                   │
│  - Sends `language: "en" | "es" | "ca"` in fill requests    │
└──────────────────────────────┬──────────────────────────────┘
                               │ HTTP POST /api/v1/forms/fill
                               ▼
┌─────────────────────────────────────────────────────────────┐
│                    FireForm Backend (FastAPI)               │
│  - FormFill / AsyncFormFill schema accepts `language` (`hi` supported on backend) │
│  - Selects localized prompt (prompts/prompt_<lang>.txt)     │
│  - Adapts User Profile context to target language           │
│  - Serializes Weather & Region context in target language   │
│  - Preserves exact PDF widget schema keys & types           │
└──────────────────────────────┬──────────────────────────────┘
                               │ Structured JSON Prompt
                               ▼
┌─────────────────────────────────────────────────────────────┐
│                    Local LLM (Ollama)                       │
│  - Extracts values from narrative in target language        │
│  - Emits JSON strictly matching target schema properties    │
└─────────────────────────────────────────────────────────────┘
```

### 2.1 Prompt Engineering Strategy
- **Schema Key Preservation**: Form field names and schema keys are invariant. Even when filling forms in Spanish or Hindi, the JSON keys match the PDF widget field names exactly.
- **Value Extraction**: Narrative summaries, incident descriptions, and textual values are extracted in the target language (`en`, `es`, `ca`, or `hi`). Hindi prompts instruct keeping Devanagari facts without translating to English while preserving English technical terms/IDs.
- **Strict Hindi Validation & Font Caveat**: Hindi fills require all schema keys, valid enums/types, and reject extra keys (`validate_json_schema(..., require_required=True, forbid_extra=True)`). Standard PDF forms using `/Helv` Type1 WinAnsi fonts emit `pypdf` encoding warnings while still storing UTF Devanagari strings in `/V`.
- **Boolean / Checkbox Consistency**: Checkbox rules remain strictly mapped (`Yes` / `Off`) to maintain compatibility with `pypdf` widget appearance states.

### 2.2 Context Adaptation
- **User Profile Context**: When `include_profile_context` is set, the profile is added as the form's preparer (see `docs/PROFILE_CONTEXT.md`). The extra prompt rule and the `<form_preparer>` labels are localized per language in `_PREPARER_TEXT` (`filler.py`): `Name` / `Position/Title`, `Nombre` / `Cargo/Título`, `Nom` / `Càrrec/Títol`, `नाम` / `पद/शीर्षक`.
- **Weather Intelligence**: Hourly weather metrics (temperature, relative humidity, precipitation, wind speed) format with localized units and Spanish/English metric names.
- **Geocoding / ZIP Code**: Nominatim address lookup parses queries in either language, extracting postal codes and place names.
- **Voice Language Routing & Analytics**: Explicit `language` (`hi`, `en`, `es`, `ca`, or `auto`/omitted for auto-detection) propagates across `POST /forms/transcribe`, `POST /input/voice`, Celery `transcribe_audio`, and `WS /ws/transcribe`. Analytics (`app/services/form.py`) preserves Devanagari combining marks (`_DEVANAGARI_MARKS`) so Hindi terms are not split across vowel signs.

---

## 3. API Usage

### Synchronous Form Fill (`POST /api/v1/forms/fill`)
```json
{
  "template_id": 1,
  "input_text": "El motor 4 respondió a un incendio estructural en Calle Mayor. Fuego contenido en cocina.",
  "language": "es"
}
```

Catalan:
```json
{
  "template_id": 1,
  "input_text": "L'autobomba 4 va respondre a un incendi estructural al carrer Major. El foc es va contenir a la cuina.",
  "language": "ca"
}
```

Hindi (requires configured provider or `LLM_HINDI_MODELS` opt-in for validated local weights):
```json
{
  "template_id": 1,
  "input_text": "इंजन 4 मुख्य मार्ग पर संरचना आग की घटना पर पहुंचा।",
  "provider": "gemini",
  "model": "gemini-2.5-flash",
  "language": "hi"
}
```

### Hindi Voice Transcription
- `POST /api/v1/forms/transcribe?language=hi` (multipart `audio`)
- `POST /api/v1/input/voice` (multipart `audio_file` + form field `language=hi`)
- `WS /ws/transcribe?language=hi&translate=false` (retains Devanagari transcript; omitting `language` or using `language=auto` keeps automatic detection)

### Asynchronous Form Fill (`POST /api/v1/forms/jobs`)
```json
{
  "template_ids": [1, 2],
  "input_id": "550e8400-e29b-41d4-a716-446655440001",
  "language": "es"
}
```

---

## 4. Adding New Languages

To introduce a new language (e.g., French `fr`):
1. Add the language code to `SupportedLanguage` in `app/api/schemas/enums.py`.
2. Add a localized prompt file under `app/services/form_filler/prompts/prompt_<lang>.txt`. Keep the same 12 numbered rules: the profile rule is appended as rule 13.
3. Add the language to `_PREPARER_TEXT` in `app/services/form_filler/filler.py` (rule 13 plus the `name` / `position` labels).
4. Add its common words to `_STOPWORDS` in `app/services/form.py`, so they don't show up in Common Terms (and extend `_DEVANAGARI_MARKS` if a new script uses non-`\w` combining marks).
5. Update `contracts/schemas/enums.yaml` and the `language` descriptions in `contracts/schemas/form-record.yaml`.
6. Frontend: add `locales/<lang>.ts`, the language code to `SUPPORTED_LANGUAGES`, and its entries in the language label and date-locale maps.

`tests/test_form_filler.py::test_every_supported_language_has_a_prompt_and_preparer_text` fails if step 2 or 3 is missing, and `tests/test_form_service.py::test_every_supported_language_has_stopwords` if step 4 is.
