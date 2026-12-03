import json
import os
import re
import uuid
import pymupdf

MIN_PDF_COUNT = 2
MAX_PDF_COUNT = 3
PDF_MAGIC_HEADER = b"%PDF-"
MANIFEST_FILENAME = "manifest.json"

# Phase 3 chunking defaults
TARGET_CHUNK_WORDS = 500
OVERLAP_WORDS = 75


def load_upload_manifest(upload_folder: str) -> dict:
    """Load the mapping of stored UUID filenames to original PDF metadata."""
    manifest_path = os.path.join(upload_folder, MANIFEST_FILENAME)
    if not os.path.exists(manifest_path):
        return {}
    try:
        with open(manifest_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_upload_manifest(upload_folder: str, manifest: dict) -> None:
    """Persist the mapping of stored filenames to original filenames."""
    os.makedirs(upload_folder, exist_ok=True)
    manifest_path = os.path.join(upload_folder, MANIFEST_FILENAME)
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)


def list_stored_pdfs(upload_folder: str) -> list[dict]:
    """Return metadata records for all PDF files currently stored in uploads/."""
    if not os.path.isdir(upload_folder):
        return []

    manifest = load_upload_manifest(upload_folder)
    records: list[dict] = []

    for entry in sorted(os.listdir(upload_folder)):
        if not entry.lower().endswith(".pdf"):
            continue
        file_path = os.path.join(upload_folder, entry)
        if not os.path.isfile(file_path):
            continue

        meta = manifest.get(entry, {})
        records.append(
            {
                "original_filename": meta.get("original_filename", entry),
                "stored_filename": entry,
                "page_count": meta.get("page_count"),
                "size_kb": meta.get(
                    "size_kb", round(os.path.getsize(file_path) / 1024, 1)
                ),
            }
        )

    return records


def validate_pdf_file(file_storage) -> tuple[bool, str | None, bytes | None, int]:
    """Validate that an uploaded FileStorage object is a genuine, readable PDF.

    Returns:
        (is_valid, error_message, file_bytes, page_count)
    """
    original_name = os.path.basename((file_storage.filename or "").strip())
    if not original_name:
        return False, "One of the selected files has no filename.", None, 0

    if not original_name.lower().endswith(".pdf"):
        return (
            False,
            f"'{original_name}' is not a PDF file. Only .pdf files are allowed.",
            None,
            0,
        )

    # Read file bytes safely from the beginning of the upload stream
    file_storage.stream.seek(0)
    file_bytes = file_storage.read()

    if not file_bytes:
        return False, f"'{original_name}' is empty (0 bytes) and cannot be uploaded.", None, 0

    # Verify the PDF magic header (%PDF-) so renamed text/image files fail fast
    if not file_bytes.startswith(PDF_MAGIC_HEADER):
        return (
            False,
            f"'{original_name}' is not a genuine PDF file (invalid file header).",
            None,
            0,
        )

    # Use PyMuPDF to confirm the file structure is valid and readable
    try:
        with pymupdf.open(stream=file_bytes, filetype="pdf") as doc:
            if doc.needs_pass:
                return (
                    False,
                    f"'{original_name}' is password-protected. Please upload an unlocked PDF.",
                    None,
                    0,
                )
            if not doc.is_pdf or doc.page_count < 1:
                return (
                    False,
                    f"'{original_name}' is not a readable PDF document.",
                    None,
                    0,
                )
            page_count = doc.page_count
    except Exception:
        return (
            False,
            f"'{original_name}' could not be read as a valid PDF (it may be corrupted).",
            None,
            0,
        )

    return True, None, file_bytes, page_count


