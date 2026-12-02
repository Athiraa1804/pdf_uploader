import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.evidence_validator import get_evidence_validator
from app.pdf_processor import extract_and_chunk_documents
from app.retriever import (
    DEFAULT_DIVERSITY_SCORE_RATIO,
    DEFAULT_MIN_SIMILARITY,
    DEFAULT_TOP_K,
    get_retriever,
    resolve_candidate_k,
    select_competitive_diverse_items,
)

BENCHMARK_DIR = os.path.dirname(os.path.abspath(__file__))
DATASET_PATH = os.path.join(BENCHMARK_DIR, "benchmark_dataset.json")
RESULTS_PATH = os.path.join(BENCHMARK_DIR, "benchmark_results.json")


def compute_ir_metrics(ranked_lists: list[list[int]], ground_truths: list[list[int]], ks=(1, 3, 5, 10)) -> dict:
    """Compute Recall@K, Precision@K (fixed-K and returned-K), and MRR on answerable queries."""
    n = len(ranked_lists)
    assert n == len(ground_truths) and n > 0

    metrics = {}
    for k in ks:
        recalls = []
        precisions_fixed = []
        precisions_returned = []
        for ranked, gt in zip(ranked_lists, ground_truths):
            gt_set = set(gt)
            top_k_ids = ranked[:k]
            hits = len(gt_set.intersection(top_k_ids))
            recalls.append(hits / len(gt_set))
            precisions_fixed.append(hits / k)
            precisions_returned.append(hits / len(top_k_ids) if top_k_ids else 0.0)

        metrics[f"recall@{k}"] = round(sum(recalls) / n, 4)
        metrics[f"precision@{k}_fixed_k"] = round(sum(precisions_fixed) / n, 4)
        metrics[f"precision@{k}_returned"] = round(sum(precisions_returned) / n, 4)

    rr_list = []
    for ranked, gt in zip(ranked_lists, ground_truths):
        gt_set = set(gt)
        rr = 0.0
        for idx, cid in enumerate(ranked, start=1):
            if cid in gt_set:
                rr = 1.0 / idx
                break
        rr_list.append(rr)
    metrics["mrr"] = round(sum(rr_list) / n, 4)
    return metrics


