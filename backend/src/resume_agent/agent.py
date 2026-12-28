import logging
import operator
from pathlib import PurePosixPath
from typing import Annotated, TypedDict

from langchain.agents import create_agent
from langchain_core.runnables import RunnableConfig
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from resume_agent import guards, screening, tracker, workspace
from resume_agent.prompts import (
    EXECUTOR_INPUT,
    EXECUTOR_SYSTEM,
    PLANNER_INPUT,
    PLANNER_SYSTEM,
    RESPONDER_INPUT,
    RESPONDER_SYSTEM,
)
from resume_agent.screening import _llm
from resume_agent.tools import RESUME_FOLDERS, TOOL_LIST, TOOLS

logger = logging.getLogger(__name__)


# ---------- State ----------


def add_or_reset(old: list | None, new: list | None) -> list:
    """Reducer for past_steps: None resets the list (new task), anything else is appended.
    With a checkpointer, operator.add alone would keep steps from earlier turns."""
    if new is None:
        return []
    return (old or []) + new


class AgentState(TypedDict):
    task: str
    plan: list[str]
    past_steps: Annotated[list[tuple[str, str]], add_or_reset]
    history: Annotated[
        list[tuple[str, str]], operator.add
    ]  # (user message, agent reply)
    response: str
    blocked: bool
    block_reason: str
    tracker_before: list[str]
    score_checked: bool


class Plan(BaseModel):
    steps: list[str] = Field(description="Ordered, concrete steps to complete the task")


def _sid(config: RunnableConfig) -> str:
    return config["configurable"]["session_id"]


def _find_resume(sid: str, resume_file: str) -> str | None:
    """The resume may have been moved: look in all three resume folders."""
    name = PurePosixPath(resume_file).name
    for folder in RESUME_FOLDERS:
        if f"{folder}/{name}" in workspace.list_folder(sid, folder):
            return f"{folder}/{name}"
    return None


def _history_text(history, last: int = 5) -> str:
    if not history:
        return "none (this is the first message)"
    return "\n".join(f"User: {t}\nAssistant: {r[:1500]}" for t, r in history[-last:])


def _steps_text(past_steps) -> str:
    return "\n".join(
        f"{i}. {s}\n   Result: {r}" for i, (s, r) in enumerate(past_steps, start=1)
    )


# ---------- Nodes ----------


def input_guard(state: AgentState, config: RunnableConfig) -> dict:
    sid = _sid(config)
    tracker_before = [r["candidate_id"] for r in tracker.read_tracker(sid)]

    problem = guards.check_task(state["task"])
    if not problem:
        try:
            jd = workspace.read_text(sid, workspace.JD_FILE)
        except ValueError:
            jd = None  # no JD yet: the planner tells the recruiter
        if jd:
            problem = guards.check_document(jd, kind="job description")

    if problem:
        logger.warning("Input guard blocked the run: %s", problem)
        return {"blocked": True, "block_reason": problem}
    return {
        "blocked": False,
        "block_reason": "",
        "tracker_before": tracker_before,
        "score_checked": False,
    }


def guard_fallback(state: AgentState) -> dict:
    return {
        "plan": [],
        "response": guards.GENERIC_BLOCK_MESSAGE,
        "history": [(state["task"], guards.GENERIC_BLOCK_MESSAGE)],
    }


def planner(state: AgentState, config: RunnableConfig) -> dict:
    sid = _sid(config)
    snapshot = workspace.snapshot(sid) + "\n" + tracker.tracker_snapshot(sid)
    plan = (
        _llm()
        .with_structured_output(Plan)
        .invoke(
            [
                ("system", PLANNER_SYSTEM.format(tool_list=TOOL_LIST)),
                (
                    "human",
                    PLANNER_INPUT.format(
                        history=_history_text(state.get("history")),
                        snapshot=snapshot,
                        task=state["task"],
                    ),
                ),
            ]
        )
    )
    logger.info("Plan has %d steps", len(plan.steps))
    return {"plan": plan.steps}


def action_guard(state: AgentState) -> dict:
    problem = guards.check_plan(state["plan"])
    if problem:
        logger.warning("Action guard blocked the plan: %s", problem)
        return {"blocked": True, "block_reason": problem}
    return {"blocked": False}


STEP_TOOL_LIMIT = 12  # max graph visits per step (~6 tool calls)


