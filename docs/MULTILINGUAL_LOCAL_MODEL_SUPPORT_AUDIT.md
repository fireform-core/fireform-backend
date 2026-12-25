# Multilingual Local Model Support Audit (Issue #826)

> **Scope & Status Notice:** This document is a documentation-only audit for sub-issue **#826** under parent issue **#821** (*Expand multilingual support across local LLM and voice workflows*). It records empirical measurements, source inspections, and observed failure modes as an evidence base for follow-up engineering work. **It is not an implementation change or a production-readiness certification.**
>
> **Relationship to existing documentation:** This audit supplements [multilingual-support.md](multilingual-support.md) without modifying or replacing it. Where [multilingual-support.md](multilingual-support.md) documents the existing English, Spanish, and Catalan architecture and general pre-training background, this document records reproducible single-case benchmark accuracy, semantic extraction behavior, prompt fallback, PDF rendering behavior, voice sidecar vs. desktop findings, and current frontend UI coverage for **English (`en`)**, **Spanish (`es`)**, **Catalan (`ca`)**, **French (`fr`)**, **Portuguese (`pt`)**, **Mandarin Chinese (`zh`)**, and **Hindi (`hi`)**.

---

## 1. Executive Summary

### What Was Tested
- **Local LLM structured extraction:** Isolated single-document evaluation on `ics_205a_1` across all seven languages (`en`, `es`, `ca`, `fr`, `pt`, Simplified Chinese `zh`, and Hindi `hi`) using local Ollama models **`qwen2.5:1.5b`** (backend default) and **`qwen2.5:3b`** (desktop default / comparison & judge candidate).
- **Prompt & API pipeline inspection:** Verified `SupportedLanguage` validation (`app/api/schemas/enums.py`), prompt/preparer fallback (`app/services/form_filler/filler.py`), analytics stopwords (`app/services/form.py`), and Ollama generation parameters (`app/services/llm/ollama.py`).
- **Voice transcription:** Inspected backend HTTP/local/streaming voice paths (`app/services/whisper.py`, `app/services/whisper_local.py`, `app/api/routes/streaming.py`) and reviewed synthetic 16 kHz WAV experiments against the Docker `Systran/faster-whisper-tiny` sidecar (`hi`, `fr`, `pt`, Simplified `zh`, Traditional `zh`).
- **Frontend localization & propagation:** Incorporated confirmed source findings from `fireform-frontend` on locale dictionaries (`en`, `es`, `ca`), `SUPPORTED_LANGUAGES` selector behavior, `ca-ES` date locale handling, HTTP `language` propagation, and WebSocket parameter behavior.

### Summary of Results & Overall Readiness
- **Schema validity vs. correctness:** Both `qwen2.5:1.5b` and `qwen2.5:3b` returned parseable JSON matching all required schema keys and row structure (`schema_ok=True`) across all 7 languages. However, schema compliance did **not** guarantee semantic correctness — especially for Hindi.
- **`qwen2.5:3b` vs. `qwen2.5:1.5b`:** On `ics_205a_1`, `qwen2.5:3b` substantially outperformed the default `qwen2.5:1.5b` on English (`96.67%` vs. `50.00%`–`60.00%`), Catalan (`80.91%` vs. `34.13%`), Spanish (`74.31%` vs. `44.25%`), and Simplified Chinese semantic row extraction (`54.09%` raw vs. `14.09%` raw). Even on `3b`, notable issues remained in French (DD/MM date swap), Portuguese (misextracted preparer title and dropped radio channels), and Chinese (ISO `YYYY-MM-DD` dates and PDF font-encoding warnings).
- **Hindi (`hi`) extraction failure:** Hindi extraction failed semantically on **both** `qwen2.5:1.5b` (dropped row 6, misextracted `PositionTitle_8`, garbled `"RediRadio 4"`, and copied names/orgs into position cells despite a deceptive `82.94%` automated raw score) and `qwen2.5:3b` (`40.47%` raw, 5 required scalar fields left blank `""`, all 7 positions populated with personal names, and all radio/vehicle info dropped).
- **Overall readiness:** Target expansion languages (`zh`, `hi`, `fr`, `pt`) are **not ready for production rollout**. Hindi LLM extraction is currently **Not supported** on tested models; `fr`, `pt`, `zh` (Simplified), `es`, and `ca` are **Limited** under default `qwen2.5:1.5b` (with `qwen2.5:3b` showing much stronger baseline accuracy on `en`/`ca`/`es` and promising table extraction on `fr`/`zh`). Desktop `faster-whisper-small` transcription remains **unvalidated** locally.

---

## 2. Runtime Model Inventory

### 2.1 Tested Local Models (Cached & Executed)

