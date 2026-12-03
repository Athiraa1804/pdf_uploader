import os
import shutil
import sys
import tempfile
import types
from unittest.mock import patch

sys.path.insert(0, os.path.abspath("."))

from app import create_app
from app.storage import LocalStorageBackend, StorageBackendError, SupabaseStorageBackend


def _env_snapshot(keys):
    return {k: os.environ.get(k) for k in keys}


def _env_restore(snapshot):
    for k, v in snapshot.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


KEYS = (
    "STORAGE_BACKEND",
    "SUPABASE_URL",
    "SUPABASE_SECRET_KEY",
    "SUPABASE_STORAGE_BUCKET",
    "DATABASE_URL",
    "DATABASE_PATH",
)


def run_tests():
    tmp_dir = tempfile.mkdtemp(prefix="doctrace_storage_cfg_")
    snap = _env_snapshot(KEYS)
    try:
        with patch("app.load_dotenv"):
            # 1. Default backend is local and local startup works without Supabase credentials
            for k in KEYS:
                os.environ.pop(k, None)

            db1 = os.path.join(tmp_dir, "default.db")
            up1 = os.path.join(tmp_dir, "uploads_default")
            app1 = create_app({"DATABASE_PATH": db1, "UPLOAD_FOLDER": up1, "TESTING": True})
            assert app1.config["STORAGE_BACKEND"] == "local"
            assert isinstance(app1.extensions["storage"], LocalStorageBackend)
            assert app1.extensions["storage"].upload_folder == os.path.abspath(up1)
            assert os.path.isdir(up1)
            assert app1.config["DATABASE_TARGET"] == db1
            print("Test 1 & 3 (Default local backend & startup without Supabase creds): PASSED")

        # 2. Explicit test_config STORAGE_BACKEND="local" overrides env STORAGE_BACKEND="supabase"
        os.environ["STORAGE_BACKEND"] = "supabase"
        os.environ.pop("SUPABASE_URL", None)
        os.environ.pop("SUPABASE_SECRET_KEY", None)

        db2 = os.path.join(tmp_dir, "override.db")
        up2 = os.path.join(tmp_dir, "uploads_override")
        app2 = create_app(
            {
                "STORAGE_BACKEND": "local",
                "DATABASE_PATH": db2,
                "UPLOAD_FOLDER": up2,
                "TESTING": True,
            }
        )
        assert app2.config["STORAGE_BACKEND"] == "local"
        assert isinstance(app2.extensions["storage"], LocalStorageBackend)
        print("Test 2 (Explicit test_config overrides environment STORAGE_BACKEND): PASSED")

        # 4. Supabase configuration selects SupabaseStorageBackend & verifies readiness cleanly
        os.environ["STORAGE_BACKEND"] = "supabase"
        os.environ["SUPABASE_URL"] = "https://proj.supabase.co"
        os.environ["SUPABASE_SECRET_KEY"] = "sb_secret_mock_value"
        os.environ["SUPABASE_STORAGE_BUCKET"] = "doctrace-pdfs"

        db3 = os.path.join(tmp_dir, "supa_mode.db")
        up3 = os.path.join(tmp_dir, "uploads_supa")
        with patch.object(SupabaseStorageBackend, "verify_ready", return_value=None) as mock_verify:
            app3 = create_app({"DATABASE_PATH": db3, "UPLOAD_FOLDER": up3, "TESTING": True})
            mock_verify.assert_called_once()
        assert app3.config["STORAGE_BACKEND"] == "supabase"
        assert isinstance(app3.extensions["storage"], SupabaseStorageBackend)
        assert app3.extensions["storage"].bucket == "doctrace-pdfs"
        assert "SUPABASE_SECRET_KEY" not in app3.config
        print("Test 4 (Supabase mode initializes SupabaseStorageBackend & calls verify_ready): PASSED")

        # 5. Missing Supabase credentials fail clearly (no silent fallback to local)
        os.environ["STORAGE_BACKEND"] = "supabase"
        os.environ["SUPABASE_URL"] = "https://proj.supabase.co"
        os.environ.pop("SUPABASE_SECRET_KEY", None)

        failed_missing = False
        with patch("app.load_dotenv"):
            try:
                create_app({"DATABASE_PATH": db3, "UPLOAD_FOLDER": up3, "TESTING": True})
            except ValueError as exc:
                failed_missing = "SUPABASE_SECRET_KEY" in str(exc)
        assert failed_missing is True, "Missing SUPABASE_SECRET_KEY must raise ValueError"
        print("Test 5 (Missing Supabase credentials fail clearly without fallback): PASSED")

        # 6. Supabase readiness failure prevents startup (no silent fallback to local)
        os.environ["SUPABASE_SECRET_KEY"] = "sb_secret_mock_value"
        with patch.object(
            SupabaseStorageBackend,
            "verify_ready",
            side_effect=StorageBackendError("Bucket unreachable"),
        ):
            failed_ready = False
            try:
                create_app({"DATABASE_PATH": db3, "UPLOAD_FOLDER": up3, "TESTING": True})
            except StorageBackendError as exc:
                failed_ready = "Bucket unreachable" in str(exc)
            assert failed_ready is True, "Bucket readiness failure must prevent startup"
        print("Test 6 (Supabase readiness failure prevents startup): PASSED")

        # 7. Existing SQLite & PostgreSQL database selection behavior remains unchanged
        fake_pg = types.ModuleType("psycopg")
        fake_rows = types.ModuleType("psycopg.rows")
        fake_rows.dict_row = object()

        class FakeCursor:
            def __init__(self, row):
                self._row = row

            def fetchone(self):
                return self._row

        class FakeConn:
            def execute(self, sql, params=()):
                if "to_regclass" in sql:
                    return FakeCursor(
                        {
                            "chats": "chats",
                            "documents": "documents",
                            "chunks": "chunks",
                            "messages": "messages",
                        }
                    )
                return FakeCursor({"?column?": 1})

            def close(self):
                pass

        fake_pg.connect = lambda *a, **kw: FakeConn()

        os.environ["STORAGE_BACKEND"] = "local"
        os.environ["DATABASE_URL"] = "postgresql://user:pw@pooler.supabase.com:6543/postgres?sslmode=require"
        with patch.dict(sys.modules, {"psycopg": fake_pg, "psycopg.rows": fake_rows}):
            app_pg = create_app({"UPLOAD_FOLDER": up1, "TESTING": True})
            assert app_pg.config["DATABASE_TARGET"] == os.environ["DATABASE_URL"]
            assert isinstance(app_pg.extensions["storage"], LocalStorageBackend)

        # test_config DATABASE_PATH still forces SQLite when env DATABASE_URL is set
        db_force = os.path.join(tmp_dir, "forced_sqlite.db")
        app_sq = create_app({"DATABASE_PATH": db_force, "UPLOAD_FOLDER": up1, "TESTING": True})
        assert app_sq.config["DATABASE_TARGET"] == db_force
        print("Test 7 (SQLite & PostgreSQL selection behavior preserved): PASSED")

        print("ALL STORAGE CONFIG TESTS PASSED!")
    finally:
        _env_restore(snap)
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_tests()
