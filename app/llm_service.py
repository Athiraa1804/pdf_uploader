import json
import os
import re
from groq import (
    APIConnectionError,
    APIError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    Groq,
    RateLimitError,
)
from app.evidence_validator import (
    _extract_required_constraints,
    constraint_matches_text,
    extract_entity_local_contexts,
    get_evidence_validator,
    split_sentences_safely,
)

# Preference order when auto-selecting an active chat model from the user's Groq account.
# If GROQ_MODEL is explicitly set in .env, that value is used instead.
PREFERRED_CHAT_MODELS = (
    "llama-3.3-70b-versatile",
    "openai/gpt-oss-120b",
    "llama-3.1-8b-instant",
    "openai/gpt-oss-20b",
    "qwen/qwen3-32b",
)

NON_CHAT_MODEL_KEYWORDS = (
    "whisper",
    "guard",
    "tts",
    "orpheus",
    "playai",
    "safeguard",
)

STRICT_SYSTEM_PROMPT = """You are a strict document-grounded question-answering assistant.
You must answer the user's question ONLY using the retrieved PDF passages supplied in the user message.

CRITICAL RULES:
1. Use ONLY facts explicitly stated in the supplied PDF passages. Do NOT use general knowledge, training knowledge, or external assumptions.
2. NEVER invent numbers, dates, quarters, years, percentages, units, equipment details, or events.
3. Do NOT infer or extrapolate missing information unless the supplied passages explicitly support it.
4. If the supplied passages do not contain enough evidence to answer the question, set "sufficient_evidence" to false and clearly state that the information could not be found in the uploaded documents.
5. Never substitute a different quarter, year, metric, or equipment identifier (for example, do NOT use Q3 data to answer a Q4 question, do NOT use Chiller 1 data to answer a Chiller 2 question, and do NOT use energy consumption to answer an energy cost question).
6. Pay strict attention to which specific equipment ID, date, or metric each value belongs to. If a passage lists multiple equipment items (such as Chiller 1 and Chiller 2), verify which item actually owns the date or fact before answering.
7. REPORTING PERIOD CLARITY: Whenever the supplied passages tie a figure or ranking to a specific reporting period (such as "in Q3 2026", a month, or a year), you MUST explicitly state that exact period inside your answer sentence (for example: "HVAC used the most energy in Q3 2026, accounting for 58% of total consumption."), even if the user's question did not name a period. Never phrase a period-specific finding as an all-time or full-year fact.
8. MULTI-PASSAGE & CROSS-DOCUMENT SYNTHESIS: You may combine facts explicitly stated across multiple supplied passages/documents when answering a multi-part question, and include all contributing chunk_id values in "supporting_chunk_ids". However, NEVER infer or assume that a specific piece of equipment is responsible for a system's total energy consumption unless the supplied passages explicitly establish that relationship.
9. If multiple supplied passages conflict, disclose the conflict clearly instead of guessing or picking an unsupported figure.
10. Do NOT claim any information exists in a PDF unless it is present in the supplied passages.
11. Identify ONLY the integer chunk_id values of the passages you actually relied upon in "supporting_chunk_ids".

Return ONLY a valid JSON object with this exact structure:
{
  "sufficient_evidence": true,
  "answer": "Clear, concise answer grounded strictly in the passages.",
  "supporting_chunk_ids": [1]
}

If evidence is insufficient, return:
{
  "sufficient_evidence": false,
  "answer": "The requested information could not be found in the uploaded documents.",
  "supporting_chunk_ids": []
}"""