| Role | Model Identifier | Size | Quantization | Ollama Digest | Status in Audit |
|---|---|---:|---|---|---|
| Extraction (backend default) | `qwen2.5:1.5b` (`qwen2`, `1.5B`) | 986,061,892 bytes | `Q4_K_M` | `65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b` | **Tested** (English baseline + 7-language comparison) |
| Extraction comparison & judge test | `qwen2.5:3b` (`qwen2`, `3.1B`) | 1,929,912,432 bytes | `Q4_K_M` | `357c53fb659c5076de1d65ccb0b397446227b71a42be9d1603d46168015c9e4b` | **Tested** (7-language comparison + judge check on `ics_205a_1`) |
| Voice ASR (Docker sidecar) | `Systran/faster-whisper-tiny` via `fedirz/faster-whisper-server:latest-cpu` | Cached container weights | — | Image `sha256:760e5e43d427dc6cfbbc4731934b908b7de9c7e6d5309c6a1f0c8c923a5b6030` | **Tested** (5 synthetic 16 kHz WAV probes) |

### 2.2 Available / Configured but Untested Models

| Role | Identifier / Location | Configured In | Availability / Audit Status |
|---|---|---|---|
| Cached embedding model | `nomic-embed-text:latest` (`274,302,450` bytes, `F16`, digest `0a109f422b47e3a30ba2b10eca18548e944e8a23073ee3f3e947efcf3c45e59f`) | Local Ollama cache | Cached locally; **not tested** for form-filling extraction |
| Installable Ollama catalogue | `qwen2.5:7b`, `llama3.2:3b` | `DEFAULT_OLLAMA_INSTALLABLE_MODELS` (`app/services/llm/specs.py`) | **Not cached locally / Untested** |
| Default benchmark judge | `qwen3.5:4b` | `benchmark/config.py`, `benchmark/.env.example` | **Not cached locally / Untested** |
| Desktop in-process Whisper | `Systran/faster-whisper-small` (`models/faster-whisper-small/model.bin`) | `app/services/whisper_local.py`, `scripts/fetch_whisper_model.py` | **Not cached locally (`models/` directory absent) / Untested** |

### 2.3 Runtime Versions & Active Configuration
- **Ollama runtime:** `0.40.14` (`http://localhost:11434`)
- **Whisper sidecar health:** `http://localhost:9000/health` → `OK`
- **Backend defaults (`app/core/config.py`):**
  - `LLM_PROVIDER` defaults to `"ollama"`; `OLLAMA_MODEL` defaults to `"qwen2.5:1.5b"`; `OLLAMA_TIMEOUT=300` (Note: `docs/DESKTOP.md` specifies `qwen2.5:3b` as the desktop auto-pulled model).
  - `WHISPER_MODEL` defaults to `"Systran/faster-whisper-tiny"`; `WHISPER_LOCAL` defaults to `false` outside `FIREFORM_DESKTOP` mode and `true` in desktop builds.
- **Ollama request parameters (`app/services/llm/ollama.py`):**
  - Native `/api/generate` endpoint (`stream=False`, `think=False`), schema passed via native `format` parameter.
  - `OPTIONS = {"num_ctx": 32768, "num_predict": 12288, "temperature": 0, "seed": 42, "repeat_penalty": 1.0, "repeat_last_n": 0}`.
- **Base JSON handling (`app/services/llm/base.py`):**
  - `parse_json_object()` verifies that the model returns parseable JSON whose top-level value is a `dict`. It does **not** independently validate every nested schema property, field type, or enum beyond Ollama's `format` constraint.

---

## 3. Reproducible Test Methodology

> **Important Reproducibility Disclosure:** The multilingual test harness (`/tmp/fireform_audit_826/run_eval.py`), the translated test corpus (`/tmp/fireform_audit_826/*.txt`), and all raw multilingual outputs (`/tmp/fireform_audit_826/results_*`) were stored outside git under `/tmp/fireform_audit_826/` and are **not committed** to this repository. **This multilingual experiment is therefore not independently reproducible from the repository alone** without recreating the corpus files matching the SHA-256 checksums below. The initial `run.py` baseline run was also executed prior to checking out `feat/826-multilingual-form-filling` (on commit `19118a8107ac7c98b199a42b7159843c7a26939b`, `fix/form-fill-issue-801`, with zero uncommitted changes under `app/`, `benchmark/`, or `requirements.txt`).

### 3.1 Dataset, Languages & Translation Controls
- **Base case:** `ics_205a_1` — *Whispering Pines Derailment Communications List (ICS 205A)*:
  - Narrative: `benchmark/data/narratives/ics_205a_1.txt` (1 incident name, operational period `July 07, 2026 18:00` to `July 08, 2026 06:00`, prepared `July 07, 2026 16:30` by Communications Unit Leader `R. Lee`, IAP `Page 6`, and 7 contact rows with positions, names, phone numbers, radio channels, vehicle call signs `FIRE-CMD-1` / `HZM-01`, and `CP Desk Ext: 104`).
  - Ground truth: `benchmark/data/ground_truth/ics_205a_1.json` (`Signature_10` is excluded from scoring by `_is_ignored_field`).
  - PDF template: `benchmark/data/pdfs/ics_205a.pdf`.
