# GST Sentinel — Consolidated Test & Validation Summary Report

**Report Date:** November 30, 2026  
**System Scope:** Three-Stage AI-Assisted HSN Classification & Statutory Verification Engine (`src/nlp/`, `src/search/`, `src/ml/`, `backend/`, `static/`)  
**Authoritative Dataset Scope:** Curated 9-Chapter Schedule (`data/raw/Master_copy_hsn.xlsx` — Chapters `19, 39, 61, 62, 73, 84, 85, 87, 94`, `4,851` HSN rows)

---

## 1. Executive Summary

| Validation Track | Execution Date | Scope Covered | Result | Key Precision / Safety Metrics |
|---|---|---|---|---|
| **Full Automated `pytest` Suite** (`reports/pytest_latest_run.log`) | **Nov 30, 2026** *(Live)* | `152` tests across `22` modules (NLP, Retrieval, Evidence, Calibration, Stage-3 Legal Verifier, API & UI) | **152 / 152 Passed (100.0%)** | `0` failed, `0` skipped, `3` non-blocking deprecation/marker warnings (`937.03s`) |
| **Live 9-Chapter Product-Description Validation** (`MASTER_WORKBOOK_27` via `scripts/eval_master_workbook_9ch.py`) | **Nov 30, 2026** *(Live)* | `27` real product descriptions spanning all `9` active chapters (`0` query leakage; `6` zero-HSN-leakage items) | **24 / 24 Predicted Correct (100.0% Hier. Precision)** | `92.59%` Ch Acc, `88.89%` Recall@5, `77.78%` Top-1, `3` Exact 8d Hits (**`0` false exacts**), `3` Safe Abstains |
| **Statutory Master Coverage & Data Audit** (`reports/phase1_statutory_master_coverage_report.md`) | **Nov 26, 2026** | All `4,851` rows of `Master_copy_hsn.xlsx` (`249` 4d, `698` 6d, `3,904` 8d) | **Verified Clean Structure** | `0` invalid/duplicate codes, `0` missing 4d parents, `28` explicitly flagged incomplete rows |
| **Extended 100-Case Commercial Audit** (`INDEPENDENT_100` in `reports/final_master_workbook_audit_closure_report.md`) | **Nov 22, 2026** *(Closure Audit)* | `100` independently authored commercial product descriptions across Chapters `39, 61, 62, 73, 84, 85, 87, 94` | **89 / 89 Covered Verified Cases Correct (100.0%)** | `92.00%` Recall@All, `15` Exact 8d Hits (**`0` false exacts**), `0/96` false parents on verified cases |

---

## 2. How Testing & Validations Were Framed

The testing and validation framework was structured around **statutory safety, zero hardcoding, zero data leakage, and hierarchical precision** rather than forcing an unverified 8-digit guess on incomplete product inputs:

1. **Three-Layer Validation Architecture**
   * **Layer 1 — Statutory Master & Schema Integrity (`Phase 1`):** Validates that every 4-digit heading, 6-digit subheading, and 8-digit tariff item loaded from `Master_copy_hsn.xlsx` is deduplicated, format-valid, and parent-consistent, while explicitly flagging missing or 255-character-truncated descriptions instead of silently fabricating records.
   * **Layer 2 — Component, Guardrail & End-to-End Integration (`pytest`, 152 tests):** Tests every pipeline stage independently and end-to-end:
     * **Zero-Hardcoding Compliance:** Automated AST/source-code scans (`test_zero_tariff_code_policy`, `test_no_hardcoded_hsn_mappings_in_stage1_or_stage2`, `test_no_hardcoded_hsn_literals_in_hierarchy_intelligence`, `test_no_hardcoded_material_multipliers_in_source`) verify that source modules contain no hardcoded product-to-HSN lookup tables.
     * **Stage 1 (Product Intent Extraction):** Verifies Qwen2.5 + structured grounding drops fictional terms, extracts primary head noun vs. material/construction/parts roles, handles out-of-schedule materials, and never turns negated clauses (`"not containing ..."`, `"other than ..."`) into positive attributes.
     * **Stage 2 (Hybrid Retrieval & Cross-Encoder Reranking):** Verifies dense + sparse retrieval across dynamic chapter indexes, Cross-Encoder scoring (`FP32` and `INT8` parity), and multi-candidate consolidation without truncating valid leaf candidates.
     * **Stage 3 (Statutory Verification & Calibration):** Verifies hierarchical inheritance, GIR/legal-note conditional checks, confidence calibration (`temperature` / `Platt`), ambiguity question generation, human-feedback verification gates, FastAPI routes, and the 3-screen sequential UI workflow.
   * **Layer 3 — Commercial Product-Description Benchmarks (Black-Box Classification):** Evaluates uncached commercial product queries (never seen in `train`/`val`) end-to-end against expected statutory 8-digit HSNs.