def executor(state: AgentState, config: RunnableConfig) -> dict:
    step = state["plan"][len(state["past_steps"])]
    completed = _steps_text(state["past_steps"]) or "(none yet)"

    step_agent = create_agent(_llm(), TOOLS, system_prompt=EXECUTOR_SYSTEM)
    step_config = {**config, "recursion_limit": STEP_TOOL_LIMIT}
    try:
        result = step_agent.invoke(
            {
                "messages": [
                    ("human", EXECUTOR_INPUT.format(completed=completed, step=step))
                ]
            },
            config=step_config,
        )
        answer = result["messages"][-1].content
    except GraphRecursionError:
        logger.warning("Step %d hit the tool-call limit", len(state["past_steps"]) + 1)
        answer = (
            "This step was stopped after too many tool calls and was not completed."
        )

    logger.info("Step %d done: %s", len(state["past_steps"]) + 1, answer[:120])
    return {"past_steps": [(step, answer)]}


def score_check(state: AgentState, config: RunnableConfig) -> dict:
    sid = _sid(config)
    try:
        jd = screening.parse_jd(workspace.read_text(sid, workspace.JD_FILE))
    except ValueError as e:
        logger.warning("Score check skipped: %s", e)
        return {"score_checked": True}

    corrections = []
    for row in tracker.read_tracker(sid):
        if row["candidate_id"] in state["tracker_before"]:
            continue  # screened in an earlier turn
        path = _find_resume(sid, row["resume_file"])
        if not path:
            logger.warning("Score check: resume for %s not found", row["candidate_id"])
            continue
        if workspace.is_flagged(sid, path):
            logger.warning("Score check: %s is flagged, skipped", row["candidate_id"])
            continue
        text = workspace.read_text(sid, path)
        problem = guards.check_document(text, kind="resume")
        if problem:  # never send an unchecked resume to the LLM
            workspace.mark_flagged(sid, path, problem)
            logger.warning("Score check: %s flagged now, skipped", row["candidate_id"])
            continue
        expected = screening.screen_resume(text, jd)
        if (
            expected["fit_score"] != row["fit_score"]
            or expected["decision"] != row["decision"]
        ):
            logger.warning(
                "Score check: %s has %s/%s, expected %s/%s",
                row["candidate_id"],
                row["fit_score"],
                row["decision"],
                expected["fit_score"],
                expected["decision"],
            )
            corrections.append(
                f"Tracker row {row['candidate_id']} ({row['name']}) is wrong. Call update_candidate to set "
                f"fit_score to {expected['fit_score']} and decision to '{expected['decision']}'. "
                f"Then make sure {path} is in the '{expected['decision']}' folder (use move_file if not)."
            )
    logger.info("Score check: %d corrections", len(corrections))
    return {"plan": state["plan"] + corrections, "score_checked": True}


def responder(state: AgentState) -> dict:
    reply = _llm().invoke(
        [
            ("system", RESPONDER_SYSTEM),
            (
                "human",
                RESPONDER_INPUT.format(
                    task=state["task"], results=_steps_text(state["past_steps"])
                ),
            ),
        ]
    )
    return {"response": reply.content, "history": [(state["task"], reply.content)]}


# ---------- Routers ----------


def route_guard(state: AgentState) -> str:
    return "blocked" if state["blocked"] else "ok"


def more_steps(state: AgentState) -> str:
    if len(state["past_steps"]) < len(state["plan"]):
        return "executor"
    if not state["score_checked"]:
        return "score_check"
    return "responder"


# ---------- Graph ----------


def build_agent(checkpointer=None):
    g = StateGraph(AgentState)
    g.add_node("input_guard", input_guard)
    g.add_node("guard_fallback", guard_fallback)
    g.add_node("planner", planner)
    g.add_node("action_guard", action_guard)
    g.add_node("executor", executor)
    g.add_node("score_check", score_check)
    g.add_node("responder", responder)

    g.add_edge(START, "input_guard")
    g.add_conditional_edges(
        "input_guard", route_guard, {"ok": "planner", "blocked": "guard_fallback"}
    )
    g.add_edge("guard_fallback", END)
    g.add_edge("planner", "action_guard")
    g.add_conditional_edges(
        "action_guard", route_guard, {"ok": "executor", "blocked": "guard_fallback"}
    )
    g.add_conditional_edges(
        "executor", more_steps, ["executor", "score_check", "responder"]
    )
    g.add_conditional_edges("score_check", more_steps, ["executor", "responder"])
    g.add_edge("responder", END)
    return g.compile(checkpointer=checkpointer)


def run_agent(agent, session_id: str, task: str) -> dict:
    """Reset per-run state on every new message; history comes from the checkpointer.
    thread_id = session_id: one recruiter session is one conversation."""
    fresh = {
        "task": task,
        "plan": [],
        "past_steps": None,
        "response": "",
        "blocked": False,
        "block_reason": "",
        "tracker_before": [],
        "score_checked": False,
    }
    return agent.invoke(
        fresh,
        config={
            "configurable": {"session_id": session_id, "thread_id": session_id},
            "recursion_limit": 100,
        },
    )
