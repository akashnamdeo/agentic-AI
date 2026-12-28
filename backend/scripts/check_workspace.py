from resume_agent import workspace as ws

S = "test2"


def upload(path, save_fn):
    with open(path, "rb") as f:
        return save_fn(S, path.split("/")[-1], f.read())


print("JD:", upload("../sample_data/job_description.md", ws.save_job_description))
print("Resume:", upload("../sample_data/rohan_mehta.txt", ws.save_resume))
print("Resume:", upload("../sample_data/karan_shah.txt", ws.save_resume))

print("\n--- snapshot ---")
print(ws.snapshot(S))

print("\n--- read ---")
print(ws.read_text(S, "resumes/karan_shah.txt")[:40])

print("\n--- move + draft ---")
print("Moved to:", ws.move(S, "resumes/karan_shah.txt", "rejected"))
print(
    "Draft:", ws.write_draft(S, "rohan.mehta@example.com", "Interview", "Hi Rohan, ...")
)

print("\n--- snapshot after ---")
print(ws.snapshot(S))

print("\n--- blocked paths ---")
for bad in ["../test1/resumes/x.txt", "secrets/keys.txt"]:
    try:
        ws.read_text(S, bad)
    except ValueError as e:
        print("Blocked:", e)
