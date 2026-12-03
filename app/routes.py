import logging

from flask import Blueprint, current_app, redirect, render_template, request, session, url_for
from app.database import (
    create_chat_with_documents_and_chunks,
    get_chat,
    get_chunks_for_chat,
    get_documents_for_chat,
    get_messages_for_chat,
    list_chats,
    save_message,
)
from app.evidence_validator import get_evidence_validator
from app.llm_service import GroqLLMService
from app.pdf_processor import extract_and_chunk_documents
from app.retriever import (
    DEFAULT_DIVERSITY_SCORE_RATIO,
    DEFAULT_MIN_SIMILARITY,
    DEFAULT_TOP_K,
    get_retriever,
    resolve_candidate_k,
    select_competitive_diverse_items,
)
from app.summarizer import (
    DEFAULT_SUMMARY_MAX_CHUNKS,
    is_summarization_request,
    sample_representative_chunks,
)

# A Blueprint groups related routes so they can live in their own file
main_bp = Blueprint("main", __name__)

logger = logging.getLogger(__name__)

MAX_PREVIEW_PER_DOC = 2
PREVIEW_CHAR_LIMIT = 220

# Shared service instance so discovered Groq model selection is cached across requests
_LLM_SERVICE = GroqLLMService()


def _build_chunk_previews(chunks: list[dict]) -> list[dict]:
    """Return up to 2 sample chunk previews per PDF so every file can be verified."""
    previews: list[dict] = []
    counts_by_file: dict[str, int] = {}

    for chunk in chunks:
        filename = chunk["filename"]
        shown_for_file = counts_by_file.get(filename, 0)
        if shown_for_file >= MAX_PREVIEW_PER_DOC:
            continue

        text = chunk["text"]
        preview_text = (
            text[:PREVIEW_CHAR_LIMIT] + "..."
            if len(text) > PREVIEW_CHAR_LIMIT
            else text
        )
        previews.append(
            {
                "chunk_id": chunk["chunk_id"],
                "filename": filename,
                "page_number": chunk["page_number"],
                "word_count": len(text.split()),
                "preview": preview_text,
            }
        )
        counts_by_file[filename] = shown_for_file + 1

    return previews


def _get_db_target() -> str:
    """Return the resolved database target (PostgreSQL DSN or SQLite file path)."""
    return current_app.config.get("DATABASE_TARGET") or current_app.config["DATABASE_PATH"]


def _get_validated_chat(db_path: str, raw_chat_id) -> dict | None:
    """Parse and validate a chat ID against SQLite; never trusts unvalidated IDs."""
    try:
        chat_id = int(raw_chat_id)
    except (TypeError, ValueError):
        return None
    return get_chat(db_path, chat_id)


def _render_page(active_chat: dict | None = None, **kwargs):
    """Render index.html with persisted chat history and strictly scoped chat data."""
    db_path = _get_db_target()
    chats = list_chats(db_path)

    chat_documents: list[dict] = []
    chat_messages: list[dict] = []
    if active_chat is not None:
        chat_documents = get_documents_for_chat(db_path, active_chat["id"])
        chat_messages = get_messages_for_chat(db_path, active_chat["id"])

    defaults = {
        "errors": [],
        "chats": chats,
        "active_chat": active_chat,
        "chat_documents": chat_documents,
        "chat_messages": chat_messages,
        "uploaded_files": [],
        "extraction_summaries": [],
        "chunk_previews": [],
        "total_chunks": 0,
        "question": "",
        "retrieval_result": None,
        "validation_result": None,
        "llm_result": None,
        "top_k": DEFAULT_TOP_K,
        "min_similarity": DEFAULT_MIN_SIMILARITY,
    }
    defaults.update(kwargs)
    return render_template("index.html", **defaults)


@main_bp.route("/", methods=["GET"])
def home():
    """Render the main Q&A page, restoring the active chat only if valid in SQLite."""
    db_path = _get_db_target()
    active_chat = None

    raw_session_id = session.get("active_chat_id")
    if raw_session_id is not None:
        active_chat = _get_validated_chat(db_path, raw_session_id)
        if active_chat is None:
            session.pop("active_chat_id", None)

    return _render_page(active_chat=active_chat)


@main_bp.route("/chats/new", methods=["POST"])
def new_chat():
    """Clear the active chat selection so the user can upload a new set of PDFs."""
    session.pop("active_chat_id", None)
    return redirect(url_for("main.home"))


@main_bp.route("/chats/<int:chat_id>", methods=["GET"])
def open_chat(chat_id: int):
    """Validate chat_id and load that chat's documents and message history."""
    db_path = _get_db_target()
    active_chat = _get_validated_chat(db_path, chat_id)

    if active_chat is None:
        if session.get("active_chat_id") == chat_id:
            session.pop("active_chat_id", None)
        return _render_page(
            active_chat=None,
            errors=[f"Chat #{chat_id} could not be found."],
        ), 404

    session["active_chat_id"] = active_chat["id"]
    return _render_page(active_chat=active_chat)


