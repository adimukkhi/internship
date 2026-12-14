from pipeline import discovery, locations, normalise, ranking, verify
from pipeline.profile import SearchRequest, build_request


def req(**kw):
    base = dict(mode="hybrid", skills=["Python", "ML", "SQL"], preferred_roles=["Machine Learning Intern"],
                degree="B.Tech CSE", grad_year=2027)
    base.update(kw)
    return SearchRequest(**base)


def test_build_request_validates():
    r, errs = build_request({"mode": "target", "skills": "Python", "preferred_roles": "SDE Intern",
                             "degree": "B.Tech", "grad_year": "2027"})
    assert r is None and any("target" in e for e in errs)
    r, errs = build_request({"mode": "hybrid", "skills": "Python, python, SQL", "preferred_roles": "SDE Intern",
                             "degree": "B.Tech", "grad_year": "2027"})
    assert not errs and r.skills == ["Python", "SQL"]


def test_classify_source():
    assert discovery.classify_source("https://boards.greenhouse.io/acme/jobs/123") == "employer_ats"
    assert discovery.classify_source("https://internshala.com/internship/detail/x") == "job_platform"
    assert discovery.classify_source("https://www.linkedin.com/jobs/view/1") == "login_wall"
    assert discovery.classify_source("https://careers.acme.com/") == "official_career_site"
    assert discovery.classify_source("https://news.example.com/article") == "irrelevant"


def test_parse_date():
    assert normalise.parse_date("Apply by 15 Jan 2027") == "2027-01-15"
    assert normalise.parse_date("05/03/2027") == "2027-03-05"  # Indian day-first format
    assert normalise.parse_date("Rolling basis") == "rolling"
    assert normalise.parse_date("2 months") == "not stated"
    assert normalise.parse_date(None) == "not stated"


def test_internship_titles():
    assert normalise.looks_like_internship("Software Engineering Intern")
    assert normalise.looks_like_internship("Graduate Engineer Trainee")
    assert normalise.looks_like_internship("Summer Analyst 2027")
    assert not normalise.looks_like_internship("Senior Engineering Manager", flagged=True)
    assert not normalise.looks_like_internship("Backend Engineer", flagged=False)


def _p(company, title, stype, url, loc="Bengaluru"):
    return normalise.normalise_posting({
        "company": company, "role_title": title, "source_type": stype, "source_url": url,
        "detail_url": url, "apply_url": None, "location": loc, "work_mode": "not stated",
        "deadline": "not stated", "posted_date": "not stated", "stipend": "not stated",
        "eligibility": "not stated", "duration": "not stated", "skills_required": [], "origin": "discover"})


def test_dedupe_keeps_all_links_and_prefers_ats():
    a = _p("Acme Pvt Ltd", "ML Intern", "job_platform", "https://internshala.com/a")
    b = _p("Acme", "ML Intern", "employer_ats", "https://jobs.lever.co/acme/1", loc="Pune")
    c = _p("Other Co", "ML Intern", "employer_ats", "https://jobs.lever.co/other/2")
    out = normalise.dedupe([a, b, c])
    assert len(out) == 2
    acme = next(x for x in out if x["company_key"] == "acme")
    assert acme["preferred_source"] == "https://jobs.lever.co/acme/1"
    assert set(acme["all_source_urls"]) == {"https://internshala.com/a", "https://jobs.lever.co/acme/1"}
    assert "Pune" in acme["location"] and "Bengaluru" in acme["location"]


def test_different_profiles_rank_differently():
    ml = _p("A", "Machine Learning Intern", "employer_ats", "https://x/1")
    ml["skills_required"] = ["Python", "PyTorch", "Machine Learning"]
    fe = _p("B", "Frontend Developer Intern", "employer_ats", "https://x/2")
    fe["skills_required"] = ["JavaScript", "React", "CSS"]
    r1 = ranking.rank([dict(ml), dict(fe)], req())
    r2 = ranking.rank([dict(ml), dict(fe)], req(skills=["JS", "ReactJS", "CSS"], preferred_roles=["Frontend Intern"]))
    assert r1[0]["company"] == "A" and r2[0]["company"] == "B"
    assert "Machine Learning" in r1[0]["matched_skills"] and "PyTorch" in r1[0]["missing_skills"]


def test_eligibility_batch_year():
    pts, note = ranking.eligibility_score("Open to 2026 graduates only", req(grad_year=2027))
    assert pts == 0 and "2026" in note
    pts, _ = ranking.eligibility_score("B.Tech students graduating in 2027", req(grad_year=2027))
    assert pts == 15


def test_preferences_rank_but_do_not_exclude():
    p = _p("A", "ML Intern", "employer_ats", "https://x/1", loc="Delhi")
    ranking.score_posting(p, req(location="Bengaluru"))
    assert p["match_score"] > 0 and "not one of your places" in p["match_rationale"]


def test_verify_classify_page():
    assert verify.classify_page("Sorry, this job is no longer accepting applications", "ML Intern")[0] == "closed"
    assert verify.classify_page("ML Intern — Apply now. Responsibilities...", "ML Intern")[0] == "open"
    assert verify.classify_page("Welcome to our careers site", "ML Intern")[0] == "unverified"
    assert verify.classify_page("", "ML Intern")[0] == "unverified"
