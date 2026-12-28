from resume_agent.screening import parse_jd, screen_resume

with open("../sample_data/job_description.md") as f:
    jd = parse_jd(f.read())
print("Parsed JD:")
print(" ", jd)

for name in ["rohan_mehta.txt", "karan_shah.txt"]:
    with open(f"../sample_data/{name}") as f:
        result = screen_resume(f.read(), jd)
    print(f"\n{name}")
    for key, value in result.items():
        print(f"  {key}: {value}")
