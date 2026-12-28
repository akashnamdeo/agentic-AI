from resume_agent import tracker, workspace
from resume_agent.prompts import PLANNER_INPUT, PLANNER_SYSTEM
from resume_agent.tools import TOOL_LIST

S = "test2"

print("===== PLANNER SYSTEM =====")
print(PLANNER_SYSTEM.format(tool_list=TOOL_LIST))

snapshot = workspace.snapshot(S) + "\n" + tracker.tracker_snapshot(S)
print("\n===== PLANNER INPUT =====")
print(
    PLANNER_INPUT.format(
        history="none (this is the first message)",
        snapshot=snapshot,
        task="Screen all resumes against the job description",
    )
)
