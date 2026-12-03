# DocTrace — Document-Grounded PDF Q&A Workspace

**DocTrace** is a Flask web application that lets users upload **2 to 3 PDF documents** into an isolated chat workspace and ask questions answered strictly from the uploaded text, complete with **original filename and page-number citations**.

To reduce unsupported claims, DocTrace separates **lexical TF-IDF retrieval** from **rule-based factual evidence validation** before and after calling the Groq LLM API, refusing to generate an answer (`Insufficient Evidence`) when passages do not match the requested equipment, quarter, year, date, or metric.

---

## Key Features

- **Multi-PDF Workspaces:** Upload 2–3 PDFs (up to **25 MB** total per batch) with magic-header (`%PDF-`) and PyMuPDF structural validation.
- **Page-Traceable Chunking:** Extracts text page by page and splits each page into ~500-word paragraph-aware chunks with 75-word overlap (never crossing page boundaries).
- **Scoped SQLite Persistence:** Stores chats, document metadata, text chunks, conversation messages, and JSON citations in SQLite (`instance/doc_qa.db` by default), strictly isolated per `chat_id`.
- **TF-IDF Retrieval Pipeline:** Unigram + bigram TF-IDF (`sublinear_tf=True`) with identifier-preserving tokenization, conservative retrieval-only query expansion, same-page deduplication, and competitive multi-document diversity.
- **Pre- & Post-Generation Validation:** Verifies quarters, years, dates, equipment IDs, local entity/quarter contexts, and metric constraints before calling Groq and again on the generated answer.
- **Application-Owned Citations:** The application maps LLM-referenced `chunk_id` values back to verified SQLite metadata (`original_filename`, `page_number`) and builds sentence-centered excerpts.
- **Modern Workspace UI:** Dark navigation sidebar (`DocTrace`), 3-slot upload preview with size meter, starter prompts, collapsible `Verified Sources`, Search Settings (`top_k`, `min_similarity`), and collapsed diagnostic panels.

---

## How I split the PDFs

PDF extraction and splitting are implemented in [`app/pdf_processor.py`](app/pdf_processor.py), and persisted metadata is managed in [`app/database.py`](app/database.py).

### 1. Chunking Strategy

- **Target chunk size:** `TARGET_CHUNK_WORDS = 500` words.
- **Overlap size:** `OVERLAP_WORDS = 75` words (~15% overlap between consecutive chunks on the same page).
- **Both page-wise and paragraph-wise splitting:**
  1. `extract_pages_from_pdf()` opens each PDF with `pymupdf.open()` and reads text **page by page**, assigning 1-based page numbers (`page_number = page_index + 1`).
  2. `process_pdf_into_chunks()` loops through each non-empty page independently and calls `chunk_page_text()` on that page's text alone.
  3. Inside each page, `chunk_page_text()` splits the text on blank lines (`\n\s*\n`) into **paragraphs**, normalizes extra whitespace, and packs whole paragraphs into a chunk up to the 500-word limit. When adding the next paragraph would exceed 500 words, the current chunk is saved and the trailing **75 words** (`current_words[-75:]`) are carried forward into the start of the next chunk. If a single paragraph is longer than 500 words, it is sliced into overlapping 500-word word windows stepping by `425` words (`target_words - overlap_words`).
- **Page boundaries:** **Chunks never cross page boundaries.** Because `chunk_page_text()` runs separately per page, every chunk belongs strictly to one PDF and one page number.

### 2. Why This Approach Was Chosen

- **Why ~500 words:** A 500-word chunk is large enough to keep related sentences, maintenance log rows, or metric breakdowns together, while staying focused enough that TF-IDF cosine similarity is not diluted across unrelated sections of a multi-page report. It also lets up to `top_k` (default `3`) chunks fit cleanly inside the LLM prompt.
- **Why ~75 words of overlap:** When a long page is split into multiple chunks, 75 words (~3–5 sentences) of trailing overlap preserves continuity across chunk boundaries so an entity name, date, or qualifier is not separated from its value at a split point.
- **Why page-wise processing:** Keeping chunks strictly within individual page boundaries ensures every retrieved chunk maps cleanly to a single verifiable `page_number`. Even when two pages discuss related topics, a citation will never report an ambiguous multi-page range.

