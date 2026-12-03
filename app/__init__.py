import os
from flask import Flask, render_template
from dotenv import load_dotenv
from app.database import init_db, verify_postgres_ready
from app.storage import DEFAULT_SUPABASE_BUCKET, get_storage_backend


def create_app(test_config: dict | None = None) -> Flask:
    """Create and configure the Flask application."""
    # Load environment variables from the .env file into os.environ
    load_dotenv()

    app = Flask(__name__, instance_relative_config=True)

    # Store configuration values cleanly on the app
    app.config["DEBUG"] = os.getenv("FLASK_DEBUG", "false").lower() == "true"

    # Required by Flask to sign session cookies (used for navigation convenience)
    app.config["SECRET_KEY"] = os.getenv(
        "SECRET_KEY", "dev-local-secret-key-change-in-production"
    )

    # Dedicated folder for storing validated uploaded PDFs (configurable for mounted disks)
    configured_upload_folder = (os.getenv("UPLOAD_FOLDER") or "").strip()
    default_upload_folder = os.path.join(app.root_path, "..", "uploads")
    app.config["UPLOAD_FOLDER"] = os.path.abspath(
        os.path.expanduser(configured_upload_folder)
        if configured_upload_folder
        else default_upload_folder
    )

    # Storage backend selection precedence:
    # 1) test_config["STORAGE_BACKEND"] (empty/None defaults to "local")
    # 2) env STORAGE_BACKEND if non-empty
    # 3) default "local"
    env_storage_backend = (os.getenv("STORAGE_BACKEND") or "").strip().lower()
    if test_config and "STORAGE_BACKEND" in test_config:
        raw_backend = test_config.get("STORAGE_BACKEND")
        selected_storage_backend = (
            raw_backend.strip().lower()
            if isinstance(raw_backend, str) and raw_backend.strip()
            else "local"
        )
    else:
        selected_storage_backend = env_storage_backend or "local"

    app.config["STORAGE_BACKEND"] = selected_storage_backend
    app.config["SUPABASE_URL"] = (os.getenv("SUPABASE_URL") or "").strip() or None
    app.config["SUPABASE_STORAGE_BUCKET"] = (
        os.getenv("SUPABASE_STORAGE_BUCKET") or ""
    ).strip() or DEFAULT_SUPABASE_BUCKET

    # Database backend selection precedence:
    # 1) test_config["DATABASE_URL"] (empty/None forces SQLite)
    # 2) test_config["DATABASE_PATH"] (forces SQLite, ignoring env DATABASE_URL)
    # 3) env DATABASE_URL if non-empty -> PostgreSQL
    # 4) env/default SQLite DATABASE_PATH
    os.makedirs(app.instance_path, exist_ok=True)
    env_db_url = (os.getenv("DATABASE_URL") or "").strip()
    env_db_path = (os.getenv("DATABASE_PATH") or "").strip() or os.path.join(
        app.instance_path, "doc_qa.db"
    )

    if test_config and "DATABASE_URL" in test_config:
        raw_url = test_config.get("DATABASE_URL")
        selected_db_url = raw_url.strip() if isinstance(raw_url, str) else ""
    elif test_config and "DATABASE_PATH" in test_config:
        selected_db_url = ""
    else:
        selected_db_url = env_db_url

    app.config["DATABASE_URL"] = selected_db_url or None
    app.config["DATABASE_PATH"] = env_db_path

    # Limit total upload request size to 25 MB
    app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024

    has_test_secret_key = bool(test_config and "SUPABASE_SECRET_KEY" in test_config)
    test_secret_key = None
    if test_config:
        sanitized_test_config = dict(test_config)
        test_secret_key = sanitized_test_config.pop("SUPABASE_SECRET_KEY", None)
        app.config.update(sanitized_test_config)

    app.config["STORAGE_BACKEND"] = selected_storage_backend
    app.config["UPLOAD_FOLDER"] = os.path.abspath(app.config["UPLOAD_FOLDER"])
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    storage_secret_key = (
        test_secret_key if has_test_secret_key else os.getenv("SUPABASE_SECRET_KEY")
    )
    storage_backend = get_storage_backend(
        storage_mode=selected_storage_backend,
        upload_folder=app.config["UPLOAD_FOLDER"],
        supabase_url=app.config.get("SUPABASE_URL"),
        secret_key=storage_secret_key,
        bucket=app.config.get("SUPABASE_STORAGE_BUCKET"),
    )
    storage_backend.verify_ready()
    app.extensions["storage"] = storage_backend

    if selected_db_url:
        app.config["DATABASE_URL"] = selected_db_url
        app.config["DATABASE_TARGET"] = selected_db_url
        verify_postgres_ready(app.config["DATABASE_TARGET"])
    else:
        app.config["DATABASE_URL"] = None
        app.config["DATABASE_TARGET"] = app.config["DATABASE_PATH"]
        init_db(app.config["DATABASE_TARGET"])

    # Import and register routes from the separate routes module
    from app.routes import main_bp
    app.register_blueprint(main_bp)

    @app.errorhandler(413)
    def request_entity_too_large(_error):
        from app.database import list_chats

        return (
            render_template(
                "index.html",
                errors=["Total upload size exceeds the 25 MB limit."],
                chats=list_chats(app.config["DATABASE_TARGET"]),
                active_chat=None,
                chat_documents=[],
                chat_messages=[],
                uploaded_files=[],
            ),
            413,
        )

    return app
