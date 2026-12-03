import io
import json
import logging
import os
import shutil
import sys
import tempfile
from unittest.mock import patch

import httpx
import pymupdf

sys.path.insert(0, os.path.abspath("."))

from app import create_app
from app.database import get_chat, get_chunks_for_chat, get_documents_for_chat, list_chats
from app.storage import LocalStorageBackend, SupabaseStorageBackend


def make_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def _make_mock_supabase_app(tmp_db: str, tmp_uploads: str, transport: httpx.BaseTransport, secret: str = "sb_secret_mock"):
    with patch.object(SupabaseStorageBackend, "verify_ready", return_value=None):
        app = create_app(
            {
                "STORAGE_BACKEND": "supabase",
                "SUPABASE_URL": "https://proj.supabase.co",
                "SUPABASE_SECRET_KEY": secret,
                "SUPABASE_STORAGE_BUCKET": "doctrace-pdfs",
                "DATABASE_PATH": tmp_db,
                "UPLOAD_FOLDER": tmp_uploads,
                "TESTING": True,
            }
        )
    app.extensions["storage"]._transport = transport
    return app


def run_tests():
    tmp_dir = tempfile.mkdtemp(prefix="doctrace_upload_int_")
    try:
        b1 = make_pdf_bytes("Chiller 2 was serviced on 22 August 2026.")
        b2 = make_pdf_bytes("Total Q3 2026 energy consumption was 1,248,600 kWh.")
        b3 = make_pdf_bytes("Solar PV baseline array output is 180 kWp.")

        # 1, 3, 9, 10: Local storage backend upload, DB creation, chat isolation, and selective rollback
        local_uploads = os.path.join(tmp_dir, "local_up")
        local_db = os.path.join(tmp_dir, "local.db")
        app_local = create_app(
            {
                "STORAGE_BACKEND": "local",
                "UPLOAD_FOLDER": local_uploads,
                "DATABASE_PATH": local_db,
                "TESTING": True,
            }
        )
        assert isinstance(app_local.extensions["storage"], LocalStorageBackend)
        client_local = app_local.test_client()

        r_up = client_local.post(
            "/upload",
            data={"pdfs": [(io.BytesIO(b1), "Maint_Local.pdf"), (io.BytesIO(b2), "Energy_Local.pdf")]},
        )
        assert r_up.status_code == 200
        html_local = r_up.get_data(as_text=True)
        assert "Chat #1:" in html_local and "Maint_Local.pdf" in html_local and "Energy_Local.pdf" in html_local
        assert len(get_documents_for_chat(local_db, 1)) == 2
        assert len(get_chunks_for_chat(local_db, 1)) == 2
        files_after_chat1 = set(os.listdir(local_uploads))
        assert "manifest.json" in files_after_chat1 and len(files_after_chat1) == 3

        # Selective rollback on DB failure preserves Chat #1 local files
        with patch("app.routes.create_chat_with_documents_and_chunks", side_effect=RuntimeError("DB fail")):
            r_local_fail = client_local.post(
                "/upload",
                data={"pdfs": [(io.BytesIO(b3), "ShouldDelete.pdf"), (io.BytesIO(b1), "ShouldDelete2.pdf")]},
            )
        assert r_local_fail.status_code == 500
        assert set(os.listdir(local_uploads)) == files_after_chat1
        assert len(list_chats(local_db)) == 1
        print("Test 1, 9, 10 (Local backend upload, manifest, selective rollback, chat isolation): PASSED")

        # 2, 3, 4: Mocked Supabase storage upload uses in-memory byte map (no disk PDF writes or downloads)
        supa_calls = []

        def supa_ok_handler(request: httpx.Request) -> httpx.Response:
            supa_calls.append(
                {"method": request.method, "url": str(request.url), "headers": dict(request.headers), "content": request.content}
            )
            return httpx.Response(200, json={"Key": "ok"})

        supa_uploads = os.path.join(tmp_dir, "supa_unused_local")
        supa_db = os.path.join(tmp_dir, "supa.db")
        app_supa = _make_mock_supabase_app(supa_db, supa_uploads, httpx.MockTransport(supa_ok_handler))
        client_supa = app_supa.test_client()

        seen_byte_maps = []
        from app.pdf_processor import extract_and_chunk_documents as real_extract

        def spy_extract(records, upload_folder=None, pdf_bytes_map=None):
            assert upload_folder is None, "Route should pass in-memory pdf_bytes_map without disk fallback"
            assert pdf_bytes_map is not None and len(pdf_bytes_map) == 2
            seen_byte_maps.append(pdf_bytes_map)
            return real_extract(records, upload_folder=upload_folder, pdf_bytes_map=pdf_bytes_map)

        with patch("app.routes.extract_and_chunk_documents", side_effect=spy_extract):
            r_supa = client_supa.post(
                "/upload",
                data={"pdfs": [(io.BytesIO(b1), "Supa_Maint.pdf"), (io.BytesIO(b2), "Supa_Energy.pdf")]},
            )

        assert r_supa.status_code == 200
        html_supa = r_supa.get_data(as_text=True)
        assert "Chat #1:" in html_supa and "Supa_Maint.pdf" in html_supa and "Supa_Energy.pdf" in html_supa
        # Confirm byte map was cleared after route completed
        assert len(seen_byte_maps) == 1 and seen_byte_maps[0] == {}
        # Confirm 2 POST uploads to Supabase, zero GET downloads, zero local PDFs saved
        assert [c["method"] for c in supa_calls] == ["POST", "POST"]
        assert os.listdir(supa_uploads) == []
        docs_supa = get_documents_for_chat(supa_db, 1)
        assert {d["original_filename"] for d in docs_supa} == {"Supa_Maint.pdf", "Supa_Energy.pdf"}
        assert len(get_chunks_for_chat(supa_db, 1)) == 2
        print("Test 2, 3, 4 (Mocked Supabase upload, in-memory byte extraction & clearing, DB persistence): PASSED")

        # Chat #2 isolation check
        supa_calls.clear()
        r_supa2 = client_supa.post(
            "/upload",
            data={"pdfs": [(io.BytesIO(b3), "Supa_Solar.pdf"), (io.BytesIO(b1), "Supa_Maint2.pdf")]},
        )
        assert r_supa2.status_code == 200
        assert "Chat #2:" in r_supa2.get_data(as_text=True)
        assert len(get_chunks_for_chat(supa_db, 1)) == 2
        assert len(get_chunks_for_chat(supa_db, 2)) == 2
        chat1_keys = {d["stored_filename"] for d in get_documents_for_chat(supa_db, 1)}
        print("Test 10b (Supabase multi-chat isolation): PASSED")

        # 5: Validation failure makes ZERO storage HTTP calls
        supa_calls.clear()
        r_bad = client_supa.post("/upload", data={"pdfs": [(io.BytesIO(b1), "only_one.pdf")]})
        assert r_bad.status_code == 400
        assert supa_calls == []
        print("Test 5 (Validation failure makes zero storage calls): PASSED")

        # 6: DB failure triggers deletion of ONLY newly uploaded batch objects (never Chat #1 objects)
        supa_calls.clear()
        with patch("app.routes.create_chat_with_documents_and_chunks", side_effect=RuntimeError("Simulated Postgres failure")):
            r_db_fail = client_supa.post(
                "/upload",
                data={"pdfs": [(io.BytesIO(b1), "RollbackA.pdf"), (io.BytesIO(b2), "RollbackB.pdf")]},
            )
        assert r_db_fail.status_code == 500
        assert "Failed to save the uploaded documents to the database." in r_db_fail.get_data(as_text=True)
        posts = [c for c in supa_calls if c["method"] == "POST"]
        deletes = [c for c in supa_calls if c["method"] == "DELETE"]
        assert len(posts) == 2 and len(deletes) == 1
        uploaded_batch_keys = [p["url"].rsplit("/", 1)[-1] for p in posts]
        deleted_prefixes = json.loads(deletes[0]["content"].decode("utf-8"))["prefixes"]
        assert deleted_prefixes == uploaded_batch_keys
        assert set(deleted_prefixes).isdisjoint(chat1_keys)
        assert get_chat(supa_db, 3) is None
        print("Test 6 (Database failure triggers batch-only Supabase object deletion): PASSED")

        # 7: Extraction failure triggers cleanup AND clears byte map
        supa_calls.clear()
        seen_fail_maps = []

        def failing_extract(records, upload_folder=None, pdf_bytes_map=None):
            seen_fail_maps.append(pdf_bytes_map)
            raise RuntimeError("Simulated extraction crash")

        with patch("app.routes.extract_and_chunk_documents", side_effect=failing_extract):
            r_ext_fail = client_supa.post(
                "/upload",
                data={"pdfs": [(io.BytesIO(b1), "ExtFailA.pdf"), (io.BytesIO(b2), "ExtFailB.pdf")]},
            )
        assert r_ext_fail.status_code == 500
        assert "Failed to extract text from the uploaded PDFs." in r_ext_fail.get_data(as_text=True)
        assert len(seen_fail_maps) == 1 and seen_fail_maps[0] == {}
        deletes_ext = [c for c in supa_calls if c["method"] == "DELETE"]
        assert len(deletes_ext) == 1
        assert len(json.loads(deletes_ext[0]["content"].decode("utf-8"))["prefixes"]) == 2
        print("Test 7 (Extraction failure triggers cleanup & clears byte map): PASSED")

        # 8: Cleanup failure does NOT hide original DB/extraction error and never exposes secrets
        secret_token = "sb_secret_do_not_leak_999"

        def cleanup_fail_handler(request: httpx.Request) -> httpx.Response:
            if request.method == "DELETE":
                return httpx.Response(500, json={"error": "Delete unreachable"})
            return httpx.Response(200, json={"Key": "ok"})

        app_cleanup_fail = _make_mock_supabase_app(
            supa_db, supa_uploads, httpx.MockTransport(cleanup_fail_handler), secret=secret_token
        )
        client_cf = app_cleanup_fail.test_client()

        captured_logs = []

        class CaptureHandler(logging.Handler):
            def emit(self, record):
                captured_logs.append(self.format(record))

        route_logger = logging.getLogger("app.routes")
        ch = CaptureHandler()
        route_logger.addHandler(ch)
        try:
            with patch("app.routes.create_chat_with_documents_and_chunks", side_effect=RuntimeError("Original DB crash")):
                r_cf = client_cf.post(
                    "/upload",
                    data={"pdfs": [(io.BytesIO(b1), "CF1.pdf"), (io.BytesIO(b2), "CF2.pdf")]},
                )
        finally:
            route_logger.removeHandler(ch)

        assert r_cf.status_code == 500
        cf_html = r_cf.get_data(as_text=True)
        assert "Failed to save the uploaded documents to the database." in cf_html
        assert secret_token not in cf_html
        assert any("Rollback cleanup failed" in msg for msg in captured_logs)
        assert all(secret_token not in msg for msg in captured_logs)
        print("Test 8 (Cleanup failure preserves original 500 error & hides credentials): PASSED")

        print("ALL UPLOAD STORAGE INTEGRATION TESTS PASSED!")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_tests()
