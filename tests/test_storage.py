import io
import json
import logging
import os
import shutil
import sys
import tempfile
from urllib.parse import quote
from werkzeug.datastructures import FileStorage

import httpx
import pymupdf

sys.path.insert(0, os.path.abspath("."))

from app.storage import (
    DEFAULT_SUPABASE_BUCKET,
    LocalStorageBackend,
    StorageBackendError,
    SupabaseStorageBackend,
    _encode_object_key,
)


def make_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def make_file_storage(pdf_bytes: bytes, filename: str) -> FileStorage:
    return FileStorage(stream=io.BytesIO(pdf_bytes), filename=filename)


def test_missing_credentials():
    orig_url = os.environ.pop("SUPABASE_URL", None)
    orig_key = os.environ.pop("SUPABASE_SECRET_KEY", None)
    try:
        for kwargs in (
            {"supabase_url": "", "secret_key": "sb_secret_dummy"},
            {"supabase_url": "https://example.supabase.co", "secret_key": ""},
            {"supabase_url": "https://example.supabase.co", "secret_key": "sb_secret_dummy", "bucket": ""},
        ):
            try:
                SupabaseStorageBackend(**kwargs)
                raise AssertionError(f"Expected ValueError for {kwargs}")
            except ValueError:
                pass
    finally:
        if orig_url is not None:
            os.environ["SUPABASE_URL"] = orig_url
        if orig_key is not None:
            os.environ["SUPABASE_SECRET_KEY"] = orig_key
    print("Test 1 (Missing credentials/config validation): PASSED")


def test_supabase_auth_header_and_multi_upload():
    requests_seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(
            {
                "method": request.method,
                "url": str(request.url),
                "headers": dict(request.headers),
                "content": request.content,
            }
        )
        return httpx.Response(200, json={"Key": "ok"})

    transport = httpx.MockTransport(handler)
    backend = SupabaseStorageBackend(
        supabase_url="https://proj.supabase.co/",
        secret_key="sb_secret_test_value_123",
        bucket="doctrace-pdfs",
        transport=transport,
    )

    assert backend.bucket == DEFAULT_SUPABASE_BUCKET
    assert "sb_secret_test_value_123" not in repr(backend)

    # verify_ready hits GET /storage/v1/bucket/doctrace-pdfs with apikey ONLY
    backend.verify_ready()
    assert requests_seen[0]["method"] == "GET"
    assert requests_seen[0]["url"] == "https://proj.supabase.co/storage/v1/bucket/doctrace-pdfs"
    assert requests_seen[0]["headers"].get("apikey") == "sb_secret_test_value_123"
    assert "authorization" not in requests_seen[0]["headers"]

    b1 = make_pdf_bytes("Chiller 2 serviced on 22 August 2026.")
    b2 = make_pdf_bytes("Total Q3 2026 consumption was 1,248,600 kWh.")
    files = [
        make_file_storage(b1, "../nested/Maint_Log.pdf"),
        make_file_storage(b2, "Energy_Report.pdf"),
    ]

    records, bytes_map, errors = backend.save_validated_pdfs_with_bytes(files)
    assert errors == []
    assert len(records) == 2
    assert len(bytes_map) == 2

    upload_reqs = requests_seen[1:]
    assert len(upload_reqs) == 2
    for idx, req in enumerate(upload_reqs):
        stored_name = records[idx]["stored_filename"]
        assert stored_name.endswith(".pdf") and len(stored_name) == 36
        assert req["method"] == "POST"
        assert req["url"] == f"https://proj.supabase.co/storage/v1/object/doctrace-pdfs/{stored_name}"
        assert req["headers"].get("apikey") == "sb_secret_test_value_123"
        assert "authorization" not in req["headers"]
        assert req["headers"].get("content-type") == "application/pdf"
        assert req["headers"].get("x-upsert") == "false"

    assert records[0]["original_filename"] == "Maint_Log.pdf"
    assert records[1]["original_filename"] == "Energy_Report.pdf"
    assert bytes_map[records[0]["stored_filename"]] == b1
    assert bytes_map[records[1]["stored_filename"]] == b2
    print("Test 2 (Supabase apikey header, endpoints, Content-Type, x-upsert: false, multi-PDF upload): PASSED")


