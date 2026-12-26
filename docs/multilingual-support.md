# Multilingual Support (English, Spanish & Catalan)

FireForm supports multiple languages across the user interface and the underlying AI form-filling pipeline (Issue #744; Catalan added in #782). This document details model capabilities, prompt localization architecture, and developer guidelines.

---

## 1. Local Ollama Model Audit

As part of the multilingual workflow evaluation, the local Ollama models configured in FireForm (`OLLAMA_INSTALLABLE_MODELS`) were audited for multilingual instruction-following and JSON extraction capabilities:

| Model Family | Target Languages Tested | Architecture & Pre-training | Native Support Verdict |
| :--- | :--- | :--- | :--- |
| **Qwen 2.5** (`1.5b`, `3b`, `7b`) | English (`en`), Spanish (`es`) | Pretrained on 18T tokens across 29+ languages including English and Spanish. Specialized in structured JSON generation and strict schema constraints. | **Natively Supported** — Follows Spanish system prompts and outputs valid schema JSON without language bleeding. |
| **Llama 3.2** (`3b`) | English (`en`), Spanish (`es`) | Pretrained and instruction-tuned by Meta on 8 core languages (English, German, French, Italian, Portuguese, Hindi, Spanish, Thai). | **Natively Supported** — Accurately handles Spanish incident narratives and maps extracted values into JSON fields. |

### Conclusion
Both available local model families (`qwen2.5` and `llama3.2`) natively support bilingual English/Spanish extraction. No secondary translation proxy or fine-tuning is required.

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
│  - FormFill / AsyncFormFill schema accepts `language`       │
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
- **Schema Key Preservation**: Form field names and schema keys are invariant. Even when filling forms in Spanish, the JSON keys match the PDF widget field names exactly.
- **Value Extraction**: Narrative summaries, incident descriptions, and textual values are extracted in the target language (`en`, `es` or `ca`).
- **Boolean / Checkbox Consistency**: Checkbox rules remain strictly mapped (`Yes` / `Off`) to maintain compatibility with `pypdf` widget appearance states.

### 2.2 Context Adaptation
- **User Profile Context**: When `include_profile_context` is set, the profile is added as the form's preparer (see `docs/PROFILE_CONTEXT.md`). The extra prompt rule and the `<form_preparer>` labels are localized per language in `_PREPARER_TEXT` (`filler.py`): `Name` / `Position/Title`, `Nombre` / `Cargo/Título`, `Nom` / `Càrrec/Títol`.
- **Weather Intelligence**: Hourly weather metrics (temperature, relative humidity, precipitation, wind speed) format with localized units and Spanish/English metric names.
- **Geocoding / ZIP Code**: Nominatim address lookup parses queries in either language, extracting postal codes and place names.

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
4. Add its common words to `_STOPWORDS` in `app/services/form.py`, so they don't show up in Common Terms.
5. Update `contracts/schemas/enums.yaml` and the `language` descriptions in `contracts/schemas/form-record.yaml`.
6. Frontend: add `locales/<lang>.ts`, the language code to `SUPPORTED_LANGUAGES`, and its entries in the language label and date-locale maps.

`tests/test_form_filler.py::test_every_supported_language_has_a_prompt_and_preparer_text` fails if step 2 or 3 is missing, and `tests/test_form_service.py::test_every_supported_language_has_stopwords` if step 4 is.

---

## 5. Community Workflow for Adding a Language

Language support is open to community contributions: FireForm is not limited to
the languages shipped today. This section is the end-to-end process for
proposing, implementing, and reviewing a new language, and for reporting how
well the local models actually cover it. It applies to the languages in the
parent issue and to any future community proposal.

### 5.1 Propose the language first

Open an issue in this repository before writing code, titled
`Add <language> (<code>) language support`, and coordinate on Discord so two
contributors do not duplicate the same language. Include:

- **Language and locale metadata**: language name (in English and in the
  language itself), ISO 639-1 code (for example `fr`), locale code if it
  differs by region (for example `pt-BR` vs `pt-PT`), text direction
  (left-to-right or right-to-left), date and number formats, and the plural
  rules the UI needs.
- **Who it serves**: which fire or emergency departments would use it, so
  reviewers can judge priority and find native-speaker reviewers.
- **Your review path**: whether you are a native or fluent speaker, or who
  will review the strings and test inputs. Machine-translated strings without
  a fluent reviewer are not merged as "supported" (see status levels below).

### 5.2 What a complete contribution contains

A language contribution is complete only when all of these land together;
partial contributions are welcome as drafts, but the language is not listed as
supported until the checklist passes.

**Backend (this repository)**

1. Add the language code to `SupportedLanguage` in
   `app/api/schemas/enums.py`.
2. Add a localized prompt file under
   `app/services/form_filler/prompts/prompt_<lang>.txt`, keeping the same
   12 numbered rules (the profile rule is appended as rule 13). Schema keys
   stay invariant; only extracted values are in the target language.
3. Add the language to `_PREPARER_TEXT` in
   `app/services/form_filler/filler.py` (rule 13 plus the `name` / `position`
   labels).
4. Add its common words to `_STOPWORDS` in `app/services/form.py`, so they do
   not show up in Common Terms.
5. Update `contracts/schemas/enums.yaml` and the `language` descriptions in
   `contracts/schemas/form-record.yaml`.

**Frontend (fireform-frontend repository)**

6. Add `locales/<lang>.ts` with the full UI string set (no missing keys),
   add the code to `SUPPORTED_LANGUAGES`, and add its entries in the language
   label and date-locale maps.
7. Check layout with the longest strings, and right-to-left mirroring if the
   language needs it.

**Representative test inputs (required evidence)**

8. Provide at least three realistic incident narratives in the language,
   covering different incident types (for example structure fire, vehicle
   incident, medical assist), each with the expected extracted values for the
   key fields. Use invented names, addresses, and details only; never paste
   real incident data or personal information into issues, tests, or PRs.
9. Include edge cases the language is known for: accented or non-Latin
   characters, local date/time and address formats, abbreviations used by
   local departments, and numbers written as words if that is common.

### 5.3 Model capability check (required)

Adding UI strings and a prompt is not enough: the local models must actually
handle the language. Run both checks and report the results in the PR, even
when the answer is "partial" or "unsupported". Honest partial coverage is
useful; silently shipping a language the models cannot extract is not.

**Local LLM extraction**

- For each installable model (`OLLAMA_INSTALLABLE_MODELS`), run the
  representative narratives from step 8 through form filling with
  `language: "<code>"` and record: model name and size, whether the output
  was valid schema JSON, whether keys stayed invariant, whether extracted
  values were correct and in the target language (no language bleeding), and
  any fields the model missed or invented.
- Repeat each narrative at least twice; a single lucky run is not evidence.

**Voice transcription**

- Record or synthesize short dictations of the same narratives and run them
  through transcription (Whisper). Record whether the transcript is usable
  as-is, needs light correction, or is unusable, and note systematic errors
  (names, numbers, department abbreviations).

**Reporting partial or unsupported coverage**

Use these status levels, per model and overall, in the PR and in the support
table below:

| Status | Meaning |
| :--- | :--- |
| **Supported** | Extraction returns valid schema JSON with correct values in the language on the representative inputs, and transcription is usable. A fluent speaker has reviewed the strings and inputs. |
| **Partial** | The language works with named limitations, for example one model family extracts correctly and another does not, transcription needs correction, or strings are not yet fluent-reviewed. The limitation must be written down where users and contributors can see it. |
| **Unsupported** | No installable model extracts reliably, or transcription is unusable. The contribution may still land as groundwork (strings, prompt, test inputs) only if maintainers agree, and the language must not be presented to users as supported. |

### 5.4 Support status table

Maintain this table as models and configurations evolve. When a model is
added, removed, or updated, re-run the capability check for each language and
update its row in the same PR. A language whose status drops must be marked
down, not left claiming support it no longer has.

| Language | Code | UI strings | Prompt | LLM extraction | Voice transcription | Fluent review | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| English | `en` | Yes | Yes | Supported (Qwen 2.5, Llama 3.2) | Supported | Yes | **Supported** |
| Spanish | `es` | Yes | Yes | Supported (Qwen 2.5, Llama 3.2) | To re-verify per model | Yes | **Supported** |
| Catalan | `ca` | Yes | Yes | Partial, re-verify per model | To verify | Yes | **Partial** |

New languages add a row here in the PR that introduces them, with the
capability-check evidence linked.

### 5.5 Validation checklist for reviewers

- [ ] Proposal issue exists and a fluent reviewer is identified.
- [ ] Backend steps 1-5 and frontend steps 6-7 are complete, or the missing
      pieces are explicitly listed as follow-ups.
- [ ] Representative narratives and expected values are included, with no
      real personal or incident data.
- [ ] Capability check results are reported per model for extraction and
      transcription, including failures.
- [ ] Support status table row added or updated, with limitations written
      down for anything below **Supported**.
- [ ] Guard tests pass:
      `tests/test_form_filler.py::test_every_supported_language_has_a_prompt_and_preparer_text`
      and `tests/test_form_service.py::test_every_supported_language_has_stopwords`.
- [ ] Full test suite and linter pass (`pytest`, `ruff`).

### 5.6 Registry note

Today the backend language registry is the `SupportedLanguage` enum in
`app/api/schemas/enums.py`: a closed, hard-coded list (`en`, `es`, `ca`), and
the frontend mirrors it in `SUPPORTED_LANGUAGES`. Adding a language therefore
currently requires a code change in both repositories (steps 1 and 6 above),
not just new strings and a prompt.

So that community languages can be accepted without editing a closed list,
the registry should move to a data-driven definition (one entry per language
carrying its code, locale metadata, prompt file, preparer text, stopwords,
and support status), validated at startup and by the guard tests, with the
API accepting any registered code. Until that change lands, treat steps 1
and 6 as the registration step and keep the support table above as the
source of truth for coverage. Maintainers: please confirm whether the
registry change belongs in #823 or a separate issue.