def run_adversarial_validator_suite(chunks: list[dict], validator, retriever) -> dict:
    """Evaluate isolated pre- and post-generation validation cases across known risk types."""
    cases = [
        # (case_id, category, stage, expected_accept, fn)
        (
            "ADV01",
            "wrong_quarter_pre",
            "validate",
            False,
            lambda: validator.validate(
                "What was the total energy consumption in Q4 2026?",
                retriever.retrieve("What was the total energy consumption in Q4 2026?", chunks, top_k=3, candidate_k=10),
            )["is_sufficient"],
        ),
        (
            "ADV02",
            "wrong_quarter_competing_chunk_pre",
            "validate",
            False,
            lambda: validator.validate(
                "What was the total energy cost for Q2 2026?",
                retriever.retrieve("What was the total energy cost for Q2 2026?", chunks, top_k=3, candidate_k=10),
            )["is_sufficient"],
        ),
        (
            "ADV03",
            "wrong_quarter_q3_plus_q4_audit_pre",
            "validate",
            False,
            lambda: validator.validate(
                "What was the energy consumption in Q4 2026?",
                {
                    "results": [
                        {
                            "chunk_id": 901,
                            "filename": "test.pdf",
                            "page_number": 1,
                            "similarity_score": 0.4,
                            "text": "Q3 2026 Consumption: 1,248,600 kWh. Q4 2026 audit scheduled.",
                        }
                    ]
                },
            )["is_sufficient"],
        ),
        (
            "ADV04",
            "wrong_equipment_chiller1_only_for_chiller2_pre",
            "validate",
            False,
            lambda: validator.validate(
                "When was Chiller 2 serviced?",
                {"results": [{**chunks[0], "text": "15 Mar 2026 Chiller 1 Annual service, filters replaced", "similarity_score": 0.4}]},
            )["is_sufficient"],
        ),
        (
            "ADV05",
            "wrong_equipment_chiller3_missing_pre",
            "validate",
            False,
            lambda: validator.validate(
                "When was Chiller 3 serviced?",
                retriever.retrieve("When was Chiller 3 serviced?", chunks, top_k=3, candidate_k=10),
            )["is_sufficient"],
        ),
        (
            "ADV06",
            "wrong_year_2025_pre",
            "validate",
            False,
            lambda: validator.validate(
                "What was the total energy consumption in Q3 2025?",
                retriever.retrieve("What was the total energy consumption in Q3 2025?", chunks, top_k=3, candidate_k=10),
            )["is_sufficient"],
        ),
        (
            "ADV07",
            "unrelated_doc_maintenance_for_energy_cost_pre",
            "validate",
            False,
            lambda: validator.validate(
                "What was the total energy cost in Q3 2026?",
                {"results": [{**chunks[0], "similarity_score": 0.3}]},
            )["is_sufficient"],
        ),
        (
            "ADV08",
            "collective_cross_doc_valid_pre",
            "validate",
            True,
            lambda: validator.validate(
                "Was any maintenance activity recorded for the system that consumed the most energy?",
                retriever.retrieve(
                    "Was any maintenance activity recorded for the system that consumed the most energy?",
                    chunks,
                    top_k=3,
                    candidate_k=10,
                ),
            )["is_sufficient"],
        ),
        (
            "ADV09",
            "genuine_insufficient_solar_pre",
            "validate",
            False,
            lambda: validator.validate(
                "What is the capacity of the building's solar panels?",
                retriever.retrieve("What is the capacity of the building's solar panels?", chunks, top_k=3, candidate_k=10),
            )["is_sufficient"],
        ),
        (
            "ADV10",
            "unsupported_number_post",
            "validate_answer",
            False,
            lambda: validator.validate_answer(
                "What was the total energy consumption in Q3 2026?",
                "In Q3 2026, total energy consumption was 9,999,999 kWh.",
                [chunks[2]],
            )[0],
        ),
        (
            "ADV11",
            "swapped_q2_value_for_q3_post",
            "validate_answer",
            False,
            lambda: validator.validate_answer(
                "What was the total energy consumption in Q3 2026?",
                "In Q3 2026, total energy consumption was 1,331,200 kWh.",
                [chunks[2]],
            )[0],
        ),
        (
            "ADV12",
            "swapped_chiller1_date_for_chiller2_post",
            "validate_answer",
            False,
            lambda: validator.validate_answer(
                "When was Chiller 2 serviced?",
                "Chiller 2 was serviced on 15 Mar 2026.",
                [chunks[0]],
            )[0],
        ),
        (
            "ADV13",
            "wrong_year_in_answer_post",
            "validate_answer",
            False,
            lambda: validator.validate_answer(
                "When was Chiller 2 serviced?",
                "Chiller 2 was serviced on 22 Aug 2025.",
                [chunks[0]],
            )[0],
        ),
        (
            "ADV14",
            "valid_q3_answer_post",
            "validate_answer",
            True,
            lambda: validator.validate_answer(
                "What was the total energy consumption in Q3 2026?",
                "In Q3 2026, the building's total energy consumption was 1,248,600 kWh.",
                [chunks[2]],
            )[0],
        ),
    ]

    tp = tn = fp = fn = 0
    details = []
    for cid, cat, stage, expected, fn_run in cases:
        actual = bool(fn_run())
        if expected and actual:
            outcome = "TP"
            tp += 1
        elif (not expected) and (not actual):
            outcome = "TN"
            tn += 1
        elif (not expected) and actual:
            outcome = "FP"
            fp += 1
        else:
            outcome = "FN"
            fn += 1
        details.append(
            {"id": cid, "category": cat, "stage": stage, "expected": expected, "actual": actual, "outcome": outcome}
        )

    fpr = round(fp / (fp + tn), 4) if (fp + tn) > 0 else 0.0
    fnr = round(fn / (fn + tp), 4) if (fn + tp) > 0 else 0.0
    return {"tp": tp, "tn": tn, "fp": fp, "fn": fn, "fpr": fpr, "fnr": fnr, "cases": details}


