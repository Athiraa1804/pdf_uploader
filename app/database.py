from datetime import datetime, timezone
import json
import os
import sqlite3


def _utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def get_db_connection(db_path: str) -> sqlite3.Connection:
    """Open a SQLite connection with row access by column name and foreign keys enabled."""
    db_dir = os.path.dirname(os.path.abspath(db_path))
    os.makedirs(db_dir, exist_ok=True)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: str) -> None:
    """Create the SQLite database file and all four Phase 6 tables if missing."""
    conn = get_db_connection(db_path)
    try:
        with conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS chats (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS documents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    original_filename TEXT NOT NULL,
                    stored_filename TEXT NOT NULL,
                    page_count INTEGER NOT NULL,
                    size_kb REAL NOT NULL,
                    uploaded_at TEXT NOT NULL,
                    UNIQUE (chat_id, stored_filename),
                    FOREIGN KEY (chat_id) REFERENCES chats(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    document_id INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    page_number INTEGER NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    UNIQUE (document_id, chunk_index),
                    FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE,
                    FOREIGN KEY (chat_id) REFERENCES chats(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    sufficient_evidence INTEGER,
                    model_name TEXT,
                    citations_json TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (chat_id) REFERENCES chats(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_documents_chat_id ON documents(chat_id);
                CREATE INDEX IF NOT EXISTS idx_chunks_chat_id ON chunks(chat_id);
                CREATE INDEX IF NOT EXISTS idx_messages_chat_id ON messages(chat_id);
                """
            )
    finally:
        conn.close()


def _build_chat_title(documents: list[dict]) -> str:
    """Create a concise readable title from the uploaded PDF filenames."""
    names = [doc.get("original_filename", "Document") for doc in documents]
    if not names:
        return "Untitled Chat"
    if len(names) <= 2:
        title = " + ".join(names)
    else:
        title = f"{names[0]} + {names[1]} (+{len(names) - 2} more)"
    if len(title) > 90:
        title = title[:87] + "..."
    return title


def create_chat_with_documents_and_chunks(
    db_path: str,
    uploaded_files: list[dict],
    chunks: list[dict],
    title: str | None = None,
) -> int:
    """Atomically insert a new chat, its uploaded documents, and its extracted chunks.

    Returns:
        The newly created chat_id.
    """
    if not uploaded_files:
        raise ValueError("Cannot create a chat without uploaded documents.")

    now = _utc_now_iso()
    chat_title = (title or "").strip() or _build_chat_title(uploaded_files)

    conn = get_db_connection(db_path)
    try:
        with conn:
            chat_cur = conn.execute(
                "INSERT INTO chats (title, created_at) VALUES (?, ?)",
                (chat_title, now),
            )
            chat_id = int(chat_cur.lastrowid)

            # Insert documents and map stored_filename -> database document_id
            doc_id_by_stored_name: dict[str, int] = {}
            for doc in uploaded_files:
                stored_name = doc["stored_filename"]
                if stored_name in doc_id_by_stored_name:
                    raise ValueError(f"Duplicate document in upload batch: {stored_name}")

                doc_cur = conn.execute(
                    """
                    INSERT INTO documents (
                        chat_id, original_filename, stored_filename,
                        page_count, size_kb, uploaded_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        chat_id,
                        doc["original_filename"],
                        stored_name,
                        int(doc.get("page_count") or 0),
                        float(doc.get("size_kb") or 0.0),
                        now,
                    ),
                )
                doc_id_by_stored_name[stored_name] = int(doc_cur.lastrowid)

            # Insert chunks linked to both their document_id and chat_id
            per_doc_counter: dict[int, int] = {}
            for chunk in chunks:
                stored_name = chunk.get("stored_filename")
                document_id = doc_id_by_stored_name.get(stored_name)
                if document_id is None:
                    raise ValueError(
                        f"Chunk references unknown document '{stored_name}'."
                    )

                chunk_index = per_doc_counter.get(document_id, 0) + 1
                per_doc_counter[document_id] = chunk_index

                conn.execute(
                    """
                    INSERT INTO chunks (
                        document_id, chat_id, page_number, chunk_index, text
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        document_id,
                        chat_id,
                        int(chunk["page_number"]),
                        chunk_index,
                        chunk["text"],
                    ),
                )

            return chat_id
    finally:
        conn.close()


def list_chats(db_path: str) -> list[dict]:
    """Return all saved chats ordered newest-first with document and message counts."""
    conn = get_db_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT
                c.id,
                c.title,
                c.created_at,
                (SELECT COUNT(*) FROM documents d WHERE d.chat_id = c.id) AS document_count,
                (SELECT COUNT(*) FROM messages m WHERE m.chat_id = c.id) AS message_count
            FROM chats c
            ORDER BY c.id DESC
            """
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def get_chat(db_path: str, chat_id: int) -> dict | None:
    """Return a single chat row by ID, or None if it does not exist."""
    if not isinstance(chat_id, int) or chat_id <= 0:
        return None

    conn = get_db_connection(db_path)
    try:
        row = conn.execute(
            "SELECT id, title, created_at FROM chats WHERE id = ?",
            (chat_id,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_documents_for_chat(db_path: str, chat_id: int) -> list[dict]:
    """Return all documents belonging strictly to chat_id."""
    if not isinstance(chat_id, int) or chat_id <= 0:
        return []

    conn = get_db_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, chat_id, original_filename, stored_filename, page_count, size_kb, uploaded_at
            FROM documents
            WHERE chat_id = ?
            ORDER BY id ASC
            """,
            (chat_id,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def get_chunks_for_chat(db_path: str, chat_id: int) -> list[dict]:
    """Return all chunks belonging strictly to chat_id in Phase 5 pipeline format.

    Each returned chunk preserves the SQLite primary key (chunks.id) as chunk_id
    alongside the document's original_filename and page_number.
    """
    if not isinstance(chat_id, int) or chat_id <= 0:
        return []

    conn = get_db_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT
                ch.id AS chunk_id,
                ch.text,
                d.original_filename AS filename,
                ch.page_number,
                d.id AS document_id,
                ch.chunk_index
            FROM chunks ch
            INNER JOIN documents d ON ch.document_id = d.id
            WHERE ch.chat_id = ? AND d.chat_id = ?
            ORDER BY ch.id ASC
            """,
            (chat_id, chat_id),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def save_message(
    db_path: str,
    chat_id: int,
    role: str,
    content: str,
    sufficient_evidence: bool | None = None,
    model_name: str | None = None,
    citations: list[dict] | None = None,
) -> int:
    """Persist a user question or assistant answer (including citations) for a chat."""
    if role not in ("user", "assistant"):
        raise ValueError(f"Invalid message role: {role}")

    chat = get_chat(db_path, chat_id)
    if chat is None:
        raise ValueError(f"Chat {chat_id} does not exist.")

    sufficient_int: int | None = None
    if sufficient_evidence is not None:
        sufficient_int = 1 if sufficient_evidence else 0

    citations_json = json.dumps(citations) if citations else None
    now = _utc_now_iso()

    conn = get_db_connection(db_path)
    try:
        with conn:
            cur = conn.execute(
                """
                INSERT INTO messages (
                    chat_id, role, content, sufficient_evidence,
                    model_name, citations_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    chat_id,
                    role,
                    content,
                    sufficient_int,
                    model_name,
                    citations_json,
                    now,
                ),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def get_messages_for_chat(db_path: str, chat_id: int) -> list[dict]:
    """Return chronological messages (with parsed citations) strictly for chat_id."""
    if not isinstance(chat_id, int) or chat_id <= 0:
        return []

    conn = get_db_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, chat_id, role, content, sufficient_evidence,
                   model_name, citations_json, created_at
            FROM messages
            WHERE chat_id = ?
            ORDER BY id ASC
            """,
            (chat_id,),
        ).fetchall()

        messages: list[dict] = []
        for row in rows:
            item = dict(row)
            if item["sufficient_evidence"] is not None:
                item["sufficient_evidence"] = bool(item["sufficient_evidence"])
            raw_citations = item.pop("citations_json", None)
            if raw_citations:
                try:
                    parsed = json.loads(raw_citations)
                    item["citations"] = parsed if isinstance(parsed, list) else []
                except json.JSONDecodeError:
                    item["citations"] = []
            else:
                item["citations"] = []
            messages.append(item)

        return messages
    finally:
        conn.close()
