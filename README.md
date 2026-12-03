# DocTrace — Document-Grounded PDF Q&A Workspace

**DocTrace** is a Flask web application that lets users upload **2 to 3 PDF documents** into an isolated chat workspace, ask factual questions, or generate cross-document summaries answered strictly from the uploaded text, complete with **original filename and page-number citations**.

To reduce unsupported claims, DocTrace separates **lexical TF-IDF retrieval** from **rule-based factual evidence validation** before and after calling the Groq LLM API, refusing to generate an answer (`Insufficient Evidence`) when passages do not match the requested equipment, quarter, year, date, or metric. In production, it runs on **Render** with **Supabase PostgreSQL** and **Supabase Storage**, while retaining zero-config **SQLite** and local filesystem storage for local development.

---

## Live Demo

- **Production URL (Render):** `https://pdf-uploader-05r1.onrender.com/` *(placeholder — replace manually with your deployed Render URL)*

---

## Key Features

- **Multi-PDF Workspaces:** Upload 2–3 PDFs (up to **25 MB** total per batch) with `%PDF-` magic-header and PyMuPDF structural validation.
- **Document-Grounded Question Answering:** Answers factual questions strictly from retrieved passages using Groq in deterministic JSON mode (`temperature=0.0`).
- **Original Filename & Page-Number Citations:** The application—not the LLM—maps cited `chunk_id` values back to verified document metadata (`original_filename`, `page_number`) and builds sentence-centered excerpts under **Verified Sources**.
- **Insufficient Evidence Handling:** Pre- and post-generation checks (`RuleBasedEvidenceValidator`) block or reject unsupported queries when quarters, years, dates, equipment IDs, or metrics lack matching evidence.
- **Multi-PDF Summarization:** Explicitly supports whole-document and multi-document summary requests (e.g., *"Summarize the key points across all uploaded documents"*) using an isolated 6-chunk round-robin representative-sampling pipeline without weakening factual Q&A safeguards.
- **Persistent Chat History:** Stores chats, uploaded document metadata, extracted chunks, messages, and citations scoped strictly by `chat_id` in **Supabase PostgreSQL** (production) or **SQLite** (local).
- **Dual Storage & Database Backends:** Uses **Supabase Storage** (private bucket) + **Supabase PostgreSQL** in production so uploads and retrieval never rely on ephemeral container disk, and defaults to local `uploads/` + SQLite locally.
- **Workspace UI:** Warm, minimal light-theme workspace with blue accents, collapsible chat sidebar (`DocTrace`), 3-slot upload preview with size meter, starter prompts, Search Settings (`top_k`, `min_similarity`), copy-answer controls, and collapsed diagnostic panels.

---

## Architecture Overview

| Component | Implementation |
| :--- | :--- |
| **Backend & WSGI** | Flask application factory (`create_app()` in `app/__init__.py`), Blueprint `main_bp` (`app/routes.py`), Jinja2 templates; served on Render via Gunicorn (`app:create_app()`) and locally via `python app.py` (`127.0.0.1:5000`) |
| **PDF Extraction & Chunking** | PyMuPDF (`import pymupdf`) in `app/pdf_processor.py` with transient in-memory byte extraction (`extract_pages_from_bytes`) |
| **Storage Abstraction** | `app/storage.py` — `SupabaseStorageBackend` (`httpx` REST client for private buckets) in production; `LocalStorageBackend` locally |
| **Database Layer** | `app/database.py` — dual SQLite (`sqlite3`) / PostgreSQL (`psycopg[binary]`) adapter; production schema in `migrations/001_initial_postgres.sql` |
| **Lexical Retrieval** | `app/retriever.py` — `scikit-learn` (`TfidfVectorizer`, `cosine_similarity`), identifier-preserving tokenization, query expansion, dedup & diversity |
| **Evidence Validation** | `app/evidence_validator.py` — custom pre- and post-generation rule-based constraint & context validator (`RuleBasedEvidenceValidator`) |
| **Summarization Pipeline** | `app/summarizer.py` — constraint-aware `is_summarization_request()` and deterministic round-robin `sample_representative_chunks()` |
| **LLM Generation** | `app/llm_service.py` — `GroqLLMService` (`groq` SDK, `STRICT_SYSTEM_PROMPT` & `SUMMARY_SYSTEM_PROMPT`, JSON output, citation grounder) |
| **Deployment** | Render Web Service (`gunicorn`), Supabase PostgreSQL (Transaction Pooler recommended), Supabase Storage |
| **Frontend** | Server-rendered HTML (`app/templates/index.html`), vanilla CSS (`app/static/css/style.css`), vanilla ES6 JS (`app/static/js/app.js`) |

