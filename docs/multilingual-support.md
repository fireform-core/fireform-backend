# Multilingual Support (English, Spanish, Catalan, Hindi, Simplified Chinese, French & Brazilian Portuguese)

FireForm currently ships English (`en`), Spanish (`es`, `#744`), and Catalan (`ca`, `#782`) across both the released frontend UI (`fireform-frontend` `origin/main`) and the merged backend pipeline (`fireform-backend` `origin/development`). On this backend feature stack (not yet merged into `origin/development`), Hindi (`hi`, `#827`), Simplified Chinese (`zh-Hans`, `#825`), French (`fr`, `#824`), and Brazilian Portuguese (`pt-BR`, `#822`) are implemented in the backend API and form-filling pipeline under strict schema and local-model compatibility gates; their companion UI translations are implemented in pending `fireform-frontend` PRs (`#117`, `#118`, `#120`, `#121`) and are **not yet merged or shipped on `fireform-frontend` `origin/main`**. This document covers runtime architecture and API usage; see [Community Workflow for Adding Languages](ADDING_LANGUAGES.md) and [Model Support Matrix](MODEL_SUPPORT_MATRIX.md) for contributor onboarding, audit requirements, and empirical model support status.

---

## 1. Model Compatibility Overview

Runtime compatibility gates (`app/services/llm/language_support.py`, `app/services/whisper.py`) reflect sub-issue `#826` (`docs/MULTILINGUAL_LOCAL_MODEL_SUPPORT_AUDIT.md` in open PR #833): local models are default-denied (`requires_verified_local=True`) for `hi`, `zh-Hans`, `fr`, and `pt-BR` unless opted in via `LLM_LANGUAGE_MODELS` (or legacy `LLM_HINDI_MODELS`), and `tiny`/`.en`/`distil` Whisper models are rejected (`422 UNSUPPORTED_LANGUAGE_MODEL`) unless overridden via `WHISPER_LANGUAGE_MODELS` (or `WHISPER_HINDI_MODELS`). See [Model Support Matrix](MODEL_SUPPORT_MATRIX.md) for per-model accuracy numbers, `Untested`/`Limited`/`Unsupported` distinctions, and PDF WinAnsi font caveats.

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

For the complete contributor workflow, translation parity rules, reproducible LLM/Whisper capability audit procedures, PR evidence template, maintainer checklist, and current closed-list registry limitations, see [Community Workflow for Adding Languages](ADDING_LANGUAGES.md).

Empirical model support verdicts and compatibility environment variable references live in [Model Support Matrix](MODEL_SUPPORT_MATRIX.md).
