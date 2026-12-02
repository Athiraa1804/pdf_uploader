from abc import ABC, abstractmethod
from collections import Counter
import re
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from app.evidence_validator import constraint_matches_text, extract_question_constraints

DEFAULT_TOP_K = 3
DEFAULT_MIN_SIMILARITY = 0.10
DEFAULT_CANDIDATE_K_MULTIPLIER = 3
DEFAULT_MIN_CANDIDATE_K = 10
# A secondary PDF only gets a reserved Pass-1 diversity slot when its best chunk
# scores at least 45% of the highest eligible score (and >= min_similarity).
# This protects multi-document recall on genuine cross-PDF queries while preventing
# weak incidental matches from displacing stronger chunks from the primary PDF.
DEFAULT_DIVERSITY_SCORE_RATIO = 0.45
# Conservative thresholds for same-PDF, same-page chunk deduplication.
# Applied strictly within the same (filename, page_number) so distinct pages/PDFs
# and non-redundant adjacent chunks (~15% overlap on ~500-word windows) stay intact.
DEFAULT_DEDUP_JACCARD_THRESHOLD = 0.70
DEFAULT_DEDUP_CONTAINMENT_THRESHOLD = 0.75

# Conservative retrieval-only query expansions.
# Applied strictly to the TF-IDF query vector—never modifies PDF text or validation rules.
CONSERVATIVE_QUERY_EXPANSIONS: tuple[tuple[str, str], ...] = (
    (r"\bmaintenance\b", "service serviced servicing"),
    (r"\bservice\b", "serviced servicing maintenance"),
    (r"\bserviced\b", "service servicing maintenance"),
    (r"\bservicing\b", "service serviced maintenance"),
    (r"\brepair\b", "repaired replacement"),
    (r"\brepaired\b", "repair replacement"),
    (r"\breplacement\b", "repair repaired"),
    (r"\benergy\s+performance\b", "energy consumption energy usage"),
    (r"\bsolar\b", "photovoltaic pv"),
    (r"\bphotovoltaic\b", "solar pv"),
    (r"\bpv\b", "solar photovoltaic"),
    (r"\btariff\b", "electricity rate cost"),
    (r"\b(?:electricity|energy|power|utility)\s+rate\b", "tariff electricity cost"),
    (r"\b(?:electricity|energy|utility)\s+cost\b", "tariff electricity rate"),
    (r"\bpeak\s+load\b", "peak demand"),
    (r"\bpeak\s+demand\b", "peak load"),
    (r"\bpanel\b", "panels"),
    (r"\bpanels\b", "panel"),
    (r"\bconsume\b", "consumed consumption"),
    (r"\bconsumed\b", "consume consumption"),
    (r"\bconsumption\b", "consume consumed"),
    (r"\bchiller\b", "chillers"),
    (r"\bchillers\b", "chiller"),
)


def expand_query_for_retrieval(question: str) -> str:
    """Append conservative domain synonyms strictly for TF-IDF retrieval matching."""
    q_clean = (question or "").strip()
    if not q_clean:
        return ""

    q_lower = q_clean.lower()
    additions: list[str] = []
    seen_terms: set[str] = set(tokenize_preserving_identifiers(q_lower))

    for pattern, extra_terms in CONSERVATIVE_QUERY_EXPANSIONS:
        if re.search(pattern, q_lower):
            for term in extra_terms.split():
                if term not in seen_terms:
                    seen_terms.add(term)
                    additions.append(term)

    if not additions:
        return q_clean
    return f"{q_clean} {' '.join(additions)}"

# Pure grammatical stop words ONLY.
# Unlike scikit-learn's built-in "english" list (which removes words like "system",
# "amount", "bill", "per", and number words), this preserves domain metrics,
# equipment numbers, quarters, and units.
SAFE_STOP_WORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "been", "being", "but", "by",
        "can", "could", "did", "do", "does", "for", "from", "had", "has", "have",
        "how", "i", "if", "in", "into", "is", "it", "its", "of", "on", "or",
        "s", "should", "that", "the", "their", "them", "there", "these", "they",
        "this", "those", "to", "was", "were", "what", "when", "where", "which",
        "who", "whom", "whose", "why", "will", "with", "would",
    }
)