2. **How Outcomes Are Scored (Pass vs. Safe Abstain vs. Failure)**
   * **PASS (`TARIFF_ITEM_8DIGIT` / `EXACT_HSN`):** Emits the exact 8-digit HSN code only when leaf evidence and calibrated confidence uniquely justify it. Must match the ground-truth 8-digit HSN (`false_exact_count = 0`).
   * **PASS (`SUBHEADING_6DIGIT` / `HEADING_4DIGIT` / `CHAPTER_2DIGIT`):** When multiple statutory 8-digit siblings match the product description and a distinguishing attribute (e.g., specific grade, power rating, weight, retail/bulk form) is unstated in the input, the engine safely stops at the deepest verified parent code (`expected_hsn.startswith(predicted_hsn)`) and prompts the user with targeted clarifying questions.
   * **SAFE ABSTAIN (`UNRESOLVED`):** When statutory evidence is split, recalled leaves conflict, or statutory cues are absent, the engine refuses to guess rather than risking an incorrect tax classification.
   * **FAILURE / REGRESSION / MISMATCH:** Any wrong exact/parent code, Stage-2 retrieval miss (`MISS`), LLM parse failure, benchmark label mismatch, or automated `pytest` / ROC-AUC regression triggers the structured handling and rectification workflow detailed below.

---

## 3. How PASSED vs. FAILED / UNRESOLVED Cases Are Handled & Rectified

This project enforces strict separation between **passing outputs**, **runtime safety fallbacks**, and **engineering root-cause rectification** — hardcoded HSN patches or unverified shortcuts are prohibited by automated tests.

### A. Handling When Validations PASS

| Pass Scenario | Runtime / System Action | Governance & Release Action |
|---|---|---|
| **Exact 8-Digit Pass (`EXACT_HSN`)** | Verified against `Master_copy_hsn.xlsx` hierarchy and Stage-3 GST rate lookup; displays the 8-digit tariff code, statutory trail, and GST rate with calibrated exact confidence. | Logged as verified baseline behavior (`0` false exacts allowed across all benchmark suites). |
| **Safe Parent Pass (`6d` / `4d` / `2d` + Clarify)** | Locks only the statutorily consistent parent prefix (`6d`, `4d`, or `2d`), renders competing leaves transparently, and triggers targeted Stage-2/Stage-3 clarifying questions to narrow down to 8 digits. | Counted as `hierarchical_correct = True` only when `expected_hsn.startswith(predicted_hsn)` and `false_parent = False`. |
| **Automated Suite & Retraining Gate Pass** | All `152 / 152` `pytest` checks must pass with `0` failures; in `FeedbackCollector.run_retraining_lifecycle()`, a retrained reranker is marked `PROMOTED` (`registry.promote()`) **only** when held-out `test_roc_auc` improves over the active production model. | Approved build / model version becomes eligible for release promotion. |

### B. Handling When Something FAILS, Regresses, or Abstains (Runtime & Governance Controls)

1. **Confidence / Evidence Failure at Runtime (`UNRESOLVED` Safe Abstention):** When evidence across headings conflicts or leaf evidence is insufficient, `MultiCandidateEngine` emits `UNRESOLVED` (`final_hsn = None`) instead of forcing a potentially illegal tax code.
2. **Stage-1 LLM Parse / Timeout Failure:** Tested via `test_phase16_task1_malformed_json_retry_and_rule_based_fallback` — if the LLM returns malformed JSON, Stage 1 automatically retries and falls back to deterministic rule-based attribute extraction without crashing.
3. **Out-of-Schedule Product Failure:** `StatutoryMasterIndex.compare_active_vs_statutory()` checks inactive statutory chapters and flags `is_out_of_schedule = True` when a commodity belongs outside the active 9-chapter schedule (e.g., Coffee Beans Ch `09` or Bath Towel Ch `63`), preventing active chapters from falsely absorbing it.
4. **Customer / User Disagreement (`PENDING_EXPERT_REVIEW` Quarantine):** When an end user flags a wrong classification, `FeedbackCollector.record_pending_feedback()` isolates it in a pending queue and **blocks** retraining (`ValueError` on unverified feedback) until a qualified GST/CA reviewer verifies both incorrect and correct statutory rows (`approve_pending_feedback()` / `confirm_expert_correction()`), generating paired `SAME_PRODUCT` (`1`) and `RELATED_PRODUCT` (`0`) examples.
5. **Model Retraining Regression Block (`REJECTED_REGRESSION`):** If a newly trained candidate scores lower than the active model on verified evaluation metrics (e.g., `0.89` vs `0.92` ROC-AUC), `run_retraining_lifecycle()` automatically aborts promotion (`promoted = False`, `registry.promote` never called).
6. **Dataset Incompleteness (`Master_copy_hsn.xlsx`):** Missing (`1` row) or 255-character-truncated (`27` rows) statutory descriptions are flagged explicitly during Phase-1 enrichment instead of fabricating tariff text.

