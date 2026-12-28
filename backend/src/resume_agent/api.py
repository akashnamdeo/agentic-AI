"""FastAPI backend used by the Streamlit UI (or any other client).

All endpoints are plain `def` (not async): boto3, psycopg and the agent are synchronous,
so FastAPI runs them in its thread pool and the event loop never blocks.
"""

import logging
import re
import threading
import uuid
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import FastAPI, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from resume_agent import tracker, workspace
from resume_agent.agent import build_agent, run_agent
from resume_agent.db import close_pool, get_checkpointer, get_pool, init_db

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

MAX_RESUMES_PER_UPLOAD = 50
SESSION_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")

_agent = None
_session_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: create tables and build the agent once (not per request)
    global _agent
    init_db()
    _agent = build_agent(checkpointer=get_checkpointer())
    logger.info("API ready")
    yield
    close_pool()  # Shutdown: close DB connections cleanly


app = FastAPI(title="Resume Screening Agent", lifespan=lifespan)


# ---------- helpers ----------


def _sid(session_id: str) -> str:
    """session_id is used in S3 keys and as the thread_id, so only safe characters are allowed."""
    if not SESSION_RE.match(session_id):
        raise HTTPException(400, "invalid session id")
    return session_id


def _lock_for(session_id: str) -> threading.Lock:
    """One chat at a time per session, so two runs never corrupt the same state."""
    with _locks_guard:
        return _session_locks.setdefault(session_id, threading.Lock())


def _config(session_id: str) -> dict:
    return {"configurable": {"session_id": session_id, "thread_id": session_id}}


# ---------- health (K8s probes) ----------


@app.get("/health")
def health():
    """Liveness: is the process alive? Deliberately skips dependency checks,
    otherwise a database outage would make Kubernetes restart every pod."""
    return {"status": "ok"}


@app.get("/ready")
def ready():
    """Readiness: can this pod take traffic? Postgres and S3 must both be reachable."""
    try:
        with get_pool().connection() as conn:
            conn.execute("SELECT 1")
        workspace._s3().head_bucket(Bucket=workspace._bucket())
    except Exception as e:  # noqa: BLE001 - any DB/S3 failure means "not ready"
        logger.warning("Not ready: %s", e)
        raise HTTPException(503, "not ready")
    return {"status": "ready"}


# ---------- sessions & uploads ----------


@app.post("/sessions")
def create_session():
    return {"session_id": uuid.uuid4().hex}


@app.post("/sessions/{session_id}/job-description")
def upload_jd(session_id: str, file: Annotated[UploadFile, File()]):
    sid = _sid(session_id)
    try:
        path = workspace.save_job_description(
            sid, file.filename or "jd.txt", file.file.read()
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"saved": path}


@app.post("/sessions/{session_id}/resumes")
def upload_resumes(session_id: str, files: Annotated[list[UploadFile], File()]):
    """Bulk upload. A bad file does not stop the others: each file gets its own result."""
    sid = _sid(session_id)
    if len(files) > MAX_RESUMES_PER_UPLOAD:
        raise HTTPException(400, f"max {MAX_RESUMES_PER_UPLOAD} resumes per upload")
    results = []
    for f in files:
        try:
            path = workspace.save_resume(sid, f.filename or "resume.txt", f.file.read())
            results.append({"file": f.filename, "saved": path})
        except ValueError as e:
            results.append({"file": f.filename, "error": str(e)})
    return {
        "results": results,
        "saved": sum("saved" in r for r in results),
        "failed": sum("error" in r for r in results),
    }


@app.get("/sessions/{session_id}/files")
def list_files(session_id: str):
    sid = _sid(session_id)
    try:
        workspace.read_text(sid, workspace.JD_FILE)
        has_jd = True
    except ValueError:
        has_jd = False
    return {
        "job_description": has_jd,
        **{folder: workspace.list_folder(sid, folder) for folder in workspace.FOLDERS},
    }


@app.get("/sessions/{session_id}/drafts")
def list_drafts(session_id: str):
    sid = _sid(session_id)
    return [
        {"path": p, "text": workspace.read_text(sid, p)}
        for p in workspace.list_folder(sid, "drafts")
    ]


@app.get("/sessions/{session_id}/candidates")
def candidates(session_id: str):
    return tracker.read_tracker(_sid(session_id))


# ---------- chat ----------


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


@app.post("/sessions/{session_id}/chat")
def chat(session_id: str, req: ChatRequest):
    sid = _sid(session_id)
    lock = _lock_for(sid)
    if not lock.acquire(blocking=False):
        raise HTTPException(409, "a previous message in this session is still running")
    try:
        state = run_agent(_agent, sid, req.message)
    except Exception:
        logger.exception("Agent failed for session %s", sid)
        raise HTTPException(500, "the agent failed on this request, please try again")
    finally:
        lock.release()
    return {
        "response": state["response"],
        "plan": state.get("plan", []),
        "steps": [{"step": s, "result": r} for s, r in state.get("past_steps", [])],
    }


@app.get("/sessions/{session_id}/history")
def history(session_id: str):
    """Conversation history from the Postgres checkpointer. A new session returns an empty list."""
    sid = _sid(session_id)
    values = _agent.get_state(_config(sid)).values
    return [{"user": t, "assistant": r} for t, r in values.get("history", [])]
