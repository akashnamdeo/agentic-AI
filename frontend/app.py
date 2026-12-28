"""Streamlit UI. Talks only to the backend API, never to S3, Postgres or OpenAI directly,
so the frontend container needs no secrets."""

import os

import pandas as pd
import requests
import streamlit as st

API = os.getenv("API_URL", "http://localhost:8000")
CHAT_TIMEOUT = 300  # an agent run can take 1-2 minutes

st.set_page_config(page_title="Resume Screening Agent", page_icon="📄", layout="wide")


def api(method: str, path: str, **kwargs):
    """Call the backend; show errors on screen instead of crashing."""
    try:
        r = requests.request(
            method, f"{API}{path}", timeout=kwargs.pop("timeout", 60), **kwargs
        )
    except requests.RequestException:
        st.error(f"Could not reach the backend at {API}. Is the API running?")
        st.stop()
    if r.status_code >= 400:
        detail = (
            r.json().get("detail", r.text)
            if r.headers.get("content-type", "").startswith("application/json")
            else r.text
        )
        st.error(f"{r.status_code}: {detail}")
        return None
    return r.json()


# ---------- session ----------


def new_session():
    st.session_state.sid = api("POST", "/sessions")["session_id"]
    st.session_state.messages = []


if "sid" not in st.session_state:
    new_session()
sid = st.session_state.sid

# ---------- sidebar: uploads + files ----------

with st.sidebar:
    st.header("📁 Workspace")
    st.caption(f"Session: `{sid}`")
    if st.button("New session"):
        new_session()
        st.rerun()

    st.subheader("1. Job description")
    jd = st.file_uploader("JD (.md / .txt / .pdf)", type=["md", "txt", "pdf"], key="jd")
    if (
        jd
        and st.button("Upload JD")
        and api(
            "POST",
            f"/sessions/{sid}/job-description",
            files={"file": (jd.name, jd.getvalue())},
        )
    ):
        st.success("JD uploaded")

    st.subheader("2. Resumes")
    resumes = st.file_uploader(
        "Resumes (bulk)",
        type=["pdf", "txt", "md"],
        accept_multiple_files=True,
        key="resumes",
    )
    if resumes and st.button(f"Upload {len(resumes)} resume(s)"):
        files = [("files", (f.name, f.getvalue())) for f in resumes]
        res = api("POST", f"/sessions/{sid}/resumes", files=files, timeout=120)
        if res:
            st.success(f"{res['saved']} saved, {res['failed']} failed")
            for r in res["results"]:
                if "error" in r:
                    st.warning(f"{r['file']}: {r['error']}")

    st.subheader("Files")
    files = api("GET", f"/sessions/{sid}/files")
    if files:
        st.write("JD:", "✅" if files["job_description"] else "❌ missing")
        for folder in ("resumes", "shortlisted", "rejected", "drafts"):
            with st.expander(f"{folder} ({len(files[folder])})"):
                for p in files[folder]:
                    st.text(p.split("/")[-1])

# ---------- main: tabs ----------

st.title("📄 Resume Screening Agent")
chat_tab, cand_tab, draft_tab = st.tabs(["💬 Chat", "📊 Candidates", "✉️ Drafts"])

with chat_tab:
    # after a page reload, load the history from Postgres
    if not st.session_state.messages:
        for h in api("GET", f"/sessions/{sid}/history") or []:
            st.session_state.messages += [
                ("user", h["user"]),
                ("assistant", h["assistant"]),
            ]

    for role, text in st.session_state.messages:
        with st.chat_message(role):
            st.markdown(text)

    if prompt := st.chat_input("e.g. Screen all resumes against the job description"):
        st.session_state.messages.append(("user", prompt))
        with st.chat_message("user"):
            st.markdown(prompt)
        with st.chat_message("assistant"):
            with st.spinner("The agent is working... (this can take 1-2 minutes)"):
                res = api(
                    "POST",
                    f"/sessions/{sid}/chat",
                    json={"message": prompt},
                    timeout=CHAT_TIMEOUT,
                )
            if res:
                st.markdown(res["response"])
                st.session_state.messages.append(("assistant", res["response"]))
                if res["steps"]:
                    with st.expander(f"Plan ({len(res['steps'])} steps)"):
                        for i, s in enumerate(res["steps"], 1):
                            st.markdown(f"**{i}. {s['step']}**  \n→ {s['result']}")

with cand_tab:
    rows = api("GET", f"/sessions/{sid}/candidates") or []
    if rows:
        df = pd.DataFrame(rows)
        st.dataframe(
            df[
                [
                    "candidate_id",
                    "name",
                    "fit_score",
                    "decision",
                    "years_experience",
                    "must_haves_met",
                    "nice_to_haves",
                    "email",
                ]
            ],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info(
            "No candidates yet. Upload resumes, then ask the agent to 'Screen all resumes'."
        )

with draft_tab:
    drafts = api("GET", f"/sessions/{sid}/drafts") or []
    if not drafts:
        st.info("No drafts yet. Drafts are saved, never sent.")
    for d in drafts:
        with st.expander(d["path"].split("/")[-1]):
            st.text(d["text"])
