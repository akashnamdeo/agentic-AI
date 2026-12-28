"""Candidates tracker backed by a Postgres table.
The function signatures match the earlier in-memory version, so callers did not change."""

from psycopg import errors, sql

from resume_agent.db import get_pool

DECISIONS = ("shortlisted", "rejected")
UPDATABLE = {"fit_score", "decision", "notes", "years_experience", "email"}
COLUMNS = (
    "candidate_id",
    "name",
    "email",
    "years_experience",
    "must_haves_met",
    "nice_to_haves",
    "fit_score",
    "decision",
    "resume_file",
    "notes",
)


def _check(field: str, value):
    """Validate a value coming from the LLM and return a clear error if it is wrong.
    (The DB CHECK constraints are a backstop; this message is readable by the LLM.)"""
    if field == "decision":
        if value not in DECISIONS:
            raise ValueError(f"decision must be one of {DECISIONS}, got '{value}'")
    elif field == "fit_score":
        value = int(value)
        if not 0 <= value <= 100:
            raise ValueError(f"fit_score must be 0-100, got {value}")
    elif field == "years_experience":
        value = int(value)
        if value < 0:
            raise ValueError("years_experience cannot be negative")
    return value


def read_tracker(session_id: str) -> list[dict]:
    with get_pool().connection() as conn:
        rows = conn.execute(
            f"SELECT {', '.join(COLUMNS)} FROM candidates WHERE session_id = %s ORDER BY candidate_id",
            (session_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def add_candidate(
    session_id: str,
    *,
    name: str,
    email: str,
    years_experience: int,
    must_haves_met: str,
    nice_to_haves: str,
    fit_score: int,
    decision: str,
    resume_file: str,
    notes: str = "",
) -> str:
    row = {
        "name": name.strip(),
        "email": email,
        "years_experience": _check("years_experience", years_experience),
        "must_haves_met": must_haves_met,
        "nice_to_haves": nice_to_haves,
        "fit_score": _check("fit_score", fit_score),
        "decision": _check("decision", decision),
        "resume_file": resume_file,
        "notes": notes,
    }
    with get_pool().connection() as conn, conn.transaction():
        # Per-session lock: two pods adding at once must not both create 'C003'.
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (session_id,))

        dup = conn.execute(
            "SELECT candidate_id FROM candidates WHERE session_id = %s "
            "AND (lower(name) = lower(%s) OR resume_file = %s)",
            (session_id, row["name"], resume_file),
        ).fetchone()
        if dup:
            raise ValueError(
                f"{name} is already in the tracker as {dup['candidate_id']}"
            )

        n = conn.execute(
            "SELECT COALESCE(MAX(substring(candidate_id FROM 2)::int), 0) + 1 AS n "
            "FROM candidates WHERE session_id = %s",
            (session_id,),
        ).fetchone()["n"]
        candidate_id = f"C{n:03d}"
        try:
            conn.execute(
                "INSERT INTO candidates (session_id, candidate_id, name, email, years_experience, "
                "must_haves_met, nice_to_haves, fit_score, decision, resume_file, notes) "
                "VALUES (%(session_id)s, %(candidate_id)s, %(name)s, %(email)s, %(years_experience)s, "
                "%(must_haves_met)s, %(nice_to_haves)s, %(fit_score)s, %(decision)s, "
                "%(resume_file)s, %(notes)s)",
                {"session_id": session_id, "candidate_id": candidate_id, **row},
            )
        except errors.UniqueViolation as e:  # DB constraint as a backstop
            raise ValueError(f"{name} is already in the tracker") from e
    return candidate_id


def update_candidate(session_id: str, candidate_id: str, field: str, value) -> None:
    if field not in UPDATABLE:
        raise ValueError(f"'{field}' cannot be changed; allowed: {sorted(UPDATABLE)}")
    value = _check(field, value)
    # A column name cannot be a %s parameter; sql.Identifier quotes it safely
    query = sql.SQL(
        "UPDATE candidates SET {} = %s WHERE session_id = %s AND candidate_id = %s"
    ).format(sql.Identifier(field))
    with get_pool().connection() as conn:
        cur = conn.execute(query, (value, session_id, candidate_id))
    if cur.rowcount == 0:
        raise ValueError(f"no candidate with id {candidate_id}")


def tracker_snapshot(session_id: str) -> str:
    """One line per candidate, for the planner."""
    rows = read_tracker(session_id)
    if not rows:
        return "candidates tracker: empty"
    lines = [f"candidates tracker ({len(rows)}):"]
    for r in rows:
        lines.append(
            f"  {r['candidate_id']} | {r['name']} | score {r['fit_score']} | "
            f"{r['decision']} | {r['resume_file']}"
        )
    return "\n".join(lines)