---

## How DocTrace Works (End-to-End Flow)

### 1. Upload, Storage & In-Memory Extraction (`POST /upload`)
1. **Batch Validation:** `upload_pdfs()` (`app/routes.py`) delegates to `current_app.extensions["storage"].save_validated_pdfs_with_bytes(files)`, enforcing 2–3 PDFs, a 25 MB total request limit (`MAX_CONTENT_LENGTH`), `%PDF-` magic bytes, and valid PyMuPDF page structure.
2. **Backend Storage & Rollback Safety:**
   - **Local mode (`STORAGE_BACKEND=local`):** Writes each PDF under a UUID filename to `UPLOAD_FOLDER` (`uploads/` by default) and updates `manifest.json`.
   - **Supabase mode (`STORAGE_BACKEND=supabase`):** Uploads each PDF (`Content-Type: application/pdf`, `x-upsert: false`) to the configured private Supabase Storage bucket (`SUPABASE_STORAGE_BUCKET`, default `doctrace-pdfs`) via `/storage/v1/object/{bucket}/{object_key}` using the `apikey` header. If a later upload in the batch fails, earlier objects in that batch are automatically deleted.
3. **In-Memory Text Extraction & Chunking:** Both backends return transient in-memory `pdf_bytes_map` keyed by `stored_filename`. `extract_and_chunk_documents()` passes those bytes directly to PyMuPDF (`pymupdf.open(stream=pdf_bytes, filetype="pdf")`) and clears the byte map in a `finally` block—so production extraction never depends on persistent local disk files.
4. **Atomic Database Persistence:** `create_chat_with_documents_and_chunks()` writes the `chats`, `documents`, and `chunks` rows inside a single SQLite or PostgreSQL transaction. If extraction or DB persistence fails, `_cleanup_stored_batch()` removes only the newly uploaded files/objects from that batch.

### 2. How PDFs Are Split into Chunks

PDF extraction and splitting are implemented in [`app/pdf_processor.py`](app/pdf_processor.py), and persisted metadata is managed in [`app/database.py`](app/database.py).

#### Chunking Strategy

- **Target chunk size:** `TARGET_CHUNK_WORDS = 500` words.
- **Overlap size:** `OVERLAP_WORDS = 75` words (~15% overlap between consecutive chunks on the same page).
- **Both page-wise and paragraph-wise splitting:**
  1. `extract_pages_from_bytes()` (or `extract_pages_from_pdf()` for disk fallback) opens each PDF with PyMuPDF and reads text **page by page**, assigning 1-based page numbers (`page_number = page_index + 1`).
  2. `process_pdf_bytes_into_chunks()` / `process_pdf_into_chunks()` loops through each non-empty page independently and calls `chunk_page_text()` on that page's text alone.
  3. Inside each page, `chunk_page_text()` splits the text on blank lines (`\n\s*\n`) into **paragraphs**, normalizes extra whitespace, and packs whole paragraphs into a chunk up to the 500-word limit. When adding the next paragraph would exceed 500 words, the current chunk is saved and the trailing **75 words** (`current_words[-75:]`) are carried forward into the start of the next chunk. If a single paragraph is longer than 500 words, it is sliced into overlapping 500-word word windows stepping by `425` words (`target_words - overlap_words`).
- **Page boundaries:** **Chunks never cross page boundaries.** Because `chunk_page_text()` runs separately per page, every chunk belongs strictly to one PDF and one page number.

#### Why This Approach Was Chosen