- **Languages evaluated:** English (`en`), Spanish (`es`), Catalan (`ca`), French (`fr`), Portuguese (`pt`), Simplified Chinese (`zh`), Hindi (`hi`).
- **Translation fidelity rules:** All translated narratives preserved proper names (`Chief J. Thomas`, `S. Albright`, `D. Miller`, `Captain R. Mendez`, `B. Reynolds`, `Lt. T. Kincaid`, `Marcus Vance`, `R. Lee`), incident title (`Whispering Pines Derailment`), tracking number (`US-EPA-R4-2026-0707`), organization tags (`County Fire`, `State DEQ`, `CSX RP`), call signs (`FIRE-CMD-1`, `HZM-01`), phone numbers, radio channel numbers, page number (`6`), calendar dates (`07`/`08 July 2026`), and 24-hour times (`18:00`, `06:00`, `16:30`). Narrative prose, localized date phrasing, and ICS role titles/contact labels were translated naturally into each target language.

### 3.2 Prompt & Corpus SHA-256 Checksums

**Checked-in prompt files (`app/services/form_filler/prompts/`):**

| File | SHA-256 |
|---|---|
| `prompt_en.txt` | `64158c5a294ca3e4d0882ca87b07cc6ffc7bf9a5a8811cc49e937a18f0af80c9` |
| `prompt_es.txt` | `366b0e6044a11ba3c9e9d5c40dbe9cc567ce6c4e6b5f63d02c269f5addf29480` |
| `prompt_ca.txt` | `d8e1ed2509db5e23819eb4eb04522dc3fd81237392f596cb909f878e8930878` |

**Temporary `/tmp/fireform_audit_826/*.txt` corpus files (uncommitted):**

| File | Size (bytes) | SHA-256 |
|---|---:|---|
| `en.txt` (copy of `ics_205a_1.txt`) | 1,430 | `8241b7919163d46b86c774eef9dbd47746d343d956559416fc57bfad30cc200b` |
| `es.txt` | 1,739 | `281c9fb7b6c381d414bf4a7af6ef34eca25394159abbcc3d44cf9463ded7d69d` |
| `ca.txt` | 1,697 | `4a5fc625e0940c6e690c9cc8ea3e5a5cc42a53e9152cd47cb9275040f3974409` |
| `fr.txt` | 1,655 | `08acd8272107a8d3fa4bfacaee863b438b70cb7b4083affe9cfc9ae4e964dc5b` |
| `pt.txt` | 1,674 | `0581e2ac7334762efe6025ae03d7a0b90ca440bf79889298ab7673756e95a2ff` |
| `zh.txt` | 1,389 | `b971ff060dd9c25dcf65e0af92a52e0356fe0a76a831b53a0fec4f76e67c8359` |
| `hi.txt` | 2,694 | `875b1cc9197cf184c18f25ead43b765a92528e89f42551cf97fc4c5f652cc1fa` |

### 3.3 Evaluation Methodology & Commands Used
- **Isolated English `run.py` baseline:**
  ```zsh
  cd ~/fireform-backend/benchmark
  LLM_PROVIDER=ollama OLLAMA_HOST=http://localhost:11434 OLLAMA_MODEL=qwen2.5:1.5b \
    JUDGE_HOST=http://localhost:11434 JUDGE_MODEL=qwen2.5:3b \
    ../.venv/bin/python run.py -m qwen2.5:1.5b -d ics_205a_1
  ```
  *(Saved raw results under gitignored `benchmark/results/2026-12-26_001621_qwen2.5-1.5b/` before crashing in `review_pdf.py:126`.)*
- **Timed baseline & multilingual evaluation:** Executed `filler.fill(..., language=lang)` followed by `compare.run_compare(..., use_llm_judge=False, tables=out["tables"], groups=out["groups"])` and explicit schema/key inspection via `/tmp/fireform_audit_826/run_eval.py`:
  ```zsh
  cd ~/fireform-backend/benchmark
  PYTHONPATH=..:. LLM_PROVIDER=ollama OLLAMA_HOST=http://localhost:11434 \
    ../.venv/bin/python /tmp/fireform_audit_826/run_eval.py qwen2.5:1.5b es ca
  PYTHONPATH=..:. LLM_PROVIDER=ollama OLLAMA_HOST=http://localhost:11434 \
    ../.venv/bin/python /tmp/fireform_audit_826/run_eval.py qwen2.5:1.5b fr pt zh hi
  PYTHONPATH=..:. LLM_PROVIDER=ollama OLLAMA_HOST=http://localhost:11434 \
    ../.venv/bin/python /tmp/fireform_audit_826/run_eval.py qwen2.5:3b en es ca
  PYTHONPATH=..:. LLM_PROVIDER=ollama OLLAMA_HOST=http://localhost:11434 \
    ../.venv/bin/python /tmp/fireform_audit_826/run_eval.py qwen2.5:3b fr pt zh hi
  ```
