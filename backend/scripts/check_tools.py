from resume_agent.tools import (
    TOOL_LIST,
    add_candidate,
    list_files,
    move_file,
    read_file,
)

cfg = {"configurable": {"session_id": "test2"}}

print("--- what the LLM sees for add_candidate ---")
print(list(add_candidate.args))  # 'config' must not appear here

print("\n--- tool list for the planner ---")
print(TOOL_LIST)

print("\n--- normal calls ---")
print(list_files.invoke({"folder": "resumes"}, config=cfg))
print(read_file.invoke({"path": "resumes/rohan_mehta.txt"}, config=cfg)[:60])
print(
    add_candidate.invoke(
        {
            "name": "Rohan Mehta",
            "email": "rohan.mehta@example.com",
            "years_experience": 4,
            "must_haves_met": "Python, SQL, Git, PyTorch or scikit-learn",
            "nice_to_haves": "AWS, Docker, LangChain, Kubernetes",
            "fit_score": 94,
            "decision": "shortlisted",
            "resume_file": "resumes/rohan_mehta.txt",
        },
        config=cfg,
    )
)

print("\n--- errors come back as text, no crash ---")
print(read_file.invoke({"path": "resumes/rohan.txt"}, config=cfg))
print(
    move_file.invoke(
        {"path": "resumes/rohan_mehta.txt", "destination": "trash"}, config=cfg
    )
)