- **Why ~500 words:** A 500-word chunk is large enough to keep related sentences, maintenance log rows, or metric breakdowns together, while staying focused enough that TF-IDF cosine similarity is not diluted across unrelated sections of a multi-page report. It also lets up to `top_k` (default `3`) chunks fit cleanly inside the LLM prompt.
- **Why ~75 words of overlap:** When a long page is split into multiple chunks, 75 words (~3–5 sentences) of trailing overlap preserves continuity across chunk boundaries so an entity name, date, or qualifier is not separated from its value at a split point.
- **Why page-wise processing:** Keeping chunks strictly within individual page boundaries ensures every retrieved chunk maps cleanly to a single verifiable `page_number`. Even when two pages discuss related topics, a citation will never report an ambiguous multi-page range.

#### Tracking Original Filenames and Page Numbers

DocTrace preserves exact source ownership from upload all the way to the citation cards shown in the UI:

1. **Preserving the original filename:** When PDFs are uploaded, the sanitized client filename (`os.path.basename(...)`) is saved as `original_filename`, while the PDF bytes are stored under a random UUID filename (`stored_filename = f"{uuid.uuid4().hex}.pdf"`) to avoid path issues and collisions.
2. **Attaching metadata during chunking:** Every generated chunk dictionary carries its source `"filename"` (`original_filename`), `"stored_filename"`, and exact 1-based `"page_number"`.
3. **Persisting relationships in SQLite / PostgreSQL (`create_chat_with_documents_and_chunks()`):**
   Inside a single atomic transaction:
   - `documents` stores `id`, `chat_id`, `original_filename`, `stored_filename`, `page_count`, `size_kb`, and `uploaded_at`.
   - `chunks` stores `id`, `document_id` (foreign key to `documents.id`), `chat_id` (foreign key to `chats.id`), `page_number`, `chunk_index` (1-based sequence within that document), and `text`.
4. **Loading and displaying citations (`get_chunks_for_chat()`, `GroqLLMService`, `index.html`):**
   - When answering a question, `get_chunks_for_chat()` joins `chunks` with `documents` (`WHERE ch.chat_id = ... AND d.chat_id = ...`) and returns `ch.id AS chunk_id`, `d.original_filename AS filename`, and `ch.page_number`.
   - The LLM receives `[PASSAGE chunk_id=...]` and passage text, and returns integer `supporting_chunk_ids`.
   - `GroqLLMService._validate_and_ground_response()` resolves those IDs against the verified `accepted_chunks` lookup—so **the application, never the LLM, supplies `filename` and `page_number`** alongside a sentence-centered excerpt (`_build_relevant_excerpt()`).
   - Citations are persisted in `messages.citations_json` (JSON text in SQLite, `JSONB` in PostgreSQL) and displayed under **Verified Sources** with original filename, page number, similarity score, and excerpt.

### 3. Retrieval, Validation, Summarization & Answer Generation (`POST /ask`)

1. **Chat-Scoped Chunk Loading:** Loads all persisted chunks strictly for the validated `chat_id` from the active database.
2. **Isolated Summarization Branch (`app/summarizer.py`):**
   - `is_summarization_request(question)` matches explicit summary/overview requests **only** when `extract_question_constraints(question)` returns empty (any question naming a specific quarter, year, date, month, equipment ID, metric, fault, or zone scope stays on the factual RAG path).
   - `sample_representative_chunks()` filters out blank chunks, preserves document order by `document_id`, sorts each document's chunks by `(page_number, chunk_index, chunk_id)`, deduplicates by `chunk_id`, and selects up to `DEFAULT_SUMMARY_MAX_CHUNKS = 6` chunks round-robin across documents (handling 2-doc, 3-doc, and uneven-length uploads).
   - `GroqLLMService.generate_grounded_answer(..., summary_mode=True)` uses `SUMMARY_SYSTEM_PROMPT` to produce per-document summaries plus a brief combined synthesis, still enforcing JSON grounding, application-owned citations, and post-generation `validate_answer()` checks. If no non-empty chunks exist, it returns `Insufficient Evidence` without calling Groq.