@main_bp.route("/upload", methods=["POST"])
def upload_pdfs():
    """Validate/store 2-3 PDFs via the active backend, extract in memory, and persist atomically."""
    storage_backend = current_app.extensions["storage"]
    db_path = _get_db_target()
    files = request.files.getlist("pdfs")

    try:
        uploaded_files, pdf_bytes_by_name, errors = storage_backend.save_validated_pdfs_with_bytes(
            files
        )
    except Exception as storage_exc:
        logger.warning(
            "Storage backend upload failed cleanly: %s",
            type(storage_exc).__name__,
        )
        raw_session_id = session.get("active_chat_id")
        active_chat = _get_validated_chat(db_path, raw_session_id)
        return (
            _render_page(
                active_chat=active_chat,
                errors=["Failed to store the uploaded PDFs. Please try again."],
            ),
            500,
        )

    if errors:
        if isinstance(pdf_bytes_by_name, dict):
            pdf_bytes_by_name.clear()
        raw_session_id = session.get("active_chat_id")
        active_chat = _get_validated_chat(db_path, raw_session_id)
        return _render_page(active_chat=active_chat, errors=errors), 400

    stored_keys = [f["stored_filename"] for f in uploaded_files]

    def _cleanup_stored_batch() -> None:
        if not stored_keys:
            return
        try:
            storage_backend.delete_files(stored_keys)
        except Exception as cleanup_exc:
            logger.warning(
                "Rollback cleanup failed for %d uploaded PDF(s): %s",
                len(stored_keys),
                type(cleanup_exc).__name__,
            )

    try:
        try:
            extraction_summaries, all_chunks = extract_and_chunk_documents(
                uploaded_files,
                pdf_bytes_map=pdf_bytes_by_name,
            )
        except Exception as extract_exc:
            logger.warning(
                "PDF extraction failed after storage upload: %s",
                type(extract_exc).__name__,
            )
            _cleanup_stored_batch()
            return (
                _render_page(
                    active_chat=None,
                    errors=["Failed to extract text from the uploaded PDFs. Please try again."],
                ),
                500,
            )
    finally:
        if isinstance(pdf_bytes_by_name, dict):
            pdf_bytes_by_name.clear()

    try:
        new_chat_id = create_chat_with_documents_and_chunks(
            db_path=db_path,
            uploaded_files=uploaded_files,
            chunks=all_chunks,
        )
    except Exception:
        # Clean up ONLY the newly saved objects/files from this failed upload batch
        _cleanup_stored_batch()
        return (
            _render_page(
                active_chat=None,
                errors=["Failed to save the uploaded documents to the database. Please try again."],
            ),
            500,
        )

    # Load persisted chunks so previews display the real database chunk IDs
    persisted_chunks = get_chunks_for_chat(db_path, new_chat_id)
    chunk_previews = _build_chunk_previews(persisted_chunks)

    session["active_chat_id"] = new_chat_id
    active_chat = get_chat(db_path, new_chat_id)

    return _render_page(
        active_chat=active_chat,
        uploaded_files=uploaded_files,
        extraction_summaries=extraction_summaries,
        chunk_previews=chunk_previews,
        total_chunks=len(persisted_chunks),
    )


