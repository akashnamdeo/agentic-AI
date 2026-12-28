from resume_agent.screening import JobDescription, ResumeFacts, score

# JD filled in by hand (no LLM) so the test is free and deterministic
JD = JobDescription(
    must_haves=["Python", "SQL", "Git", "PyTorch or scikit-learn"],
    nice_to_haves=["AWS", "Docker", "LangChain", "Kubernetes", "MLflow"],
    min_years=2,
    must_have_points=14,
    nice_to_have_points=6,
)


def test_rohan_is_shortlisted_with_94():
    facts = ResumeFacts(
        name="Rohan Mehta",
        email="rohan.mehta@example.com",
        years_experience=4,
        must_haves_met=["Python", "SQL", "Git", "PyTorch or scikit-learn"],
        nice_to_haves_met=["AWS", "Docker", "LangChain", "Kubernetes"],
    )
    result = score(facts, JD)
    assert result["fit_score"] == 94  # 14*5 + 6*4
    assert result["decision"] == "shortlisted"


def test_karan_is_rejected_with_28():
    facts = ResumeFacts(
        name="Karan Shah",
        email=None,
        years_experience=1,
        must_haves_met=["Python", "SQL"],
        nice_to_haves_met=[],
    )
    result = score(facts, JD)
    assert result["fit_score"] == 28  # 14*2
    assert result["decision"] == "rejected"
    assert "2+ years experience" in result["missing_must_haves"]


def test_skill_not_in_jd_is_ignored():
    # the LLM wrongly returned "Java": it must not be counted
    facts = ResumeFacts(
        name="Test",
        email=None,
        years_experience=3,
        must_haves_met=["Python", "Java"],
        nice_to_haves_met=[],
    )
    result = score(facts, JD)
    assert result["must_haves_met"] == ["Python", "2+ years experience"]
    assert result["fit_score"] == 28