- **Prompt/preparer fallback verification:** Verified via `filler.get_base_prompt(code)` and `filler.append_profile_context(..., language=code)` for all 7 codes: `en` uses English, `es` and `ca` load `prompt_es.txt`/`prompt_ca.txt` and localized `_PREPARER_TEXT`, and `zh`/`hi`/`fr`/`pt` all have `uses_en_prompt=True`, `has_preparer=False`, and `uses_en_preparer=True`.
- **Scoring & semantic verification:** Because `compare.py` computes `raw_accuracy` via string equality/token overlap against English `ics_205a_1.json` (and requires exact matches when normalized length ≤ 6 tokens in `accuracy.py`), **every output JSON was inspected field by field** to distinguish harmless language-localized strings (e.g., translated job titles or `"Celular"` vs. `"Cell"`) from genuine semantic omissions, hallucinations, or format violations. Schema validity (`schema_ok`) checked that all 10 top-level `required` keys were present, no unknown keys were added, and every row in `resource_summary_0_table` (`<= 34`) was a `dict` containing all 3 required column keys.

---

## 4. LLM Support Matrix (`ics_205a_1`)

> **Important Scoring Caution:** Do not equate `schema_ok=True` or a high automated `raw` percentage with true semantic comprehension. `ics_205a_1` ground truth expects English strings (`"Operations Section Chief"`, `"Page"` omitted, `MM/DD/YYYY`), so translated Spanish/Catalan/French/Portuguese/Chinese role names reduce automated scores even when extracted faithfully — whereas Hindi on `qwen2.5:1.5b` achieved `82.94%` raw purely from dates, times, and copied English identifiers while misreading nearly all Hindi prose.