# Preserves dates (2026-08-15, 08/15/2026), currency/decimals/percentages ($1,250.50, 42.5%),
# single-digit equipment IDs (2), quarters (Q3, Q4), units (kWh), and hyphenated IDs (AHU-1).
TOKEN_PATTERN = re.compile(
    r"(?:"
    r"\d{1,4}[-/]\d{1,2}[-/]\d{1,4}"
    r"|\$?\d+(?:,\d{3})*(?:\.\d+)?%?"
    r"|[a-zA-Z0-9]+(?:-[a-zA-Z0-9]+)*"
    r")"
)

def tokenize_preserving_identifiers(text: str) -> list[str]:
    """Tokenize text while keeping numbers, dates, quarters, units, and equipment IDs."""
    if not text:
        return []
    tokens = TOKEN_PATTERN.findall(text.lower())
    return [tok for tok in tokens if tok not in SAFE_STOP_WORDS]


def extract_question_signals(question: str) -> list[dict]:
    """Extract key dates, quarters, years, equipment IDs, and metric constraints via the validator.

    Delegates to app.evidence_validator.extract_question_constraints() so retrieval
    diagnostics and evidence validation always inspect the exact same signals.
    """
    signals: list[dict] = []
    for constraint in extract_question_constraints(question):
        patterns = list(constraint["patterns"])
        signals.append(
            {
                "key": constraint["key"],
                "label": constraint["label"],
                "kind": constraint["kind"],
                "patterns": patterns,
                "pattern": "(?:" + "|".join(patterns) + ")",
            }
        )
    return signals


def inspect_passage_signals(question_signals: list[dict], passage_text: str) -> dict:
    """Check which critical question signals appear in a retrieved passage."""
    if not question_signals:
        return {
            "expected_signals": [],
            "matched_signals": [],
            "missing_signals": [],
            "has_all_signals": True,
            "note": "No specific dates, quarters, equipment IDs, or metric keywords detected in question.",
        }

    text_lower = (passage_text or "").lower()
    matched: list[str] = []
    missing: list[str] = []

    for sig in question_signals:
        if constraint_matches_text(sig, text_lower):
            matched.append(sig["label"])
        else:
            missing.append(sig["label"])

    has_all = len(missing) == 0
    if has_all:
        note = "All key question terms were found in this passage."
    else:
        note = (
            f"Missing key term(s): {', '.join(missing)}. "
            "Do not assume this passage answers the question based on similarity score alone."
        )

    return {
        "expected_signals": [s["label"] for s in question_signals],
        "matched_signals": matched,
        "missing_signals": missing,
        "has_all_signals": has_all,
        "note": note,
    }


def _compute_token_overlap(tokens_a: list[str], tokens_b: list[str]) -> tuple[float, float]:
    """Return (jaccard_similarity, containment_ratio) over content tokens."""
    if not tokens_a or not tokens_b:
        return 0.0, 0.0
    counts_a = Counter(tokens_a)
    counts_b = Counter(tokens_b)
    intersection = sum((counts_a & counts_b).values())
    union = sum((counts_a | counts_b).values())
    min_len = min(len(tokens_a), len(tokens_b))
    jaccard = intersection / union if union > 0 else 0.0
    containment = intersection / min_len if min_len > 0 else 0.0
    return jaccard, containment