### 3. Tracking Original Filenames and Page Numbers

DocTrace preserves exact source ownership from file upload all the way to the citation cards shown in the UI:

1. **Preserving the original filename on disk (`save_validated_pdfs()`):**
   When PDFs are uploaded, the sanitized client filename (`os.path.basename(...)`) is saved as `original_filename`, while the PDF bytes are written to `uploads/` under a random UUID filename (`stored_filename = f"{uuid.uuid4().hex}.pdf"`) to avoid path issues and filename collisions. The mapping is also recorded in `uploads/manifest.json`.
2. **Attaching metadata during chunking (`process_pdf_into_chunks()`, `extract_and_chunk_documents()`):**
   Every generated chunk dictionary carries its source `"filename"` (`original_filename`), `"stored_filename"`, and exact 1-based `"page_number"`.
3. **Persisting relationships in SQLite (`create_chat_with_documents_and_chunks()`):**
   Inside a single atomic transaction:
   - `documents` stores `id`, `chat_id`, `original_filename`, `stored_filename`, `page_count`, `size_kb`, and `uploaded_at`.
   - `chunks` stores `id`, `document_id` (foreign key to `documents.id`), `chat_id` (foreign key to `chats.id`), `page_number`, `chunk_index` (1-based sequence within that document), and `text`.
4. **Loading and displaying citations (`get_chunks_for_chat()`, `GroqLLMService`, `index.html`):**
   - When answering a question, `get_chunks_for_chat()` joins `chunks` with `documents` (`WHERE ch.chat_id = ? AND d.chat_id = ?`) and returns `ch.id AS chunk_id`, `d.original_filename AS filename`, and `ch.page_number`.
   - The LLM receives only `[PASSAGE chunk_id=...]` and text, and returns integer `supporting_chunk_ids`.
   - `GroqLLMService._validate_and_ground_response()` resolves those IDs against the verified `accepted_chunks` lookup—so **the application, never the LLM, supplies `filename` and `page_number`** alongside a sentence-centered excerpt (`_build_relevant_excerpt()`).
   - Citations are stored in `messages.citations_json` and displayed in the chat thread under **Verified Sources** with the original filename, page number, similarity score, and excerpt.

---

## Technology Stack

| Component | Implementation |
| :--- | :--- |
| **Language** | Python (tested on Python 3.12.7) |
| **Web Framework** | Flask (`app/__init__.py`, Blueprint `main_bp` in `app/routes.py`), Jinja2 templates |
| **PDF Extraction** | PyMuPDF (`import pymupdf`) |
| **Database** | SQLite (`sqlite3` with `PRAGMA foreign_keys = ON;`) |
| **Retrieval** | `scikit-learn` (`TfidfVectorizer`, `cosine_similarity`) — lexical retrieval |
| **Evidence Validation** | Custom rule-based constraint & context validator (`RuleBasedEvidenceValidator`) |
| **LLM Provider** | Groq Python SDK (`groq`, JSON mode at `temperature=0.0`) |
| **Environment Loading** | `python-dotenv` |
| **Frontend** | Server-rendered HTML, vanilla CSS, vanilla ES6 JavaScript |

---

## Project Structure

