# Community Workflow for Adding Languages

FireForm welcomes community language contributions under parent issue [#821](https://github.com/fireform-core/fireform-backend/issues/821) and issue [#823](https://github.com/fireform-core/fireform-backend/issues/823). This guide defines the end-to-end engineering, translation, testing, capability audit, and review process for proposing and shipping a new language across `fireform-backend` and `fireform-frontend`.

> **Companion documents:**
> - For model-by-model empirical coverage and opt-in environment variables, see [Model Support Matrix](MODEL_SUPPORT_MATRIX.md).
> - For runtime architecture, prompt strategy, and API payloads, see [Multilingual Support](multilingual-support.md).

---

## A. Before You Start

### 1. Propose the Language in an Issue First
Before writing translations or code, open an issue in `fireform-core/fireform-backend` (and link a companion issue in `fireform-core/fireform-frontend`):

- **Title format:** `Add <Language> (<canonical-code>) language support`
- **Coordinate early:** Check existing issues/PRs and coordinate on [Discord](https://discord.gg/nBv5b6kF68) so contributors do not duplicate work.
- **Wait for maintainer scope alignment:** Maintainers confirm the canonical code, regional/script scope, and priority before large translation PRs are opened.

### 2. Required Reviewers & No-PII Rule
- **Native or fluent reviewer expectation:** Every language proposal must identify who is providing or reviewing UI strings, extraction prompts, and test narratives. Machine-translated UI strings or prompts without fluent review **cannot** be classified as `Supported`.
- **Zero PII / synthetic data only:** Never paste real emergency dispatch logs, patient records, real names, real badge numbers, real unit call signs tied to real incidents, or private addresses into issues, PRs, prompts, tests, or audit corpora. All test narratives must be 100% synthetic.

### 3. Language vs. Script vs. Regional Variant
Do not treat language codes, script codes, and country subtags as interchangeable:

| Axis | Standard | What It Selects | Examples in FireForm |
| :--- | :--- | :--- | :--- |
| **Language** | ISO 639-1 | Core shared written/spoken language | `hi` (Hindi in Devanagari), `fr` (French) |
| **Script** | ISO 15924 (`<lang>-<Script>`) | Distinct writing system when characters are not mutually safe | `zh-Hans` (Simplified Chinese) vs. `zh-Hant` (Traditional Chinese) |
| **Regional variant** | ISO 3166-1 (`<lang>-<REGION>`) | Distinct terminology, spelling, or speech phonetics by region | `pt-BR` (Brazilian Portuguese) vs. `pt-PT` (European Portuguese) |

**Scope discipline (do not over-claim coverage):**
- **Hindi (`hi`)**: Uses Devanagari (`prompt_hi.txt`, combining marks in `app/services/form.py`).
- **Simplified Chinese (`zh-Hans`)**: Explicitly scoped to Simplified Chinese. Bare `zh` and Traditional Chinese (`zh-Hant`) are **not supported** and are rejected (`422 UNSUPPORTED_LANGUAGE`) because `#826` only tested Simplified Chinese LLM extraction and observed script mixing under Whisper `zh`.
- **French (`fr`)**: Uses ISO 639-1 `fr`.
- **Brazilian Portuguese (`pt-BR`)**: Explicitly scoped to Brazilian Portuguese because `#826` evaluated Brazilian Portuguese phrasing (`Celular`, `Ramal`, `Planejamento`, `Seção`). Bare `pt` and European Portuguese (`pt-PT`) are **not supported** and are rejected (`422 UNSUPPORTED_LANGUAGE`).

---

## B. Current Architecture and Files

Language support currently touches closed definitions and paired policy tables across both repositories. Contributors must inspect all affected files rather than only adding a prompt file.

### Backend (`fireform-backend`)

| Area | Path | Key Symbols & Responsibility |
| :--- | :--- | :--- |
| **Language enum & normalization** | `app/api/schemas/enums.py` | `SupportedLanguage` (`en`, `es`, `ca`, `hi`, `zh_hans = "zh-Hans"`, `fr`, `pt_br = "pt-BR"`); `_missing_()` normalizes whitespace/casefold while returning canonical casing. |
| **LLM language policy & gating** | `app/services/llm/language_support.py` | `LLMLanguagePolicy`, `_LLM_POLICIES`, `KNOWN_UNSUPPORTED_HINDI_MODELS`, `KNOWN_UNSUPPORTED_MANDARIN_MODELS`, `LOCAL_PROVIDERS`, `normalize_supported_language()`, `strict_schema_for_language()`, `requires_language_check()`, `check_model_language_support()`, `validate_model_for_language()`, `configured_language_models()`. |
| **LLM schema validation & routing** | `app/services/llm/base.py`, `app/services/llm/registry.py`, `app/services/llm/validator.py`, `app/api/routes/llm.py` | `LLM.generate_json()`, `validate_json_schema()`, `LLMRegistry.resolve()`, `ModelValidator.probe()`, `list_llm_models()` (`GET /api/v1/system/llm/models?language=...`), `_annotate_model()`, `test_llm_model()` (`POST /api/v1/system/llm/test`). |
| **Whisper policy & engine boundary** | `app/services/whisper.py` | `WhisperLanguagePolicy`, `_WHISPER_POLICIES`, `normalize_transcription_language()`, `whisper_engine_language()`, `whisper_lang_kwargs()`, `validate_whisper_for_language()`, `ensure_whisper_for_language()`, `call_whisper_asr()`. |
| **Desktop bundled Whisper** | `app/services/whisper_local.py`, `scripts/fetch_whisper_model.py` | `MODEL_NAME = "small"`, `MODEL_DIR = BASE_DIR / "models" / "faster-whisper-small"`, `is_available()`, `transcribe_bytes()`, `StreamingTranscriber`. |
| **Form-filler prompts & preparer context** | `app/services/form_filler/prompts/`, `app/services/form_filler/filler.py` | `prompts/prompt_<lang>.txt`, `_canonical_language_code()`, `get_base_prompt()`, `PROMPT_*` constants, `_PREPARER_TEXT`, `append_profile_context()`, `build_prompt()`, `call_model()`, `fill()`. |
| **Analytics & orchestration** | `app/services/form.py` | `_STOPWORDS`, `_ALSO_ENGLISH`, `_DEVANAGARI_MARKS`, `_HAN_RANGE`, `_WORD`, `_HAN_RUN`, `_ZH_SPLIT_TERMS`, `_ZH_STOP_SPLIT`, `_get_terms()`, `FormService.fill_form()`, `FormService.fill_and_persist()`, `FormService.get_analytics()`. |
| **Runtime config env vars** | `app/core/config.py` | `LLM_LANGUAGE_MODELS`, `WHISPER_LANGUAGE_MODELS`, `LLM_HINDI_MODELS`, `WHISPER_HINDI_MODELS`, `WHISPER_MODEL`, `WHISPER_LOCAL`, `WHISPER_ENABLED`, `FIREFORM_STREAMING_ENABLED`. |
| **Routes & background tasks** | `app/api/routes/forms.py`, `app/api/routes/input.py`, `app/api/routes/jobs.py`, `app/api/routes/streaming.py`, `app/services/input.py`, `app/tasks/fill.py`, `app/tasks/transcribe.py` | `fill_form()` (`POST /api/v1/forms/fill`), `transcribe()` (`POST /api/v1/forms/transcribe`), `submit_voice_input()` (`POST /api/v1/input/voice`), `InputService.process_voice_upload()`, `transcribe_audio_task()`, `submit_async_form_fill()` (`POST /api/v1/forms/jobs`), `fill_form_task()`, `websocket_transcribe()` (`WS /api/v1/ws/transcribe`), `_build_whisper_ws_url()`, `_transcribe_locally()`. |
| **OpenAPI contracts** | `contracts/schemas/enums.yaml`, `contracts/schemas/form-record.yaml`, `contracts/schemas/system.yaml`, `contracts/path/forms.yaml`, `contracts/path/input.yaml`, `contracts/path/system.yaml` | `SupportedLanguage` schema enum and endpoint descriptions checked against routes by `tests/test_contracts.py`. |

### Frontend (`fireform-frontend`)

| Area | Path | Key Symbols & Responsibility |
| :--- | :--- | :--- |
| **Closed language list & persistence** | `src/renderer/lib/storage.ts` | `SUPPORTED_LANGUAGES`, `SupportedLanguage` union type, `isSupportedLanguage()`, `loadLanguage()`, `saveLanguage()`. |
| **Locale dictionaries** | `src/renderer/lib/i18n/locales/<code>.ts` | UI strings implementing `Translations` (`typeof en`). |
| **Dictionary & Intl lookup** | `src/renderer/lib/i18n/index.ts` | Static imports, `translations: Record<SupportedLanguage, Translations>`, `LOCALES: Record<SupportedLanguage, string \| undefined>`, `useTranslation()`, `getTranslation()`, `localeFor()`. |
| **Settings selector** | `src/renderer/features/settings/Settings.tsx` | `languageLabels: Record<SupportedLanguage, string>` mapped over `SUPPORTED_LANGUAGES`. |
| **Compatibility metadata & messages** *(multilingual PR stack)* | `src/renderer/lib/languageSupport.ts` | `EXPLICIT_COMPATIBILITY_LANGUAGES`, `LANGUAGE_NAMES`, `requiresExplicitModelCompatibility()`, `getModelCompatibilityStatus()`, `shouldShowCompatibilityBadge()`, `formatLanguageCompatibilityMessage()`, `formatSttErrorMessage()`, `getCompatibilityBadgeText()`, `formatUnverifiedModelNotice()`, `getModelTestButtonLabel()`, `formatModelTestResultMessage()`. |
| **API, Store & Voice propagation** | `src/renderer/lib/api.ts`, `src/renderer/store/index.ts`, `src/renderer/features/fill-form/FillForm.tsx`, `src/renderer/features/fill-form/hooks.ts`, `src/renderer/features/studio/Studio.tsx` | `fillTemplate()`, `fetchLLMModels()`, `getTranscribeWsUrl()`, `transcribeAudio()`, `submitVoiceInput()`, `setLanguage()`, `refreshLLMModels()`. Note: `fireform-frontend` `origin/main` calls `getTranscribeWsUrl({ translate: false })` without `language`; the multilingual PR stack passes `language: activeLanguage`. |

### Necessary Validation vs. Unnecessary Hard-Coded Coupling
- **Necessary validation boundaries:** Rejecting unknown or unverified locale codes with `422 UNSUPPORTED_LANGUAGE`, enforcing strict JSON Schema (`strict_schema=True`) and verified local model gates (`422 UNSUPPORTED_LANGUAGE_MODEL`), mapping to Whisper ISO 639-1 engine codes only at Whisper invocation, verifying prompt/preparer/stopword presence, and checking complete frontend translation keys.
- **Unnecessary hard-coded coupling:** Duplicating closed lists across `SupportedLanguage` (`enums.py`), `PROMPT_*` constants and `_PREPARER_TEXT` (`filler.py`), `_STOPWORDS` / `_ALSO_ENGLISH` (`form.py`), `_LLM_POLICIES` (`language_support.py`), `_WHISPER_POLICIES` (`whisper.py`), `contracts/schemas/enums.yaml`, plus frontend `SUPPORTED_LANGUAGES`, `LOCALES`, `translations`, `languageLabels`, and `languageSupport.ts` record maps. See [Section L](#l-registry-extensibility-limitation).

---

## C. Language Registration Requirements

Every registered language requires consistent definitions for these fields:

1. **Canonical BCP-47 code & exact casing:** Register the exact canonical string (for example `hi`, `zh-Hans`, `fr`, `pt-BR`) in `SupportedLanguage` and `contracts/schemas/enums.yaml`. Case-insensitive API inputs (such as `zh-hans` or `pt-br`) must resolve back to the canonical member value via `SupportedLanguage._missing_()`.
2. **Regional / script variant policy:** Expose only variants backed by direct prompt and audit evidence. Reject untested aliases (such as `zh`, `zh-Hant`, `pt`, `pt-PT`) rather than silently falling back to another script or English.
3. **Native endonym:** Use the language's own script and name in UI labels (for example `हिन्दी (HI)`, `简体中文`, `Français`, `Português (Brasil)`).
4. **Intl locale mapping (boundary-only):** Register the formatting locale in `LOCALES` (`src/renderer/lib/i18n/index.ts`) so `localeFor(language)` only converts at UI date/number formatting boundaries.
5. **Whisper engine ISO code mapping (boundary-only):** Register `WhisperLanguagePolicy(whisper_code=..., reject_unsuitable=True)` in `_WHISPER_POLICIES` (`app/services/whisper.py`). Always keep the canonical BCP-47 code in API payloads, Celery jobs, and error `detail` objects; convert via `whisper_engine_language()` **only** at Whisper engine boundaries (`/asr`, `/v1/audio/transcriptions`, `whisper_local.py`, and upstream `WS /ws/transcribe`).
6. **Prompt & preparer labels:** Add `app/services/form_filler/prompts/prompt_<lang>.txt` following the 12-rule contract, plus `PROMPT_<LANG>` and `_PREPARER_TEXT["<lang>"]` (`rule` 13, `name`, `position`) in `app/services/form_filler/filler.py`.
7. **Stopwords & script-aware tokenization:** Add `_STOPWORDS["<lang>"]` in `app/services/form.py` (enforced by `tests/test_form_service.py::test_every_supported_language_has_stopwords`), update `_ALSO_ENGLISH` if any stopword is a valid English incident term (`car` for French, `do` for Portuguese), and add script handling if whitespace/`\w` regexes split words incorrectly (such as `_DEVANAGARI_MARKS` or `_HAN_RUN` / `_ZH_STOP_SPLIT`).
8. **Strict JSON Schema policy:** Set `strict_schema=True` in `_LLM_POLICIES` (`app/services/llm/language_support.py`) so `filler.fill()` enforces `validate_json_schema(..., require_required=True, forbid_extra=True)`.
9. **Local model verification policy:** Set `requires_verified_local=True` unless every shipped local default model is proven reliable across multi-form tests, and list proven failing weights in `known_unsupported_models`.
10. **OpenAPI contract updates:** Update `contracts/schemas/enums.yaml` and descriptions in `contracts/schemas/form-record.yaml`, `contracts/path/forms.yaml`, `contracts/path/input.yaml`, and `app/api/routes/forms.py`.
11. **Frontend dictionary & compatibility updates:** Add `locales/<code>.ts`, update `storage.ts`, `i18n/index.ts`, `Settings.tsx`, and `languageSupport.ts` (including `LANGUAGE_NAMES` and localized error/badge records).

**Boundary mapping examples** *(illustrative examples for current languages, not a universal programmatic rule — scripts and Whisper ISO codes must be checked per language)*:
- `zh-Hans` → Intl `zh-CN`, Whisper `zh`
- `pt-BR` → Intl `pt-BR`, Whisper `pt`
- `hi` → Intl `hi-IN`, Whisper `hi`
- `fr` → Intl `fr-FR`, Whisper `fr`

---

## D. Frontend Translation Requirements

Inspect `src/renderer/lib/i18n/locales/en.ts` in `fireform-frontend` as the structural schema (`export type Translations = typeof en`):

- **Key & leaf parity:** Every locale dictionary must currently provide all **282 string leaves** across all **8 sections**:
  - `nav` (10 leaves)
  - `settings` (44 leaves)
  - `studio` (35 leaves)
  - `weather` (39 leaves)
  - `zipcode` (15 leaves)
  - `reports` (65 leaves across 54 keys, including the **12-entry `reports.months` tuple** `as [string, ..., string]`)
  - `submissions` (45 leaves)
  - `templatesList` (29 leaves)
- **Placeholder parity:** Preserve `{period}` (`reports.generatingReport`, `reports.couldNotGetReport`, `reports.reportReady`) and `{name}` (`templatesList.unsavedMessage`, `templatesList.deleteMessage`) verbatim with matching braces (distinct from JavaScript template interpolations such as `${name}` in `src/renderer/lib/languageSupport.ts`).
- **No empty translations:** No leaf may be empty (`""`) or left untranslated as English filler unless it is a technical identifier below.
- **Preserve technical identifiers verbatim:** Keep product/protocol/example tokens intact where they appear: `FireForm`, `Open-Meteo`, `Redis`, `PDF`, `JSON`, `LLM`, `ID`, `GPS`, `MIT`, `Whisper` (in `languageSupport.ts`), `badge_number`, `station_id`, and `127.0.0.1:8000`.
- **Native endonym policy:** Display language selector buttons in Settings using the target language's native endonym (not translated into whatever UI language happens to be active).
- **Intl locale mapping:** Add a valid BCP-47 tag in `LOCALES` (`src/renderer/lib/i18n/index.ts`) for date/number formatting (`toLocaleDateString(localeFor(language))`).
- **Exhaustive `Record<SupportedLanguage, ...>` updates:** Every new language requires updating `translations` and `LOCALES` (`i18n/index.ts`), `languageLabels` (`Settings.tsx`), and the exhaustive Record maps in `src/renderer/lib/languageSupport.ts` (`LANGUAGE_NAMES`, `prefix`, `fallback`, `labels`, `messages`, `busy`, `idle`, `okMessages`, `fallbackError`).
- **Layout, accessibility & script rendering:** Test with long translated strings (button wrapping with `flex-wrap`, `aria-pressed` states, modals/tables overflow, contrast) and verify system font rendering for CJK/Devanagari or other scripts.
- **RTL is not implemented:** Right-to-left (`dir="rtl"`, CSS logical properties, mirrored icons/drawers) is **not currently wired** in `fireform-frontend`. Do not claim UI support for an RTL language (`ar`, `he`, `ur`, `fa`) until RTL layout support is implemented and tested.
- **Multi-file reality:** Adding a single frontend language currently requires editing multiple files (`storage.ts`, `i18n/locales/<code>.ts`, `i18n/index.ts`, `Settings.tsx`, `languageSupport.ts`, and `FillForm`/`hooks`/`Studio` only if new propagation behavior is needed).

---

## E. Representative Test Corpus

Contributors must supply **at least three representative synthetic incident narratives** (zero PII) alongside **expected structured JSON outputs** for each narrative, exercising more than a single simple template:

| Coverage Requirement | What the Corpus + Expected JSON Must Exercise |
| :--- | :--- |
| **Plain text fields** | Incident names, locations, narrative summaries, preparation metadata, concise page numbers (e.g., `"6"`, not prose wrappers). |
| **Tables** | Multi-row contact/resource tables (`resource_summary_*_table` style arrays) with multiple channels per row (`cell`, `radio channel`, `vehicle call sign`, `CP ext`). |
| **Checkboxes & radio buttons** | Explicit `"Yes"` / `"Off"` evidence and multi-choice radio selections across real templates in `benchmark/data/pdfs/` (not just text-only forms like `ics_205a`). |
| **Names, roles & organization details** | Distinguish form preparer `<form_preparer>` / `Prepared by` title (`PositionTitle_8`) from commanders, crew members, and agency tags (`(County Fire)`, `(State DEQ)`). |
| **Dates & times** | Ambiguous day/month inputs (e.g., `07/08/2026` meaning August 7 vs. July 8) normalized to US `MM/DD/YYYY` (never `DD/MM/YYYY` or `YYYY-MM-DD`); 24-hour `HH:MM` (never AM/PM or `"h"`/`"horas"`); operational period times separated from document preparation time. |
| **Numbers in words & abbreviations** | Spelled-out quantities/times (e.g., *"quatro viaturas"*, *"três canais"*, *"vinte minutos"*) and regional fire/EMS abbreviations. |
| **Diacritics & script mechanics** | Language diacritics (`á, ç, ñ, ï, œ`, etc.), Catalan middle dot `·`, French apostrophe elisions (`aujourd'hui`), Devanagari combining marks (vowel matras, nukta, anusvara, visarga, virama), and unspaced Han runs requiring stop-particle segmentation. |
| **Technical identifiers intact** | Tracking numbers (`US-EPA-R4-2026-0707`), call signs (`FIRE-CMD-1`, `HZM-01`), ICS codes (`ICS 205A`), radio channels, and English agency tags preserved without translation or corruption. |

Keep synthetic narratives and expected outputs in your PR description or an explicitly agreed non-PII test fixture location—remember maintainer feedback on `#827`/`#825`/`#824`/`#822` requested excluding `tests/` edits from feature PRs unless maintainers explicitly ask for test additions.

---

## F. Local LLM Capability Audit

### Reproducible Benchmark Procedure

Existing repository tooling in `benchmark/`:
- `benchmark/run.py` runs `-m <model>` and `-d <doc1 doc2 ...>` (or `--baseline` for full runs across all 56 English narratives in `benchmark/data/narratives/`), writing `run_info.json` via `benchmark/run_info.py`, scoring via `benchmark/compare.py`, and annotating PDFs via `benchmark/review_pdf.py`.
- **Important tooling scope:** `benchmark/run.py` currently reads `benchmark/data/narratives/*.txt` and `filler.PROMPT` (English) and does **not** have a `--language` flag.

To evaluate a new language reproducibly against a template (`benchmark/data/pdfs/`), run **both** (1) an English baseline reference if using a newly tested local model, and (2) repeated (`>= 2` runs per narrative) `filler.fill(..., language="<code>")` evaluations on your translated/synthetic narratives:

```zsh
# 1. Verify Ollama runtime, pulled model tags/digests, and Python venv
curl -sf http://localhost:11434/api/tags
ollama show <model> --modelfile

# 2. Optional: run single-doc English reference from benchmark/
#    (NOTE: review_pdf.py caveat below under pypdf 7.x)
(
  cd benchmark && \
  LLM_PROVIDER=ollama OLLAMA_HOST=http://localhost:11434 \
    ../.venv/bin/python run.py -m <model> -d ics_205a_1
)

# 3. Run direct multilingual extraction from the repo root via filler.fill()
LLM_PROVIDER=ollama OLLAMA_HOST=http://localhost:11434 \
  .venv/bin/python -c '
import json, time
from pathlib import Path
from app.services.form_filler import filler
from app.services.llm.base import validate_json_schema

narrative = Path("/path/to/synthetic_narrative.txt").read_text(encoding="utf-8")
t0 = time.perf_counter()
out = filler.fill(
    "benchmark/data/pdfs/ics_205a.pdf",
    narrative,
    out_path="/tmp/audit_filled.pdf",
    model="<model>",
    provider="ollama",
    language="<code>",
    strict_schema=True,
)
elapsed = time.perf_counter() - t0
print("latency_seconds:", round(elapsed, 2))
print(out["response_text"])
'
```

### Mandatory Metrics & Metadata to Capture
Use `benchmark/run_info.py` conventions alongside per-run logs:
1. **Model identity:** exact tag (`qwen2.5:1.5b`), Ollama SHA-256 `digest` (`/api/tags`), quantization level (`Q4_K_M`, etc.), and `ollama_version`.
2. **Corpus & prompt integrity:** SHA-256 checksum of each narrative file and of `app/services/form_filler/prompts/prompt_<code>.txt`.
3. **Runtime generation settings (`app/services/llm/ollama.py` `OPTIONS`):** `num_ctx=32768`, `num_predict=12288`, `temperature=0`, `seed=42`, `repeat_penalty=1.0`, `repeat_last_n=0`.
4. **Code revision:** `git rev-parse HEAD`, branch name, and uncommitted/dirty file list.
5. **Latency:** wall-clock seconds per fill.
6. **Schema validity:** whether `validate_json_schema(..., require_required=True, forbid_extra=True)` passed, plus `missing_count` and `unsupported_count` (fields left blank vs. hallucinated/extra).
7. **Raw score vs. manual field-by-field semantic review:** record automated `compare.run_compare()` scores where applicable, **and manually inspect every extracted field** against the source narrative.
8. **PDF rendering & encoding warnings:** capture any `pypdf` font-encoding warnings (such as WinAnsi `/Helv` Type1 warnings seen on CJK outputs) and inspect `/V` field values (plus viewer rendering for non-Latin scripts).

### Why Semantic Review Is Mandatory (Hindi `#826` Example)
Do not confuse `schema_ok=True` or high string-match percentages with accuracy:
- In audit `#826`, **`qwen2.5:1.5b` scored `82.94%` raw accuracy on Hindi (`ics_205a_1`)**, solely because copied English names, phone numbers, dates, and identifiers matched ground truth strings.
- Field-by-field inspection showed **complete semantic failure**: `1.5b` dropped row 6 entirely (`Lt. T. Kincaid`, Hazmat Branch Director, `HZM-01`; `3` missing cells), put `"Chief J. Thomas"` into `PositionTitle_8`, wrote agency names or personal names into `Incident_Assigned_Position`, garbled `"रेडियो चैनल"` as `"RediRadio 1"` / `"RediRadio 4"`, and fabricated channel 4 on row 3. Meanwhile `qwen2.5:3b` dropped to `40.47%` raw, leaving 5 required scalars blank `""`.

### Verified Benchmark Tooling Caveats
1. **`benchmark/review_pdf.py` under `pypdf >= 7.0.0`:** Line 126 calls `document.compress_identical_objects(remove_identicals=True, remove_orphans=True)`. Because `requirements.txt` installs unpinned `pypdf` (7.4.2 in the `#826` env), `run.py` currently crashes after `compare.run_compare()` when generating `review.pdf` (`DeprecationError: remove_identicals is deprecated and was removed in pypdf 7.0.0`). Call `filler.fill()` + `compare.run_compare()` directly when running multilingual checks until `review_pdf.py` is fixed in its own PR.
2. **`benchmark/llm_judge.py` schema drift:** `llm_judge.py` compares values against English ground truth and passes `"format": "json"` (not a strict JSON Schema). Under smaller judges like `qwen2.5:3b` in `#826`, judge IDs lost the `"field-"` prefix or truncated field names, yielding `"Judge returned no valid decisions"`.

---

## G. Whisper Voice Capability Audit

### Supported Execution Paths
1. **Docker sidecar HTTP (`/asr` and `/v1/audio/transcriptions`):** `POST /api/v1/forms/transcribe?language=<code>` (`app/api/routes/forms.py`) calls `app/services/whisper.py:call_whisper_asr()` against `WHISPER_HOST` (`fedirz/faster-whisper-server:latest-cpu`, default `WHISPER_MODEL=Systran/faster-whisper-tiny`).
2. **Async voice upload + Celery HTTP/local path:** `POST /api/v1/input/voice` (`app/api/routes/input.py` with `Form` field `language`) → `InputService.process_voice_upload()` → `app/tasks/transcribe.py:transcribe_audio_task()` → `call_whisper_asr()`.
3. **Desktop bundled in-process `faster-whisper`:** `app/services/whisper_local.py` (`MODEL_NAME = "small"`, `MODEL_DIR = BASE_DIR / "models" / "faster-whisper-small"`, `compute_type="int8"`, `beam_size=1`, `condition_on_previous_text=False`) runs when `WHISPER_LOCAL=true` (desktop mode; weights fetched by `scripts/fetch_whisper_model.py`).
4. **WebSocket streaming gateway:** `WS /api/v1/ws/transcribe?language=<code>&translate=<true|false>` (`app/api/routes/streaming.py:websocket_transcribe()`) forwards 16 kHz mono PCM `s16le` frames either to upstream `WHISPER_WS_URL` (via `_build_whisper_ws_url()`) or local `_transcribe_locally()` (`whisper_local.StreamingTranscriber`).
5. **Frontend HTTP transcription fallback:** When WebSocket streaming fails or closes before final text, `src/renderer/features/fill-form/hooks.ts` falls back to `transcribeAudio()` (`POST /api/v1/forms/transcribe`).

### Mandatory Capture Fields for Whisper Audits
- **Engine & exact model:** e.g., Docker `fedirz/faster-whisper-server:latest-cpu` (`Systran/faster-whisper-tiny`) vs. local `faster-whisper` (`Systran/faster-whisper-small`).
- **Model hash / image digest & compute type:** container image digest or Hugging Face commit / `model.bin` hash, plus `int8` / `float16` / `cpu`.
- **Forced `language` vs. `auto`:** test **both** explicit forced Whisper engine code (`whisper_engine_language(code)`) and `language=auto`.
- **Audio specification:** verify `16 kHz`, mono, PCM `s16le` WAV/PCM format (and compressed upload formats if testing `/input/voice`), plus exact audio duration in seconds.
- **Speaker realism & conditions:** explicitly label **native human speaker** vs. **synthetic TTS**; record **regional accents** tested and **background noise** conditions (clean vs. station/apparatus/ambient noise).
- **Transcript comparison:** diff raw ASR transcript against the reference script, specifically auditing **proper nouns, radio channels, call signs, numerals, dates, and department terminology**.

**Strict evidence rules:**
- **Never treat synthetic TTS clips as proof of real-speaker support** (classify TTS-only results as `Limited` at best).
- **Never claim a Whisper model is supported merely because weights download or `is_available()` returns `True`.**

---

## H. Four-Level Status Classification

Use **exactly** these four capability labels, **evaluated separately per capability** (never assign one blanket badge to an entire language, and **never confuse unmerged PR / release state with `Unsupported` capability** — track implementation & merge state alongside capability status):

1. **UI localization** (`fireform-frontend` dictionaries, selector, Intl formatting, RTL/wrapping, compatibility UI — reporting implementation state, merge/release state on `origin/main`, and capability status separately)
2. **Prompt & analytics implementation and localized prompt evaluation** (distinguish code implementation — `SupportedLanguage`, `prompt_<lang>.txt`, `_PREPARER_TEXT`, `_STOPWORDS`, contracts — from whether the **dedicated localized prompt** itself has been empirically evaluated in benchmark runs, and from per-model extraction quality)
3. **Docker Whisper** (`Systran/faster-whisper-tiny` / sidecar model)
4. **Desktop Whisper** (`Systran/faster-whisper-small` in `app/services/whisper_local.py`)
5. **Local LLM extraction** (evaluated per model tag: `qwen2.5:1.5b`, `qwen2.5:3b`, `qwen2.5:7b`, `llama3.2:3b`, etc.)
6. **Hosted LLM extraction** (`openai`, `gemini`, `anthropic` — **only classify as `Supported`/`Limited`/`Unsupported` if actual benchmark evidence exists; otherwise mark `Untested`**)

| Status | Evidence Required |
| :--- | :--- |
| **`Supported`** | **UI:** Complete 282-leaf dictionary + placeholder/technical-ID parity, Intl locale, selector/rendering/accessibility check, compatible metadata alignment, and fluent/maintainer review. **Prompts & LLMs:** Repeatable runs (`>= 2` per narrative) **across multiple ICS form types** (`benchmark/data/pdfs/`), valid JSON Schema output, strong field-by-field semantic accuracy (correct dates, tables, checkboxes, preparer separation), and fluent reviewer approval. **Whisper STT:** Realistic multi-speaker voice validation (16 kHz mono PCM, accents, clean + noisy) preserving proper nouns and technical terms. |
| **`Limited`** | Works on a subset of forms or configurations, relies on provisional/synthetic evidence (e.g. single synthetic TTS sample, single ICS form `ics_205a_1`, unbenchmarked multi-form behavior, or unmerged PR pending fluent/runtime review or full compatibility-badge alignment), or has known reproducible weaknesses (date swaps, dropped metadata). Named limitations **must** be documented, and unverified local models remain default-denied. |
| **`Untested`** | Zero direct target-language FireForm evaluation evidence (even if the prompt file exists in code after a prior English-fallback audit, the model's vendor claims multilingual support, weights exist on disk, or a hosted provider is permitted when external consent is enabled). |
| **`Unsupported`** | Demonstrated capability failure (e.g., `#826` Hindi extraction on `qwen2.5:1.5b` / `3b`, Romanized Hindi ASR on Docker `tiny`), English-only `.en` models, or explicitly rejected locales/scripts (`zh`, `zh-Hant`, `pt`, `pt-PT`). Do **not** label an implemented-but-unmerged feature `Unsupported` without actual evidence of failure. |

---

## I. Frontend/Backend Coordination

Coordinate cross-repository changes in this order:

1. Agree on canonical language code, script/region scope, Whisper engine code, and Intl locale in the tracking issue.
2. Backend: add canonical member to `SupportedLanguage` and casefold normalization in `app/api/schemas/enums.py`.
3. Backend: add localized 12-rule `app/services/form_filler/prompts/prompt_<lang>.txt` and register `PROMPT_*` + `_PREPARER_TEXT["<lang>"]` in `app/services/form_filler/filler.py`.
4. Backend: add `_STOPWORDS["<lang>"]` (plus `_ALSO_ENGLISH` and any script-regex rules) in `app/services/form.py`.
5. Backend: add `WhisperLanguagePolicy` entry in `_WHISPER_POLICIES` (`app/services/whisper.py`) so `/forms/transcribe`, `/input/voice`, `InputService`, Celery `transcribe_audio_task`, `whisper_local`, and `WS /ws/transcribe` map to the right Whisper engine code.
6. Backend: add `LLMLanguagePolicy` entry in `_LLM_POLICIES` (`app/services/llm/language_support.py`) with `strict_schema=True`, `requires_verified_local=True`, and `known_unsupported_models`.
7. Backend: update OpenAPI `contracts/` (`enums.yaml`, `form-record.yaml`, `forms.yaml`, `input.yaml`), `app/api/routes/forms.py`, and docs ([Model Support Matrix](MODEL_SUPPORT_MATRIX.md), [Multilingual Support](multilingual-support.md)).
8. Frontend: add `src/renderer/lib/i18n/locales/<code>.ts` (all 282 leaves), update `SUPPORTED_LANGUAGES` (`storage.ts`), `translations` and `LOCALES` (`i18n/index.ts`), and `languageLabels` (`Settings.tsx`).
9. Frontend: update compatibility messages and `Record<SupportedLanguage, ...>` tables in `src/renderer/lib/languageSupport.ts`.
10. Frontend: ensure `FillForm.tsx`, `Studio.tsx`, `store/index.ts` (`refreshLLMModels`), and `hooks.ts` (`getTranscribeWsUrl` + `transcribeAudio`) pass canonical `language` end-to-end.
11. End-to-end verification across both repos before removing draft status or documenting as ready.

### Critical Compatibility Pitfalls
- **Never merge/ship a frontend selector before backend support lands:** Sending an unregistered code triggers `422 UNSUPPORTED_LANGUAGE` on `/api/v1/forms/fill`, `/api/v1/forms/jobs`, `/api/v1/forms/transcribe`, `/api/v1/input/voice`, `/api/v1/system/llm/models`, `/api/v1/system/llm/test`, and closes `/api/v1/ws/transcribe` with code `1008`.
- **Align `requires_verified_local` with `language_compatible` UI badges (current mismatch):** On the backend stack (`app/services/llm/language_support.py`), `requires_verified_local=True` is enabled for `hi`, `zh-Hans`, `fr`, and `pt-BR`, and `GET /api/v1/system/llm/models?language=<code>` returns `language_compatible` and `language_note` per model. However, in the companion `fireform-frontend` PR stack (`src/renderer/lib/languageSupport.ts`), `EXPLICIT_COMPATIBILITY_LANGUAGES` currently only contains `'hi'`: if metadata is absent (`language_compatible === undefined`), `getModelCompatibilityStatus()` treats non-`hi` languages (`zh-Hans`, `fr`, `pt-BR`) as `'compatible'`, and `shouldShowCompatibilityBadge()` / `ModelSelector` suppress unverified/compatible notices unless `language_compatible === false` has arrived. **Do not assume frontend compatibility badges automatically mirror new backend `requires_verified_local` entries until `EXPLICIT_COMPATIBILITY_LANGUAGES` (or backend-driven metadata) is updated to match.**

---

## J. Contributor PR Evidence Template

Copy this block into backend/frontend PR descriptions and audit updates:

```markdown
## Language Contribution Evidence

- **Canonical Language Code & Variant:** `<code (e.g., pt-BR)>` (Explicitly excluded variants: `<e.g., pt, pt-PT>`)
- **Native / Fluent Reviewer:** `@<github-handle>` (scope reviewed: UI strings / prompt / synthetic corpus)
- **Related PRs:** Backend `#<id>` · Frontend `#<id>`

### Changed Files
- **Backend (`fireform-backend`):** `<list modified/created files>`
- **Frontend (`fireform-frontend`):** `<list modified/created files>`
- **Prompt SHA-256 (`prompt_<code>.txt`):** `<sha256>`

### Representative Synthetic Corpus (No PII)
- **Corpus Summary (>= 3 narratives + expected JSON links/gists):** `<describe scenarios, templates tested (plain text, tables, checkboxes, dates, script marks)>`
- **Confirmation:** `[x]` All names, addresses, tracking numbers, and contact channels are 100% invented.

### Models & Environment Tested
- **Code Commit & Branch:** `<commit-sha>` (`<branch>`, clean/dirty)
- **Ollama Version:** `<version>` · **Generation Options:** `num_ctx=32768, num_predict=12288, temperature=0, seed=42`
- **LLM Models Tested:** `<model:tag>` (`quantization`, `digest: <sha256>`)
- **Whisper Engines Tested:** `<Docker image/model or desktop whisper_local>` (`compute_type`, `hash/digest`)

### Evaluation Results
- **LLM Extraction Results (per model, >= 2 runs/doc):**
  - `<model>`: `schema_ok=<true/false>`, `latency=<s>`, `missing=<n>`, `unsupported=<n>`, `raw_acc=<pct>`, **Manual semantic findings:** `<describe field-level errors, date swaps, PDF warnings>`
- **Voice Transcription Results (forced language vs auto):**
  - `<engine/model>`: format `16kHz mono s16le`, duration `<s >`, source `<native speaker / synthetic TTS>`, accent `<region>`, noise `<clean / noisy>`, **Transcript accuracy & proper-noun findings:** `<details>`
- **Semantic Failure Analysis:** `<explain deceptive raw scores, dropped rows, script/date/preparer mistakes>`

### Compatibility & Commands
- **Opt-In / Override Env Vars (if Limited):** `LLM_LANGUAGE_MODELS="<code>=<model>"` · `WHISPER_LANGUAGE_MODELS="<code>=<model>"`
- **Commands Executed:** `<exact verification commands & test counts>`
- **Known Limitations & Untested Areas:** `<list untested models, desktop weights, forms, hosted providers, or UI/badge gaps>`
```

*(Note on backend test files: recent #821 language PR reviews excluded `tests/` edits from feature PRs in favor of separate test PRs; confirm with maintainers whether representative test cases belong in the PR description or a test PR.)*

---

## K. Maintainer Review and Ongoing Maintenance

### Maintainer Review Checklist
Before approving a language PR or updating its support status, verify every item:
- [ ] **Language scope:** Canonical BCP-47 code unambiguous; untested regional/script variants explicitly rejected (`422`), not aliased.
- [ ] **Native-language quality:** Fluent/native reviewer verified prompt rules, `<form_preparer>` labels, stopwords, and UI strings without machine-translation artifacts.
- [ ] **API compatibility:** `SupportedLanguage` enum + `_missing_()` normalization preserve canonical casing and reject invalid codes cleanly; no breaking changes to `en`/`es`/`ca`.
- [ ] **Strict schema:** `strict_schema=True` enforced in `_LLM_POLICIES` (unless explicitly waived with evidence).
- [ ] **Analytics tokenization:** `_STOPWORDS[code]` complete; English word collisions added to `_ALSO_ENGLISH`; combining marks or unspaced scripts handled safely in `app/services/form.py`.
- [ ] **Whisper mapping:** Canonical code preserved in API/DB/errors; ISO 639-1 mapping happens only via `whisper_engine_language()` across HTTP, `InputService`, Celery, local desktop, and WebSocket routes.
- [ ] **Model compatibility defaults:** Known failing models listed in `known_unsupported_models`; unvalidated local models gated with `requires_verified_local=True` and desktop/Whisper `tiny`/`.en`/`distil` safely rejected; `LLM_LANGUAGE_MODELS` / `WHISPER_LANGUAGE_MODELS` opt-ins intact.
- [ ] **UI accessibility & parity:** All 282 string leaves and 8 sections populated (`en.ts` parity), placeholders intact, endonyms used, `Settings.tsx` wrapping/ARIA preserved, `languageSupport.ts` `EXPLICIT_COMPATIBILITY_LANGUAGES` aligned, RTL limitation respected.
- [ ] **OpenAPI consistency:** `contracts/` updated and `tests/test_contracts.py` passes.
- [ ] **Evidence reproducibility:** Exact model digests, prompt hashes, semantic error notes (not just raw accuracy), audio realism (`TTS` vs native speaker), and zero PII disclosed.
- [ ] **Documentation updates:** [Model Support Matrix](MODEL_SUPPORT_MATRIX.md) and [Multilingual Support](multilingual-support.md) updated conservatively (no `Supported` claims without multi-form semantic + voice evidence).

### Triggers Requiring Re-Evaluation of Compatibility Status
Re-run the capability audit and update [Model Support Matrix](MODEL_SUPPORT_MATRIX.md) whenever any of the following changes:
1. A default or installable LLM model version changes (e.g., `OLLAMA_MODEL`, desktop `qwen2.5:3b`, `DEFAULT_OLLAMA_INSTALLABLE_MODELS`).
2. An Ollama model digest or quantization changes (`run_info.py` digest mismatch under the same model tag).
3. Prompt wording changes in `app/services/form_filler/prompts/prompt_<lang>.txt` or `_PREPARER_TEXT`.
4. Whisper engine version, default `WHISPER_MODEL`, or bundled desktop `faster-whisper-small` model files change.
5. Generation or inference settings change (`OPTIONS` in `ollama.py`, `validate_json_schema()`, `StreamingTranscriber`, VAD settings).
6. New benchmark evidence covers additional ICS templates (`ics_201`–`ics_213`), real-speaker audio, or hosted providers.
7. Users report reproducible semantic extraction failures or transcription corruption—immediately downgrade the affected cell from `Supported` to `Limited` or `Unsupported` rather than leaving stale claims.

---

## L. Registry Extensibility Limitation

Issue `#823` acceptance criterion #2 requires a language registry/selection mechanism that accepts additional languages without changing a closed, hard-coded list.

**Honest status today:** **That acceptance criterion is NOT met by documentation alone, and this codebase still uses closed lists across both repositories:**
- **Backend:** `SupportedLanguage` (`app/api/schemas/enums.py`), `_LLM_POLICIES` (`app/services/llm/language_support.py`), `_WHISPER_POLICIES` (`app/services/whisper.py`), `PROMPT_*` and `_PREPARER_TEXT` (`app/services/form_filler/filler.py`), `_STOPWORDS` / `_ALSO_ENGLISH` (`app/services/form.py`), and the static enum list in `contracts/schemas/enums.yaml` (plus route/contract prose strings).
- **Frontend:** `SUPPORTED_LANGUAGES` tuple and union type (`src/renderer/lib/storage.ts`), static locale imports and `translations` / `LOCALES` (`src/renderer/lib/i18n/index.ts`), `languageLabels` (`Settings.tsx`), and `EXPLICIT_COMPATIBILITY_LANGUAGES`, `LANGUAGE_NAMES`, and exhaustive `Record<SupportedLanguage, string>` maps (`src/renderer/lib/languageSupport.ts`).

**Why we must not simply "accept arbitrary strings":** Dropping validation to allow any string would silently route typos or unvetted codes to English prompt fallback (`get_base_prompt()`), bypass strict JSON schema enforcement and unverified-local model gates, break `test_every_supported_language_has_stopwords`, and confuse Whisper with invalid BCP-47 tags.

**Recommended follow-up engineering issue:** Track a dedicated data-driven registry refactor (summarized in [Model Support Matrix — Section 4](MODEL_SUPPORT_MATRIX.md#4-registry-refactor-follow-up)) that moves language definitions into validated backend/frontend manifests while keeping strict validation and explicit compatibility metadata intact.
