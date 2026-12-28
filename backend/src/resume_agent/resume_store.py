import io
import re
from pathlib import PurePath

import boto3
from pypdf import PdfReader

from resume_agent.config import get_settings

ALLOWED_TYPES = {".pdf", ".txt", ".md"}


def _client():
    s = get_settings()
    return boto3.client("s3", region_name=s.aws_region)


def _safe_name(filename: str) -> str:
    """'../../a b.pdf' -> 'a_b.pdf': drop the path and replace unsafe characters with _."""
    name = filename.replace("\\", "/").split("/")[-1]
    return re.sub(r"[^A-Za-z0-9._-]", "_", name)


def extract_text(filename: str, data: bytes) -> str:
    ext = PurePath(filename).suffix.lower()
    if ext == ".pdf":
        reader = PdfReader(io.BytesIO(data))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    else:
        text = data.decode("utf-8", errors="ignore")
    if not text.strip():
        raise ValueError("no text found (scanned PDF?)")
    return text


def save_resume(session_id: str, filename: str, data: bytes) -> str:
    """Store the original file and its extracted text in S3. Returns the resume name (no extension)."""
    s = get_settings()
    name = _safe_name(filename)
    ext = PurePath(name).suffix.lower()

    if ext not in ALLOWED_TYPES:
        raise ValueError(f"{filename}: only {sorted(ALLOWED_TYPES)} allowed")
    if len(data) > s.max_upload_mb * 1024 * 1024:
        raise ValueError(f"{filename}: bigger than {s.max_upload_mb} MB")

    text = extract_text(name, data)
    stem = PurePath(name).stem

    c = _client()
    c.put_object(Bucket=s.s3_bucket, Key=f"sessions/{session_id}/raw/{name}", Body=data)
    c.put_object(
        Bucket=s.s3_bucket,
        Key=f"sessions/{session_id}/text/{stem}.txt",
        Body=text.encode("utf-8"),
        ContentType="text/plain",
    )
    return stem


def list_resumes(session_id: str) -> list[str]:
    """Names of all resumes in this session."""
    s = get_settings()
    prefix = f"sessions/{session_id}/text/"
    names = []
    # the paginator walks every page (one call returns at most 1000 keys)
    for page in (
        _client()
        .get_paginator("list_objects_v2")
        .paginate(Bucket=s.s3_bucket, Prefix=prefix)
    ):
        for obj in page.get("Contents", []):
            names.append(PurePath(obj["Key"]).stem)
    return sorted(names)


def read_resume(session_id: str, name: str) -> str:
    """Text of one resume."""
    s = get_settings()
    key = f"sessions/{session_id}/text/{_safe_name(name)}.txt"
    obj = _client().get_object(Bucket=s.s3_bucket, Key=key)
    return obj["Body"].read().decode("utf-8")
