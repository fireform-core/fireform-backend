# Multilingual Support (English, Spanish, Catalan, Hindi, Simplified Chinese, French & Brazilian Portuguese)

FireForm supports multiple languages across the user interface, voice transcription forwarding, and the AI form-filling pipeline (Issue #744; Catalan added in #782; Hindi, Simplified Chinese `zh-Hans`, French `fr`, and Brazilian Portuguese `pt-BR` integrated under #821). This document details model audit findings, prompt localization architecture, voice language routing, and developer guidelines.

---

## 1. Local Ollama & Whisper Model Audit

As part of the multilingual workflow evaluation (including Issue #826), local models configured in FireForm (`OLLAMA_INSTALLABLE_MODELS`) and Whisper engines were evaluated manually for multilingual instruction-following, JSON extraction, and transcription quality. The backend forwards the selected language without hardcoding runtime model compatibility gates.

| Model Family | Target Languages Audited | Observed Capabilities & Notes |
| :--- | :--- | :--- |
| **Qwen 2.5** (`1.5b`, `3b`, `7b`) | `en`, `es`, `ca`, `hi`, `zh-Hans`, `fr`, `pt-BR` | **Baseline (`en`, `es`)**: Strong structured JSON extraction. **Audit #826 (`ics_205a_1`, benchmark)**: `fr` and `pt-BR` extracted structured fields with minor date/time format normalization issues addressed in dedicated prompts; `zh-Hans` failed/errored on `1.5b` while `3b` extracted Simplified Chinese structured output; `hi` Devanagari extraction failed reliably on `<=3b` weights—prefer larger local weights (`7b+`) or a configured cloud provider for Hindi. |
| **Llama 3.2** (`3b`) | `en`, `es` | Pretrained and instruction-tuned by Meta across 8 core languages (`en`, `de`, `fr`, `it`, `pt`, `hi`, `es`, `th`). Verified on English/Spanish narratives; other requested locales remain untested in the automated ICS benchmark. |
| **Whisper** (`base` Docker / desktop `small`) | `en`, `es`, `ca`, `hi`, `zh-Hans`, `fr`, `pt-BR` | Supports explicit `language` hints (`zh-Hans` mapped to `zh` and `pt-BR` mapped to `pt` at engine boundaries) or `auto`/omitted auto-detection. For non-English or noisy audio, multilingual `small`/`medium`/`large-v3` weights generally outperform `base`. |

---

## 2. Architecture Overview

Multilingual operation spans two integrated dimensions:

```
┌─────────────────────────────────────────────────────────────┐
│                       FireForm Frontend                     │
│  - UI Language Switcher in Settings                         │
│    (EN / ES / CA / HI / zh-Hans / FR / pt-BR)               │
│  - Type-safe i18n localization dictionary                   │
│  - Sends `language` in fill and transcription requests      │
└──────────────────────────────┬──────────────────────────────┘
                               │ HTTP POST /api/v1/forms/fill
                               ▼
┌─────────────────────────────────────────────────────────────┐
│                    FireForm Backend (FastAPI)               │
│  - SupportedLanguage normalizes canonical locale codes      │
│  - Selects localized prompt (prompts/prompt_<lang>.txt)     │
│  - Adapts User Profile context to target language           │
│  - Forwards optional STT language hint (zh-Hans->zh, pt-BR->pt) │
│  - Preserves exact PDF widget schema keys & types           │
└──────────────────────────────┬──────────────────────────────┘
                               │ Structured JSON Prompt
                               ▼
┌─────────────────────────────────────────────────────────────┐
│                    Local LLM (Ollama) / Cloud LLM           │
│  - Extracts values from narrative in target language        │
│  - Emits JSON strictly matching target schema properties    │
└─────────────────────────────────────────────────────────────┘
```

### 2.1 Prompt Engineering Strategy
- **Schema Key Preservation**: Form field names and schema keys are invariant. Even when filling forms in non-English languages, the JSON keys match the PDF widget field names exactly.
- **Locale Normalization & Value Extraction**: `SupportedLanguage` normalizes case-insensitively to canonical codes (`en`, `es`, `ca`, `hi`, `zh-Hans`, `fr`, `pt-BR`). Unsupported umbrella or variant tags (`zh`, `zh-Hant`, `pt`, `pt-PT`) return HTTP `422` (`VALIDATION_ERROR` on Pydantic form-fill endpoints and `UNSUPPORTED_LANGUAGE` on Whisper/transcription endpoints; direct Python calls to `filler.py` / `FormService` preserve English fallback). Narrative summaries and descriptions are extracted in the target language while preserving English technical identifiers and codes.
- **Boolean / Checkbox Consistency**: Checkbox rules remain strictly mapped (`Yes` / `Off`) to maintain compatibility with `pypdf` widget appearance states.

### 2.2 Context, Voice & Analytics Adaptation
- **User Profile Context**: When `include_profile_context` is set, the profile is added as the form's preparer (see `docs/PROFILE_CONTEXT.md`). The extra prompt rule and `<form_preparer>` labels are localized per language in `_PREPARER_TEXT` (`filler.py`): `Name` / `Position/Title` (`en`), `Nombre` / `Cargo/Título` (`es`), `Nom` / `Càrrec/Títol` (`ca`), `नाम` / `पद/शीर्षक` (`hi`), `姓名` / `职务/头衔` (`zh-Hans`), `Nom` / `Poste/Titre` (`fr`), and `Nome` / `Cargo/Título` (`pt-BR`).
- **Voice Language Forwarding**: Optional `language` (`en`, `es`, `ca`, `hi`, `zh-Hans`, `fr`, `pt-BR`, or `auto`/omitted for auto-detection) flows through `POST /forms/transcribe`, `POST /input/voice`, Celery `transcribe_audio`, `WS /ws/transcribe`, and `whisper_local.py`. Region-qualified locales map to Whisper ISO codes (`zh-Hans` → `zh`, `pt-BR` → `pt`) strictly at engine boundaries.
- **Analytics Tokenization**: `app/services/form.py` retains Devanagari combining marks (`_DEVANAGARI_MARKS`), splits unspaced Hanzi runs around common Chinese particles while keeping meaningful 2-character terms, and filters stopwords across all 7 languages while keeping shared English words (`als`, `car`, `do`, `dos`, `era`, `hay`, `per`, `plus`, `pour`, `son`, `van`) in `_ALSO_ENGLISH`.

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

Hindi / Simplified Chinese / French / Brazilian Portuguese:
```json
{
  "template_id": 1,
  "input_text": "O caminhão 4 respondeu a um incêndio estrutural na Rua Principal.",
  "language": "pt-BR"
}
```
(Replace `"language"` with `"hi"`, `"zh-Hans"`, or `"fr"` as needed.)

### Asynchronous Form Fill (`POST /api/v1/forms/jobs`)
```json
{
  "template_ids": [1, 2],
  "input_id": "550e8400-e29b-41d4-a716-446655440001",
  "language": "fr"
}
```

### Voice Transcription (`POST /api/v1/forms/transcribe`, `POST /api/v1/input/voice`, `WS /api/v1/ws/transcribe`)
Pass optional `language` (`en`, `es`, `ca`, `hi`, `zh-Hans`, `fr`, `pt-BR`, or `auto`/omitted for auto-detection). Region-tagged locales map at the Whisper boundary (`zh-Hans` → `zh`, `pt-BR` → `pt`).

---

## 4. Adding New Languages

To introduce a new language (e.g., German `de`):
1. Add the canonical code to `SupportedLanguage` in `app/api/schemas/enums.py`.
2. Add a localized prompt file under `app/services/form_filler/prompts/prompt_<lang>.txt` keeping the 12 numbered rules (the profile rule is appended as rule 13).
3. Add the language to `_PREPARER_TEXT` in `app/services/form_filler/filler.py` (rule 13 plus `name` / `position` labels).
4. Add its common words to `_STOPWORDS` in `app/services/form.py` (and script tokenization rules if non-Latin), so they don't show up in Common Terms.
5. If Whisper expects a different ISO code than the canonical locale, add the mapping to `_WHISPER_LANGUAGE_CODES` in `app/services/whisper.py`.
6. Update `contracts/schemas/enums.yaml`, the `language` descriptions in `contracts/schemas/form-record.yaml`, `contracts/path/forms.yaml`, and `contracts/path/input.yaml`, and the supported-language list in `docs/STREAMING_ASR.md`.
7. Frontend: add `locales/<lang>.ts`, add the code to `SUPPORTED_LANGUAGES`, and update the UI language label and date-locale maps.

`tests/test_form_filler.py::test_every_supported_language_has_a_prompt_and_preparer_text` fails if step 2 or 3 is missing, `tests/test_form_service.py::test_every_supported_language_has_stopwords` if step 4 is, and `tests/test_form_filler.py::test_supported_language_contract_matches_enum` if `contracts/schemas/enums.yaml` is out of sync (with `test_supported_language_contracts_list_all_languages` checking the remaining contract descriptions and examples).