def main():
    with open(DATASET_PATH, "r", encoding="utf-8") as f:
        dataset = json.load(f)

    upload_folder = os.path.abspath(os.path.join(BENCHMARK_DIR, "..", "uploads"))
    doc_records = dataset["metadata"]["documents"]
    summaries, chunks = extract_and_chunk_documents(doc_records, upload_folder)

    retriever = get_retriever("tfidf")
    validator = get_evidence_validator("rule_based")
    top_k = DEFAULT_TOP_K
    cand_k = resolve_candidate_k(top_k)

    init_ranked_ans = []
    pool_ranked_ans = []
    final_top3_ranked_ans = []
    gt_ans = []

    unans_init_exposed = 0
    unans_pool_exposed = 0
    unans_total = 0

    tp = tn = fp = fn = 0
    per_question = []
    category_stats = {}

    for item in dataset["questions"]:
        q = item["question"]
        gt_ids = item["relevant_chunk_ids"]
        is_ans = item["expected_answerable"]

        # 1. Initial TF-IDF candidate ranking (>= min_similarity, before dedup & diversity)
        init_res = retriever.retrieve(
            question=q,
            chunks=chunks,
            top_k=len(chunks),
            min_similarity=DEFAULT_MIN_SIMILARITY,
            candidate_k=len(chunks),
            diversity_score_ratio=1.0,
            dedup_jaccard_threshold=2.0,
            dedup_containment_threshold=2.0,
        )
        init_ids = [r["chunk_id"] for r in init_res["results"]]
        init_scores = [(r["chunk_id"], r["similarity_score"]) for r in init_res["results"]]

        # 2. Candidate pool after dedup + diversity (production retrieve() call with candidate_k=10)
        pool_res = retriever.retrieve(
            question=q,
            chunks=chunks,
            top_k=top_k,
            min_similarity=DEFAULT_MIN_SIMILARITY,
            candidate_k=cand_k,
            diversity_score_ratio=DEFAULT_DIVERSITY_SCORE_RATIO,
        )
        pool_ids = [r["chunk_id"] for r in pool_res["results"]]

        # 3. Pure retrieval top_k=3 truncation after dedup + diversity (before validation)
        final_top3_items = select_competitive_diverse_items(
            items=pool_res["results"],
            limit=top_k,
            min_similarity=DEFAULT_MIN_SIMILARITY,
            diversity_score_ratio=DEFAULT_DIVERSITY_SCORE_RATIO,
        )
        final_top3_ids = [r["chunk_id"] for r in final_top3_items]

        # 4. Pre-generation evidence validation (production routes.py flow)
        val_res = validator.validate(q, pool_res)
        is_sufficient = bool(val_res["is_sufficient"])
        accepted_ids = [c["chunk_id"] for c in val_res["accepted_chunks"]]
        final_routes_items = (
            select_competitive_diverse_items(
                items=val_res["accepted_chunks"],
                limit=top_k,
                min_similarity=DEFAULT_MIN_SIMILARITY,
                diversity_score_ratio=DEFAULT_DIVERSITY_SCORE_RATIO,
            )
            if is_sufficient
            else []
        )
        final_routes_ids = [c["chunk_id"] for c in final_routes_items]

        # Record IR lists
        if is_ans:
            init_ranked_ans.append(init_ids)
            pool_ranked_ans.append(pool_ids)
            final_top3_ranked_ans.append(final_top3_ids)
            gt_ans.append(gt_ids)
        else:
            unans_total += 1
            if init_ids:
                unans_init_exposed += 1
            if pool_ids:
                unans_pool_exposed += 1

        # Classify end-to-end validation outcome
        if is_ans:
            has_relevant_accepted = bool(set(gt_ids).intersection(accepted_ids))
            if is_sufficient and has_relevant_accepted:
                val_outcome = "TP"
                tp += 1
            elif is_sufficient and not has_relevant_accepted:
                # Accepted ONLY wrong chunk(s) -> hallucination risk (FP)
                val_outcome = "FP"
                fp += 1
            else:
                val_outcome = "FN"
                fn += 1
        else:
            if is_sufficient:
                val_outcome = "FP"
                fp += 1
            else:
                val_outcome = "TN"
                tn += 1

        # Multi-passage completeness check for final delivered chunks
        all_gt_in_routes_final = set(gt_ids).issubset(set(final_routes_ids)) if is_ans else (not is_sufficient)
        all_gt_in_top3_pure = set(gt_ids).issubset(set(final_top3_ids)) if is_ans else None

        entry = {
            "id": item["id"],
            "category": item["category"],
            "question": q,
            "expected_answerable": is_ans,
            "ground_truth_chunk_ids": gt_ids,
            "multi_passage_necessary": item["multi_passage_necessary"],
            "initial_ranked": init_scores,
            "pool_ranked_ids": pool_ids,
            "final_top3_pure_ids": final_top3_ids,
            "validator_expected_checks": val_res["expected_checks"],
            "validator_is_sufficient": is_sufficient,
            "validator_accepted_ids": accepted_ids,
            "validator_rejected": [
                {"chunk_id": r["chunk_id"], "missing": r["missing_requirements"]}
                for r in val_res["rejected_chunks"]
            ],
            "validator_reason": val_res["reason"],
            "routes_final_top3_ids": final_routes_ids,
            "validation_outcome": val_outcome,
            "all_gt_covered_in_routes_final": all_gt_in_routes_final,
            "all_gt_covered_in_pure_top3": all_gt_in_top3_pure,
        }
        per_question.append(entry)

        cat = item["category"]
        if cat not in category_stats:
            category_stats[cat] = {"total": 0, "val_ok": 0, "full_gt_ok": 0}
        category_stats[cat]["total"] += 1
        if val_outcome in ("TP", "TN"):
            category_stats[cat]["val_ok"] += 1
        if all_gt_in_routes_final:
            category_stats[cat]["full_gt_ok"] += 1

    initial_ir = compute_ir_metrics(init_ranked_ans, gt_ans, ks=(1, 3, 5, 10))
    pool_ir = compute_ir_metrics(pool_ranked_ans, gt_ans, ks=(1, 3, 5, 10))
    final_top3_ir = compute_ir_metrics(final_top3_ranked_ans, gt_ans, ks=(1, 3, 5, 10))

    fpr = round(fp / (fp + tn), 4) if (fp + tn) > 0 else 0.0
    fnr = round(fn / (fn + tp), 4) if (fn + tp) > 0 else 0.0
    e2e_val = {
        "tp": tp,
        "tn": tn,
        "fp": fp,
        "fn": fn,
        "fpr": fpr,
        "fnr": fnr,
        "accuracy": round((tp + tn) / len(per_question), 4),
    }

    adversarial_val = run_adversarial_validator_suite(chunks, validator, retriever)

    output = {
        "corpus_summaries": summaries,
        "total_chunks": len(chunks),
        "dataset_size": len(per_question),
        "answerable_count": len(gt_ans),
        "unanswerable_count": unans_total,
        "retrieval_metrics": {
            "initial_tfidf_ranking": initial_ir,
            "post_dedup_diversity_pool_k10": pool_ir,
            "final_selected_top3_before_validation": final_top3_ir,
            "unanswerable_exposed_above_threshold": {
                "initial": unans_init_exposed,
                "pool": unans_pool_exposed,
                "total_unanswerable": unans_total,
            },
        },
        "validation_end_to_end": e2e_val,
        "validation_adversarial_suite": adversarial_val,
        "category_breakdown": category_stats,
        "per_question": per_question,
    }

    with open(RESULTS_PATH, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2)

    print("=== BENCHMARK SUMMARY ===")
    print(f"Corpus: {len(summaries)} PDFs, {len(chunks)} total chunks | Questions: {len(per_question)} ({len(gt_ans)} answerable, {unans_total} unanswerable)")
    print("\n[Initial TF-IDF Ranking (before dedup & diversity)]")
    print(json.dumps(initial_ir, indent=2))
    print("\n[Post-Dedup & Diversity Pool (candidate_k=10)]")
    print(json.dumps(pool_ir, indent=2))
    print("\n[Final Selected Top-3 (top_k=3, before validation)]")
    print(json.dumps(final_top3_ir, indent=2))
    print("\n[End-to-End Validation Confusion Matrix]")
    print(json.dumps(e2e_val, indent=2))
    print("\n[Adversarial Pre/Post-Generation Validator Suite]")
    print(json.dumps({k: v for k, v in adversarial_val.items() if k != "cases"}, indent=2))

    print("\n[NOTABLE FAILURES / PARTIAL COVERAGE]")
    for e in per_question:
        if e["validation_outcome"] in ("FP", "FN") or not e["all_gt_covered_in_routes_final"]:
            print(
                f"  {e['id']} ({e['category']}): outcome={e['validation_outcome']} | "
                f"gt={e['ground_truth_chunk_ids']} | init={e['initial_ranked']} | "
                f"routes_final={e['routes_final_top3_ids']} | reason={e['validator_reason']}"
            )
    for c in adversarial_val["cases"]:
        if c["outcome"] in ("FP", "FN"):
            print(f"  ADV {c['id']} ({c['category']}): outcome={c['outcome']} expected={c['expected']} actual={c['actual']}")


if __name__ == "__main__":
    main()
