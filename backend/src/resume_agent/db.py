"""Postgres connection pool and schema setup.

The pool keeps a few connections open and reuses them (~1 ms instead of ~50-100 ms
for a new connection). The tracker and the LangGraph checkpointer share it.
"""

import atexit

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from resume_agent.config import get_settings

_pool: ConnectionPool | None = None

SCHEMA = [
    """
CREATE TABLE IF NOT EXISTS candidates (
    session_id       TEXT        NOT NULL,
    candidate_id     TEXT        NOT NULL,
    name             TEXT        NOT NULL,
    email            TEXT        NOT NULL DEFAULT '',
    years_experience INT         NOT NULL CHECK (years_experience >= 0),
    must_haves_met   TEXT        NOT NULL DEFAULT '',
    nice_to_haves    TEXT        NOT NULL DEFAULT '',
    fit_score        INT         NOT NULL CHECK (fit_score BETWEEN 0 AND 100),
    decision         TEXT        NOT NULL CHECK (decision IN ('shortlisted', 'rejected')),
    resume_file      TEXT        NOT NULL,
    notes            TEXT        NOT NULL DEFAULT '',
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (session_id, candidate_id),
    UNIQUE (session_id, resume_file)
)
""",
    # one candidate name per session, case-insensitive
    """
CREATE UNIQUE INDEX IF NOT EXISTS candidates_session_name
    ON candidates (session_id, lower(name))
""",
]
# psycopg 3 runs one SQL command per execute(), so the statements are kept separate.


def get_pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            get_settings().database_url,
            min_size=1,
            max_size=10,
            # autocommit + dict_row + prepare_threshold=0 are required by PostgresSaver
            kwargs={
                "autocommit": True,
                "row_factory": dict_row,
                "prepare_threshold": 0,
            },
            open=True,
        )
        atexit.register(
            close_pool
        )  # close the pool on exit (avoids "couldn't stop thread" warnings)
    return _pool


def init_db() -> None:
    """Run once at startup: candidates table plus the checkpointer tables."""
    with get_pool().connection() as conn:
        for statement in SCHEMA:
            conn.execute(statement)
    get_checkpointer().setup()


def get_checkpointer():
    from langgraph.checkpoint.postgres import PostgresSaver

    return PostgresSaver(get_pool())


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None