```text
Doc_upload/
├── app.py                              # Local Flask entry point (127.0.0.1:5000)
├── requirements.txt                    # Python dependencies
├── .env.example                        # Environment variable template
├── .gitignore                          # Excludes .venv, .env*, caches, uploads/, instance/, *.db
├── app/
│   ├── __init__.py                     # create_app(), config, 25 MB upload limit, DB init, 413 handler
│   ├── routes.py                       # Routes: /, /chats/new, /chats/<id>, /upload, /ask
│   ├── pdf_processor.py                # Upload validation, UUID storage, page-wise extraction & chunking
│   ├── database.py                     # SQLite schema, atomic chat/doc/chunk creation, message storage
│   ├── retriever.py                    # TfidfRetriever, query expansion, deduplication, diversity selection
│   ├── evidence_validator.py           # Pre- and post-generation rule-based factual evidence checks
│   ├── llm_service.py                  # GroqLLMService, strict JSON prompt, citation & excerpt builder
│   ├── templates/
│   │   └── index.html                  # DocTrace workspace UI template
│   └── static/
│       ├── css/style.css               # Workspace styling and responsive breakpoints
│       └── js/app.js                   # Upload 3-slot preview, sidebar accessibility, composer controls
└── benchmarks/
    ├── benchmark_dataset.json          # 38-question benchmark dataset (31 answerable, 7 unanswerable)
    ├── benchmark_tfidf.py              # Reproducible retrieval + validation benchmark script
    ├── benchmark_results.json          # Machine-readable benchmark output
    └── BENCHMARK_REPORT.md             # Written baseline benchmark report
```

---

## Retrieval & Evidence Validation Architecture

Request flow for `POST /ask` (`app/routes.py`):

1. **Chat-Scoped Chunk Loading:** Loads chunks strictly for the validated `chat_id` from SQLite.
2. **Candidate Pool Expansion:** Expands `top_k` (default `3`, configurable `1–10`) to `candidate_k = max(top_k * 3, 10)` (`10` by default) so relevant lower-ranked chunks can reach validation.
3. **Lexical TF-IDF Retrieval (`app/retriever.py`):**
   - Uses `TfidfVectorizer` with `ngram_range=(1, 2)`, `sublinear_tf=True`, `SAFE_STOP_WORDS` (retaining units, numbers, and domain nouns), and `tokenize_preserving_identifiers()` (preserving tokens like `Q3`, `Q4`, `AHU-4`, `MTR-SRV-01`, `1,248,600`, `$1,250.50`).
   - Applies conservative retrieval-only synonym expansion (`expand_query_for_retrieval()`), filters below `min_similarity` (default `0.10`), performs conservative same-PDF/same-page deduplication (`jaccard >= 0.70` or `containment >= 0.75`, keeping distinct numbers/signals), and reserves competitive multi-document diversity slots (`diversity_score_ratio = 0.45`).
4. **Pre-Generation Validation (`RuleBasedEvidenceValidator.validate()`):**
   - Extracts hard constraints from the question: quarters (`Q1`–`Q4`), years, numeric dates, months, equipment IDs (`Chiller 2`, `Chiller 2A`, `Unit B`, `AHU-4`, etc.), strict metric families (`cost`, `consumption`, `capacity`, `share`, `solar`), topical activity terms (`maintenance`, `metering`), fault confirmations, and zone scopes.
   - Isolates equipment-local sentences (with safe adjacent-sentence anaphora resolution) and competing-quarter contexts so facts from `Chiller 1` or `Q3` cannot satisfy `Chiller 2` or `Q4`.
   - Allows bounded multi-document/multi-passage synthesis for cross-document queries (`allow_collective_topic_split` and `allow_equip_complementary_split`).
   - If validation fails, the Groq call is **skipped** and an `Insufficient Evidence` response is saved and displayed.
5. **Grounded Generation & Post-Generation Validation:**
   - Truncates accepted chunks via `select_competitive_diverse_items(..., limit=top_k)` and prompts `GroqLLMService` (`temperature=0.0`, JSON object output).
   - Verifies non-empty `supporting_chunk_ids`, attaches application-owned source metadata and sentence-centered excerpts (`_build_relevant_excerpt()`), and runs `RuleBasedEvidenceValidator.validate_answer()` to catch swapped quarters, unsupported years, missing equipment IDs, or unverified numbers/dates.

> **Important Scope Note:** Retrieval is strictly lexical (TF-IDF, not dense semantic embeddings), and validation is rule-based. While these safeguards strongly reduce mismatched or unsupported answers, they do not guarantee 100% immunity to paraphrasing gaps or subtle reasoning errors outside explicit rule coverage.

---

## Database Schema (`app/database.py`)

