"""Private persistent report storage backend supporting Supabase Storage (private bucket) and local disk.

Security guarantees:
- Uses server-side SUPABASE_SERVICE_ROLE_KEY only (never exposed to templates, logs, or API responses).
- Enforces private bucket creation (`public: false`).
- On serverless runtimes (e.g. Vercel), refuses ephemeral `/tmp` fallback so medical/lab reports are never lost.
- Existing local VS Code execution keeps using `config.UPLOADS_DIR` seamlessly unless Supabase Storage is configured.
"""

import json
import mimetypes
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request

import config


class StorageConfigurationError(RuntimeError):
    """Raised when persistent private storage is required (e.g. serverless) but credentials are missing."""


class StorageBackendError(RuntimeError):
    """Raised on upstream storage upload/download failure without leaking credentials or secrets."""


def is_supabase_storage_configured() -> bool:
    return bool(config.SUPABASE_URL and config.SUPABASE_SERVICE_ROLE_KEY and config.SUPABASE_STORAGE_BUCKET)


def resolve_active_storage_backend() -> str:
    """Return 'supabase' or 'local'; raise StorageConfigurationError if cloud ephemeral lacks Supabase Storage."""
    mode = (config.STORAGE_BACKEND or "auto").strip().lower()
    if mode == "supabase":
        if not is_supabase_storage_configured():
            raise StorageConfigurationError(
                "Supabase Storage is selected but SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY are not configured."
            )
        return "supabase"

    if is_supabase_storage_configured():
        return "supabase"

    if config.IS_CLOUD_EPHEMERAL:
        raise StorageConfigurationError(
            "Persistent private report storage (Supabase Storage) is required in cloud environments (Render/Vercel); "
            "refusing temporary local filesystem storage for medical/laboratory records."
        )
    return "local"


def _supabase_headers(extra: dict = None) -> dict:
    headers = {
        "Authorization": f"Bearer {config.SUPABASE_SERVICE_ROLE_KEY}",
        "apikey": config.SUPABASE_SERVICE_ROLE_KEY,
    }
    if extra:
        headers.update(extra)
    return headers


def _supabase_request(method: str, path: str, body: bytes = None, headers: dict = None, timeout: int = 20) -> tuple[int, bytes, dict]:
    base = config.SUPABASE_URL.rstrip("/")
    url = f"{base}{path}"
    req = urllib.request.Request(url, data=body, headers=_supabase_headers(headers), method=method)
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return resp.status, resp.read(), dict(resp.headers.items())
    except urllib.error.HTTPError as err:
        raw = b""
        try:
            raw = err.read()
        except Exception:
            pass
        return err.code, raw, dict(err.headers.items()) if err.headers else {}
    except urllib.error.URLError as exc:
        raise StorageBackendError(f"Unable to reach Supabase Storage endpoint cleanly ({type(exc.reason).__name__}).") from exc


def ensure_private_bucket(bucket_name: str = None) -> dict:
    """Verify or create a PRIVATE Supabase Storage bucket (`public: false`)."""
    if not is_supabase_storage_configured():
        raise StorageConfigurationError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required.")
    bucket = (bucket_name or config.SUPABASE_STORAGE_BUCKET).strip()
    enc_bucket = urllib.parse.quote(bucket, safe="")

    st, raw, _ = _supabase_request("GET", f"/storage/v1/bucket/{enc_bucket}")
    if st == 200:
        info = json.loads(raw.decode("utf-8", errors="replace"))
        if info.get("public"):
            _supabase_request(
                "PUT",
                f"/storage/v1/bucket/{enc_bucket}",
                body=json.dumps({"id": bucket, "name": bucket, "public": False}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            info["public"] = False
        return {"bucket": bucket, "status": "verified_private", "public": False}

    if st in (400, 404):
        payload = json.dumps({
            "id": bucket,
            "name": bucket,
            "public": False,
            "file_size_limit": 10 * 1024 * 1024,
        }).encode("utf-8")
        c_st, c_raw, _ = _supabase_request(
            "POST",
            "/storage/v1/bucket",
            body=payload,
            headers={"Content-Type": "application/json"},
        )
        if c_st in (200, 201):
            return {"bucket": bucket, "status": "created_private", "public": False}
        raise StorageBackendError(f"Failed to create private Supabase bucket (HTTP {c_st}).")

    raise StorageBackendError(f"Failed to verify Supabase Storage bucket (HTTP {st}).")


def save_report_bytes(category: str, stored_filename: str, raw_bytes: bytes, content_type: str = None) -> str:
    """Persist medical or lab report bytes cleanly and return stored DB reference."""
    safe_name = os.path.basename(stored_filename)
    safe_cat = category.strip("/").strip() or "reports"
    backend = resolve_active_storage_backend()

    if backend == "local":
        os.makedirs(config.UPLOADS_DIR, exist_ok=True)
        dest = os.path.join(config.UPLOADS_DIR, safe_name)
        with open(dest, "wb") as fh:
            fh.write(raw_bytes)
        return safe_name

    # Supabase private bucket upload
    object_key = f"{safe_cat}/{safe_name}"
    enc_bucket = urllib.parse.quote(config.SUPABASE_STORAGE_BUCKET, safe="")
    enc_key = urllib.parse.quote(object_key, safe="/")
    ctype = content_type or mimetypes.guess_type(safe_name)[0] or "application/octet-stream"

    st, _, _ = _supabase_request(
        "POST",
        f"/storage/v1/object/{enc_bucket}/{enc_key}",
        body=raw_bytes,
        headers={
            "Content-Type": ctype,
            "x-upsert": "false",
        },
        timeout=30,
    )
    if st not in (200, 201):
        raise StorageBackendError(f"Private report upload to Supabase Storage failed (HTTP {st}).")
    return f"sb://{object_key}"


def read_report_bytes(stored_ref: str) -> tuple[bytes, str] | tuple[None, None]:
    """Read report bytes + detected MIME type from private Supabase Storage or local uploads/."""
    if not stored_ref:
        return None, None

    if stored_ref.startswith("sb://"):
        if not is_supabase_storage_configured():
            raise StorageConfigurationError(
                "Report resides in private Supabase Storage, but SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY are missing."
            )
        object_key = stored_ref[len("sb://"):].lstrip("/")
        enc_bucket = urllib.parse.quote(config.SUPABASE_STORAGE_BUCKET, safe="")
        enc_key = urllib.parse.quote(object_key, safe="/")
        st, raw, hdrs = _supabase_request(
            "GET",
            f"/storage/v1/object/authenticated/{enc_bucket}/{enc_key}",
            timeout=30,
        )
        if st in (400, 404):
            return None, None
        if st != 200:
            raise StorageBackendError(f"Failed to retrieve private report from Supabase Storage (HTTP {st}).")
        ctype = hdrs.get("Content-Type") or mimetypes.guess_type(object_key)[0] or "application/octet-stream"
        return raw, ctype

    # Local persistent disk file
    base_dir = os.path.realpath(config.UPLOADS_DIR)
    candidate = os.path.realpath(os.path.join(base_dir, os.path.basename(stored_ref)))
    if not (candidate == base_dir or candidate.startswith(base_dir + os.sep)):
        raise ValueError("Invalid report path.")
    if not os.path.isfile(candidate):
        return None, None
    with open(candidate, "rb") as fh:
        data = fh.read()
    ctype = mimetypes.guess_type(candidate)[0] or "application/octet-stream"
    return data, ctype