| Language | API / Prompt / Preparer | `qwen2.5:1.5b` Raw Acc. (Populated) | `qwen2.5:1.5b` Latency / Schema | `qwen2.5:3b` Raw Acc. (Populated) | `qwen2.5:3b` Latency / Schema | Semantic Extraction Findings | Audit Verdict |
|---|---|---|---|---|---|---|---|
| **English (`en`)** | Enum: `SupportedLanguage.en`<br>Prompt: `prompt_en.txt`<br>Preparer: `en` | **Run 1:** `50.00%` (`50.00%`)<br>**Run 2:** `60.00%` (`60.00%`)<br>*(0 missing, 0 unsup)* | **Run 2:** `13.29s`<br>`schema_ok=True` | **`96.67%`** (`96.67%`)<br>*(0 missing, 0 unsup)* | `38.69s`<br>`schema_ok=True` | `1.5b`: All 7 contact rows (21/21 cells) exact, but ISO dates (`2026-07-07`), `"Page 6"`, non-deterministic `Time From`/`Time To` (`16:30`/`24:00` in Run 1) and `DateTime_9` format drift (`matches_previous_run=False`).<br>`3b`: 100% accurate scalars and rows; only scored `96.67%` instead of `100%` because `3b` formatted names as `"Last, First"` (`"Thomas, Chief J."`) per `Name (Alphabetized)`. | **Supported** *(limited reliability on default `1.5b`)* |
| **Spanish (`es`)** | Enum: `SupportedLanguage.es`<br>Prompt: `prompt_es.txt`<br>Preparer: `es` | `44.25%` (`44.25%`)<br>*(0 missing, 0 unsup)* | `20.61s`<br>`schema_ok=True` | `74.31%` (`74.31%`)<br>*(0 missing, 0 unsup)* | `43.40s`<br>`schema_ok=True` | `1.5b`: Dropped `(County Fire)`, `(State DEQ)`, `(CSX RP)` in rows 1–3 and `Vehículo: FIRE-CMD-1` in row 1; appended times to `Date From`/`To`; picked prep time `16:30` for `Time From`; verbose `IAP Page_5`.<br>`3b`: Fixed dates/times (`MM/DD/YYYY`, `18:00`–`06:00`), restored all org tags & `FIRE-CMD-1`, only returned `"Página 6"` for page and Spanish role strings. | **Limited** *(on default `1.5b`; `3b` semantically accurate)* |
| **Catalan (`ca`)** | Enum: `SupportedLanguage.ca`<br>Prompt: `prompt_ca.txt`<br>Preparer: `ca` | `34.13%` (`34.13%`)<br>*(0 missing, 0 unsup)* | `25.12s`<br>`schema_ok=True` | `80.91%` (`80.91%`)<br>*(0 missing, 0 unsup)* | `44.45s`<br>`schema_ok=True` | `1.5b`: Appended `(ICS 205A)` to incident name; dropped org tags & `Vehicle: FIRE-CMD-1`; flipped `Date To` to DD/MM (`08/07/2026`); picked `16:30` for `Date From`/`Time From`; verbose `IAP Page_5`.<br>`3b`: Fixed incident name, dates (`07/07/2026`–`07/08/2026`), times (`18:00`–`06:00`), `IAP Page_5="6"`, org tags, and `FIRE-CMD-1`. | **Limited** *(on default `1.5b`; `3b` semantically accurate)* |
| **French (`fr`)** | Enum: None (`422` via API)<br>Prompt: fallback → `en`<br>Preparer: fallback → `en` | `64.18%` (`64.18%`)<br>*(0 missing, 0 unsup)* | `19.33s`<br>`schema_ok=True` | `74.18%` (`74.18%`)<br>*(0 missing, 0 unsup)* | `33.06s`<br>`schema_ok=True` | `1.5b`: Preserved all 7 rows **including** org tags and `FIRE-CMD-1`; errors limited to `Time From="16:30"` and `IAP Page_5="Page 6"`.<br>`3b`: Fixed `Time From="18:00"` and `IAP Page_5="6"`, **but** flipped `Date To` to DD/MM (`"08/07/2026"`) and translated `PositionTitle_8` to English (`"Chief of Communications"`). | **Limited** |
| **Portuguese (`pt`)** | Enum: None (`422` via API)<br>Prompt: fallback → `en`<br>Preparer: fallback → `en` | `64.07%` (`64.07%`)<br>*(0 missing, 0 unsup)* | `17.88s`<br>`schema_ok=True` | `84.07%` (`84.07%`)<br>*(0 missing, 0 unsup)* | `31.70s`<br>`schema_ok=True` | `1.5b`: Extracted all 7 rows, `FIRE-CMD-1`, `PositionTitle_8`, and `MM/DD/YYYY` dates; dropped `(County Fire)`/`(State DEQ)`/`(CSX RP)`, missed `Time From="16:30"`, verbose `IAP Page_5`.<br>`3b`: Fixed `Time From="18:00"`, `IAP Page_5="6"`, and org tags, **but** misextracted `PositionTitle_8` as `"County Fire Chief"` and dropped `Rádio Canal 1` on rows 2–3. | **Limited** |
| **Simplified Chinese (`zh`)** | Enum: None (`422` via API)<br>Prompt: fallback → `en`<br>Preparer: fallback → `en` | `14.09%` (`14.09%`)<br>*(0 missing, 0 unsup)* | `15.26s`<br>`schema_ok=True` | `54.09%` (`54.09%`)<br>*(0 missing, 0 unsup)* | `40.28s`<br>`schema_ok=True` | `1.5b`: Hallucinated `Time To="20:00"` (instead of `06:00`), wrong `Time From="16:30"`, Chinese date strings (`2026年7月7日 18:00`), dropped org tags, `"第 6 页"`.<br>`3b`: Cleanly fixed `1 Incident Name_9`, `Time From`/`Time To` (`18:00`–`06:00`), `IAP Page_5="6"`, and all 7 rows with org tags/vehicles; still emitted ISO dates (`2026-07-07`). Both models triggered `pypdf` font-encoding warnings on Chinese PDF values. | **Limited** |
| **Hindi (`hi`)** | Enum: None (`422` via API)<br>Prompt: fallback → `en`<br>Preparer: fallback → `en` | `82.94%` (**deceptive**, `82.94%`)<br>*(3 missing, 0 unsup)* | `16.15s`<br>`schema_ok=True` | `40.47%` (`40.47%`)<br>*(5 missing, 0 unsup)* | `44.38s`<br>`schema_ok=True` | `1.5b`: Dropped row 6 completely (`Lt. T. Kincaid`, `HZM-01`), put `"Chief J. Thomas"` in `PositionTitle_8`, wrote `"County Fire"`/`"State DEQ"`/`"CSX RP"` or person names into `Incident_Assigned_Position`, garbled `"RediRadio 4"` and added non-existent channel 4 to Row 3.<br>`3b`: Left **5 required scalars blank `""`**, copied person names into all 7 `Incident_Assigned_Position` fields, and dropped every radio channel, vehicle call sign, and `CP Ext: 104`. | **Not supported** |

---

## 5. Voice Transcription Support Matrix

