import io
import re
from pathlib import PurePosixPath

import boto3
from botocore.exceptions import ClientError
from pypdf import PdfReader

from resume_agent.config import get_settings

FOLDERS = ["resumes", "shortlisted", "rejected", "drafts"]
JD_FILE = "job_description.md"
UPLOAD_TYPES = {".pdf", ".txt", ".md"}


def _s3():
    return boto3.client("s3", region_name=get_settings().aws_region)


def _bucket() -> str:
    return get_settings().s3_bucket


def _key(session_id: str, path: str) -> str:
    """Workspace path -> S3 key. Rejects paths that escape the workspace."""
    p = PurePosixPath(path)
    if p.is_absolute() or ".." in p.parts:
        raise ValueError(f"'{path}' is outside the workspace")
    if str(p) != JD_FILE and p.parts[0] not in FOLDERS:
        raise ValueError(f"'{path}' must be {JD_FILE} or inside {FOLDERS}")
    return f"sessions/{session_id}/{p}"


def _safe_filename(filename: str) -> str:
    """'../../a b.pdf' -> 'a_b.pdf'"""
    name = filename.replace("\\", "/").split("/")[-1]
    return re.sub(r"[^A-Za-z0-9._-]", "_", name)


def _to_text(filename: str, data: bytes) -> str:
    ext = PurePosixPath(filename).suffix.lower()
    if ext not in UPLOAD_TYPES:
        raise ValueError(f"{filename}: only {sorted(UPLOAD_TYPES)} allowed")
    if len(data) > get_settings().max_upload_mb * 1024 * 1024:
        raise ValueError(f"{filename}: bigger than {get_settings().max_upload_mb} MB")
    if ext == ".pdf":
        reader = PdfReader(io.BytesIO(data))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    else:
        text = data.decode("utf-8", errors="ignore")
    if not text.strip():
        raise ValueError(f"{filename}: no text found (scanned PDF?)")
    return text


# ---------- Uploads (used by the API) ----------

def save_resume(session_id: str, filename: str, data: bytes) -> str:
    name = _safe_filename(filename)
    text = _to_text(name, data)
    path = f"resumes/{PurePosixPath(name).stem}.txt"
    s3 = _s3()
    # the original file goes to raw/, outside the folders the agent can touch
    s3.put_object(Bucket=_bucket(), Key=f"sessions/{session_id}/raw/{name}", Body=data)
    s3.put_object(Bucket=_bucket(), Key=_key(session_id, path), Body=text.encode("utf-8"))
    return path


def save_job_description(session_id: str, filename: str, data: bytes) -> str:
    text = _to_text(_safe_filename(filename), data)
    _s3().put_object(Bucket=_bucket(), Key=_key(session_id, JD_FILE), Body=text.encode("utf-8"))
    return JD_FILE


# ---------- Used by the agent's tools ----------

def list_folder(session_id: str, folder: str) -> list[str]:
    if folder not in FOLDERS:
        raise ValueError(f"unknown folder '{folder}', use one of {FOLDERS}")
    prefix = f"sessions/{session_id}/{folder}/"
    paths = []
    for page in _s3().get_paginator("list_objects_v2").paginate(Bucket=_bucket(), Prefix=prefix):
        for obj in page.get("Contents", []):
            paths.append(f"{folder}/{PurePosixPath(obj['Key']).name}")
    return sorted(paths)


def read_text(session_id: str, path: str) -> str:
    try:
        obj = _s3().get_object(Bucket=_bucket(), Key=_key(session_id, path))
    except ClientError as e:
        if e.response["Error"]["Code"] == "NoSuchKey":
            raise ValueError(f"'{path}' not found") from e
        raise
    return obj["Body"].read().decode("utf-8")


def _exists(key: str) -> bool:
    try:
        _s3().head_object(Bucket=_bucket(), Key=key)
        return True
    except ClientError:
        return False


def move(session_id: str, source: str, dest_folder: str) -> str:
    """S3 has no rename: copy, then delete the original.
    Safe rules: same folder is a no-op; never delete until the copy is confirmed."""
    if dest_folder not in ("shortlisted", "rejected"):
        raise ValueError("resumes can only be moved to 'shortlisted' or 'rejected'")
    if PurePosixPath(source).parts[0] not in ("resumes", "shortlisted", "rejected"):
        raise ValueError(f"'{source}' is not a resume")
    dest = f"{dest_folder}/{PurePosixPath(source).name}"
    src_key, dest_key = _key(session_id, source), _key(session_id, dest)

    if src_key == dest_key:                      # shortlisted -> shortlisted
        if not _exists(src_key):
            raise ValueError(f"'{source}' not found")
        return dest                              # already there: nothing to do
    if not _exists(src_key):
        if _exists(dest_key):
            return dest                          # already moved
        raise ValueError(f"'{source}' not found")

    s3 = _s3()
    s3.copy_object(Bucket=_bucket(), Key=dest_key,
                   CopySource={"Bucket": _bucket(), "Key": src_key})
    if not _exists(dest_key):                    # copy not confirmed: leave the source alone
        raise ValueError(f"could not copy '{source}', nothing was changed")
    s3.delete_object(Bucket=_bucket(), Key=src_key)
    return dest


# ---------- Flagged resumes (blocked by the document guard) ----------
# Flags are keyed by file name, not folder, so they survive a move.

def _flag_key(session_id: str, path: str) -> str:
    return f"sessions/{session_id}/flagged/{PurePosixPath(path).name}"


def mark_flagged(session_id: str, path: str, reason: str) -> None:
    _s3().put_object(Bucket=_bucket(), Key=_flag_key(session_id, path),
                     Body=reason.encode("utf-8"), ContentType="text/plain")


def is_flagged(session_id: str, path: str) -> bool:
    return _exists(_flag_key(session_id, path))


def write_draft(session_id: str, to: str, subject: str, body: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", to.lower()).strip("_") or "draft"
    path = f"drafts/{slug}.txt"
    content = f"To: {to}\nSubject: {subject}\n\n{body}\n"
    _s3().put_object(Bucket=_bucket(), Key=_key(session_id, path), Body=content.encode("utf-8"))
    return path


def snapshot(session_id: str) -> str:
    """For the planner: file names only, no content."""
    try:
        read_text(session_id, JD_FILE)
        lines = [f"{JD_FILE}: present"]
    except ValueError:
        lines = [f"{JD_FILE}: MISSING"]
    for folder in FOLDERS:
        files = list_folder(session_id, folder)
        lines.append(f"{folder}/ ({len(files)}): " + (", ".join(files) or "empty"))
    return "\n".join(lines)