"""Private storage for uploaded medical documents.

Two backends, chosen by STORAGE_BACKEND (auto | supabase | local):

* supabase - a PRIVATE Supabase Storage bucket. Objects are only ever read and
  written server-side with the project's secret key; no public or signed URL is
  ever handed to the browser. Files survive redeploys (required on Railway).
* local    - files under UPLOAD_FOLDER/<user_id>/ (outside /static). Used for
  offline development and tests.

"auto" uses Supabase when SUPABASE_URL and SUPABASE_SECRET_KEY are set, else local.
Each report remembers which backend holds its file, so switching backends never
orphans existing reports.

Object keys are "<user_id>/<random uuid>.<ext>" - they never contain the
original file name or anything else that identifies the patient.
"""
import os
import shutil
from urllib.parse import quote

import requests
from flask import current_app

TIMEOUT = 30


class StorageError(Exception):
    pass


# ----------------------------------------------------------------- configuration
def supabase_configured():
    c = current_app.config
    return bool(c.get("SUPABASE_URL") and c.get("SUPABASE_SECRET_KEY"))


def active_backend():
    choice = (current_app.config.get("STORAGE_BACKEND") or "auto").lower()
    if choice == "supabase":
        if not supabase_configured():
            raise StorageError("STORAGE_BACKEND=supabase but SUPABASE_URL / SUPABASE_SECRET_KEY are not set.")
        return "supabase"
    if choice == "local":
        return "local"
    return "supabase" if supabase_configured() else "local"


def _headers(content_type=None):
    key = current_app.config["SUPABASE_SECRET_KEY"]
    headers = {"apikey": key}
    # Legacy service_role keys are JWTs and go in Authorization too; the new
    # sb_secret_ keys are accepted via the apikey header alone.
    if not key.startswith("sb_"):
        headers["Authorization"] = f"Bearer {key}"
    if content_type:
        headers["Content-Type"] = content_type
    return headers


def _base():
    return current_app.config["SUPABASE_URL"].rstrip("/") + "/storage/v1"


def _bucket():
    return current_app.config.get("SUPABASE_BUCKET") or "medical-reports"


def _object_url(key):
    return f"{_base()}/object/{_bucket()}/{quote(key)}"


def _local_path(key):
    root = os.path.abspath(current_app.config["UPLOAD_FOLDER"])
    path = os.path.abspath(os.path.join(root, key))
    if not path.startswith(root + os.sep):  # defence in depth: keys are generated, never user input
        raise StorageError("Invalid storage key.")
    return path


def _check(resp, action):
    if resp.status_code >= 400:
        current_app.logger.error("Supabase Storage %s failed: HTTP %s %s", action, resp.status_code, resp.text[:300])
        raise StorageError(f"Secure file storage is unavailable ({action} failed). Please try again shortly.")


# ----------------------------------------------------------------- operations
def ensure_bucket():
    """Create the private bucket if it does not exist (idempotent). Returns a status string."""
    if active_backend() != "supabase":
        return "local storage in use; nothing to create"
    limit = current_app.config["MAX_UPLOAD_MB"] * 1024 * 1024
    body = {"id": _bucket(), "name": _bucket(), "public": False, "file_size_limit": limit,
            "allowed_mime_types": ["application/pdf", "image/jpeg", "image/png"]}
    resp = requests.post(f"{_base()}/bucket", json=body, headers=_headers(), timeout=TIMEOUT)
    if resp.status_code in (200, 201):
        return f"created private bucket '{_bucket()}'"
    if resp.status_code in (400, 409) and "exist" in resp.text.lower():
        info = requests.get(f"{_base()}/bucket/{_bucket()}", headers=_headers(), timeout=TIMEOUT)
        _check(info, "bucket lookup")
        if info.json().get("public"):
            upd = requests.put(f"{_base()}/bucket/{_bucket()}", json={**body, "public": False},
                               headers=_headers(), timeout=TIMEOUT)
            _check(upd, "bucket update")
            return f"bucket '{_bucket()}' existed and was PUBLIC - it has been made private"
        return f"private bucket '{_bucket()}' already exists"
    _check(resp, "bucket create")
    return "ok"


def put(key, data, content_type):
    """Store bytes under key. Returns the backend name used."""
    backend = active_backend()
    if backend == "supabase":
        resp = requests.post(_object_url(key), data=data, timeout=TIMEOUT,
                             headers={**_headers(content_type), "x-upsert": "false"})
        _check(resp, "upload")
    else:
        path = _local_path(key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)
    return backend


def get(key, backend):
    """Return the stored bytes, or None when the object does not exist."""
    if backend == "supabase":
        if not supabase_configured():
            raise StorageError("This report is stored in Supabase Storage, which is not configured.")
        resp = requests.get(_object_url(key), headers=_headers(), timeout=TIMEOUT)
        if resp.status_code in (400, 404):
            return None
        _check(resp, "download")
        return resp.content
    path = _local_path(key)
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as fh:
        return fh.read()


def delete(key, backend):
    """Delete one object. Never raises for a missing object."""
    try:
        if backend == "supabase":
            if supabase_configured():
                requests.delete(f"{_base()}/object/{_bucket()}", json={"prefixes": [key]},
                                headers=_headers(), timeout=TIMEOUT)
        else:
            os.remove(_local_path(key))
    except (OSError, requests.RequestException, StorageError):
        current_app.logger.warning("Could not delete stored object %s (%s)", key, backend, exc_info=True)


def delete_user_files(user_id, keys_by_backend):
    """Remove every stored document of a user (account deletion)."""
    for backend, keys in keys_by_backend.items():
        for key in keys:
            delete(key, backend)
    shutil.rmtree(_local_path(str(user_id)), ignore_errors=True)