def deduplicate_overlapping_candidates(
    candidates: list[dict],
    jaccard_threshold: float = DEFAULT_DEDUP_JACCARD_THRESHOLD,
    containment_threshold: float = DEFAULT_DEDUP_CONTAINMENT_THRESHOLD,
) -> list[dict]:
    """Conservatively remove substantially redundant candidates from the same PDF and page.

    - Never deduplicate across different PDFs (filename) or different pages (page_number).
    - Process candidates in descending similarity_score order so the highest-scoring
      candidate is always retained.
    - Preserve both chunks if each contains distinct numeric/identifier tokens or if the
      lower-scoring candidate matches question signals missing from the retained chunk.
    - Preserve original candidate dicts (chunk_id, filename, page_number, similarity_score).
    """
    if len(candidates) <= 1:
        return list(candidates)

    sorted_candidates = sorted(
        candidates,
        key=lambda item: float(item.get("similarity_score", 0.0)),
        reverse=True,
    )

    retained: list[dict] = []
    retained_by_page: dict[tuple[str, int], list[tuple[dict, list[str], set[str]]]] = {}

    for candidate in sorted_candidates:
        filename = candidate.get("filename", "")
        page_number = int(candidate.get("page_number", 0) or 0)
        page_key = (filename, page_number)

        cand_tokens = tokenize_preserving_identifiers(candidate.get("text", ""))
        cand_nums = {tok for tok in cand_tokens if any(ch.isdigit() for ch in tok)}
        cand_signals = set((candidate.get("signal_check") or {}).get("matched_signals") or [])

        is_redundant = False
        for existing, existing_tokens, existing_nums in retained_by_page.get(page_key, []):
            # Distinct numeric/identifier facts in both chunks -> preserve both
            if (cand_nums - existing_nums) and (existing_nums - cand_nums):
                continue

            # Distinct matched question signals in the lower-scoring candidate -> preserve
            existing_signals = set((existing.get("signal_check") or {}).get("matched_signals") or [])
            if cand_signals - existing_signals:
                continue

            jaccard, containment = _compute_token_overlap(existing_tokens, cand_tokens)
            if jaccard >= jaccard_threshold or containment >= containment_threshold:
                is_redundant = True
                break

        if not is_redundant:
            retained.append(candidate)
            retained_by_page.setdefault(page_key, []).append((candidate, cand_tokens, cand_nums))

    return retained


def resolve_candidate_k(top_k: int, candidate_k: int | None = None) -> int:
    """Return the retrieval candidate pool size before evidence validation."""
    safe_top_k = max(1, int(top_k))
    if candidate_k is not None:
        return max(safe_top_k, int(candidate_k))
    return max(safe_top_k * DEFAULT_CANDIDATE_K_MULTIPLIER, DEFAULT_MIN_CANDIDATE_K)


def select_competitive_diverse_items(
    items: list[dict],
    limit: int,
    min_similarity: float = DEFAULT_MIN_SIMILARITY,
    diversity_score_ratio: float = DEFAULT_DIVERSITY_SCORE_RATIO,
) -> list[dict]:
    """Select up to `limit` items while preserving competitive multi-document coverage.

    Pass 1 reserves one slot per distinct filename ONLY if that document's top
    chunk meets `max(min_similarity, top_score * diversity_score_ratio)`.
    Pass 2 fills any remaining slots by highest similarity score overall.
    """
    if not items or limit <= 0:
        return []

    sorted_items = sorted(
        items,
        key=lambda item: float(item.get("similarity_score", 0.0)),
        reverse=True,
    )
    top_score = float(sorted_items[0].get("similarity_score", 0.0))
    competitive_floor = max(
        float(min_similarity),
        top_score * max(0.0, min(1.0, float(diversity_score_ratio))),
    )

    selected: list[dict] = []
    seen_filenames: set[str] = set()
    selected_ids: set[int] = set()

    # Pass 1: competitive per-document diversity
    for idx, item in enumerate(sorted_items):
        score = float(item.get("similarity_score", 0.0))
        if score < competitive_floor:
            continue
        fname = item.get("filename", "")
        if fname not in seen_filenames:
            seen_filenames.add(fname)
            selected.append(item)
            selected_ids.add(idx)
            if len(selected) >= limit:
                break

    # Pass 2: fill remaining slots with highest-scoring remaining items
    if len(selected) < limit:
        for idx, item in enumerate(sorted_items):
            if idx not in selected_ids:
                selected.append(item)
                selected_ids.add(idx)
                if len(selected) >= limit:
                    break

    selected.sort(
        key=lambda item: float(item.get("similarity_score", 0.0)),
        reverse=True,
    )
    return selected