3. **Factual Q&A Path (Default):**
   - **Candidate Pool Expansion & Lexical Retrieval (`app/retriever.py`):** Expands `top_k` (default `3`, configurable `1–10`) to `candidate_k = max(top_k * 3, 10)`, runs `TfidfVectorizer` (`ngram_range=(1, 2)`, `sublinear_tf=True`, `SAFE_STOP_WORDS`, `tokenize_preserving_identifiers()`) with conservative retrieval-only synonym expansion (`expand_query_for_retrieval()`), filters below `min_similarity` (default `0.10`), deduplicates same-page near-duplicates, and reserves competitive multi-document diversity (`diversity_score_ratio = 0.45`).
   - **Pre-Generation Validation (`RuleBasedEvidenceValidator.validate()`):** Extracts hard constraints (quarters `Q1`–`Q4`, years, numeric dates, months, equipment IDs, strict metric families, topical terms, faults, and zones), isolates equipment-local and competing-quarter contexts, and allows bounded cross-document synthesis where appropriate. If insufficient, Groq is **skipped** and `Insufficient Evidence` is persisted.
   - **Grounded Generation & Post-Generation Validation:** Truncates accepted chunks via `select_competitive_diverse_items(..., limit=top_k)`, calls Groq (`temperature=0.0`, `response_format={"type": "json_object"}`), validates `supporting_chunk_ids`, builds sentence-centered excerpts, and runs `RuleBasedEvidenceValidator.validate_answer()` to catch swapped quarters, unsupported years, missing equipment IDs, or unverified numbers/dates.

---

## Project Structure

```text
Doc_upload/
├── app.py                              # Local Flask development server runner (127.0.0.1:5000); Render uses app:create_app()
├── requirements.txt                    # Python dependencies (including gunicorn, psycopg[binary], httpx)
├── .env.example                        # Environment variable template (no real secrets)
├── .gitignore                          # Excludes .venv, .env*, caches, uploads/, instance/, *.db
├── migrations/
│   └── 001_initial_postgres.sql        # Supabase-compatible PostgreSQL schema & indexes
├── app/
│   ├── __init__.py                     # create_app(), config resolution, 25 MB limit, backend readiness checks
│   ├── routes.py                       # Routes: /, /chats/new, /chats/<id>, /upload, /ask
│   ├── storage.py                      # BaseStorageBackend, LocalStorageBackend, SupabaseStorageBackend
│   ├── pdf_processor.py                # Upload validation, page-wise extraction (bytes & disk) & chunking
│   ├── database.py                     # Dual SQLite / PostgreSQL adapter, atomic persistence, startup schema check
│   ├── retriever.py                    # TfidfRetriever, query expansion, deduplication, diversity selection
│   ├── evidence_validator.py           # Pre- and post-generation rule-based factual evidence checks
│   ├── summarizer.py                   # Constraint-aware summary intent & round-robin representative sampling
│   ├── llm_service.py                  # GroqLLMService, factual & summary prompts, citation & excerpt builder
│   ├── templates/
│   │   └── index.html                  # DocTrace workspace UI template
│   └── static/
│       ├── css/style.css               # Workspace styling and responsive breakpoints
│       └── js/app.js                   # Upload 3-slot preview, sidebar accessibility, composer controls
├── tests/
│   ├── test_storage.py                 # Storage backend unit tests (mocked HTTP)
│   ├── test_storage_config.py          # App factory storage & DB backend selection tests
│   ├── test_upload_storage_integration.py # /upload integration tests across local & mocked Supabase Storage
│   ├── test_ask_flow.py                # /ask end-to-end flow tests (mocked Groq)
│   └── test_summarization.py           # Offline 6-chunk round-robin sampling, intent, grounding & rejection tests (mocked Groq)
└── benchmarks/
    ├── benchmark_dataset.json          # 38-question benchmark dataset (31 answerable, 7 unanswerable)
    ├── benchmark_tfidf.py              # Reproducible retrieval + validation benchmark script
    ├── benchmark_results.json          # Machine-readable benchmark output
    └── BENCHMARK_REPORT.md             # Written baseline benchmark report
```

---

## Database Schema (`app/database.py` & `migrations/001_initial_postgres.sql`)

Both SQLite (`PRAGMA foreign_keys = ON;`) locally and PostgreSQL in production use four cascaded tables:

