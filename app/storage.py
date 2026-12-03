from abc import ABC, abstractmethod
import logging
import os
from urllib.parse import quote
import uuid

import httpx

from app.pdf_processor import (
    MAX_PDF_COUNT,
    MIN_PDF_COUNT,
    list_stored_pdfs,
    remove_uploaded_files,
    save_validated_pdfs_with_bytes,
    validate_pdf_file,
)

DEFAULT_SUPABASE_BUCKET = "doctrace-pdfs"
DEFAULT_STORAGE_TIMEOUT = 30.0

logger = logging.getLogger(__name__)


def _validate_pdf_batch(files: list) -> tuple[list[tuple[str, bytes, int]], list[str]]:
    """Validate 2-3 PDF FileStorage inputs in memory using pdf_processor rules."""
    selected_files = [f for f in files if f and f.filename and f.filename.strip()]

    if not selected_files:
        return [], [f"Please select between {MIN_PDF_COUNT} and {MAX_PDF_COUNT} PDF files to upload."]

    if len(selected_files) < MIN_PDF_COUNT:
        return [], [
            f"Please upload at least {MIN_PDF_COUNT} PDF files simultaneously "
            f"(you selected {len(selected_files)})."
        ]

    if len(selected_files) > MAX_PDF_COUNT:
        return [], [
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

    if errors:
        return [], errors

    return validated_items, []


def _encode_object_key(object_key: str) -> str:
    """URL-encode each segment of a Supabase Storage object key safely."""
    parts = [part for part in (object_key or "").strip().lstrip("/").split("/") if part]
    if not parts or any(part in (".", "..") for part in parts):
        raise ValueError("Invalid storage object key.")
    return "/".join(quote(part, safe="") for part in parts)


def _normalize_object_keys(object_keys: list[str]) -> list[str]:
    """Normalize and filter object keys without stripping folder prefixes."""
    normalized: list[str] = []
    for raw_key in object_keys:
        cleaned = (raw_key or "").strip().lstrip("/")
        if not cleaned:
            continue
        parts = [p for p in cleaned.split("/") if p]
        if any(part in (".", "..") for part in parts):
            continue
        normalized.append("/".join(parts))
    return normalized


class StorageBackendError(RuntimeError):
    """Raised when a remote storage operation fails."""


class BaseStorageBackend(ABC):
    """Abstract storage interface for PDF uploads, deletions, and readiness checks."""

    @abstractmethod
    def verify_ready(self) -> None:
        """Verify that the storage target is configured and reachable."""

    @abstractmethod
    def save_validated_pdfs_with_bytes(
        self, files: list
    ) -> tuple[list[dict], dict[str, bytes], list[str]]:
        """Validate 2-3 PDFs, store them, and return metadata + transient bytes."""

    @abstractmethod
    def delete_files(self, stored_filenames: list[str]) -> None:
        """Delete the specified stored PDF keys (best-effort cleanup on rollback)."""


class LocalStorageBackend(BaseStorageBackend):
    """Local filesystem storage backend wrapping app.pdf_processor."""

    def __init__(self, upload_folder: str) -> None:
        self.upload_folder = os.path.abspath(upload_folder)

    def verify_ready(self) -> None:
        os.makedirs(self.upload_folder, exist_ok=True)

    def save_validated_pdfs_with_bytes(
        self, files: list
    ) -> tuple[list[dict], dict[str, bytes], list[str]]:
        return save_validated_pdfs_with_bytes(files, self.upload_folder)

    def delete_files(self, stored_filenames: list[str]) -> None:
        remove_uploaded_files(stored_filenames, self.upload_folder)

    def list_files(self) -> list[dict]:
        return list_stored_pdfs(self.upload_folder)


class SupabaseStorageBackend(BaseStorageBackend):
    """Private Supabase Storage backend authenticating via SUPABASE_SECRET_KEY."""

    def __init__(
        self,
        supabase_url: str | None = None,
        secret_key: str | None = None,
        bucket: str | None = None,
        timeout: float = DEFAULT_STORAGE_TIMEOUT,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        raw_url = supabase_url if supabase_url is not None else os.getenv("SUPABASE_URL")
        raw_key = secret_key if secret_key is not None else os.getenv("SUPABASE_SECRET_KEY")
        raw_bucket = (
            bucket
            if bucket is not None
            else (os.getenv("SUPABASE_STORAGE_BUCKET") or DEFAULT_SUPABASE_BUCKET)
        )

        self.supabase_url = (raw_url or "").strip().rstrip("/")
        self.secret_key = (raw_key or "").strip()
        self.bucket = (raw_bucket or "").strip()
        self.timeout = float(timeout)
        self._transport = transport

        if not self.supabase_url:
            raise ValueError("SUPABASE_URL is required for Supabase Storage.")
        if not self.secret_key:
            raise ValueError("SUPABASE_SECRET_KEY is required for Supabase Storage.")
        if not self.bucket:
            raise ValueError("SUPABASE_STORAGE_BUCKET is required for Supabase Storage.")

    def __repr__(self) -> str:
        return (
            f"SupabaseStorageBackend(supabase_url={self.supabase_url!r}, "
            f"bucket={self.bucket!r})"
        )

    def _auth_headers(self) -> dict[str, str]:
        return {"apikey": self.secret_key}

    def _build_client(self) -> httpx.Client:
        kwargs: dict = {"timeout": self.timeout}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    def _upload_url(self, object_key: str) -> str:
        encoded_bucket = quote(self.bucket, safe="")
        encoded_key = _encode_object_key(object_key)
        return f"{self.supabase_url}/storage/v1/object/{encoded_bucket}/{encoded_key}"

    def _delete_url(self) -> str:
        encoded_bucket = quote(self.bucket, safe="")
        return f"{self.supabase_url}/storage/v1/object/{encoded_bucket}"

    def _bucket_url(self) -> str:
        encoded_bucket = quote(self.bucket, safe="")
        return f"{self.supabase_url}/storage/v1/bucket/{encoded_bucket}"

    def verify_ready(self) -> None:
        """Confirm the target private bucket exists and responds to SUPABASE_SECRET_KEY."""
        try:
            with self._build_client() as client:
                response = client.get(
                    self._bucket_url(),
                    headers=self._auth_headers(),
                )
        except httpx.HTTPError as exc:
            raise StorageBackendError(
                f"Failed to verify Supabase Storage bucket '{self.bucket}': {type(exc).__name__}"
            ) from exc

        if response.status_code >= 400:
            raise StorageBackendError(
                f"Supabase Storage bucket '{self.bucket}' check failed with HTTP {response.status_code}."
            )

    def _delete_prefixes(self, client: httpx.Client, object_keys: list[str]) -> None:
        cleaned = _normalize_object_keys(object_keys)
        if not cleaned:
            return

        response = client.request(
            "DELETE",
            self._delete_url(),
            headers=self._auth_headers(),
            json={"prefixes": cleaned},
        )
        if response.status_code >= 400:
            raise StorageBackendError(
                f"Supabase Storage delete failed with HTTP {response.status_code}."
            )

    def save_validated_pdfs_with_bytes(
        self, files: list
    ) -> tuple[list[dict], dict[str, bytes], list[str]]:
        """Validate 2-3 PDFs in memory and upload each to Supabase Storage.

        If any upload fails partway through a batch, all objects uploaded earlier
        in the same batch are deleted before re-raising the original error.
        """
        validated_items, errors = _validate_pdf_batch(files)
        if errors:
            return [], {}, errors

        saved_records: list[dict] = []
        pdf_bytes_by_stored_name: dict[str, bytes] = {}
        uploaded_keys: list[str] = []

        with self._build_client() as client:
            for original_name, file_bytes, page_count in validated_items:
                stored_filename = f"{uuid.uuid4().hex}.pdf"
                headers = {
                    **self._auth_headers(),
                    "Content-Type": "application/pdf",
                    "x-upsert": "false",
                }
                try:
                    response = client.post(
                        self._upload_url(stored_filename),
                        headers=headers,
                        content=file_bytes,
                    )
                    if response.status_code >= 400:
                        raise StorageBackendError(
                            f"Supabase Storage upload failed for '{original_name}' "
                            f"with HTTP {response.status_code}."
                        )
                except Exception as upload_exc:
                    if uploaded_keys:
                        try:
                            self._delete_prefixes(client, uploaded_keys)
                        except Exception as cleanup_exc:
                            logger.warning(
                                "Partial-upload cleanup failed for %d object(s) (%s): %s",
                                len(uploaded_keys),
                                ", ".join(uploaded_keys),
                                type(cleanup_exc).__name__,
                            )
                    raise upload_exc

                uploaded_keys.append(stored_filename)
                saved_records.append(
                    {
                        "original_filename": original_name,
                        "stored_filename": stored_filename,
                        "page_count": page_count,
                        "size_kb": round(len(file_bytes) / 1024, 1),
                    }
                )
                pdf_bytes_by_stored_name[stored_filename] = file_bytes

        return saved_records, pdf_bytes_by_stored_name, []

    def delete_files(self, stored_filenames: list[str]) -> None:
        """Delete exact object keys from the Supabase Storage bucket."""
        cleaned = _normalize_object_keys(stored_filenames)
        if not cleaned:
            return

        with self._build_client() as client:
            self._delete_prefixes(client, cleaned)


def get_storage_backend(
    storage_mode: str = "local",
    upload_folder: str | None = None,
    supabase_url: str | None = None,
    secret_key: str | None = None,
    bucket: str | None = None,
) -> BaseStorageBackend:
    """Return the configured local or Supabase storage backend."""
    mode = (storage_mode or "local").strip().lower()
    if mode == "supabase":
        return SupabaseStorageBackend(
            supabase_url=supabase_url,
            secret_key=secret_key,
            bucket=bucket,
        )
    if mode == "local":
        if not upload_folder:
            raise ValueError("upload_folder is required for local storage mode.")
        return LocalStorageBackend(upload_folder=upload_folder)
    raise ValueError(f"Unsupported storage backend mode: {storage_mode}")
