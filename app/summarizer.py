import re

from app.evidence_validator import extract_question_constraints

DEFAULT_SUMMARY_MAX_CHUNKS = 6

_EXPLICIT_SUMMARY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:summarize|summarise|summarization|summarisation)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:give|provide|write|make|create|show|prepare)\s+(?:me\s+)?"
        r"(?:a\s+|an\s+)?(?:brief\s+|concise\s+|short\s+|overall\s+|high[- ]level\s+)?"
        r"(?:summary|overview|recap|rundown)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:summary|overview)\s+(?:of|for|across)\s+"
        r"(?:the\s+|all\s+|both\s+|these\s+|my\s+|uploaded\s+)?"
        r"(?:pdfs?|documents?|files?|reports?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:main|key)\s+(?:points|takeaways|highlights|findings|themes)\s+"
        r"(?:of|in|from|across)\s+"
        r"(?:the\s+|all\s+|both\s+|these\s+|my\s+|uploaded\s+)?"
        r"(?:pdfs?|documents?|files?|reports?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:main|key)\s+(?:points|takeaways|highlights)\s+(?:from|of|across)\s+"
        r"(?:both|all|uploaded)\b",
        re.IGNORECASE,
    ),
)


def is_summarization_request(question: str) -> bool:
    """Return True only for constraint-free whole/multi-document summary requests.

    Any question containing specific dates, quarters, years, months, equipment IDs,
    metrics, faults, or zone scopes stays on the strict factual TF-IDF + validation path.
    """
    clean_q = (question or "").strip()
    if not clean_q:
        return False

    if extract_question_constraints(clean_q):
        return False

    return any(pattern.search(clean_q) for pattern in _EXPLICIT_SUMMARY_PATTERNS)


def sample_representative_chunks(
    chunks: list[dict],
    max_chunks: int = DEFAULT_SUMMARY_MAX_CHUNKS,
) -> list[dict]:
    """Select up to `max_chunks` non-empty chunks round-robin across all documents.

    Preserves document insertion order, sorts each document's chunks by
    (page_number, chunk_index, chunk_id), avoids duplicates, and represents every
    non-empty document whenever the budget permits.
    """
    if not chunks or max_chunks <= 0:
        return []

    buckets: dict[object, list[dict]] = {}
    for chunk in chunks:
        if not (chunk.get("text") or "").strip():
            continue
        doc_key = (
            chunk.get("document_id")
            if chunk.get("document_id") is not None
            else chunk.get("filename", "")
        )
        buckets.setdefault(doc_key, []).append(chunk)

    if not buckets:
        return []

    ordered_lists: list[list[dict]] = []
    for doc_chunks in buckets.values():
        sorted_doc = sorted(
            doc_chunks,
            key=lambda c: (
                int(c.get("page_number") or 0),
                int(c.get("chunk_index") or 0),
                int(c.get("chunk_id") or 0),
            ),
        )
        ordered_lists.append(sorted_doc)

    selected: list[dict] = []
    seen_ids: set[int] = set()
    round_idx = 0

    while len(selected) < max_chunks:
        added_this_round = False
        for doc_chunks in ordered_lists:
            if round_idx >= len(doc_chunks):
                continue
            candidate = doc_chunks[round_idx]
            cid = candidate.get("chunk_id")
            if cid is not None:
                if cid in seen_ids:
                    continue
                seen_ids.add(cid)

            item = dict(candidate)
            item["similarity_score"] = 1.0
            selected.append(item)
            added_this_round = True
            if len(selected) >= max_chunks:
                break

        if not added_this_round:
            break
        round_idx += 1

    return selected