- **`chats`**: `id` (PK), `title`, `created_at`
- **`documents`**: `id` (PK), `chat_id` (FK → `chats.id`), `original_filename`, `stored_filename`, `page_count`, `size_kb`, `uploaded_at` (`UNIQUE(chat_id, stored_filename)`)
- **`chunks`**: `id` (PK), `document_id` (FK → `documents.id`), `chat_id` (FK → `chats.id`), `page_number`, `chunk_index`, `text` (`UNIQUE(document_id, chunk_index)`)
- **`messages`**: `id` (PK), `chat_id` (FK → `chats.id`), `role` (`'user'` or `'assistant'`), `content`, `sufficient_evidence`, `model_name`, `citations_json` (`TEXT` in SQLite / `JSONB` in PostgreSQL), `created_at`

In PostgreSQL mode, `verify_postgres_ready()` checks connectivity and verifies all four tables exist at startup without executing DDL automatically.

---

## Benchmark Summary

Evaluated with `benchmarks/benchmark_tfidf.py` over `benchmarks/benchmark_dataset.json` (**2 assignment PDFs, 5 chunks, 38 questions: 31 answerable, 7 unanswerable**):

- **Retrieval (`top_k=3`, `candidate_k=10`, `min_similarity=0.10`):**
  - `Recall@1`: `0.8172` | `Recall@3`: `0.9247` | `MRR`: `0.9355`
- **End-to-End Pre-Generation Validation (`N = 38`):**
  - `TP = 30`, `TN = 7`, `FP = 0`, `FN = 1` (`Q01` below `0.10` threshold)
  - `FPR = 0.0` | `FNR = 0.0323` | **Accuracy = `0.9737` (97.37%)**
- **Adversarial Validation Suite (`N = 14`, `ADV01`–`ADV14`):**
  - `TP = 2`, `TN = 12`, `FP = 0`, `FN = 0` (`FPR = 0.0`, `FNR = 0.0`)

**Benchmark Limitations:** The evaluation corpus contains 5 single-chunk pages (so same-page deduplication and `Recall@5`/`Recall@10` differentiation are not stressed in this dataset), `6 / 7` unanswerable queries still exceeded `0.10` TF-IDF similarity before being stopped by `RuleBasedEvidenceValidator`, and `benchmark_tfidf.py` expects the two benchmark PDFs to be present in `uploads/`.

---

## Local Setup & Running (Windows)

### 1. Prerequisites
- Python **3.10+** (verified on Python **3.12.7**)
- A valid **Groq API key**

### 2. Installation (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 3. Local Environment Setup

Copy `.env.example` to `.env` and fill in your local credentials (never commit `.env` to Git):

```powershell
Copy-Item .env.example .env
```

For local development, keep `STORAGE_BACKEND=local` and leave `DATABASE_URL` unset so DocTrace uses local SQLite (`instance/doc_qa.db`) and `uploads/` automatically without needing Supabase credentials.

### 4. Start the Local Server

```powershell
python app.py
```

Open `http://127.0.0.1:5000` in your browser, upload 2–3 PDFs (up to 25 MB total), and click **Start Chat**.

---

## Environment Variables

Configure variables locally in `.env` (for development) and in the Render dashboard Environment settings (for production). Never store actual secrets in Git.

| Variable | Required? | Purpose |
| :--- | :--- | :--- |
| `SECRET_KEY` | Yes (Production) | Flask session-cookie signing secret; defaults to a local development fallback if omitted. |
| `GROQ_API_KEY` | Yes | Server-side API key used by `GroqLLMService` to call the Groq API. |
| `GROQ_MODEL` | Optional | Explicit Groq chat model ID; when unset, an active chat model is auto-selected from Groq's models list. |
| `FLASK_DEBUG` | Optional | Enables Flask debug mode only when set to `true`; defaults to `false` for production safety. |
| `DATABASE_URL` | Yes (Production) | PostgreSQL connection URI (e.g., Supabase Transaction Pooler with SSL). When unset, DocTrace uses local SQLite. |
| `DATABASE_PATH` | Optional (Local) | Custom SQLite database file path used when `DATABASE_URL` is not set (defaults to `instance/doc_qa.db`). |
| `STORAGE_BACKEND` | Yes (Production) | Selects PDF storage backend: `local` (default) or `supabase`. |
| `SUPABASE_URL` | When `STORAGE_BACKEND=supabase` | Base HTTPS URL of your Supabase project for Storage REST calls. |
| `SUPABASE_SECRET_KEY` | When `STORAGE_BACKEND=supabase` | Server-side Supabase secret key sent via the `apikey` header for private Storage bucket operations. |
| `SUPABASE_STORAGE_BUCKET` | Optional | Target private Supabase Storage bucket name (defaults to `doctrace-pdfs`). |
| `UPLOAD_FOLDER` | Optional (Local) | Custom local directory for uploaded PDFs when `STORAGE_BACKEND=local` (defaults to `uploads/`). |

