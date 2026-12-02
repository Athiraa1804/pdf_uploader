# TF-IDF Retrieval & Evidence Validation Baseline Benchmark Report

**Date:** 2026-12-03  
**Scope:** Evaluation-only baseline benchmark of the unmodified production pipeline (`app/retriever.py`, `app/evidence_validator.py`, `app/routes.py`, `app/llm_service.py`) after TF-IDF Improvements #1–#6 and PyMuPDF compatibility cleanup.  
**Reproducible Artifacts:**
- Benchmark dataset: [benchmark_dataset.json](file:///c:/PROJECTS/Doc_upload/benchmarks/benchmark_dataset.json)
- Benchmark runner: [benchmark_tfidf.py](file:///c:/PROJECTS/Doc_upload/benchmarks/benchmark_tfidf.py)
- Raw machine-readable output: [benchmark_results.json](file:///c:/PROJECTS/Doc_upload/benchmarks/benchmark_results.json)

---

## 1. Pipeline Overview & Corpus Characteristics

Production retrieval and validation flow (`app/routes.py`, `app/retriever.py`, `app/evidence_validator.py`):
1. **PDF Extraction & Chunking (`app/pdf_processor.py`):** Page-wise extraction via `pymupdf` (`TARGET_CHUNK_WORDS=500`, `OVERLAP_WORDS=75`).
   - `Kuroshio_Test_Maintenance_Log_2026.pdf`: 2 pages → **2 chunks** (`chunk_id` `1`, `2`).
   - `Kuroshio_Test_Energy_Report_Q3_2026.pdf`: 3 pages → **3 chunks** (`chunk_id` `3`, `4`, `5`).
   - **Total evaluation corpus:** **2 PDFs, 5 chunks**.
2. **TF-IDF Retrieval (`TfidfRetriever.retrieve()`):**
   - Custom identifier-preserving tokenizer (`tokenize_preserving_identifiers()`), `lowercase=False` (lowered inside tokenizer), `ngram_range=(1, 2)`, `sublinear_tf=True`.
   - Retrieval-only conservative synonym expansion (`expand_query_for_retrieval()`).
   - Threshold filter (`score >= min_similarity = 0.10`).
   - Same-PDF, same-page conservative deduplication (`DEFAULT_DEDUP_JACCARD_THRESHOLD=0.70`, `DEFAULT_DEDUP_CONTAINMENT_THRESHOLD=0.75`).
   - Competitive multi-document diversity (`DEFAULT_DIVERSITY_SCORE_RATIO=0.45`) up to `candidate_k = resolve_candidate_k(3) = 10`.
3. **Evidence Validation (`RuleBasedEvidenceValidator`):**
   - Pre-generation `validate()` enforces quarters, dates, years, months, equipment IDs (with local row/sentence isolation), competing-quarter local-context isolation, strict quantitative metric pairing, and collective multi-document topic splits (`allow_collective_topic_split`).
   - `routes.py` truncates accepted chunks via `select_competitive_diverse_items(..., limit=3)` before calling `GroqLLMService`.
   - Post-generation `validate_answer()` verifies cited chunks, quarter non-substitution, year grounding, equipment-local numbers/dates, and competing-quarter numbers/dates.

---

## 2. Dataset Size & Question Categories

Total dataset: **38 questions** (**31 answerable**, **7 unanswerable**), derived verbatim from the 5 extracted chunks of the two assignment PDFs:

| Category | Count | Question IDs | Expected Answerable |
|---|---:|---|---:|
| 1. Direct factual | 4 | Q01–Q04 | 4 / 4 |
| 2. Numerical & unit-based | 4 | Q05–Q08 | 4 / 4 |
| 3. Date & equipment-specific | 4 | Q09–Q12 | 4 / 4 |
| 4. Quarter-specific | 3 | Q13–Q15 | 3 / 3 |
| 5. Multi-document | 3 | Q16–Q18 | 3 / 3 |
| 6. Multi-passage | 3 | Q19–Q21 | 3 / 3 |
| 7. Competing facts in same chunk | 4 | Q22–Q25 | 3 / 4 (`Q25` unanswerable) |
| 8. Deliberately unavailable answers | 6 | Q26–Q31 | 0 / 6 |
| 9. Synonyms & alternative terminology | 4 | Q32–Q35 | 4 / 4 |
| 10. Non-top-1 initial candidate / lexical gap | 3 | Q36–Q38 | 3 / 3 |
| **Total** | **38** | **Q01–Q38** | **31 answerable, 7 unanswerable** |

---

## 3. Ground-Truth Methodology

- Every chunk (`1`–`5`) was extracted directly via `extract_and_chunk_documents()` and inspected in full.
- Each benchmark item records: `expected_answerable`, `relevant_filenames`, `relevant_pages`, `relevant_chunk_ids`, `required_constraints`, `multi_passage_necessary`, and `multi_document_necessary`.
- Ground-truth chunk IDs were verified manually from actual PDF text—never generated or inferred.

### Metric Definitions & Handling of Unanswerable Questions
Let $N_{\text{ans}} = 31$ be the set of answerable questions ($|R_q| > 0$):
- **Recall@K:** $\frac{1}{N_{\text{ans}}} \sum_{q} \frac{|R_q \cap \text{Retrieved}_q[:K]|}{|R_q|}$
- **Fixed-K Precision@K:** $\frac{1}{N_{\text{ans}}} \sum_{q} \frac{|R_q \cap \text{Retrieved}_q[:K]|}{K}$
- **Returned-Set Precision@K:** $\frac{1}{N_{\text{ans}}} \sum_{q} \frac{|R_q \cap \text{Retrieved}_q[:K]|}{\max(1, |\text{Retrieved}_q[:K]|)}$ (0 if empty). Because the corpus has only 5 chunks and `min_similarity=0.10` typically admits 1–3 chunks, Fixed-K Precision@5 and Fixed-K Precision@10 artificially shrink when dividing by `K > |Retrieved|`; Returned-Set Precision@K avoids that distortion.
- **MRR:** $\frac{1}{N_{\text{ans}}} \sum_{q} \frac{1}{\text{rank}_q}$ (or $0$ if no relevant chunk appears above threshold).
- **Unanswerable queries ($N_{\text{unans}} = 7$):** Excluded from Recall@K and MRR (where $R_q = \emptyset$ makes $|R_q|$ denominator 0), and evaluated separately for **threshold-abstention vs. false-alarm exposure** in retrieval and **True Negative / False Positive rate** in evidence validation.

---

## 4. Retrieval Metric Results

Evaluated across **Stage 1 (Initial TF-IDF cosine ranking `>= 0.10`, before dedup & diversity)**, **Stage 2a (Post-dedup & diversity pool, `candidate_k=10`)**, and **Stage 2b (Final pure retrieval truncation `top_k=3`, before validation)**:

| Metric | Initial TF-IDF Ranking | Post-Dedup & Diversity Pool (`k=10`) | Final Selected (`top_k=3`) |
|---|---:|---:|---:|
| **Recall@1** | 0.8172 | 0.8172 | 0.8172 |
| **Recall@3** | 0.9247 | 0.9247 | 0.9247 |
| **Recall@5** | 0.9247 | 0.9247 | 0.9247 |
| **Recall@10** | 0.9247 | 0.9247 | 0.9247 |
| **Precision@1 (Fixed-K / Returned)** | 0.9032 / 0.9032 | 0.9032 / 0.9032 | 0.9032 / 0.9032 |
| **Precision@3 (Fixed-K / Returned)** | 0.3656 / 0.7043 | 0.3656 / 0.7043 | 0.3656 / 0.7043 |
| **Precision@5 (Fixed-K / Returned)** | 0.2194 / 0.7043 | 0.2194 / 0.7043 | 0.2194 / 0.7043 |
| **Precision@10 (Fixed-K / Returned)** | 0.1097 / 0.7043 | 0.1097 / 0.7043 | 0.1097 / 0.7043 |
| **MRR** | 0.9355 | 0.9355 | 0.9355 |

### Unanswerable Retrieval Exposure (`N = 7`)
- **Initial & Pool candidates returned above `min_similarity = 0.10`:** **6 / 7 (85.7%)** unanswerable questions still retrieved `>= 1` candidate chunk with similarity `0.2341`–`0.3417` (`Q25`–`Q27`, `Q29`–`Q31`). Only `Q28` (`solar panels`) abstained cleanly at retrieval (`[]`).
- **Interpretation:** TF-IDF similarity cannot distinguish missing years (`Q3 2025`), missing quarters (`Q4 2026`, `Q2 2026 cost`), or missing equipment (`Chiller 3`, `Chiller 1 consumption`) when shared domain terms (`energy`, `cost`, `Chiller`) appear in the corpus.

### Why Initial, Pool (`k=10`), and Final (`k=3`) Metrics Are Identical on This Corpus
- With only **5 chunks total** (one chunk per PDF page), `deduplicate_overlapping_candidates()` never triggers (no two chunks share the same `(filename, page_number)`), and at most **3 chunks** cleared `min_similarity=0.10` for any query in the benchmark. Thus `candidate_k=10` and `top_k=3` receive the exact same ranked items before validation. (On larger multi-page PDFs with >3 eligible chunks, Improvement #1 and #2 remain critical, as shown in `test_retrieval_improvements.py`.)

---

## 5. Evidence Validation Results

### A. End-to-End Pre-Generation Validation on Benchmark Queries (`N = 38`)
Positive class = valid `is_sufficient=True` with at least one ground-truth chunk in `accepted_chunks`. (`is_sufficient=True` with zero ground-truth chunks counts as `FP`, never `TP`.)

| Metric | Value | Details |
|---|---:|---|
| **True Positives (TP)** | **29** | Validated answerable queries (`29 / 31`) |
| **True Negatives (TN)** | **7** | Refused unanswerable queries (`7 / 7`: Q25–Q31) |
| **False Positives (FP)** | **0** | Zero unsupported answers allowed through pre-validation |
| **False Negatives (FN)** | **2** | `Q01` (below similarity cutoff) & `Q07` (over-strict multi-sentence equipment split) |
| **False-Positive Rate (FPR)** | **0.0000 (0.0%)** | `0 / (0 + 7)` |
| **False-Negative Rate (FNR)** | **0.0645 (6.5%)** | `2 / (2 + 29)` |
| **Overall Decision Accuracy** | **0.9474 (94.7%)** | `36 / 38` |

> **Important nuance:** Among the 29 `TP` queries, **4 multi-passage / multi-document queries (`Q18`, `Q19`, `Q20`, `Q21`)** had `is_sufficient=True` with only a **subset** of their required ground-truth chunks delivered (`all_gt_covered_in_routes_final = 25 / 31 = 80.6%` for answerable queries; `32 / 38 = 84.2%` overall). Those 4 partial-coverage cases are detailed below.

### B. Isolated Adversarial Pre- & Post-Generation Suite (`N = 14`)
Evaluates `RuleBasedEvidenceValidator.validate()` and `validate_answer()` directly against targeted failure modes (`ADV01`–`ADV14` in [benchmark_tfidf.py](file:///c:/PROJECTS/Doc_upload/benchmarks/benchmark_tfidf.py)):

| Risk Vector Tested | Cases | Outcome |
|---|---|---|
| Wrong quarter (Q4 asked against Q3/Q2; Q3 consumption + Q4 audit) | `ADV01`–`ADV03` (`validate`) | **3 / 3 TN** |
| Wrong equipment ID (Chiller 1 for Chiller 2; missing Chiller 3) | `ADV04`–`ADV05` (`validate`) | **2 / 2 TN** |
| Wrong year (Q3 2025 against 2026) | `ADV06` (`validate`) | **1 / 1 TN** |
| Unrelated document (Maintenance Log for Q3 energy cost) | `ADV07` (`validate`) | **1 / 1 TN** |
| Collective cross-document synthesis (HVAC max energy + maintenance) | `ADV08` (`validate`) | **1 / 1 TP** |
| Genuine insufficient evidence (solar capacity) | `ADV09` (`validate`) | **1 / 1 TN** |
| Unsupported / swapped numbers, dates, years post-generation | `ADV10`–`ADV13` (`validate_answer`) | **4 / 4 TN** |
| Legitimate Q3 2026 grounded answer post-generation | `ADV14` (`validate_answer`) | **1 / 1 TP** |
| **Total Adversarial Confusion Matrix** | **TP=2, TN=12, FP=0, FN=0** | **FPR = 0.0%, FNR = 0.0%** |

---

## 6. Per-Question Failures, Partial Coverage, & Root Causes

| ID | Category | Type | Ground Truth | Initial / Final Delivered | Exact Cause |
|---|---|---|---|---|---|
| **Q01** | Direct factual | **FN (Retrieval miss)** | `[1, 3]` | `init=[]` (top score `0.0829` `< 0.10`) / `[]` | *"What building do these documents cover?"* shares only high-DF token `"building"` with Chunks 1 & 3; lexical TF-IDF fails below `0.10` even though `"Marina Heights Office Tower"` is present. |
| **Q07** | Numerical & unit | **FN (Validator over-rejection)** | `[5]` | `init=[(5, 0.2019), ...]` / `accepted=[]` | TF-IDF ranked Chunk 5 `#1`, **but** `validate()` rejected Chunk 5! Chunk 5 names `Chiller 2` in Sentence 1 and states `"estimated wasted energy was 18,400 kWh (about AED 8,280)"` in Sentence 2. Because `extract_entity_local_contexts()` isolates single sentences around `Chiller 2`, Sentence 2 was stripped out, causing `Equipment Chiller 2 paired with Metric (cost)` to fail. |
| **Q18** | Multi-document | **Partial coverage** | `[1, 5]` | `init=[(1, 0.3091), (5, 0.1553), ...]` / `routes_final=[1]` | Question combines waste (`Chunk 5`: `18,400 kWh`) + August 2026 repair (`Chunk 1`). Both were retrieved, but `validate()` requires *every* chunk to hold `Chiller 2 + Month August + Topic (maintenance)` when `equip_constraints` is present, so `Chunk 5` was rejected. |
| **Q19** | Multi-passage | **Partial coverage** | `[1, 2]` | `init=[(1, 0.2357)]` / `routes_final=[1]` | Chunk 2 (`Page 2`, `MTR-SRV-01`, `Main DB panel`) lacks `"maintenance"` and `"log"` in its text, scoring `< 0.10` on *"List all equipment mentioned in the maintenance log..."*. |
| **Q20** | Multi-passage | **Partial coverage** | `[4, 5]` | `init=[(3, 0.247), (4, 0.1787)]` / `routes_final=[4]` | Two compound gaps: (1) Chunk 5 (`"Retrofit lighting on floors 3 to 7..."`) uses `"Recommendations"`/`"Retrofit"` rather than `"recommended"`/`"upgrades"`, scoring `< 0.10`; (2) even if retrieved, Chunk 5 lacks `Quarter Q3` and `Metric (share)`, so `validate()` would reject it under strict single-chunk pairing. |
| **Q21** | Multi-passage | **Partial coverage** | `[4, 5, 2]` | `init=[(2, 0.1755), (4, 0.1605), (3, 0.1037)]` / `routes_final=[4, 3]` | Chunk 5 scored `< 0.10` (`"metering issues"` vs `"irregular readings"`), and Chunk 2 was rejected by `validate()` because it lacks `Metric (consumption)` + `Metric (share)` (`allow_collective_topic_split` only relaxes pairing for `topic:maintenance`, not multi-clause reporting questions). |
| **Q36** | Non-top-1 initial | *(Rescued)* | `[5]` | `init=[(1, 0.172), (5, 0.108)]` / `routes_final=[1, 5]` | Chunk 1 ranked above Chunk 5 initially due to `"HVAC"` + `"overnight"`; `top_k=3` / `candidate_k=10` retained Chunk 5 cleanly. |

---

## 7. Key Remaining Limitations

1. **Corpus Size Ceiling for Benchmarking (`5 chunks`):** With only 2 short PDFs totaling 5 single-chunk pages, `Recall@5` and `Recall@10` saturate identically to `Recall@3`, deduplication (`Improvement #4`) never activates, and `candidate_k=10` cannot be stressed by long multi-page rankings beyond what `test_retrieval_improvements.py` and `test_improvement4.py` test synthetically.
2. **TF-IDF Vocabulary Mismatch on Paraphrases & Broad Questions:** Queries without exact stem matches (`Q01` *"cover"*, `Q19` Page 2 *"maintenance log"*, `Q20` *"upgrades"* vs *"retrofit"*, `Q21` *"metering issues"* vs *"irregular readings"*) fall below `min_similarity=0.10`.
3. **TF-IDF Over-Scoring on Unanswerable Queries (`85.7%` exposure):** TF-IDF cannot abstain reliably on out-of-scope period/entity queries (`0.23–0.34` cosine similarity); safety currently depends almost entirely on `RuleBasedEvidenceValidator`.
4. **Multi-Sentence Equipment Context & Multi-Part Synthesis Strictness:**
   - **Validator Anaphora Gap (`Q07`):** Cross-sentence follow-up details (e.g., cost in Sentence 2 referring to `Chiller 2` in Sentence 1) are stripped by strict single-sentence equipment isolation.
   - **Multi-Part Synthesis Gap (`Q18`, `Q20`, `Q21`):** Requiring *every* chunk to hold all constraints when an equipment ID or multiple metric families (`consumption` + `share`) appear blocks valid complementary passages in multi-passage synthesis.

---

## 8. Recommendation: Ready for Hybrid Retrieval?

**Conditional YES — proceed to hybrid retrieval (BM25 + dense semantic embeddings) with two targeted prerequisites:**

1. **Why hybrid retrieval is warranted now:**
   - Single-chunk factual, numerical, date, equipment, and synonym retrieval is already strong (**MRR = 0.9355**, **Recall@3 = 0.9247**, **0% pre/post-validation FPR**).
   - The remaining retrieval misses (`Q01` broad phrasing, `Q19` Page 2 omission, `Q20` `"upgrades"` vs `"retrofit"`, `Q21` `"metering issues"` vs `"irregular readings"`) are **pure lexical/vocabulary gaps** that TF-IDF synonym lists cannot scale to cover without risking false matches. Dense embeddings + BM25 hybrid scoring directly address semantic phrasing gaps while keeping exact identifier/number matching (`Chiller 2A`, `MTR-SRV-01`, `0.45`, `Q4`) sharp.
2. **Important caution before / alongside hybrid retrieval:**
   - **Do NOT relax `RuleBasedEvidenceValidator` guards** when adding semantic embeddings: dense embeddings score *higher* on topically similar out-of-scope passages (e.g., `Q4 2026` vs `Q3 2026`, `Chiller 3` vs `Chiller 2`), increasing false-alarm candidate exposure. Keep pre- and post-generation validation intact.
   - **Before or alongside multi-doc RAG evaluation:** Fix the two validation over-strictness bugs exposed here (`Q07` multi-sentence equipment anaphora within the same equipment block, and `Q18`/`Q20`/`Q21` multi-chunk synthesis where complementary chunks each satisfy *part* of a multi-part question without swapping entities/periods), and expand the benchmark corpus to multi-page PDFs (`>= 20–30` chunks) so `Recall@5`, `Recall@10`, deduplication, and diversity pool mechanics can be measured without the 5-chunk ceiling.