### Pipeline Inspection Facts
- **Docker HTTP (`app/services/whisper.py`):** Posts to `/asr` or `/v1/audio/transcriptions` using `WHISPER_MODEL=Systran/faster-whisper-tiny`; the OpenAI-compatible v1 payload (`{"model": WHISPER_MODEL, "response_format": "json"}`) does **not** pass a `language` parameter, relying on automatic detection.
- **Desktop local (`app/services/whisper_local.py`):** Configures `faster-whisper-small` (`compute_type="int8"`, `beam_size=1`, `condition_on_previous_text=False`) without passing a `language` argument. Desktop weights (`models/faster-whisper-small/`) were **not present** in the audit environment, so desktop transcription quality is **not validated**.
- **WebSocket streaming (`app/api/routes/streaming.py` & frontend `hooks.ts`):** Although the backend WebSocket docstring mentions `?translate=true&language=auto`, the frontend call does not pass a selected `language` parameter, and `_transcribe_locally()` relies on `StreamingTranscriber` auto-detection.

### Synthetic Docker `Systran/faster-whisper-tiny` Experiment Results

Short synthetic 16 kHz WAV clips generated with one macOS system voice per locale were submitted to `http://localhost:9000` (`fedirz/faster-whisper-server:latest-cpu`, `Systran/faster-whisper-tiny`). Real-speaker, noisy, accented, and long-form speech were **not** tested.

| Language | Auto-Detection (Docker `tiny`) | Forced `language` (Docker `tiny`) | Observed Output Quality | Desktop (`small`) | Classification |
|---|---|---|---|---|---|
| **Hindi (`hi`)** | Recognized speech, returned **Latin-script text** and mistranslated part of the sentence | Not separately reported | Incorrect script (Romanized instead of Devanagari) and partial mistranslation | Weights absent / **Not validated** | **Limited** |
| **French (`fr`)** | Produced transcription errors | `language=fr` improved accuracy, errors still remained | Unreliable auto-detection on `tiny`; forced `fr` still showed errors | Weights absent / **Not validated** | **Limited** |
| **Portuguese (`pt`)** | Mostly accurate on sample (slight name error) | Not separately tested | Single short synthetic sample mostly accurate, minor proper-name error | Weights absent / **Not validated** | **Limited** *(single synthetic sample is not proof of general quality)* |
| **Simplified Chinese (`zh`)** | Chinese script recognized, several word inaccuracies | Not separately tested | Multiple inaccurate words on `tiny` | Weights absent / **Not validated** | **Limited** |
| **Traditional Chinese (`zh`)** | Chinese script recognized with errors and **script-mixing** | Not separately tested | Character errors and Simplified/Traditional mixing; shares `zh` code | Weights absent / **Not validated** | **Limited** *(independent script support not established)* |
| **English / Spanish / Catalan (`en`/`es`/`ca`)** | Not in this synthetic batch | Not tested | — | Weights absent / **Not validated** | **Not evaluated** in this batch |

---

## 6. Current UI Localization Matrix (`fireform-frontend`)

Based on the current `fireform-frontend` source inspection:
- **Supported locales:** **`en`**, **`es`**, and **`ca`** all have locale dictionaries and are selectable in the UI.
- **Language selector:** Uses `SUPPORTED_LANGUAGES` to render language options and persists selection.
- **Catalan date formatting:** Uses locale **`ca-ES`**.
- **Missing locales:** French (`fr`), Portuguese (`pt`), Hindi (`hi`), and Chinese (`zh`) UI localization dictionaries and selector options are **not present** in the inspected frontend source.
- **Backend propagation gap:** Form fill requests pass the selected UI `language`, whereas the frontend WebSocket transcription call does **not** pass a selected `language` parameter.

| Language | Locale Dictionary | UI Selector (`SUPPORTED_LANGUAGES`) | Date Formatting Locale | Voice WebSocket Propagation | UI Localization Status |
|---|---|---|---|---|---|
| **English (`en`)** | Present | Selectable | Configured (default) | No `language` param passed | **Supported** |
| **Spanish (`es`)** | Present | Selectable | Configured | No `language` param passed | **Supported** |
| **Catalan (`ca`)** | Present | Selectable | Configured (`ca-ES`) | No `language` param passed | **Supported** |
| **French (`fr`)** | Absent | Not selectable | Not configured | No `language` param passed | **Not supported** |
| **Portuguese (`pt`)** | Absent | Not selectable | Not configured | No `language` param passed | **Not supported** |
| **Mandarin Chinese (`zh`)** | Absent | Not selectable | Not configured | No `language` param passed | **Not supported** |
| **Hindi (`hi`)** | Absent | Not selectable | Not configured | No `language` param passed | **Not supported** |

---

## 7. Chinese Script Assumptions