---

## Production Deployment (Supabase + Render)

### 1. Prepare Supabase
1. **Apply the PostgreSQL schema:** Open the Supabase **SQL Editor** and run [`migrations/001_initial_postgres.sql`](migrations/001_initial_postgres.sql) to create `chats`, `documents`, `chunks`, and `messages` along with their indexes. (`verify_postgres_ready()` verifies table presence on boot and does not run DDL automatically.)
2. **Create a private Storage bucket:** In Supabase Storage, create a **private** bucket named `doctrace-pdfs` (or match your `SUPABASE_STORAGE_BUCKET` value).
3. **Collect connection details:**
   - **PostgreSQL DSN (`DATABASE_URL`):** Use the Supabase **Transaction Pooler** URI (port `6543`, `?sslmode=require`) for IPv4 compatibility on Render Free (`app/database.py` sets `prepare_threshold=None` for pooler support).
   - **Storage credentials:** Copy your project URL (`SUPABASE_URL`) and server-side secret key (`SUPABASE_SECRET_KEY`).

### 2. Deploy on Render (Web Service)
1. Push your repository to GitHub and create a new **Web Service** on Render connected to the repository.
2. Set the **Build Command**:
   ```bash
   pip install -r requirements.txt
   ```
3. Set the **Start Command**:
   ```bash
   gunicorn 'app:create_app()' --bind 0.0.0.0:$PORT --workers 1 --threads 2 --timeout 120
   ```
   *(Uses one worker and two threads to limit process overhead on Render Free. Actual memory usage depends on document size and request workload.)*
4. Add all required production environment variables in Render (`SECRET_KEY`, `GROQ_API_KEY`, `DATABASE_URL`, `STORAGE_BACKEND=supabase`, `SUPABASE_URL`, `SUPABASE_SECRET_KEY`, `SUPABASE_STORAGE_BUCKET=doctrace-pdfs`, and omit `FLASK_DEBUG` or set `FLASK_DEBUG=false`).

---

## Testing & Verification

Run the offline test suites and retrieval/validation benchmark from your activated `.venv`:

```powershell
# Storage unit tests (mocked HTTP, zero live Supabase calls)
python tests/test_storage.py

# Storage & database factory configuration tests
python tests/test_storage_config.py

# Upload route integration tests (local + mocked Supabase Storage)
python tests/test_upload_storage_integration.py

# Question-submission flow tests (local SQLite, mocked Groq)
python tests/test_ask_flow.py

# Multi-PDF summarization tests (intent safeguards, 6-chunk round-robin sampling, mocked Groq, DB persistence & hallucination rejection)
python tests/test_summarization.py

# TF-IDF retrieval & RuleBasedEvidenceValidator benchmark (requires benchmark PDFs in uploads/)
python benchmarks/benchmark_tfidf.py
```

---

## Limitations

- **Representative Summarization Budget:** Multi-PDF summarization (`app/summarizer.py`) samples up to **`DEFAULT_SUMMARY_MAX_CHUNKS = 6` representative chunks** round-robin across uploaded documents. On long multi-page documents totaling more than 6 chunks, summaries reflect a deterministic representative overview rather than an exhaustive summary of every page.
- **Lexical Retrieval & Rule-Based Validation:** Retrieval uses lexical TF-IDF (`scikit-learn`) rather than dense semantic embeddings, and `RuleBasedEvidenceValidator` relies on explicit factual constraint/context rules—so paraphrased concepts without lexical overlap or constraints outside rule coverage can still trigger conservative `Insufficient Evidence` responses.
- **Render Free Tier Behavior:** Free Render web services spin down after periods of inactivity, so the first request after idle triggers a cold start while Gunicorn boots and verifies Supabase PostgreSQL and Storage connectivity.