def save_validated_pdfs_with_bytes(
    files: list,
    upload_folder: str,
) -> tuple[list[dict], dict[str, bytes], list[str]]:
    """Validate 2-3 uploaded PDFs, save locally, and return transient PDF bytes.

    All files in the batch are validated before any file is written to disk.
    Original filenames are preserved separately from the generated stored filenames.
    Raw PDF bytes are returned only transiently in memory and are never written
    to manifest.json or metadata records.

    Returns:
        (saved_files_metadata, pdf_bytes_by_stored_filename, error_messages)
    """
    # Filter out empty file inputs when no file was chosen
    selected_files = [f for f in files if f and f.filename and f.filename.strip()]

    if not selected_files:
        return [], {}, [f"Please select between {MIN_PDF_COUNT} and {MAX_PDF_COUNT} PDF files to upload."]

    if len(selected_files) < MIN_PDF_COUNT:
        return [], {}, [
            f"Please upload at least {MIN_PDF_COUNT} PDF files simultaneously "
            f"(you selected {len(selected_files)})."
        ]

    if len(selected_files) > MAX_PDF_COUNT:
        return [], {}, [
            f"You can upload a maximum of {MAX_PDF_COUNT} PDF files at once "
            f"(you selected {len(selected_files)})."
        ]

    validated_items: list[tuple[str, bytes, int]] = []
    errors: list[str] = []

    for file_storage in selected_files:
        is_valid, error_msg, file_bytes, page_count = validate_pdf_file(file_storage)
        if not is_valid:
            errors.append(error_msg)
        else:
            original_name = os.path.basename(file_storage.filename.strip())
            validated_items.append((original_name, file_bytes, page_count))

    # Reject the whole batch if any single file failed validation
    if errors:
        return [], {}, errors

    os.makedirs(upload_folder, exist_ok=True)
    manifest = load_upload_manifest(upload_folder)
    saved_records: list[dict] = []
    pdf_bytes_by_stored_name: dict[str, bytes] = {}

    for original_name, file_bytes, page_count in validated_items:
        # Generate a random UUID filename on disk to prevent collisions or path issues
        stored_filename = f"{uuid.uuid4().hex}.pdf"
        destination_path = os.path.join(upload_folder, stored_filename)

        with open(destination_path, "wb") as output_file:
            output_file.write(file_bytes)

        record = {
            "original_filename": original_name,
            "stored_filename": stored_filename,
            "page_count": page_count,
            "size_kb": round(len(file_bytes) / 1024, 1),
        }
        saved_records.append(record)
        manifest[stored_filename] = record
        pdf_bytes_by_stored_name[stored_filename] = file_bytes

    save_upload_manifest(upload_folder, manifest)
    return saved_records, pdf_bytes_by_stored_name, []


def save_validated_pdfs(files: list, upload_folder: str) -> tuple[list[dict], list[str]]:
    """Validate a batch of 2-3 uploaded PDFs and save them with unique filenames.

    All files in the batch are validated before any file is written to disk.
    Original filenames are preserved separately from the generated stored filenames.

    Returns:
        (saved_files_metadata, error_messages)
    """
    saved_records, _pdf_bytes_map, errors = save_validated_pdfs_with_bytes(
        files, upload_folder
    )
    return saved_records, errors


def _extract_pages_from_doc(doc) -> list[dict]:
    """Extract 1-based page text entries from an open PyMuPDF document."""
    pages: list[dict] = []
    for page_index, page in enumerate(doc):
        raw_text = page.get_text("text") or ""
        pages.append(
            {
                "page_number": page_index + 1,
                "text": raw_text,
            }
        )
    return pages


def extract_pages_from_bytes(pdf_bytes: bytes) -> list[dict]:
    """Extract text page by page from in-memory PDF bytes using PyMuPDF.

    Page numbers always start at 1 (matching human-readable PDF page numbers).
    """
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        return _extract_pages_from_doc(doc)


def extract_pages_from_pdf(pdf_path: str) -> list[dict]:
    """Extract text page by page from a PDF using PyMuPDF.

    Page numbers always start at 1 (matching human-readable PDF page numbers).
    """
    with pymupdf.open(pdf_path) as doc:
        return _extract_pages_from_doc(doc)


def chunk_page_text(
    page_text: str,
    target_words: int = TARGET_CHUNK_WORDS,
    overlap_words: int = OVERLAP_WORDS,
) -> list[str]:
    """Split a single page's text into chunks of ~target_words with ~overlap_words.

    Prefers splitting on paragraph boundaries without letting chunks grow
    excessively large if a single paragraph exceeds target_words.
    """
    cleaned_page = page_text.replace("\r\n", "\n").strip()
    if not cleaned_page:
        return []

    # Split on blank lines to identify paragraphs while normalizing extra spaces inside each
    raw_paragraphs = re.split(r"\n\s*\n", cleaned_page)
    paragraphs = [" ".join(p.split()) for p in raw_paragraphs if p.strip()]
    if not paragraphs:
        return []

    step = max(1, target_words - overlap_words)
    chunks: list[str] = []
    current_words: list[str] = []

    for paragraph in paragraphs:
        para_words = paragraph.split()

        # Case 1: Single paragraph is larger than target_words -> slice with word windows
        if len(para_words) > target_words:
            if current_words:
                chunks.append(" ".join(current_words))
                overlap = current_words[-overlap_words:] if overlap_words > 0 else []
                combined_words = overlap + para_words
            else:
                combined_words = para_words

            start = 0
            while start < len(combined_words):
                end = start + target_words
                piece = combined_words[start:end]
                if end >= len(combined_words):
                    # Leave the tail in current_words so any short paragraph after it can attach
                    current_words = piece
                    break
                chunks.append(" ".join(piece))
                start += step
            continue

        # Case 2: Normal paragraph -> flush current chunk if adding it would exceed target_words
        if current_words and len(current_words) + len(para_words) > target_words:
            chunks.append(" ".join(current_words))
            overlap = current_words[-overlap_words:] if overlap_words > 0 else []
            current_words = overlap + para_words
        else:
            current_words.extend(para_words)

    if current_words:
        chunks.append(" ".join(current_words))

    return chunks