### C. Actual Failures Observed During Testing & How Each Was Rectified

| # | Defect / Failure Observed | Root Cause Identified | How It Was Rectified (Zero-Hardcoding) | Verified Post-Fix Result |
|---:|---|---|---|---|
| **1** | **Negative Query Clause Regression** (`eval_unseen_cross_chapter.py` dropped `90.91% -> 79.55%` across 6 cases) | `_split_top_level_clauses` in `product_intent_analyzer.py` parsed `"NOT CONTAINING ..."` / `"OTHER THAN ..."` as positive attributes, causing self-contradiction. | Fixed clause splitting in `src/nlp/product_intent_analyzer.py` & exclusion tokenization in `src/ml/candidate_evidence_evaluator.py`; added dedicated unit regression tests. | All `6/6` cases recovered (`95.45%` Ch, `88.64%` Recall, `77.27%` Top-1, `0` false exacts). |
| **2** | **False Parent on Knitted Wool Cardigan (`#22`: `61101120` -> `610431`)** | `superseded_set` cleanup removed statutory winner `61101110` from active leaves while leaving off-heading `61043100`. | Preserved `winner_cand` alongside `non_sup` in `src/ml/multi_candidate_engine.py`. | Eliminated false parent errors (`0/96` on verified `INDEPENDENT_100`; `0/27` on `MASTER_WORKBOOK_27`). |
| **3** | **False Exact on Vacuum Cleaner (`#73`: `85086000` vs `85091000`)** | Rescued competing heading candidates were not checked before locking `EXACT_HSN`. | Added competing rescued-heading compatibility check in `multi_candidate_engine.py` routing `#73` to `MULTIPLE_CANDIDATES`. | False exact 8-digit predictions reduced to **`0`** across all benchmark suites. |
| **4** | **Unnecessary `UNRESOLVED` Abstentions (`16 -> 8` cases in `INDEPENDENT_100`)** | Empty `active_cons` ignored unanimous `RELATED_PRODUCT` / rescued primary-head agreement (`#27, #32, #44, #58, #72, #73, #94, #97`), and rescue loop failed to refresh `qualifying_h4s` (`#57`). | Added calibrated (`>=0.70`) unanimous primary-head consensus and updated `qualifying_h4s` inside the selective rescue loop. | Hierarchical coverage increased `+8.00 pp` (`84.0% -> 92.0%`) with `100%` verified parent precision. |
| **5** | **4 Ground-Truth Label Errors in Legacy Benchmark (`#61, #67, #79, #80`)** | Direct audit against `Master_copy_hsn.xlsx` proved the legacy test labels did not match statutory text (e.g., `#61` `84198970` semiconductor deposition vs statutory autoclave `84192010`). | Preserved original labels untouched (**no code hacks**); documented as `LABEL_MISMATCH` in traceable inventory (`scripts/build_master_workbook_inventory.py`). | `89/89 (100.0%)` precision verified cleanly on all `96` statutorily valid cases. |
| **6** | **3 Remaining `UNRESOLVED` Cases in Live 9-Ch Run (`#21` `85334030`, `#22` `87011000`, `#23` `87012090`)** | Cross-chapter implement vs. tractor overlap (`#22`: Ch `84` vs `87`), split numeric qualifier evidence (`#23`: `>1800cc`), and sparse leaf tie (`#21`). | Safely abstained (`0` wrong guesses). Pending rectification path: targeted user clarification prompts, CA-verified feedback pairs via `FeedbackCollector`, and ingesting remaining Section/Chapter legal notes (`Ch 19, 39, 73, 84`). | Safe `0`-error behavior maintained; clear non-hardcoded remediation path defined. |

---

## 4. Automated `pytest` Suite Results (Live Run: Nov 30, 2026)

* **Command:** `.\venv\Scripts\pytest.exe -v --tb=short`
* **Summary:** **`152 passed, 0 failed, 0 skipped`** (`3` non-blocking warnings: 2 FastAPI `on_event` deprecation notices, 1 custom `@pytest.mark.slow` registration notice) in **`937.03s` (`15m 37s`)**.
* **Raw Log:** `reports/pytest_latest_run.log`

