"""Postgres tracker test. Run it twice: on the second run the data should already be there (persistence)."""

from resume_agent import tracker
from resume_agent.db import init_db

init_db()
S = "tracker-test"

print("Before:", tracker.tracker_snapshot(S))

try:
    cid = tracker.add_candidate(
        S,
        name="Rohan Mehta",
        email="rohan@example.com",
        years_experience=4,
        must_haves_met="Python, SQL",
        nice_to_haves="AWS",
        fit_score=94,
        decision="shortlisted",
        resume_file="resumes/rohan_mehta.txt",
    )
    print("Added Rohan as", cid)
except ValueError as e:
    print("Expected on 2nd run ->", e)

for bad in [{"fit_score": 150}, {"decision": "maybe"}]:
    try:
        tracker.add_candidate(
            S,
            name="Test Bad",
            email="",
            years_experience=1,
            must_haves_met="",
            nice_to_haves="",
            resume_file="resumes/bad.txt",
            **{"fit_score": 50, "decision": "rejected", **bad},
        )
    except ValueError as e:
        print("Blocked ->", e)

tracker.update_candidate(S, "C001", "notes", "strong AWS")
for bad in [("C001", "name", "X"), ("C999", "notes", "x")]:
    try:
        tracker.update_candidate(S, *bad)
    except ValueError as e:
        print("Blocked ->", e)

print("After:", tracker.tracker_snapshot(S))
print(tracker.read_tracker(S))