def _chunk_pages(
    pages: list[dict],
    original_filename: str,
    start_chunk_id: int = 1,
) -> tuple[dict, list[dict]]:
    """Build document summary and metadata-rich chunks from extracted page dicts."""
    chunks: list[dict] = []
    pages_with_text = 0
    next_chunk_id = start_chunk_id

    for page in pages:
        page_text = page["text"]
        if not page_text.strip():
            continue

        pages_with_text += 1
        page_chunks = chunk_page_text(page_text)

        for chunk_text in page_chunks:
            chunks.append(
                {
                    "chunk_id": next_chunk_id,
                    "text": chunk_text,
                    "filename": original_filename,
                    "page_number": page["page_number"],
                }
            )
            next_chunk_id += 1

    warning = None
    if pages_with_text == 0:
        warning = (
            "No extractable text found in this PDF "
            "(it may contain only scanned images)."
        )

    summary = {
        "original_filename": original_filename,
        "total_pages": len(pages),
        "pages_with_text": pages_with_text,
        "chunks_count": len(chunks),
        "warning": warning,
    }

    return summary, chunks


def process_pdf_bytes_into_chunks(
    pdf_bytes: bytes,
    original_filename: str,
    start_chunk_id: int = 1,
) -> tuple[dict, list[dict]]:
    """Extract text page by page from PDF bytes and build metadata-rich chunks.

    Each page is chunked independently so content from different pages is never mixed.
    """
    pages = extract_pages_from_bytes(pdf_bytes)
    return _chunk_pages(pages, original_filename, start_chunk_id=start_chunk_id)


def process_pdf_into_chunks(
    pdf_path: str,
    original_filename: str,
    start_chunk_id: int = 1,
) -> tuple[dict, list[dict]]:
    """Extract text page by page from one PDF and build metadata-rich chunks.

    Each page is chunked independently so content from different pages is never mixed.
    """
    pages = extract_pages_from_pdf(pdf_path)
    return _chunk_pages(pages, original_filename, start_chunk_id=start_chunk_id)


def extract_and_chunk_documents(
    pdf_records: list[dict],
    upload_folder: str | None = None,
    pdf_bytes_map: dict[str, bytes] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Extract and chunk a list of uploaded PDF records.

    Uses transient in-memory bytes from `pdf_bytes_map` (keyed by `stored_filename`)
    when available, falling back to `upload_folder` disk paths for backward compatibility.

    Returns:
        (document_summaries, all_chunks)
    """
    document_summaries: list[dict] = []
    all_chunks: list[dict] = []
    next_chunk_id = 1

    for record in pdf_records:
        stored_filename = record["stored_filename"]
        original_filename = record["original_filename"]
        pdf_bytes = pdf_bytes_map.get(stored_filename) if pdf_bytes_map else None

        try:
            if pdf_bytes is not None:
                summary, doc_chunks = process_pdf_bytes_into_chunks(
                    pdf_bytes=pdf_bytes,
                    original_filename=original_filename,
                    start_chunk_id=next_chunk_id,
                )
            else:
                if not upload_folder:
                    raise FileNotFoundError("Missing upload folder")
                pdf_path = os.path.join(upload_folder, stored_filename)
                if not os.path.isfile(pdf_path):
                    raise FileNotFoundError(pdf_path)
                summary, doc_chunks = process_pdf_into_chunks(
                    pdf_path=pdf_path,
                    original_filename=original_filename,
                    start_chunk_id=next_chunk_id,
                )
            for chunk in doc_chunks:
                chunk["stored_filename"] = stored_filename
            document_summaries.append(summary)
            all_chunks.extend(doc_chunks)
            next_chunk_id += len(doc_chunks)
        except FileNotFoundError:
            document_summaries.append(
                {
                    "original_filename": original_filename,
                    "total_pages": record.get("page_count") or 0,
                    "pages_with_text": 0,
                    "chunks_count": 0,
                    "warning": "Stored PDF file could not be found on disk.",
                }
            )
        except Exception:
            document_summaries.append(
                {
                    "original_filename": original_filename,
                    "total_pages": record.get("page_count") or 0,
                    "pages_with_text": 0,
                    "chunks_count": 0,
                    "warning": "Could not extract text from this PDF.",
                }
            )

    return document_summaries, all_chunks


def remove_uploaded_files(stored_filenames: list[str], upload_folder: str) -> None:
    """Remove only the specified stored PDF files (used when rolling back a failed upload)."""
    for stored_name in stored_filenames:
        safe_name = os.path.basename(stored_name or "")
        if not safe_name:
            continue
        file_path = os.path.join(upload_folder, safe_name)
        if os.path.isfile(file_path):
            try:
                os.remove(file_path)
            except OSError:
                pass