class BaseRetriever(ABC):
    """Abstract interface for document chunk retrievers.

    Keeping this interface consistent allows adding semantic embeddings or
    hybrid retrieval later without changing Flask routes or templates.
    """

    @abstractmethod
    def retrieve(
        self,
        question: str,
        chunks: list[dict],
        top_k: int = DEFAULT_TOP_K,
        min_similarity: float = DEFAULT_MIN_SIMILARITY,
        candidate_k: int | None = None,
        diversity_score_ratio: float = DEFAULT_DIVERSITY_SCORE_RATIO,
        dedup_jaccard_threshold: float = DEFAULT_DEDUP_JACCARD_THRESHOLD,
        dedup_containment_threshold: float = DEFAULT_DEDUP_CONTAINMENT_THRESHOLD,
    ) -> dict:
        """Return ranked candidate passages for a question from active chunks."""


class TfidfRetriever(BaseRetriever):
    """TF-IDF + cosine similarity retriever using unigrams and bigrams."""

    def __init__(self, ngram_range: tuple[int, int] = (1, 2)) -> None:
        self.ngram_range = ngram_range

    def retrieve(
        self,
        question: str,
        chunks: list[dict],
        top_k: int = DEFAULT_TOP_K,
        min_similarity: float = DEFAULT_MIN_SIMILARITY,
        candidate_k: int | None = None,
        diversity_score_ratio: float = DEFAULT_DIVERSITY_SCORE_RATIO,
        dedup_jaccard_threshold: float = DEFAULT_DEDUP_JACCARD_THRESHOLD,
        dedup_containment_threshold: float = DEFAULT_DEDUP_CONTAINMENT_THRESHOLD,
    ) -> dict:
        clean_question = (question or "").strip()
        if not clean_question:
            return {
                "question": "",
                "results": [],
                "message": "Please enter a question to search the uploaded documents.",
                "signal_warning": None,
                "expected_signals": [],
                "total_chunks_searched": 0,
                "top_score": 0.0,
                "strategy": "tfidf_unigram_bigram",
            }

        valid_chunks = [c for c in chunks if (c.get("text") or "").strip()]
        if not valid_chunks:
            return {
                "question": clean_question,
                "results": [],
                "message": "No searchable text chunks are available in the active PDFs.",
                "signal_warning": None,
                "expected_signals": [],
                "total_chunks_searched": 0,
                "top_score": 0.0,
                "strategy": "tfidf_unigram_bigram",
            }

        chunk_texts = [c["text"] for c in valid_chunks]
        question_signals = extract_question_signals(clean_question)

        # Configure TF-IDF with unigrams + bigrams (ngram_range=(1, 2)), sublinear TF scaling
        # (1 + log(tf)) to prevent repetitive boilerplate from dominating, and custom
        # identifier-preserving tokenization so Q3, Q4, Chiller 2, amounts, and units remain intact.
        vectorizer = TfidfVectorizer(
            tokenizer=tokenize_preserving_identifiers,
            token_pattern=None,
            lowercase=False,
            ngram_range=self.ngram_range,
            sublinear_tf=True,
        )

        try:
            chunk_matrix = vectorizer.fit_transform(chunk_texts)
        except ValueError:
            return {
                "question": clean_question,
                "results": [],
                "message": "No searchable keywords were found in the uploaded documents.",
                "signal_warning": None,
                "expected_signals": [s["label"] for s in question_signals],
                "total_chunks_searched": len(valid_chunks),
                "top_score": 0.0,
                "strategy": "tfidf_unigram_bigram",
            }

        # Expand query conservatively with retrieval-only synonyms so terms like
        # "maintenance" or "energy performance" can match "service"/"serviced" or "energy consumption".
        expanded_query = expand_query_for_retrieval(clean_question)
        question_vector = vectorizer.transform([expanded_query])
        if question_vector.nnz == 0:
            return {
                "question": clean_question,
                "results": [],
                "message": (
                    "No sufficiently relevant information was found in the uploaded documents "
                    "(none of the question's keywords or identifiers appeared in any chunk)."
                ),
                "signal_warning": None,
                "expected_signals": [s["label"] for s in question_signals],
                "total_chunks_searched": len(valid_chunks),
                "top_score": 0.0,
                "strategy": "tfidf_unigram_bigram",
            }

        similarities = cosine_similarity(question_vector, chunk_matrix).flatten()
        sorted_indices = similarities.argsort()[::-1]
        top_score = float(similarities[sorted_indices[0]]) if len(sorted_indices) > 0 else 0.0

        pool_limit = (
            max(1, int(candidate_k))
            if candidate_k is not None
            else max(1, int(top_k))
        )

        eligible_candidates: list[dict] = []
        for idx in sorted_indices:
            score = float(similarities[int(idx)])
            if score <= 0.0 or score < min_similarity:
                break
            chunk = valid_chunks[int(idx)]
            signal_check = inspect_passage_signals(question_signals, chunk["text"])
            eligible_candidates.append(
                {
                    "chunk_id": chunk["chunk_id"],
                    "text": chunk["text"],
                    "filename": chunk["filename"],
                    "page_number": chunk["page_number"],
                    "similarity_score": round(score, 4),
                    "signal_check": signal_check,
                }
            )

        deduped_candidates = deduplicate_overlapping_candidates(
            candidates=eligible_candidates,
            jaccard_threshold=dedup_jaccard_threshold,
            containment_threshold=dedup_containment_threshold,
        )

        results = select_competitive_diverse_items(
            items=deduped_candidates,
            limit=pool_limit,
            min_similarity=min_similarity,
            diversity_score_ratio=diversity_score_ratio,
        )

        message = None
        signal_warning = None

        if not results:
            message = (
                "No sufficiently relevant passages were found in the uploaded documents "
                f"(highest similarity score {top_score:.4f} was below the {min_similarity:.2f} threshold)."
            )
        elif question_signals and not any(
            item["signal_check"]["has_all_signals"] for item in results
        ):
            signal_warning = (
                "Caution: Retrieved passages met the similarity threshold, but none contain "
                "all key dates, quarters, equipment IDs, or metrics from your question. "
                "Inspect the matched vs. missing terms below carefully."
            )

        return {
            "question": clean_question,
            "results": results,
            "message": message,
            "signal_warning": signal_warning,
            "expected_signals": [s["label"] for s in question_signals],
            "total_chunks_searched": len(valid_chunks),
            "top_score": round(top_score, 4),
            "strategy": "tfidf_unigram_bigram",
        }