def test_url_encoding_and_exact_key_deletion():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, str(request.url), dict(request.headers), request.content))
        return httpx.Response(200, json=[])

    backend = SupabaseStorageBackend(
        supabase_url="https://proj.supabase.co",
        secret_key="sb_secret_test_key",
        bucket="doc bucket",
        transport=httpx.MockTransport(handler),
    )

    assert _encode_object_key("folder name/file #1.pdf") == "folder%20name/file%20%231.pdf"
    assert backend._upload_url("folder name/file #1.pdf") == (
        "https://proj.supabase.co/storage/v1/object/"
        f"{quote('doc bucket', safe='')}/folder%20name/file%20%231.pdf"
    )

    # delete_files preserves subfolder prefixes exactly
    keys = ["batch-1/abc123.pdf", "/batch-2/def456.pdf"]
    backend.delete_files(keys)
    assert len(seen) == 1
    method, url, headers, raw_body = seen[0]
    assert method == "DELETE"
    assert url == f"https://proj.supabase.co/storage/v1/object/{quote('doc bucket', safe='')}"
    assert headers.get("apikey") == "sb_secret_test_key"
    assert "authorization" not in headers
    assert json.loads(raw_body.decode("utf-8")) == {"prefixes": ["batch-1/abc123.pdf", "batch-2/def456.pdf"]}
    print("Test 3 (URL encoding & exact object-key deletion): PASSED")


def test_partial_upload_cleanup_and_cleanup_failure_preserves_original_error():
    calls = []

    def handler_cleanup_ok(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, str(request.url), request.content))
        if request.method == "POST" and len([c for c in calls if c[0] == "POST"]) == 2:
            return httpx.Response(500, json={"error": "Simulated upload failure"})
        return httpx.Response(200, json={"ok": True})

    b1 = make_pdf_bytes("PDF one.")
    b2 = make_pdf_bytes("PDF two.")
    b3 = make_pdf_bytes("PDF three.")

    backend_ok = SupabaseStorageBackend(
        supabase_url="https://proj.supabase.co",
        secret_key="sb_secret_partial",
        bucket="doctrace-pdfs",
        transport=httpx.MockTransport(handler_cleanup_ok),
    )

    raised = None
    try:
        backend_ok.save_validated_pdfs_with_bytes(
            [make_file_storage(b1, "1.pdf"), make_file_storage(b2, "2.pdf"), make_file_storage(b3, "3.pdf")]
        )
    except StorageBackendError as exc:
        raised = exc

    assert raised is not None and "HTTP 500" in str(raised)
    posts = [c for c in calls if c[0] == "POST"]
    deletes = [c for c in calls if c[0] == "DELETE"]
    assert len(posts) == 2
    assert len(deletes) == 1
    first_uploaded_key = posts[0][1].rsplit("/", 1)[-1]
    assert deletes[0][1] == "https://proj.supabase.co/storage/v1/object/doctrace-pdfs"
    assert json.loads(deletes[0][2].decode("utf-8")) == {"prefixes": [first_uploaded_key]}

    # Now simulate BOTH 2nd upload failure AND cleanup failure: original upload error must survive without leaking secret
    calls2 = []
    secret_val = "sb_secret_super_sensitive_token"

    def handler_cleanup_fail(request: httpx.Request) -> httpx.Response:
        calls2.append(request.method)
        if request.method == "POST" and calls2.count("POST") == 2:
            return httpx.Response(503, json={"error": "Service unavailable"})
        if request.method == "DELETE":
            return httpx.Response(500, json={"error": "Cleanup also failed"})
        return httpx.Response(200, json={"ok": True})

    backend_fail = SupabaseStorageBackend(
        supabase_url="https://proj.supabase.co",
        secret_key=secret_val,
        bucket="doctrace-pdfs",
        transport=httpx.MockTransport(handler_cleanup_fail),
    )

    log_records = []

    class ListHandler(logging.Handler):
        def emit(self, record):
            log_records.append(self.format(record))

    storage_logger = logging.getLogger("app.storage")
    lh = ListHandler()
    storage_logger.addHandler(lh)
    try:
        try:
            backend_fail.save_validated_pdfs_with_bytes(
                [make_file_storage(b1, "1.pdf"), make_file_storage(b2, "2.pdf")]
            )
            raise AssertionError("Expected original StorageBackendError")
        except StorageBackendError as exc:
            assert "HTTP 503" in str(exc)
            assert secret_val not in str(exc)
    finally:
        storage_logger.removeHandler(lh)

    assert len(log_records) == 1
    assert "Partial-upload cleanup failed" in log_records[0]
    assert secret_val not in log_records[0]
    print("Test 4 (Partial-upload rollback & original exception preservation): PASSED")