| # | Test Module (`tests/`) | Cases | Passed | What It Validates |
|---|---|---:|---:|---|
| 1 | `test_article_identity_compatibility.py` | 7 | 7 | Head-noun identity vs. modifier overlap, cross-chapter separation, parts role alignment, parent inheritance |
| 2 | `test_banner_logic.py` | 3 | 3 | Multi-chapter vs. same-chapter clarification banner consistency |
| 3 | `test_candidate_evidence_evaluator.py` | 15 | 15 | Leaf evidence evaluation, unstated attributes, exclusion parsing, parts vs. complete article protection |
| 4 | `test_confidence_calibrator.py` | 4 | 4 | Temperature/Platt calibration, ECE improvement, chapter vs. HSN sibling tie separation, thresholds |
| 5 | `test_feedback_and_statutory.py` | 4 | 4 | Pending vs. verified human feedback separation, out-of-schedule detection, safe model promotion gates |
| 6 | `test_final_closure_accuracy.py` | 6 | 6 | Apparatus stemming, leaf material priority, unplasticised/hyphen exclusions, parts heading alignment |
| 7 | `test_full_system_verification.py` | 4 | 4 | FastAPI homepage, route hygiene, empty-input validation, sequential API step endpoints |
| 8 | `test_generic_material_routing.py` | 4 | 4 | Zero hardcoded material multipliers; material-driven Ch `73`/`39` vs. ambiguous routing |
| 9 | `test_hierarchy_intelligence.py` | 5 | 5 | Zero hardcoded HSN literals, statutory exclusion parsing, qualifying leaf derivation from master |
| 10 | `test_intent_extractor.py` | 16 | 16 | Zero tariff policy, strict schema rejection, unstated attributes, Qwen2.5 uncached pipeline, malformed-JSON retry |
| 11 | `test_model_registry_and_eval.py` | 2 | 2 | Model artifact registration, comparison, threshold calibration, and promotion lifecycle |
| 12 | `test_multi_candidate_engine.py` | 10 | 10 | `>100` candidate pagination, incomplete discovery honesty, progressive clarification, parent-never-exact rule |
| 13 | `test_no_legacy_chapters.py` | 8 | 8 | Strict 9-chapter schedule alignment (`19, 39, 61, 62, 73, 84, 85, 87, 94`) & out-of-schedule abstention |
| 14 | `test_phase4_retrieval_and_ch98.py` | 4 | 4 | Special regime Ch `98` gate, permissive material headings, Ch `85` leaf-first hybrid retrieval |
| 15 | `test_phase5_performance.py` | 1 | 1 | Cross-Encoder CPU `INT8` quantization parity against `FP32` |
| 16 | `test_product_tariff_reranker.py` | 5 | 5 | Sigmoid calibration bounds, tariff context formatting, Cross-Encoder rerank ordering, tariff tier classification |
| 17 | `test_relevance_and_ambiguity.py` | 9 | 9 | Genuine vs. false ambiguity separation, 4-class relevance labels, numeric constraints, sibling safety |
| 18 | `test_stage1_product_intent.py` | 7 | 7 | Composite product decomposition, entity-relationship graph, multi-noun/parenthesis extraction, UI rendering |
| 19 | `test_stage1_to_stage2_handoff.py` | 26 | 26 | Dynamic catalog loading, 5 canonical products, 11 regression-recovery products, UI handoff & zero-hardcoding |
| 20 | `test_stage3_statutory_verifier.py` | 6 | 6 | Prefix hierarchy checks, GIR applicability, statutory note evaluation, verified GST rate lookup |
| 21 | `test_statutory_master_enrichment.py` | 3 | 3 | Strict 9-chapter master enrichment, hierarchy/residual flags, config-driven explicit incomplete flags |
| 22 | `test_three_screen_workflow_ui.py` | 3 | 3 | 3-screen sequential UI state machine (`static/` & `frontend/`) + end-to-end stainless steel bolt flow |
| **Total** | **22 Test Files** | **152** | **152** | **100.0% Automated Pass Rate (`0` Failed, `0` Skipped)** |

---

## 5. Live 9-Chapter Product-Description Validation (`MASTER_WORKBOOK_27`)

Executed **live on November 30, 2026** via `.\venv\Scripts\python.exe scripts\eval_master_workbook_9ch.py` (saved to `reports/master_workbook_9ch_eval.json`).

### How This Validation Was Framed
* **Balanced Across All 9 Chapters:** Exactly **3 diverse commercial product descriptions per chapter** (`3 × 9 = 27` cases) drawn from `Master_copy_hsn.xlsx` rows across Chapters `19, 39, 61, 62, 73, 84, 85, 87, 94`.
* **Leakage Controls:**
  * `zero_query_leakage_verified = true` — **0 of 27** test product descriptions appear anywhere in training or validation data.
  * **Cases #16–#21** (Chapters `84` & `85`) are **double zero-leakage**: neither the query text nor the target 8-digit HSN code appears in training/validation pairs.
* **Aggregate Metrics (Live Run):**
  * **Chapter Accuracy (Top-1):** **`92.59%`** (`25 / 27`)
  * **Candidate Recall / Recall@5:** **`88.89%`** (`24 / 27`)
  * **Top-1 Exact Candidate Rank (`rank == 1`):** **`77.78%`** (`21 / 27`)
  * **Exact 8-Digit HSN Hits:** **`3`** (`100.0%` precision — **`0` false exact predictions**)
  * **Hierarchical Coverage & Accuracy:** **`88.89%`** (`24 / 27` predicted; **`24 / 24 = 100.0%` hierarchical precision**, **`0` false parent predictions**)
  * **Safe Abstentions (`UNRESOLVED`):** **`3 / 27`** (`#21, #22, #23`)
  * **Latency (CPU, uncached):** Mean **`14,906.6 ms`** (`14.9 s`) | P95 **`19,684.5 ms`** (`19.7 s`)