SUMMARY_SYSTEM_PROMPT = """You are a strict document-grounded summarization assistant.
You must summarize the uploaded PDF documents ONLY using the representative PDF passages supplied in the user message.

CRITICAL RULES:
1. Summarize ONLY facts explicitly stated in the supplied PDF passages. Do NOT use general knowledge or external assumptions.
2. NEVER invent numbers, dates, quarters, years, percentages, units, equipment details, or unsupported conclusions.
3. Cover each represented document separately with a brief, clear summary of its main points, followed by a concise combined synthesis across the represented documents.
4. Include ONLY the integer chunk_id values of passages you relied upon in "supporting_chunk_ids", covering every summarized section and represented document.
5. Do NOT claim any information exists in a PDF unless it is present in the supplied passages.
6. Whenever the passages tie a figure to a specific reporting period (such as "Q3 2026"), preserve that period accurately.
7. If the supplied passages contain no usable content to summarize, set "sufficient_evidence" to false.

Return ONLY a valid JSON object with this exact structure:
{
  "sufficient_evidence": true,
  "answer": "Document-by-document summary and combined synthesis grounded strictly in the passages.",
  "supporting_chunk_ids": [1, 2]
}"""


EXCERPT_STOP_WORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "been", "by", "did", "do",
        "does", "for", "from", "had", "has", "have", "how", "in", "into", "is",
        "it", "its", "of", "on", "or", "that", "the", "their", "there", "these",
        "this", "those", "to", "was", "were", "what", "when", "where", "which",
        "who", "why", "will", "with",
    }
)


def _split_sentences_safely(text: str) -> list[str]:
    """Delegate to the shared sentence splitter in evidence_validator."""
    return split_sentences_safely(text)


def _window_around_offset(text: str, focus_pos: int, max_chars: int) -> str:
    """Center a clean word-boundary window of up to `max_chars` around `focus_pos`."""
    if len(text) <= max_chars:
        return text

    half = max_chars // 2
    start = max(0, focus_pos - half)
    end = start + max_chars
    if end > len(text):
        end = len(text)
        start = max(0, end - max_chars)

    # Snap to word boundaries so numbers/units (e.g. 0.45 AED/kWh, 1,248,600 kWh) are not split
    if start > 0:
        space_after = text.find(" ", start)
        if 0 < space_after < end - 20:
            start = space_after + 1
    if end < len(text):
        space_before = text.rfind(" ", start, end)
        if space_before > start + 20:
            end = space_before

    window = text[start:end].strip()
    if start > 0:
        window = "... " + window
    if end < len(text):
        window = window + "..."
    return window


def _center_excerpt_on_sentences(text: str, question: str, max_chars: int) -> str:
    """Pick the highest-relevance sentence(s) for `question` and expand surrounding context."""
    sentences = _split_sentences_safely(text)
    constraints = _extract_required_constraints(question)
    q_terms = {
        tok
        for tok in re.findall(r"[a-z0-9]+(?:[.,/-][a-z0-9]+)*", (question or "").lower())
        if len(tok) >= 2 and tok not in EXCERPT_STOP_WORDS
    }

    if not sentences:
        # Fallback if segmentation yields nothing
        sentences = [text]

    best_idx = 0
    best_score = -1.0
    sent_scores: list[float] = []

    for idx, sent in enumerate(sentences):
        sent_lower = sent.lower()
        constraint_hits = sum(
            1 for c in constraints if constraint_matches_text(c, sent_lower)
        )
        term_hits = sum(
            1 for term in q_terms if re.search(rf"\b{re.escape(term)}\b", sent_lower)
        )
        score = float(constraint_hits * 3 + term_hits)
        if score > 0 and re.search(r"\d", sent_lower):
            score += 0.5
        sent_scores.append(score)
        if score > best_score:
            best_score = score
            best_idx = idx

    # Safe fallback when a single sentence/block exceeds max_chars or no hits matched cleanly
    if best_score <= 0 or len(sentences[best_idx]) > max_chars:
        target_block = sentences[best_idx] if best_score > 0 else text
        block_lower = target_block.lower()
        hit_positions: list[int] = []
        for c in constraints:
            for pat in c.get("patterns", []):
                m = re.search(pat, block_lower)
                if m:
                    hit_positions.append(m.start())
                    break
        for term in q_terms:
            m = re.search(rf"\b{re.escape(term)}\b", block_lower)
            if m:
                hit_positions.append(m.start())

        if hit_positions:
            # Find position with highest local hit density within max_chars
            best_pos = hit_positions[0]
            best_cluster = 0
            half_win = max_chars // 2
            for pos in hit_positions:
                cluster = sum(1 for p in hit_positions if abs(p - pos) <= half_win)
                if cluster > best_cluster:
                    best_cluster = cluster
                    best_pos = pos
            return _window_around_offset(target_block, best_pos, max_chars)

        return _window_around_offset(text, 0, max_chars)

    # Expand symmetrically around best_idx while staying within max_chars
    left = best_idx
    right = best_idx
    chosen = [sentences[best_idx]]
    current_len = len(sentences[best_idx])

    while True:
        can_left = left > 0
        can_right = right < len(sentences) - 1
        if not can_left and not can_right:
            break

        left_cand_len = len(sentences[left - 1]) + 1 if can_left else max_chars + 1
        right_cand_len = len(sentences[right + 1]) + 1 if can_right else max_chars + 1
        left_fit = can_left and (current_len + left_cand_len <= max_chars)
        right_fit = can_right and (current_len + right_cand_len <= max_chars)

        if not left_fit and not right_fit:
            break

        # Prefer expanding toward the higher-scoring neighbor (or right if tied)
        if left_fit and (not right_fit or sent_scores[left - 1] > sent_scores[right + 1]):
            left -= 1
            chosen.insert(0, sentences[left])
            current_len += left_cand_len
        else:
            right += 1
            chosen.append(sentences[right])
            current_len += right_cand_len

    excerpt = " ".join(chosen)
    if left > 0:
        excerpt = "... " + excerpt
    if right < len(sentences) - 1:
        excerpt = excerpt + "..."
    return excerpt


