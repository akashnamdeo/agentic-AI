from resume_agent import resume_store

SESSION = "test1"

with open("../sample_data/rohan_mehta.txt", "rb") as f:
    data = f.read()

name = resume_store.save_resume(SESSION, "rohan_mehta.txt", data)
print("Saved:", name)

print("All resumes:", resume_store.list_resumes(SESSION))

text = resume_store.read_resume(SESSION, name)
print("Text:\n", text[:100])

# wrong file type: should be blocked
try:
    resume_store.save_resume(SESSION, "virus.exe", b"abc")
except ValueError as e:
    print("Blocked as expected:", e)