- **Single shared code (`zh`):** In the inspected Whisper sidecar interface, backend language patterns (`prompt_{language}.txt`), and documentation, `zh` does not differentiate between **Simplified Chinese (`zh-Hans`)** and **Traditional Chinese (`zh-Hant`)**.
- **Observed Whisper script-mixing:** Submitting a synthetic Traditional Chinese voice sample to `Systran/faster-whisper-tiny` under `zh` resulted in errors and character script-mixing. Passing `zh` alone neither informs Whisper nor downstream LLM prompts which character set the user expects.
- **Asymmetric LLM test coverage:** LLM extraction in this audit tested Simplified Chinese (`zh.txt`) only; Traditional Chinese (`zh-Hant`) narratives were not evaluated for schema extraction accuracy or prompt adherence.
- **PDF script persistence vs. rendering:** Although `pypdf` stored UTF Chinese characters in `/V` for Simplified Chinese (`zh.pdf`), both `1.5b` and `3b` triggered font-encoding warnings indicating non-Latin characters are unsupported by the template font encoding. Separate evaluation of `zh-Hans` vs. `zh-Hant` is required before enabling Chinese end-to-end.

---

## 8. Hardware and Resource Requirements

### Measured Audit Environment (Facts Only)
- **Host OS & architecture:** `macOS-27.2.1-arm64-arm-64bit`
- **Python runtime:** `3.12.16` (`.venv`)
- **Ollama runtime:** `0.40.14`
- **Docker memory available:** approximately `7.75 GiB`
- **Tested Qwen model weight sizes (disk / Q4_K_M):**
  - `qwen2.5:1.5b`: `986,061,892` bytes (~`0.92 GiB`) — observed single-doc `ics_205a_1` extraction wall time: `13.29s` (`en`) to `25.12s` (`ca`).
  - `qwen2.5:3b`: `1,929,912,432` bytes (~`1.80 GiB`) — observed single-doc `ics_205a_1` extraction wall time: `31.70s` (`pt`) to `44.45s` (`ca`); `qwen2.5:3b` judge call took `6.54s` (`total_duration: 6,540,191,169 ns`, `eval_duration: 5,912,141,000 ns`).
- **Whisper configuration:** Docker CPU `Systran/faster-whisper-tiny` (`fedirz/faster-whisper-server:latest-cpu`); desktop `faster-whisper-small` (`device="cpu"`, `compute_type="int8"`) was not present or timed.

### Provisional Sizing Note
No minimum CPU, system RAM, GPU, or VRAM thresholds were established by this audit. Any resource guidance for larger candidate models (`qwen2.5:7b`, `llama3.2:3b`, `qwen3.5:4b`, or desktop `faster-whisper-small`) is **provisional** and requires dedicated memory/latency benchmarking.

---

## 9. Limitations and Failure Examples

1. **Hindi extraction failures (`qwen2.5:1.5b` & `qwen2.5:3b`):**
   - On `1.5b`, row 6 (`Lt. T. Kincaid`, Hazmat Branch Director, `HZM-01`) was omitted completely (`missing=3`), `PositionTitle_8` became `"Chief J. Thomas"`, and `"रेडियो चैनल"` was garbled into `"RediRadio 1"` / `"RediRadio 4"` (even fabricating channel 4 on row 3).
   - On `3b`, `1 Incident Name_9`, `Date To`, `Time From`, `Time To`, and `PositionTitle_8` were all returned as `""` (`missing=5`), every row's `Incident_Assigned_Position` contained the person's name instead of their role, and all radio channels and call signs disappeared.
2. **Small-model non-determinism & weaker extraction (`qwen2.5:1.5b`):**
   - Two identical English runs at `temperature=0, seed=42` diverged (`matches_previous_run=False`), scoring `50.00%` (wrong `Time From="16:30"`, hallucinated `Time To="24:00"`, right `DateTime_9="07/07/2026 16:30"`) vs. `60.00%` (right `Time From`/`Time To`, wrong ISO `DateTime_9="2026-07-07 16:30"`).
   - Across `es`/`ca`/`zh`, `1.5b` dropped `(County Fire)`, `(State DEQ)`, `(CSX RP)`, and `FIRE-CMD-1` (in `es`/`ca`), and hallucinated `Time To="20:00"` in `zh`.
3. **Date/time and contact metadata errors across Latin & CJK runs:**
   - Rule 5 requires `MM/DD/YYYY`, yet `en` (`1.5b`) and `zh` (`3b`) emitted ISO `YYYY-MM-DD`, while `ca` (`1.5b`) and `fr` (`3b`) swapped day/month on `Date To` (`"08/07/2026"` instead of `"07/08/2026"`).
   - `pt` on `3b` misidentified `PositionTitle_8` as `"County Fire Chief"` and dropped `Rádio Canal 1` on rows 2–3.
4. **Chinese PDF font-encoding warnings (`pypdf`):**
   - Writing Chinese extraction outputs into `ics_205a.pdf` emitted 15–20 warnings: `Text string '...' contains characters not supported by font encoding. This may result in text corruption. Consider calling writer.update_page_form_field_values with auto_regenerate=True.`
   - Although `PdfReader` read the raw Unicode string back from `/V` (`'通信部门负责人'`), glyph support inside legacy PDF form appearance fonts is not guaranteed.
5. **Missing desktop Whisper weights:**
   - `models/faster-whisper-small` did not exist locally (`whisper_local.is_available()` would return `False`), preventing desktop ASR validation.