@main_bp.route("/ask", methods=["POST"])
def ask_question():
    """Retrieve SQLite chunks strictly for the validated chat, run Phase 5 checks, and save history."""
    db_path = _get_db_target()
    raw_chat_id = request.form.get("chat_id") or session.get("active_chat_id")
    question = request.form.get("question", "")

    try:
        min_similarity = float(
            request.form.get("min_similarity", DEFAULT_MIN_SIMILARITY)
        )
        min_similarity = max(0.0, min(1.0, min_similarity))
    except (TypeError, ValueError):
        min_similarity = DEFAULT_MIN_SIMILARITY

    try:
        top_k = int(request.form.get("top_k", DEFAULT_TOP_K))
        top_k = max(1, min(10, top_k))
    except (TypeError, ValueError):
        top_k = DEFAULT_TOP_K

    active_chat = _get_validated_chat(db_path, raw_chat_id)
    if active_chat is None:
        return (
            _render_page(
                active_chat=None,
                errors=[
                    "No valid chat is selected. Please upload 2-3 PDFs or open an existing chat first."
                ],
                question=question,
                top_k=top_k,
                min_similarity=min_similarity,
            ),
            404 if raw_chat_id else 400,
        )

    chat_id = active_chat["id"]
    session["active_chat_id"] = chat_id

    try:
        chat_chunks = get_chunks_for_chat(db_path, chat_id)

        if is_summarization_request(question):
            clean_question = (question or "").strip()
            sampled_chunks = sample_representative_chunks(
                chat_chunks,
                max_chunks=DEFAULT_SUMMARY_MAX_CHUNKS,
            )
            non_empty_count = sum(
                1 for chunk in chat_chunks if (chunk.get("text") or "").strip()
            )
            if sampled_chunks:
                retrieval_result = {
                    "question": clean_question,
                    "results": sampled_chunks,
                    "message": None,
                    "signal_warning": None,
                    "expected_signals": [],
                    "total_chunks_searched": non_empty_count,
                    "top_score": 1.0,
                    "strategy": "representative_summary_sampling",
                }
                validation_result = {
                    "is_sufficient": True,
                    "accepted_chunks": sampled_chunks,
                    "rejected_chunks": [],
                    "expected_checks": [],
                    "reason": None,
                }
                llm_result = _LLM_SERVICE.generate_grounded_answer(
                    question=clean_question,
                    accepted_chunks=sampled_chunks,
                    summary_mode=True,
                )
            else:
                reason = "No searchable text chunks are available in the active PDFs."
                retrieval_result = {
                    "question": clean_question,
                    "results": [],
                    "message": reason,
                    "signal_warning": None,
                    "expected_signals": [],
                    "total_chunks_searched": 0,
                    "top_score": 0.0,
                    "strategy": "representative_summary_sampling",
                }
                validation_result = {
                    "is_sufficient": False,
                    "accepted_chunks": [],
                    "rejected_chunks": [],
                    "expected_checks": [],
                    "reason": reason,
                }
                llm_result = {
                    "success": True,
                    "sufficient_evidence": False,
                    "answer": reason,
                    "citations": [],
                    "model": None,
                    "error": None,
                }
        else:
            # Step 1: Retrieve a wider candidate pool strictly from this chat_id
            candidate_k = resolve_candidate_k(top_k)
            retriever = get_retriever("tfidf")
            retrieval_result = retriever.retrieve(
                question=question,
                chunks=chat_chunks,
                top_k=top_k,
                min_similarity=min_similarity,
                candidate_k=candidate_k,
                diversity_score_ratio=DEFAULT_DIVERSITY_SCORE_RATIO,
            )

            # Step 2: Validate the full candidate pool before truncating to top_k
            validator = get_evidence_validator("rule_based")
            validation_result = validator.validate(
                question=retrieval_result["question"],
                retrieval_result=retrieval_result,
            )

            # Step 3: Retain the highest-ranked top_k accepted chunks (with competitive diversity)
            # and call Groq ONLY when pre-generation evidence validation passes.
            if validation_result["is_sufficient"]:
                final_accepted_chunks = select_competitive_diverse_items(
                    items=validation_result["accepted_chunks"],
                    limit=top_k,
                    min_similarity=min_similarity,
                    diversity_score_ratio=DEFAULT_DIVERSITY_SCORE_RATIO,
                )
                validation_result["accepted_chunks"] = final_accepted_chunks
                llm_result = _LLM_SERVICE.generate_grounded_answer(
                    question=retrieval_result["question"],
                    accepted_chunks=final_accepted_chunks,
                )
            else:
                llm_result = {
                    "success": True,
                    "sufficient_evidence": False,
                    "answer": validation_result["reason"],
                    "citations": [],
                    "model": None,
                    "error": None,
                }

        # Step 4: Persist both user question and assistant response (including Insufficient Evidence)
        if llm_result["success"] and retrieval_result["question"]:
            save_message(
                db_path=db_path,
                chat_id=chat_id,
                role="user",
                content=retrieval_result["question"],
            )
            save_message(
                db_path=db_path,
                chat_id=chat_id,
                role="assistant",
                content=llm_result["answer"],
                sufficient_evidence=llm_result["sufficient_evidence"],
                model_name=llm_result.get("model"),
                citations=llm_result.get("citations") or [],
            )
    except Exception as ask_exc:
        logger.warning("Question processing failed cleanly: %s", type(ask_exc).__name__)
        return (
            _render_page(
                active_chat=active_chat,
                errors=["An unexpected error occurred while processing your question. Please try again."],
                question=question,
                top_k=top_k,
                min_similarity=min_similarity,
            ),
            500,
        )

    ask_errors = (
        [llm_result.get("error") or "Failed to generate an answer. Please try again."]
        if not llm_result["success"]
        else []
    )

    return _render_page(
        active_chat=active_chat,
        errors=ask_errors,
        question="" if llm_result["success"] else retrieval_result["question"],
        retrieval_result=retrieval_result,
        validation_result=validation_result,
        llm_result=llm_result,
        top_k=top_k,
        min_similarity=min_similarity,
    )
