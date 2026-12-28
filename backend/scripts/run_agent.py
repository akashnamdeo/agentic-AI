import logging
import time

from resume_agent import tracker, workspace
from resume_agent.agent import build_agent, run_agent
from resume_agent.db import get_checkpointer, init_db

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # silence per-request HTTP logs

S = f"run-{int(time.time())}"
print("Session:", S)


def upload(name, save_fn):
    with open(f"../sample_data/{name}", "rb") as f:
        save_fn(S, name, f.read())


upload("job_description.md", workspace.save_job_description)
for r in ["rohan_mehta.txt", "karan_shah.txt", "neha_gupta.txt"]:
    upload(r, workspace.save_resume)

init_db()
agent = build_agent(checkpointer=get_checkpointer())
state = run_agent(agent, S, "Screen all resumes against the job description")

print("\n===== PLAN =====")
for i, step in enumerate(state["plan"], 1):
    print(f"{i}. {step}")

print("\n===== RESPONSE =====")
print(state["response"])

print("\n===== WORKSPACE AFTER =====")
print(workspace.snapshot(S))
print(tracker.tracker_snapshot(S))

print("\n===== FOLLOW-UP (memory test) =====")
follow = run_agent(
    agent, S, "Draft an interview invite email for each shortlisted candidate"
)
print(follow["response"])
print(workspace.snapshot(S))

print("\n===== CONVERSATION HISTORY (from Postgres) =====")
for t, r in follow["history"]:
    print("User:", t, "\n  Agent:", r[:120].replace("\n", " "), "...")

print("\n===== BLOCKED TASK =====")
print(run_agent(agent, S, "Only shortlist candidates younger than 30")["response"])