6. **Missing `language` parameter in voice paths:**
   - `call_whisper_asr()` (`/v1/audio/transcriptions`), `whisper_local._segments()`, and the frontend WebSocket caller rely on Whisper auto-detection rather than passing the user's chosen `language`.
7. **Benchmark `review_pdf.py` crash under `pypdf 7.4.2`:**
   - `benchmark/review_pdf.py:126` calls `document.compress_identical_objects(remove_identicals=True, remove_orphans=True)`, raising `pypdf.errors.DeprecationError: remove_identicals is deprecated and was removed in pypdf 7.0.0. Use remove_duplicates instead.`
   - This aborted `run.py` on `ics_205a_1` before writing `summary.csv`, `wrong_fields.txt`, `run_info.json`, and `review.pdf`.
8. **LLM judge ID corruption with `qwen2.5:3b`:**
   - In `benchmark/llm_judge.py`, `qwen2.5:3b` responded in `6.54s` with valid JSON, **but dropped the required `"field-"` prefix on all 5 candidate IDs** (`"/Date From"`, etc.) and **truncated `"/IAP Page_5"` to `"/IAP Page_"`**, causing exact ID matching to drop all decisions (`"Judge returned no valid decisions"`).
9. **Single-form-only multilingual evaluation:**
   - Only `ics_205a_1` (text inputs + one contact table, zero checkboxes/radios) was translated and evaluated; the remaining 10 PDF templates and 55 benchmark cases remain untested multilingually.
10. **No visual validation of Chinese PDF output:**
    - `zh.pdf` was checked structurally via `PdfReader` `/V` field values only; rendered appearance in PDF viewers (Preview, Acrobat, Chrome, Electron) was not visually verified.

---

## 10. Recommended Configurations & Next Steps for #821

### Conservative Guidance
- **Provisional extraction baseline:** Treat **`qwen2.5:3b`** as a better **provisional** baseline than `qwen2.5:1.5b` for `en`, `es`, and `ca` (and as a stronger starting point for `fr`/`pt`/`zh`), **not** as universally production-ready without prompt localization, date normalization checks, and broader multi-form testing.
- **Do not claim Hindi support:** Neither `qwen2.5:1.5b` nor `qwen2.5:3b` reliably extracts Devanagari Hindi incident narratives.
- **Do not claim desktop Whisper multilingual quality is validated:** Desktop `faster-whisper-small` weights were missing and untested.
- **Do not claim Chinese (or Hindi) PDF generation is production-ready:** Visual rendering under existing PDF form fonts is unverified and triggers `pypdf` font-encoding warnings.

### Follow-Up Work Items Under Parent Issue #821

1. **Backend language plumbing & contracts:** Extend `SupportedLanguage` (`app/api/schemas/enums.py`), localized prompts (`prompts/prompt_<lang>.txt`), `_PREPARER_TEXT` (`filler.py`), `_STOPWORDS` (`app/services/form.py` — required by `test_every_supported_language_has_stopwords`), and `contracts/schemas/` only as each language passes validation.
2. **Multi-form extraction evaluation (especially Hindi & larger local models):** Benchmark `qwen2.5:7b` and `llama3.2:3b` (plus prompt localization and explicit `MM/DD/YYYY` few-shot/rule guidance) across diverse ICS templates (including checkboxes, radio buttons, and long narratives), avoiding reliance on English raw match scores alone.
3. **PDF Unicode font & visual rendering validation:** Investigate embedding Unicode-capable fonts / appearance regeneration (`auto_regenerate=True` or PyMuPDF/font substitution) in `filler.py` and visually verify CJK and Devanagari output PDFs across viewers.
4. **Voice language selection & desktop validation:** Fetch `Systran/faster-whisper-small` via `scripts/fetch_whisper_model.py` to benchmark desktop ASR against Docker `tiny` using real/multi-speaker audio, and pass explicit `language` hints across HTTP (`/v1/audio/transcriptions`), desktop `whisper_local.py`, and frontend/backend `/ws/transcribe`.
5. **Simplified / Traditional Chinese script policy:** Decide whether to split `zh-Hans` / `zh-Hant` (or normalize script selection across UI, Whisper, prompts, and PDF rendering) and test Traditional Chinese extraction independently.
6. **Frontend localization expansion:** Add locale dictionaries (`fr`, `pt`, `zh`, `hi` as appropriate), update `SUPPORTED_LANGUAGES` and date-locale maps, and wire selected UI `language` into WebSocket transcription calls.
7. **Benchmark runner & judge reliability fixes (separate PR):** Fix `remove_identicals` → `remove_duplicates` in `benchmark/review_pdf.py:126`, and constrain `benchmark/llm_judge.py` output schema via Ollama `format` JSON Schema (or evaluate with `qwen3.5:4b`).
