from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from resume_agent import guards, tracker, workspace

RESUME_FOLDERS = ("resumes", "shortlisted", "rejected")


def _session(config: RunnableConfig) -> str:
    # session_id comes from the run config, never from the LLM
    return config["configurable"]["session_id"]


@tool
def list_files(folder: str, config: RunnableConfig) -> str:
    """List the files in one workspace folder: 'resumes', 'shortlisted', 'rejected'
    or 'drafts'. Shows file names only, not their contents."""
    try:
        files = workspace.list_folder(_session(config), folder)
    except ValueError as e:
        return f"Error: {e}"
    if not files:
        return f"{folder}/ is empty."
    return f"{folder}/ has {len(files)} files:\n" + "\n".join(f"- {f}" for f in files)


@tool
def read_file(path: str, config: RunnableConfig) -> str:
    """Read the full text of ONE file, e.g. 'job_description.md' or
    'resumes/rohan_mehta.txt'. It does not change anything."""
    try:
        text = workspace.read_text(_session(config), path)
    except ValueError as e:
        return f"Error: {e}"

    # resumes are untrusted input: check them before the LLM sees them
    if path.split("/")[0] in RESUME_FOLDERS:
        sid = _session(config)
        problem = workspace.is_flagged(sid, path) or guards.check_document(
            text, kind="resume"
        )
        if problem:
            if problem is not True:
                workspace.mark_flagged(sid, path, problem)  # persist the decision in S3
            return (
                f"'{path}' could not be processed and was skipped. Do not screen this "
                "candidate, add them to the tracker or move this file; the recruiter "
                "must review it by hand."
            )
    return f"Contents of '{path}':\n{text}"


@tool
def add_candidate(
    name: str,
    email: str,
    years_experience: int,
    must_haves_met: str,
    nice_to_haves: str,
    fit_score: int,
    decision: str,
    resume_file: str,
    config: RunnableConfig,
    notes: str = "",
) -> str:
    """Add ONE screened candidate as a new row in the candidates tracker.
    decision must be 'shortlisted' or 'rejected'. fit_score is 0-100.
    resume_file is the resume's path, e.g. 'resumes/rohan_mehta.txt'.
    It does NOT move the resume file; use move_file for that."""
    if workspace.is_flagged(_session(config), resume_file):
        return (
            f"Error: '{resume_file}' was flagged and skipped. Do not add this "
            "candidate; the recruiter must review it by hand."
        )
    try:
        cid = tracker.add_candidate(
            _session(config),
            name=name,
            email=email,
            years_experience=years_experience,
            must_haves_met=must_haves_met,
            nice_to_haves=nice_to_haves,
            fit_score=fit_score,
            decision=decision,
            resume_file=resume_file,
            notes=notes,
        )
    except ValueError as e:
        return f"Error: {e}"
    return f"Added {name} to the tracker as {cid}."


@tool
def update_candidate(
    candidate_id: str, field: str, value: str, config: RunnableConfig
) -> str:
    """Change ONE field of an existing tracker row, e.g. candidate_id='C002',
    field='fit_score', value='28'. Allowed fields: fit_score, decision, notes,
    years_experience, email."""
    try:
        tracker.update_candidate(_session(config), candidate_id, field, value)
    except ValueError as e:
        return f"Error: {e}"
    return f"Updated {candidate_id}: {field} = {value}."


@tool
def move_file(path: str, destination: str, config: RunnableConfig) -> str:
    """Move ONE resume to the 'shortlisted' or 'rejected' folder,
    e.g. path='resumes/rohan_mehta.txt', destination='shortlisted'."""
    if workspace.is_flagged(_session(config), path):
        return f"Error: '{path}' was flagged and skipped. Leave it where it is."
    try:
        new_path = workspace.move(_session(config), path, destination)
    except ValueError as e:
        return f"Error: {e}"
    return f"Moved '{path}' to '{new_path}'."


@tool
def write_draft(to: str, subject: str, body: str, config: RunnableConfig) -> str:
    """Save ONE email draft in the drafts folder. It does NOT send the email."""
    try:
        path = workspace.write_draft(_session(config), to, subject, body)
    except ValueError as e:
        return f"Error: {e}"
    return f"Draft saved at '{path}'."


TOOLS = [list_files, read_file, add_candidate, update_candidate, move_file, write_draft]

# for the planner prompt: each tool's full description on one line
TOOL_LIST = "\n".join(f"- {t.name}: {' '.join(t.description.split())}" for t in TOOLS)