SQLite enforces foreign keys (`PRAGMA foreign_keys = ON;`) with four cascaded tables:

- **`chats`**: `id` (PK), `title`, `created_at`
- **`documents`**: `id` (PK), `chat_id` (FK → `chats.id`), `original_filename`, `stored_filename`, `page_count`, `size_kb`, `uploaded_at` (`UNIQUE(chat_id, stored_filename)`)
- **`chunks`**: `id` (PK), `document_id` (FK → `documents.id`), `chat_id` (FK → `chats.id`), `page_number`, `chunk_index`, `text` (`UNIQUE(document_id, chunk_index)`)
- **`messages`**: `id` (PK), `chat_id` (FK → `chats.id`), `role` (`'user'` or `'assistant'`), `content`, `sufficient_evidence`, `model_name`, `citations_json`, `created_at`

If database persistence fails during `/upload`, the SQLite transaction rolls back automatically and `remove_uploaded_files()` deletes only the newly written PDFs from `uploads/`.

---

## Benchmark Summary

Evaluated with `benchmarks/benchmark_tfidf.py` over `benchmarks/benchmark_dataset.json` (**2 assignment PDFs, 5 chunks, 38 questions: 31 answerable, 7 unanswerable**):

- **Retrieval (`top_k=3`, `candidate_k=10`, `min_similarity=0.10`):**
  - `Recall@1`: `0.8172` | `Recall@3`: `0.9247` | `MRR`: `0.9355`
- **End-to-End Pre-Generation Validation (`N = 38`, current `benchmark_results.json`):**
  - `TP = 30`, `TN = 7`, `FP = 0`, `FN = 1` (`Q01` below `0.10` threshold)
  - `FPR = 0.0` | `FNR = 0.0323` | **Accuracy = `0.9737` (97.37%)**
- **Adversarial Validation Suite (`N = 14`, `ADV01`–`ADV14`):**
  - `TP = 2`, `TN = 12`, `FP = 0`, `FN = 0` (`FPR = 0.0`, `FNR = 0.0`)

**Benchmark Limitations:** The evaluation corpus contains 5 single-chunk pages (so same-page deduplication and `Recall@5`/`Recall@10` differentiation are not stressed in this dataset), `6 / 7` unanswerable queries still exceeded `0.10` TF-IDF similarity before being stopped by `RuleBasedEvidenceValidator`, and `benchmark_tfidf.py` expects the two benchmark PDFs to be present in `uploads/`.

---

## Local Setup & Running

### 1. Prerequisites
- Python **3.10+** (verified on Python **3.12.7**)
- A valid **Groq API key** (`GROQ_API_KEY`)

### 2. Installation

```bash
python -m venv .venv
# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -r requirements.txt
```

### 3. Environment Configuration

Copy `.env.example` to `.env` and replace the placeholder values with your own secrets (never commit `.env`):

```env
FLASK_DEBUG=true
SECRET_KEY=replace-with-a-random-secret-key
GROQ_API_KEY=your-real-groq-api-key
# Optional: leave blank to auto-select an active chat model
# GROQ_MODEL=llama-3.3-70b-versatile
```

Optional variable supported by `create_app()`:
- `DATABASE_PATH`: Custom path for the SQLite file (defaults to `instance/doc_qa.db`).

### 4. Start the Application

```bash
python app.py
```

Open `http://127.0.0.1:5000` in your browser, upload 2–3 PDFs (up to 25 MB total), and click **Start Chat**.

---

## Deployment Notes

- **Persistent storage required:** Both SQLite (`instance/doc_qa.db`) and uploaded PDFs (`uploads/`) are stored on the local filesystem. Deploy with persistent mounted disk storage so chats and PDFs survive restarts.
- **Production WSGI server:** `app.py` runs Flask's development server (`127.0.0.1:5000`) and `requirements.txt` does not include a production WSGI server. For production, install and run a WSGI server (such as `gunicorn` or `waitress`) against `app:app`, configure reverse-proxy upload limits `>= 25M`, set `FLASK_DEBUG=false`, and supply a strong `SECRET_KEY`.