def test_validation_rejection_makes_zero_http_calls():
    called = []

    def handler(request: httpx.Request) -> httpx.Response:
        called.append(request)
        return httpx.Response(200)

    backend = SupabaseStorageBackend(
        supabase_url="https://proj.supabase.co",
        secret_key="sb_secret_test",
        bucket="doctrace-pdfs",
        transport=httpx.MockTransport(handler),
    )
    b1 = make_pdf_bytes("Only one.")
    recs, bmap, errs = backend.save_validated_pdfs_with_bytes([make_file_storage(b1, "one.pdf")])
    assert recs == [] and bmap == {} and len(errs) == 1
    assert called == []

    bad = FileStorage(stream=io.BytesIO(b"not a pdf"), filename="fake.pdf")
    recs2, bmap2, errs2 = backend.save_validated_pdfs_with_bytes([make_file_storage(b1, "one.pdf"), bad])
    assert recs2 == [] and bmap2 == {} and len(errs2) == 1
    assert called == []
    print("Test 5 (Validation reuse rejects bad batches before HTTP upload): PASSED")


def test_local_backend_compatibility():
    tmp_dir = tempfile.mkdtemp(prefix="doctrace_local_storage_")
    try:
        local = LocalStorageBackend(tmp_dir)
        local.verify_ready()
        b1 = make_pdf_bytes("Local PDF 1.")
        b2 = make_pdf_bytes("Local PDF 2.")

        recs, bmap, errs = local.save_validated_pdfs_with_bytes(
            [make_file_storage(b1, "local_1.pdf"), make_file_storage(b2, "local_2.pdf")]
        )
        assert errs == [] and len(recs) == 2 and len(bmap) == 2

        manifest_path = os.path.join(tmp_dir, "manifest.json")
        assert os.path.isfile(manifest_path)
        with open(manifest_path, "r", encoding="utf-8") as mf:
            manifest = json.load(mf)
        assert len(manifest) == 2

        listed = local.list_files()
        assert {item["original_filename"] for item in listed} == {"local_1.pdf", "local_2.pdf"}

        # Delete first file only, verify second stays intact
        local.delete_files([recs[0]["stored_filename"]])
        assert not os.path.exists(os.path.join(tmp_dir, recs[0]["stored_filename"]))
        assert os.path.isfile(os.path.join(tmp_dir, recs[1]["stored_filename"]))
        print("Test 6 (LocalStorageBackend manifest, metadata, cleanup parity): PASSED")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    test_missing_credentials()
    test_supabase_auth_header_and_multi_upload()
    test_url_encoding_and_exact_key_deletion()
    test_partial_upload_cleanup_and_cleanup_failure_preserves_original_error()
    test_validation_rejection_makes_zero_http_calls()
    test_local_backend_compatibility()
    print("ALL STORAGE UNIT TESTS PASSED!")