def get_retriever(strategy: str = "tfidf") -> BaseRetriever:
    """Factory returning the configured retriever implementation."""
    if strategy == "tfidf":
        return TfidfRetriever(ngram_range=(1, 2))
    raise ValueError(f"Unsupported retrieval strategy: {strategy}")


def retrieve_relevant_chunks(
    question: str,
    chunks: list[dict],
    top_k: int = DEFAULT_TOP_K,
    min_similarity: float = DEFAULT_MIN_SIMILARITY,
    candidate_k: int | None = None,
    diversity_score_ratio: float = DEFAULT_DIVERSITY_SCORE_RATIO,
    dedup_jaccard_threshold: float = DEFAULT_DEDUP_JACCARD_THRESHOLD,
    dedup_containment_threshold: float = DEFAULT_DEDUP_CONTAINMENT_THRESHOLD,
) -> dict:
    """Convenience wrapper using the default modular retriever."""
    retriever = get_retriever("tfidf")
    return retriever.retrieve(
        question=question,
        chunks=chunks,
        top_k=top_k,
        min_similarity=min_similarity,
        candidate_k=candidate_k,
        diversity_score_ratio=diversity_score_ratio,
        dedup_jaccard_threshold=dedup_jaccard_threshold,
        dedup_containment_threshold=dedup_containment_threshold,
    )