def _build_relevant_excerpt(text: str, question: str, max_chars: int = 380) -> str:
    """Return a sentence-centred excerpt of a cited chunk around the most relevant facts.

    Handles flattened multi-sentence PDF text, equipment local contexts, decimals,
    abbreviations, dates, and units, while safely falling back if segmentation fails.
    """
    clean_text = (text or "").strip()
    if len(clean_text) <= max_chars:
        return clean_text

    constraints = _extract_required_constraints(question)
    equip_patterns = [
        pat for c in constraints if c["kind"] == "equipment" for pat in c["patterns"]
    ]

    if equip_patterns:
        local_contexts = extract_entity_local_contexts(clean_text, equip_patterns)
        if local_contexts:
            focused = " ... ".join(local_contexts)
            if len(focused) <= max_chars:
                return focused
            return _center_excerpt_on_sentences(focused, question, max_chars)

    return _center_excerpt_on_sentences(clean_text, question, max_chars)


class GroqLLMService:
    """Handles strict document-grounded answer generation using the Groq API."""

    def __init__(self) -> None:
        self._cached_model_id: str | None = None

    def _get_api_key(self) -> str:
        api_key = (os.getenv("GROQ_API_KEY") or "").strip()
        if not api_key or api_key == "your_groq_api_key_here":
            raise ValueError(
                "Groq API key is missing. Please add your GROQ_API_KEY to the .env file."
            )
        return api_key

    def _select_model(self, client: Groq) -> str:
        """Choose a supported chat model from GROQ_MODEL or the live Groq models list."""
        configured_model = (os.getenv("GROQ_MODEL") or "").strip()
        if configured_model:
            return configured_model

        if self._cached_model_id:
            return self._cached_model_id

        models_response = client.models.list()
        available_ids: list[str] = []

        for model in getattr(models_response, "data", []):
            model_id = getattr(model, "id", "")
            is_active = getattr(model, "active", True)
            if not model_id or not is_active:
                continue
            lower_id = model_id.lower()
            if any(bad in lower_id for bad in NON_CHAT_MODEL_KEYWORDS):
                continue
            available_ids.append(model_id)

        if not available_ids:
            raise RuntimeError(
                "No active chat completion models were found on your Groq account."
            )

        for preferred in PREFERRED_CHAT_MODELS:
            if preferred in available_ids:
                self._cached_model_id = preferred
                return preferred

        self._cached_model_id = available_ids[0]
        return self._cached_model_id

    @staticmethod
    def _build_user_prompt(
        question: str,
        accepted_chunks: list[dict],
        summary_mode: bool = False,
    ) -> str:
        """Format only chunk_id and text so the application—not the LLM—owns citations."""
        passage_blocks = []
        for chunk in accepted_chunks:
            if summary_mode:
                doc_name = chunk.get("filename", "Document")
                passage_blocks.append(
                    f"[PASSAGE chunk_id={chunk['chunk_id']} document={doc_name}]\n{chunk['text']}"
                )
            else:
                passage_blocks.append(
                    f"[PASSAGE chunk_id={chunk['chunk_id']}]\n{chunk['text']}"
                )
        joined_passages = "\n\n---\n\n".join(passage_blocks)
        if summary_mode:
            return (
                f"SUMMARIZATION REQUEST:\n{question}\n\n"
                f"REPRESENTATIVE PDF PASSAGES:\n{joined_passages}\n\n"
                "Remember: Respond strictly with JSON using only the passages above. "
                "Summarize each represented document separately, then provide a brief combined "
                "synthesis, and include supporting chunk_id values from every summarized section."
            )
        return (
            f"QUESTION:\n{question}\n\n"
            f"RETRIEVED PDF PASSAGES:\n{joined_passages}\n\n"
            "Remember: Respond strictly with JSON using only the passages above, "
            "and explicitly state the source reporting period (e.g., Q3 2026) if the passage scopes a figure to one."
        )

    @staticmethod
    def _validate_and_ground_response(
        raw_text: str,
        question: str,
        accepted_chunks: list[dict],
        model_id: str,
    ) -> dict:
        """Parse Groq JSON, verify entity/period grounding, and attach real PDF metadata."""
        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError:
            return {
                "success": False,
                "sufficient_evidence": False,
                "answer": "",
                "citations": [],
                "model": model_id,
                "error": "The AI returned an invalid non-JSON response. Please try again.",
            }

        if not isinstance(payload, dict):
            return {
                "success": False,
                "sufficient_evidence": False,
                "answer": "",
                "citations": [],
                "model": model_id,
                "error": "The AI returned an unexpected response format.",
            }

        sufficient = payload.get("sufficient_evidence")
        answer = payload.get("answer")
        raw_chunk_ids = payload.get("supporting_chunk_ids", [])

        if not isinstance(sufficient, bool) or not isinstance(answer, str) or not answer.strip():
            return {
                "success": False,
                "sufficient_evidence": False,
                "answer": "",
                "citations": [],
                "model": model_id,
                "error": "The AI response was missing required answer fields.",
            }

        if not isinstance(raw_chunk_ids, list):
            raw_chunk_ids = []

        # Map chunk IDs strictly against the actual chunks sent to the LLM.
        # The application determines filename and page_number—never the LLM.
        chunks_by_id = {int(c["chunk_id"]): c for c in accepted_chunks}
        verified_citations: list[dict] = []
        cited_chunks: list[dict] = []
        seen_sources: set[tuple[str, int, int]] = set()

        for cid in raw_chunk_ids:
            try:
                int_cid = int(cid)
            except (TypeError, ValueError):
                continue

            matched_chunk = chunks_by_id.get(int_cid)
            if not matched_chunk:
                continue

            dedupe_key = (
                matched_chunk["filename"],
                matched_chunk["page_number"],
                int_cid,
            )
            if dedupe_key in seen_sources:
                continue
            seen_sources.add(dedupe_key)
            cited_chunks.append(matched_chunk)

            verified_citations.append(
                {
                    "chunk_id": int_cid,
                    "filename": matched_chunk["filename"],
                    "page_number": matched_chunk["page_number"],
                    "similarity_score": matched_chunk.get("similarity_score"),
                    "excerpt": _build_relevant_excerpt(matched_chunk["text"], question),
                }
            )

        if not sufficient:
            return {
                "success": True,
                "sufficient_evidence": False,
                "answer": answer.strip(),
                "citations": [],
                "model": model_id,
                "error": None,
            }

        # Refuse to display a "supported" answer if no valid source chunk IDs matched
        if not verified_citations:
            return {
                "success": True,
                "sufficient_evidence": False,
                "answer": (
                    "The model could not link its answer to verified source passages in the "
                    "uploaded documents, so the answer was withheld."
                ),
                "citations": [],
                "model": model_id,
                "error": None,
            }

        # Post-generation entity, quarter, and fact-binding verification
        validator = get_evidence_validator("rule_based")
        is_grounded, fail_reason = validator.validate_answer(
            question=question,
            answer=answer.strip(),
            cited_chunks=cited_chunks,
        )
        if not is_grounded:
            return {
                "success": True,
                "sufficient_evidence": False,
                "answer": (
                    "Insufficient verified evidence: "
                    f"{fail_reason} The generated answer was withheld."
                ),
                "citations": [],
                "model": model_id,
                "error": None,
            }

        return {
            "success": True,
            "sufficient_evidence": True,
            "answer": answer.strip(),
            "citations": verified_citations,
            "model": model_id,
            "error": None,
        }

    def generate_grounded_answer(
        self,
        question: str,
        accepted_chunks: list[dict],
        summary_mode: bool = False,
    ) -> dict:
        """Generate a strictly grounded answer from pre-validated PDF chunks."""
        if not accepted_chunks:
            return {
                "success": True,
                "sufficient_evidence": False,
                "answer": "No sufficiently relevant evidence was found in the uploaded documents.",
                "citations": [],
                "model": None,
                "error": None,
            }

        try:
            api_key = self._get_api_key()
        except ValueError as exc:
            return {
                "success": False,
                "sufficient_evidence": False,
                "answer": "",
                "citations": [],
                "model": None,
                "error": str(exc),
            }

        client = Groq(api_key=api_key, timeout=30.0)

        system_prompt = SUMMARY_SYSTEM_PROMPT if summary_mode else STRICT_SYSTEM_PROMPT

        try:
            model_id = self._select_model(client)
            completion = client.chat.completions.create(
                model=model_id,
                temperature=0.0,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": system_prompt},
                    {
                        "role": "user",
                        "content": self._build_user_prompt(
                            question, accepted_chunks, summary_mode=summary_mode
                        ),
                    },
                ],
            )
            raw_content = completion.choices[0].message.content or ""
            return self._validate_and_ground_response(
                raw_text=raw_content,
                question=question,
                accepted_chunks=accepted_chunks,
                model_id=model_id,
            )

        except AuthenticationError:
            return {
                "success": False,
                "sufficient_evidence": False,
                "answer": "",
                "citations": [],
                "model": None,
                "error": "Groq API authentication failed. Please check that your GROQ_API_KEY in .env is valid.",
            }
        except RateLimitError:
            return {
                "success": False,
                "sufficient_evidence": False,
                "answer": "",
                "citations": [],
                "model": None,
                "error": "Groq API rate limit reached. Please wait a moment and try again.",
            }
        except (APIConnectionError, APITimeoutError):
            return {
                "success": False,
                "sufficient_evidence": False,
                "answer": "",
                "citations": [],
                "model": None,
                "error": "Could not connect to the Groq API. Please check your internet connection and try again.",
            }
        except APIStatusError as exc:
            return {
                "success": False,
                "sufficient_evidence": False,
                "answer": "",
                "citations": [],
                "model": None,
                "error": f"Groq API returned an unexpected status error (HTTP {exc.status_code}).",
            }
        except APIError:
            return {
                "success": False,
                "sufficient_evidence": False,
                "answer": "",
                "citations": [],
                "model": None,
                "error": "A Groq API error occurred while generating the answer.",
            }
        except Exception:
            return {
                "success": False,
                "sufficient_evidence": False,
                "answer": "",
                "citations": [],
                "model": None,
                "error": "An unexpected error occurred while contacting the LLM service.",
            }
