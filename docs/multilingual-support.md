# Multilingual Support (English, Spanish, Catalan, Hindi, Simplified Chinese, French & Brazilian Portuguese)

FireForm supports multiple languages across the user interface and the underlying AI form-filling pipeline (Issue #744; Catalan added in #782; backend Hindi added in #827; backend Simplified Chinese `zh-Hans` added in #825; backend French `fr` added in #824; backend Brazilian Portuguese `pt-BR` added in #822). This document details model capabilities, prompt localization architecture, compatibility gates, and developer guidelines.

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
- **Local LLMs**: Audit #826 found `qwen2.5:1.5b` and `qwen2.5:3b` semantically unreliable on Devanagari Hindi extraction. Both (plus `qwen2.5:0.5b`) are rejected with `422 UNSUPPORTED_LANGUAGE_MODEL` for `language="hi"`. Larger local models (`qwen2.5:7b`, `llama3.2:3b`, etc.) have not been benchmarked on live Hindi data and require explicit opt-in via `LLM_HINDI_MODELS` (or `LLM_LANGUAGE_MODELS="hi=..."`). Hosted providers (`openai`, `gemini`, `anthropic`) are allowed when configured.
- **Whisper STT**: Audit #826 found `Systran/faster-whisper-tiny` produced mistranslations for Hindi; `tiny`, `.en`, and `distil` Whisper models are rejected for `hi` unless overridden via `WHISPER_HINDI_MODELS` (or `WHISPER_LANGUAGE_MODELS`). Desktop `faster-whisper-small` weights require local installation (`503 HINDI_STT_UNAVAILABLE` if missing) and remain unbenchmarked on live Hindi speech.

### Simplified Chinese (`zh-Hans`) Compatibility Gates & Limitations (#825 / #826)
- **Canonical locale vs. Whisper boundary (`zh-Hans` → `zh`)**: FireForm API endpoints, request schemas, async jobs, and error payloads preserve exact BCP-47 `zh-Hans` (bare `zh` and Traditional `zh-Hant` are rejected with `422 UNSUPPORTED_LANGUAGE`). Only at the Whisper engine boundary (`whisper_local`, Docker `/asr`, `/v1/audio/transcriptions`, and WS streaming) is `zh-Hans` mapped to `zh`, because `faster-whisper` only accepts ISO 639-1 language codes. Because Whisper's `zh` code does not isolate Simplified from Traditional characters, ASR output may occasionally mix scripts.
- **Local LLMs**: Audit #826 measured `14.09%` raw accuracy for `qwen2.5:1.5b` on Simplified Chinese (`ics_205a_1`, hallucinated times and non-standard Chinese dates). `qwen2.5:0.5b` and `qwen2.5:1.5b` are rejected with `422 UNSUPPORTED_LANGUAGE_MODEL`. `qwen2.5:3b` reached `54.09%` raw accuracy on the single checkbox-free `ics_205a_1` test case (fixing table rows, though still emitting ISO dates with English fallback prompts); therefore `qwen2.5:3b` is **provisional only** and, alongside untested local models (`qwen2.5:7b`, `llama3.2:3b`, etc.), is default-denied unless explicitly opted in via `LLM_LANGUAGE_MODELS="zh-Hans=<model>"`. Hosted providers are allowed when configured.
- **Whisper STT**: Audit #826 observed inaccurate Simplified Chinese transcriptions with Docker `Systran/faster-whisper-tiny`; `tiny`, `.en`, and `distil` Whisper models are rejected with `422 UNSUPPORTED_LANGUAGE_MODEL` unless overridden via `WHISPER_LANGUAGE_MODELS="zh-Hans=<model>"`. Desktop `faster-whisper-small` weights were absent in the audit environment and remain **unverified** for Mandarin speech (`503 STT_UNAVAILABLE` if missing locally).
- **PDF Font-Encoding Limitation**: Writing Simplified Chinese strings into standard ICS PDF templates using WinAnsi `/Helv` Type1 fonts triggers `pypdf` font-encoding warnings even though UTF text is stored in `/V`. Visual glyph rendering across external PDF viewers has not been validated.

### French (`fr`) Compatibility Gates & Limitations (#824 / #826)
- **Local LLMs**: Audit #826 tested `qwen2.5:1.5b` (`64.18%` raw accuracy, picking preparation time `16:30` for `Time From` and returning verbose `"Page 6"`) and `qwen2.5:3b` (`74.18%` raw accuracy, swapping `Date To` to French `DD/MM/YYYY` `"08/07/2026"` and translating `PositionTitle_8` to English); both models are classified **Limited**, while `llama3.2:3b`, `qwen2.5:7b`, and hosted providers (`openai`, `gemini`, `anthropic`) were **untested** for French in #826. Local models are therefore default-denied (`422 UNSUPPORTED_LANGUAGE_MODEL`) unless explicitly opted in via `LLM_LANGUAGE_MODELS="fr=<model>"` after validating extraction accuracy. Hosted providers remain allowed when explicitly configured (`LLM_ALLOW_EXTERNAL=true`).
- **Date-Format & Schema Protections**: `app/services/form_filler/prompts/prompt_fr.txt` reinforces strict `MM/DD/YYYY` (avoiding French `DD/MM/YYYY` and `YYYY-MM-DD`), 24-hour `HH:MM`, separation of preparation vs. operational times, and French text with English technical identifiers intact. French fills enforce strict JSON Schema validation (`require_required=True, forbid_extra=True`).
- **Whisper STT**: Whisper uses ISO 639-1 `fr` natively across `POST /forms/transcribe`, `POST /input/voice`, Celery `transcribe_audio`, `whisper_local.py`, and `WS /ws/transcribe` (passing `language=fr` explicitly instead of relying on automatic detection). Audit #826 observed transcription errors on Docker `Systran/faster-whisper-tiny` (even with forced `fr`), so `tiny`, `.en`, and `distil` models are rejected (`422 UNSUPPORTED_LANGUAGE_MODEL`) unless overridden via `WHISPER_LANGUAGE_MODELS="fr=<model>"`. Desktop `faster-whisper-small` weights remain **unverified** for French speech (`503 STT_UNAVAILABLE` if missing locally).

### Brazilian Portuguese (`pt-BR`) Compatibility Gates & Limitations (#822 / #826)
- **Canonical locale scope (`pt-BR` only; `pt-BR` → `pt` at Whisper)**: FireForm API endpoints, request schemas, async jobs, and error payloads accept `pt-BR` (normalized case-insensitively from `pt-br` / `PT-BR`) and **reject bare `pt` and European Portuguese `pt-PT`** with `422 UNSUPPORTED_LANGUAGE`. Audit #826 only evaluated Brazilian Portuguese phrasing (`Celular`, `Ramal`, `Planejamento`, `Seção`); European Portuguese (`pt-PT`) vocabulary and phonetics remain untested. Only at the Whisper engine boundary (`whisper_local`, Docker `/asr`, `/v1/audio/transcriptions`, and WS streaming) does `pt-BR` map to ISO 639-1 `pt`, because `faster-whisper` accepts `"pt"` rather than regional subtags.
- **Local LLMs**: Audit #826 classified both `qwen2.5:1.5b` (`64.07%` raw accuracy: picked preparation time `16:30` for `Time From`, returned verbose `"Página 6..."`, and dropped `(County Fire)` / `(State DEQ)` / `(CSX RP)` org tags) and `qwen2.5:3b` (`84.07%` raw accuracy: misextracted `PositionTitle_8` as `"County Fire Chief"` and dropped `Rádio Canal 1` on rows 2–3) as **Limited** on Brazilian Portuguese, while `qwen2.5:7b`, `llama3.2:3b`, and all other local weights remain **untested** and are not presented as supported. Local models are therefore default-denied (`422 UNSUPPORTED_LANGUAGE_MODEL`) unless explicitly opted in via `LLM_LANGUAGE_MODELS="pt-BR=<model>"` after validating extraction accuracy. Hosted providers remain allowed when external providers are enabled (`LLM_ALLOW_EXTERNAL=true`).
- **Date/Time & Schema Protections**: `app/services/form_filler/prompts/prompt_pt-BR.txt` enforces strict US `MM/DD/YYYY` dates (preventing `DD/MM/YYYY` and `YYYY-MM-DD`), 24-hour `HH:MM`, clear separation of document preparation time from operational start/end times and preparer title from commander/organization fields, concise numeric page values, preserved contact channels and technical IDs, and Brazilian Portuguese diacritics. Fills enforce strict JSON Schema validation (`require_required=True, forbid_extra=True`).
- **Whisper STT**: Audit #826 evaluated only one short synthetic macOS TTS sample on Docker `Systran/faster-whisper-tiny` (**Limited**; not proof of general quality); `tiny`, `.en`, and `distil` Whisper models are rejected (`422 UNSUPPORTED_LANGUAGE_MODEL`) unless overridden via `WHISPER_LANGUAGE_MODELS="pt-BR=<model>"`. Desktop `faster-whisper-small` weights were absent in the audit environment and remain **unverified** for Portuguese speech (`503 STT_UNAVAILABLE` if missing locally).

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
│  - FormFill / AsyncFormFill schema accepts `language` (`hi` / `zh-Hans` / `fr` / `pt-BR` on backend) │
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
- **Value Extraction**: Narrative summaries, incident descriptions, and textual values are extracted in the target language (`en`, `es`, `ca`, `hi`, `zh-Hans`, `fr`, or `pt-BR`). Hindi, Simplified Chinese, French, and Brazilian Portuguese prompts instruct keeping source-language facts without translating to English while preserving English technical terms/IDs and enforce `MM/DD/YYYY` / `HH:MM` date-time formatting.
- **Strict Non-English Validation & Font Caveat**: Hindi, Simplified Chinese, French, and Brazilian Portuguese fills require all schema keys, valid enums/types, and reject extra keys (`validate_json_schema(..., require_required=True, forbid_extra=True)`). Standard PDF forms using `/Helv` Type1 WinAnsi fonts emit `pypdf` encoding warnings while still storing UTF Devanagari or Chinese strings in `/V`.
- **Boolean / Checkbox Consistency**: Checkbox rules remain strictly mapped (`Yes` / `Off`) to maintain compatibility with `pypdf` widget appearance states.

### 2.2 Context Adaptation
- **User Profile Context**: When `include_profile_context` is set, the profile is added as the form's preparer (see `docs/PROFILE_CONTEXT.md`). The extra prompt rule and the `<form_preparer>` labels are localized per language in `_PREPARER_TEXT` (`filler.py`): `Name` / `Position/Title`, `Nombre` / `Cargo/Título`, `Nom` / `Càrrec/Títol`, `नाम` / `पद/शीर्षक`, `姓名` / `职务/头衔`, `Nom` / `Poste/Titre`, `Nome` / `Cargo/Título`.
- **Weather Intelligence**: Hourly weather metrics (temperature, relative humidity, precipitation, wind speed) format with localized units and Spanish/English metric names.
- **Geocoding / ZIP Code**: Nominatim address lookup parses queries in either language, extracting postal codes and place names.
- **Voice Language Routing & Analytics**: Explicit `language` (`en`, `es`, `ca`, `hi`, `zh-Hans`, `fr`, `pt-BR`, or `auto`/omitted for auto-detection) propagates across `POST /forms/transcribe`, `POST /input/voice`, Celery `transcribe_audio`, and `WS /ws/transcribe` (converting `zh-Hans` → `zh` and `pt-BR` → `pt` only at Whisper engines; passing `fr` natively). Analytics (`app/services/form.py`) preserves Devanagari combining marks (`_DEVANAGARI_MARKS`), segments unspaced Han runs on stop-particles to retain meaningful 2-character Chinese terms (e.g. `火灾`, `消防`, `现场`), and filters French/Portuguese stopwords while keeping shared English words like `car` and `do` in `_ALSO_ENGLISH`.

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

Hindi (requires configured provider or `LLM_HINDI_MODELS` / `LLM_LANGUAGE_MODELS` opt-in for validated local weights):
```json
{
  "template_id": 1,
  "input_text": "इंजन 4 मुख्य मार्ग पर संरचना आग की घटना पर पहुंचा।",
  "provider": "gemini",
  "model": "gemini-2.5-flash",
  "language": "hi"
}
```

Simplified Chinese (rejects `qwen2.5:1.5b`; requires configured hosted provider or `LLM_LANGUAGE_MODELS="zh-Hans=<model>"` opt-in for local models):
```json
{
  "template_id": 1,
  "input_text": "4号消防车抵达主街建筑火灾现场。",
  "provider": "gemini",
  "model": "gemini-2.5-flash",
  "language": "zh-Hans"
}
```

French (requires configured hosted provider or `LLM_LANGUAGE_MODELS="fr=<model>"` opt-in after validating local model accuracy):
```json
{
  "template_id": 1,
  "input_text": "Le fourgon 4 est intervenu pour un incendie rue Principale.",
  "provider": "gemini",
  "model": "gemini-2.5-flash",
  "language": "fr"
}
```

Brazilian Portuguese (requires configured hosted provider or `LLM_LANGUAGE_MODELS="pt-BR=<model>"` opt-in after validating local model accuracy; bare `pt` and `pt-PT` are rejected):
```json
{
  "template_id": 1,
  "input_text": "A viatura 4 atendeu um incêndio na Rua Principal.",
  "provider": "gemini",
  "model": "gemini-2.5-flash",
  "language": "pt-BR"
}
```

### Hindi, Simplified Chinese, French & Brazilian Portuguese Voice Transcription
- `POST /api/v1/forms/transcribe?language=hi` / `?language=zh-Hans` / `?language=fr` / `?language=pt-BR` (multipart `audio`)
- `POST /api/v1/input/voice` (multipart `audio_file` + form field `language=hi`, `zh-Hans`, `fr`, or `pt-BR`)
- `WS /ws/transcribe?language=hi&translate=false` / `?language=zh-Hans&translate=false` / `?language=fr&translate=false` / `?language=pt-BR&translate=false` (omitting `language` or using `language=auto` keeps automatic detection; `zh-Hans` → `zh` and `pt-BR` → `pt` at the Whisper engine boundary, while `fr` passes natively)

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

To introduce a new language (e.g., Italian `it`):
1. Add the language code to `SupportedLanguage` in `app/api/schemas/enums.py`.
2. Add a localized prompt file under `app/services/form_filler/prompts/prompt_<lang>.txt`. Keep the same 12 numbered rules: the profile rule is appended as rule 13.
3. Add the language to `_PREPARER_TEXT` in `app/services/form_filler/filler.py` (rule 13 plus the `name` / `position` labels).
4. Add its common words to `_STOPWORDS` in `app/services/form.py`, so they don't show up in Common Terms (and extend `_DEVANAGARI_MARKS` or Han segmentation if a script requires non-`\w` handling).
5. If local LLM or Whisper models require verification gating, add entries to `_LLM_POLICIES` (`app/services/llm/language_support.py`) and `_WHISPER_POLICIES` (`app/services/whisper.py`), configurable via `LLM_LANGUAGE_MODELS` / `WHISPER_LANGUAGE_MODELS`.
6. Update `contracts/schemas/enums.yaml` and the `language` descriptions in `contracts/schemas/form-record.yaml`, `contracts/path/forms.yaml`, and `contracts/path/input.yaml`.
7. Frontend: add `locales/<lang>.ts`, the language code to `SUPPORTED_LANGUAGES`, and its entries in the language label and date-locale maps.

`tests/test_form_filler.py::test_every_supported_language_has_a_prompt_and_preparer_text` fails if step 2 or 3 is missing, and `tests/test_form_service.py::test_every_supported_language_has_stopwords` if step 4 is.