### Complete Product-by-Product Validation Table (All 27 Cases)

| ID | Ch | Difficulty / Tag | Product Description Tested | Expected HSN | Top-1 Retrieved (Rank) | Prediction Mode & Output | Validation Outcome | Latency (ms) |
|---:|:---:|---|---|---|---|---|---|---:|
| **1** | `19` | `commercial_specific` | malted milk infant food powder in retail tin | `19011010` | `19011010` (#1) | `SUBHEADING_6DIGIT` `190110` (`CHAPTER_ONLY_CLARIFY`) | **PASS** *(Safe 6d + Clarify)* | 12,347.8 |
| **2** | `19` | `processing_modifier` | uncooked dry pasta containing egg semolina | `19021100` | `19021100` (#1) | `HEADING_4DIGIT` `1902` (`CHAPTER_ONLY_CLARIFY`) | **PASS** *(Safe 4d + Clarify)* | 9,429.5 |
| **3** | `19` | `simple` | liquid barley malt extract brewing ingredient | `19019010` | `19019010` (#1) | `SUBHEADING_6DIGIT` `190190` (`CHAPTER_ONLY_CLARIFY`) | **PASS** *(Safe 6d + Clarify)* | 13,291.1 |
| **4** | `39` | `technical_polymer` | linear low density polyethylene plastic pellets primary form | `39011010` | `39011010` (#1) | `HEADING_4DIGIT` `3901` (`CHAPTER_ONLY_CLARIFY`) | **PASS** *(Safe 4d + Clarify)* | 9,539.5 |
| **5** | `39` | `technical_polymer` | low density polyethylene resin granules primary form | `39011020` | `39011010` (#2) | `HEADING_4DIGIT` `3901` (`CHAPTER_ONLY_CLARIFY`) | **PASS** *(Safe 4d + Clarify)* | 9,126.9 |
| **6** | `39` | `material_form` | interlocking poly vinyl chloride rigid conduit pipe | `39172310` | `39172390` (#3) | `SUBHEADING_6DIGIT` `391723` (`CHAPTER_ONLY_CLARIFY`) | **PASS** *(Safe 6d + Clarify)* | 11,518.8 |
| **7** | `61` | `construction_material` | men knitted pure wool warm winter overcoat | `61011010` | `61011010` (#1) | `CHAPTER_2DIGIT` `61` (`MULTIPLE_CANDIDATES`) | **PASS** *(Safe 2d + Clarify)* | 11,072.7 |
| **8** | `61` | `material_specific` | men knitted kashmir goat cashmere luxury coat | `61011020` | `61011020` (#1) | `CHAPTER_2DIGIT` `61` (`MULTIPLE_CANDIDATES`) | **PASS** *(Safe 2d + Clarify)* | 10,868.0 |
| **9** | `61` | `article_material` | knitted cotton yarn gloves for industrial handling | `61169200` | `61169200` (#1) | `HEADING_4DIGIT` `6116` (`CHAPTER_ONLY_CLARIFY`) | **PASS** *(Safe 4d + Clarify)* | 9,046.9 |
| **10** | `62` | `construction_material` | men woven fine animal hair tailored overcoat | `62011100` | `62012010` (#2) | `CHAPTER_2DIGIT` `62` (`MULTIPLE_CANDIDATES`) | **PASS** *(Safe 2d + Clarify)* | 9,393.8 |
| **11** | `62` | `functional_garment` | men woven waterproof cotton rain trench coat | `62011210` | `62011210` (#1) | `HEADING_4DIGIT` `6201` (`CHAPTER_ONLY_CLARIFY`) | **PASS** *(Safe 4d + Clarify)* | 9,537.0 |
| **12** | `62` | `simple` | woven cotton fabric handkerchief pocket square | `62132000` | `62132000` (#1) | `TARIFF_ITEM_8DIGIT` **`62132000`** (`EXACT_HSN`) | **PASS (EXACT 8-DIGIT)** | 9,322.9 |
| **13** | `73` | `structural_industrial` | hot rolled steel sheet piling interlocking structural beam | `73011000` | `73011000` (#1) | `HEADING_4DIGIT` `7301` (`CHAPTER_ONLY_CLARIFY`) | **PASS** *(Safe 4d + Clarify)* | 15,468.6 |
| **14** | `73` | `simple` | perforated slotted mild steel racking angle section | `73012010` | `73012010` (#1) | `TARIFF_ITEM_8DIGIT` **`73012010`** (`EXACT_HSN`) | **PASS (EXACT 8-DIGIT)** | 81,158.9 |
| **15** | `73` | `material_article` | stainless steel twisted wire rope strand cable | `73121030` | `73121030` (#1) | `CHAPTER_2DIGIT` `73` (`MULTIPLE_CANDIDATES`) | **PASS** *(Safe 2d + Clarify)* | 14,926.2 |
| **16** | `84` | `zero_leakage_technical` | highly polished zinc sheet for printing process block making | `84425050` | `84425050` (#1) | `SUBHEADING_6DIGIT` `844250` (`CHAPTER_ONLY_CLARIFY`) | **PASS** *(Safe 6d, 0-Leak HSN)* | 17,893.2 |
| **17** | `84` | `zero_leakage_complete` | rotary gravure printing press industrial machinery | `84431700` | `84431700` (#1) | `HEADING_4DIGIT` `8443` (`CHAPTER_ONLY_CLARIFY`) | **PASS** *(Safe 4d, 0-Leak HSN)* | 18,585.4 |
| **18** | `84` | `zero_leakage_industry` | industrial cotton textile dyeing and bleaching machine | `84514011` | `84451910` (MISS) | `CHAPTER_2DIGIT` `84` (`MULTIPLE_CANDIDATES`) | **PASS** *(Safe Ch `84`, 0-Leak)* | 11,850.6 |
| **19** | `85` | `zero_leakage_technical` | high bit rate digital subscriber line hdsl telecom system | `85175040` | `85175040` (#1) | `HEADING_4DIGIT` `8517` (`CHAPTER_ONLY_CLARIFY`) | **PASS** *(Safe 4d, 0-Leak HSN)* | 20,155.6 |
| **20** | `85` | `zero_leakage_device` | cathode ray tube computer display monitor unit | `85284100` | `85284100` (#1) | `CHAPTER_2DIGIT` `85` (`MULTIPLE_CANDIDATES`) | **PASS** *(Safe Ch `85`, 0-Leak)* | 14,772.5 |
| **21** | `85` | `zero_leakage_component` | negative temperature coefficient thermistor resistor component | `85334030` | `85334030` (#1) | `UNRESOLVED` (`None`, `MULTIPLE_CANDIDATES`) | **SAFE ABSTAIN** *(Top-1 right, withheld decision safely)* | 16,738.1 |
| **22** | `87` | `vehicle_specific` | pedestrian controlled walking agricultural garden tractor | `87011000` | `84321020` (MISS) | `UNRESOLVED` (`None`, `MULTIPLE_CANDIDATES`) | **SAFE ABSTAIN** *(No false tractor/machinery guess)* | 10,869.2 |
| **23** | `87` | `numeric_threshold` | heavy commercial semi trailer road tractor over 1800cc | `87012090` | `None` (MISS) | `UNRESOLVED` (`None`, `INSUFFICIENT_INFORMATION`) | **SAFE ABSTAIN** *(No forced output)* | 12,266.6 |
| **24** | `87` | `simple` | armoured military combat fighting motor vehicle | `87100000` | `87100000` (#1) | `TARIFF_ITEM_8DIGIT` **`87100000`** (`EXACT_HSN`) | **PASS (EXACT 8-DIGIT)** | 10,507.1 |
| **25** | `94` | `intended_use` | passenger seat built for commercial aircraft cabin | `94011000` | `94011000` (#1) | `HEADING_4DIGIT` `9401` (`CHAPTER_ONLY_CLARIFY`) | **PASS** *(Safe 4d + Clarify)* | 11,723.5 |
| **26** | `94` | `intended_use` | ergonomic bucket passenger seat for motor vehicle | `94012000` | `94012000` (#1) | `HEADING_4DIGIT` `9401` (`CHAPTER_ONLY_CLARIFY`) | **PASS** *(Safe 4d + Clarify)* | 9,440.2 |
| **27** | `94` | `functional_feature` | height adjustable revolving office swivel chair seat | `94013000` | `94013000` (#1) | `HEADING_4DIGIT` `9401` (`CHAPTER_ONLY_CLARIFY`) | **PASS** *(Safe 4d + Clarify)* | 11,628.8 |

> **Why `#21`, `#22`, and `#23` Abstained Safely:**  
> * **#21 (`85334030`, NTC Thermistor):** The engine retrieved `85334030` at **Rank #1**, but withheld a confident parent lock due to mixed leaf/evidence support rather than guessing an adjacent resistor item.  
> * **#22 (`87011000`, Walking Garden Tractor):** Semantic similarity with agricultural implements in Chapter `84` (`84321020`) conflicted with Chapter `87` tractor identity, triggering an abstention instead of returning the wrong chapter.  
> * **#23 (`87012090`, Semi-Trailer Road Tractor >1800cc):** Numeric/head qualifiers split candidate evidence (`INSUFFICIENT_INFORMATION`), preventing a false classification.

---

## 6. Extended 100-Case Commercial Benchmark Summary (`INDEPENDENT_100` — Nov 22, 2026 Audit)

To validate generalization at larger scale across commercial phrasing, `100` independently authored product descriptions were evaluated in the **Nov 22, 2026 audit closure** (`reports/final_master_workbook_audit_closure_report.md`, `reports/final_100_hierarchical_validation.json`).

### Chapter-Wise Summary (`INDEPENDENT_100` — 100 Cases)

| Chapter | Commodity Domain | Cases | Top-1 Ch Hit | Recall@All | Exact 8d Hits | Hierarchical Preds Correct / Covered |
|:---:|---|---:|---:|---:|---:|---:|
| `39` | Plastics & articles thereof | 18 | 18/18 (100.0%) | 17/18 | 2 | **16 / 16** (`0` false) |
| `61` | Knitted/crocheted apparel | 8 | 8/8 (100.0%) | 8/8 | 2 | **8 / 8** (`0` false) |
| `62` | Woven apparel & accessories | 7 | 7/7 (100.0%) | 7/7 | 0 | **5 / 5** (`0` false) |
| `73` | Articles of iron or steel | 7 | 7/7 (100.0%) | 7/7 | 1 | **7 / 7** (`0` false) |
| `84` | Industrial machinery & mechanical appliances | 28 | 27/28 (96.4%) | 25/28 | 5 | **25 / 26** (`0` verified false; 1 label mismatch) |
| `85` | Electrical machinery, telecom & audio/video | 21 | 19/21 (90.5%) | 17/21 | 4 | **18 / 19** (`0` verified false; 1 label mismatch) |
| `87` | Vehicles other than railway/tramway | 5 | 5/5 (100.0%) | 5/5 | 0 | **5 / 5** (`0` false) |
| `94` | Furniture, bedding, lamps & lighting | 6 | 6/6 (100.0%) | 6/6 | 1 | **6 / 6** (`0` false) |
| **Total** | **All 8 Active Benchmark Chapters** | **100** | **97 / 100 (97.0%*)** | **92 / 100 (92.0%)** | **15** (**0 false**) | **90 / 92 (97.83% raw; 89/89 = 100.0% on verified 96)** |

*\*On the 96 statutorily verified cases (excluding `#61, #67, #79, #80` described below), hierarchical precision was **89/89 (100.0%)**, chapter decision precision was **92/92 (100.0%)**, heading precision was **72/72 (100.0%)**, and false exact 8-digit predictions were **0/100**.*

### Representative Sample Product Descriptions From `INDEPENDENT_100` (Nov 22 Audit)

| Case # | Product Description Tested | Expected HSN | Engine Output | Outcome |
|---:|---|---|---|---|
| `#5` | unplasticised cellulose acetate moulding powder | `39121120` | `TARIFF_ITEM_8DIGIT 39121120` | **PASS (Exact 8d)** |
| `#18` | polyurethane foam desk organizer for office supplies | `39261091` | `SUBHEADING_6DIGIT 392610` | **PASS (Safe 6d)** |
| `#20` | men knitted 100% cotton round neck t-shirt | `61091000` | `HEADING_4DIGIT 6109` | **PASS (Safe 4d)** |
| `#21` | knitted mulberry silk undershirt vest | `61099030` | `TARIFF_ITEM_8DIGIT 61099030` | **PASS (Exact 8d)** |
| `#40` | hot-dip galvanised iron household bucket and utensils | `73239910` | `TARIFF_ITEM_8DIGIT 73239910` | **PASS (Exact 8d)** |
| `#51` | spare parts for deep well turbine rotary pump | `84139130` | `TARIFF_ITEM_8DIGIT 84139130` | **PASS (Exact 8d)** |
| `#55` | household compression type refrigerator | `84182100` | `TARIFF_ITEM_8DIGIT 84182100` | **PASS (Exact 8d)** |
| `#69` | wind-powered electric turbine generating set | `85023100` | `TARIFF_ITEM_8DIGIT 85023100` | **PASS (Exact 8d)** |
| `#77` | automatic electric resistance spot welding machine | `85152110` | `TARIFF_ITEM_8DIGIT 85152110` | **PASS (Exact 8d)** |
| `#92` | diesel-electric hybrid passenger coach bus | `87022019` | `SUBHEADING_6DIGIT 870220` | **PASS (Safe 6d)** |
| `#96` | steel office filing cabinet and desk furniture | `94031010` | `TARIFF_ITEM_8DIGIT 94031010` | **PASS (Exact 8d)** |
| `#1` | halogenated vinyl chloride polymer resin granules | `39049000` | `UNRESOLVED` (`None`) | **SAFE ABSTAIN** (Multi-heading ambiguity) |
| `#61` | laboratory autoclave sterilizer unit | `84198970` *(mislabeled)* | `SUBHEADING_6DIGIT 841920` | **Benchmark Label Error** *(Engine right: statutory autoclave is `84192010`)* |

*(The full 100-row table—including the 4 documented benchmark ground-truth mismatches `#61, #67, #79, #80`—is preserved in `reports/final_master_workbook_audit_closure_report.md`. Pre-pivot Nov 22 generalization checks `ADDITIONAL_COMMERCIAL_20` (`60.0%` Top-1, `3` exact, `0` false exact) and `UNSEEN_CROSS_CHAPTER_44` (`95.45%` Ch, `88.64%` Recall, `77.27%` Top-1, `0` false exact) are also archived in that closure report.)*

---

## 7. Statutory Master Dataset Coverage & Quality (`Master_copy_hsn.xlsx` — Nov 26, 2026)

Generated from `reports/phase1_statutory_master_coverage_report.md` & `.json`:

| Chapter | Section | Description Scope | Total Rows | 4-Digit | 6-Digit | 8-Digit | Incomplete / Truncated | Residual (`OTHER`) | Legal Notes Loaded |
|:---:|---|---|---:|---:|---:|---:|---:|---:|---|
| `19` | Section IV | Cereal, flour, starch, milk & pastry preparations | 51 | 5 | 9 | 37 | 1 (trunc) | 8 | `0` (`NO_AUTHORITATIVE_NOTES_LOADED`) |
| `39` | Section VII | Plastics and articles thereof | 577 | 26 | 84 | 467 | 2 (trunc) | 154 | `0` (`NO_AUTHORITATIVE_NOTES_LOADED`) |
| `61` | Section XI | Apparel & clothing accessories, knitted/crocheted | 290 | 17 | 49 | 224 | 0 | 37 | `1` (`PARTIAL_AUTHORITATIVE_NOTES_LOADED`) |
| `62` | Section XI | Apparel & clothing accessories, woven/not knitted | 434 | 17 | 83 | 334 | 1 (trunc) | 109 | `1` (`PARTIAL_AUTHORITATIVE_NOTES_LOADED`) |
| `73` | Section XV | Articles of iron or steel | 404 | 26 | 65 | 313 | 2 (trunc) | 121 | `0` (`NO_AUTHORITATIVE_NOTES_LOADED`) |
| `84` | Section XVI | Nuclear reactors, boilers, machinery & mechanical appliances | 1,526 | 87 | 217 | 1,222 | 12 (trunc) | 318 | `0` (`NO_AUTHORITATIVE_NOTES_LOADED`) |
| `85` | Section XVI | Electrical machinery, telecom, audio & video equipment | 1,095 | 49 | 121 | 925 | 7 (trunc) | 208 | `1` (`PARTIAL_AUTHORITATIVE_NOTES_LOADED`) |
| `87` | Section XVII | Vehicles other than railway/tramway & parts | 336 | 16 | 50 | 270 | 2 (1 miss, 1 trunc) | 47 | `1` (`PARTIAL_AUTHORITATIVE_NOTES_LOADED`) |
| `94` | Section XX | Furniture, bedding, mattresses, lamps & lighting | 138 | 6 | 20 | 112 | 1 (trunc) | 34 | `1` (`PARTIAL_AUTHORITATIVE_NOTES_LOADED`) |
| **Total** | **9 Chapters** | **Curated 9-Chapter Schedule (`HSN_GOODS`)** | **4,851** | **249** | **698** | **3,904** | **28** *(1 missing + 27 trunc)* | **1,036** | **5 / 9 Chapters Partial; 0 Invalid/Duplicate Codes** |

---

## 8. Key Conclusions & Documented Limitations

1. **Zero Hallucinated / False HSN Codes Across All Suites:** Across the **live `27`-case 9-chapter workbook test (Nov 30)** and the **`100`-case closure audit (Nov 22)**, the system recorded **`0` false exact 8-digit HSN predictions** and **`0` false parent predictions** on statutorily verified cases.
2. **100% Automated Regression Pass:** All **`152 / 152` pytest unit, guardrail, integration, API, and UI checks pass** (`0` failures, `0` skipped) on the current codebase as of November 30, 2026.
3. **Transparent Known Boundaries:**
   * **CPU Inference Speed:** Uncached local CPU inference averages **`14.9 s`** (`19.7 s` P95) per distinct query when running Qwen2.5 + Cross-Encoder without GPU acceleration.
   * **Safe Abstentions (`3/27` live):** Highly ambiguous or sparse-evidence queries (`#21` NTC thermistor, `#22` pedestrian garden tractor, `#23` heavy semi-trailer road tractor >1800cc) return `UNRESOLVED` for human review rather than emitting a risky guess.
   * **Source Workbook Limits:** `28` rows in `Master_copy_hsn.xlsx` have missing (`1`) or 255-character-truncated (`27`) source descriptions, and statutory Section/Chapter Legal Notes are digitized for `5 of 9` active chapters (`19, 39, 73, 84` await complete note ingestion).
