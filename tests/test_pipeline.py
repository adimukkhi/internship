"""End-to-end test of the pipeline + Flask routes with stubbed network clients.
The stubs live ONLY in this test file; the app never uses canned data."""
import pytest

from app import create_app
from config import Config
from models import Posting, SearchRun, Source, db
from pipeline.runner import Pipeline


class StubTinyFish:
    def __init__(self):
        self.fetched, self.agent_calls = [], 0

    def search(self, query, location="IN", language="en"):
        return [
            {"url": "https://boards.greenhouse.io/acme", "title": "Acme jobs"},
            {"url": "https://internshala.com/internships/ml", "title": "ML internships"},
            {"url": "https://www.linkedin.com/jobs/view/9", "title": "LinkedIn"},
            {"url": "https://blog.example.com/top-10", "title": "blog"},
            {"url": "https://careers.slowco.com/", "title": "SlowCo careers"},
        ]

    def fetch(self, urls, live=False):
        url = urls[0]
        self.fetched.append(url)
        if "slowco" in url:
            return [], [{"url": url, "code": "bot_blocked"}]
        if "closedjob" in url:
            return [{"url": url, "text": "This job is no longer accepting applications"}], []
        return [{"url": url, "final_url": url, "title": "page", "text": f"PAGE {url} Machine Learning Intern " * 100}], []

    def agent(self, url, goal, browser_profile="lite"):
        self.agent_calls += 1
        return {"blocked": True, "reason": "CAPTCHA shown", "roles": []}


class StubLLM:
    def json(self, prompt):
        if "judging how well" in prompt:
            return {"judgments": [{"id": 0, "fit": 90, "reason": "Python and ML match the role.", "covered": []}]}
        if "greenhouse.io/acme/jobs/1" in prompt:
            return {"page_kind": "posting", "postings": [{
                "company": "Acme", "role_title": "Machine Learning Intern", "skills_required": ["Python", "PyTorch"],
                "deadline": "31 Dec 2099", "eligibility": "2027 batch", "stipend": "₹40,000/month",
                "location": "Bengaluru", "work_mode": "hybrid", "is_internship": True}]}
        if "greenhouse.io/acme" in prompt:
            return {"page_kind": "listing", "postings": [
                {"company": "Acme", "role_title": "Machine Learning Intern", "detail_url": "/acme/jobs/1", "is_internship": True},
                {"company": "Acme", "role_title": "Staff Engineer", "detail_url": "/acme/jobs/2", "is_internship": False}]}
        if "internshala" in prompt:
            return {"page_kind": "listing", "postings": [
                {"company": "Acme Pvt Ltd", "role_title": "Machine Learning Intern", "detail_url": "https://internshala.com/d/1", "is_internship": True},
                {"company": "Beta", "role_title": "Data Science Intern", "detail_url": "https://closedjob.example.com/2", "is_internship": True}]}
        return {"page_kind": "other", "postings": []}


class TestConfig(Config):
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    TINYFISH_API_KEY = "test"
    GEMINI_API_KEY = "test"
    PAGE_CACHE_TTL = 0  # no cross-test cache


@pytest.fixture
def app():
    return create_app(TestConfig)


def test_full_pipeline(app):
    with app.app_context():
        profile = dict(mode="hybrid", skills=["Python", "Machine Learning"], preferred_roles=["ML Intern"],
                       degree="B.Tech", grad_year=2027, target_companies=[], location="", work_mode="",
                       min_duration_months=None, min_stipend=None, domains=[], resume_text="")
        run = SearchRun(mode="hybrid", profile=profile)
        db.session.add(run); db.session.commit()
        tf = StubTinyFish()
        Pipeline(app, run, tf=tf, llm=StubLLM()).execute()

        assert run.status == "done"
        final = Posting.query.filter_by(run_id=run.id, final=True).all()
        assert Posting.query.filter_by(run_id=run.id, final=False).count() == 0
        titles = {(p.company, p.role_title) for p in final}
        # Staff Engineer dropped, Acme ML Intern merged across greenhouse + internshala
        assert ("Acme", "Machine Learning Intern") in titles and len(final) == 2
        acme = next(p for p in final if p.company == "Acme")
        assert acme.preferred_source.startswith("https://boards.greenhouse.io/acme/jobs/1")
        assert len(acme.all_source_urls) >= 2 and acme.deadline == "2099-12-31"
        assert acme.status == "open" and "PyTorch" in acme.missing_skills
        beta = next(p for p in final if p.company == "Beta")
        assert beta.status == "closed"
        statuses = {s.domain: s.status for s in Source.query.filter_by(run_id=run.id)}
        assert statuses["linkedin.com"] == "blocked"         # login wall reported, not bypassed
        assert statuses["careers.slowco.com"] == "blocked"   # agent hit CAPTCHA
        assert "blog.example.com" not in statuses
        assert tf.agent_calls <= TestConfig.MAX_AGENT_RUNS
        assert run.summary["failed_sources"]
        assert acme.source_domain and acme.score_breakdown["ai_fit"] == 90
        assert "AI read" in acme.match_rationale
        assert [p.rank_pos for p in sorted(final, key=lambda p: p.rank_pos)] == [0, 1]
        assert sorted(final, key=lambda p: p.rank_pos)[-1].status == "closed"  # closed sorts last


def test_routes(app):
    c = app.test_client()
    assert c.get("/").status_code == 200
    r = c.post("/search", data={"mode": "target", "skills": "Python", "preferred_roles": "SDE",
                                "degree": "BTech", "grad_year": "2027"})
    assert r.status_code == 400 and b"target companies" in r.data
    with app.app_context():
        run = SearchRun(mode="hybrid", profile={"preferred_roles": ["x"], "degree": "B", "grad_year": 2027}, status="done")
        db.session.add(run); db.session.commit()
        rid = run.id
    assert c.get(f"/runs/{rid}").status_code == 200
    assert c.get(f"/api/runs/{rid}").json["status"] == "done"
    assert c.get(f"/runs/{rid}/export.csv").data.startswith(b"search_mode,company")
    assert c.get(f"/runs/{rid}/export.json").json == []
    assert c.get(f"/?from={rid}").status_code == 200
    assert c.get(f"/runs/{rid}/deadlines.ics").data.startswith(b"BEGIN:VCALENDAR")
    assert c.get("/api/locations/resolve?q=Bangalore").json["name"] == "Bengaluru"
    assert c.get("/tracker").status_code == 200
    with app.app_context():
        p = Posting(run_id=rid, final=True, company="Acme", role_title="Intern", apply_url="https://x/1/")
        db.session.add(p); db.session.commit()
        pid = p.id
    assert c.post("/api/tracker", json={"posting_id": pid, "status": "applied"}).json["status"] == "applied"
    assert c.post("/api/tracker", json={"posting_id": pid, "status": "bogus"}).status_code == 400
    assert c.get(f"/api/runs/{rid}").json["postings"][0]["tracked"] == "applied"
    [t] = c.get("/api/tracker").json
    assert c.delete(f"/api/tracker/{t['id']}").json["ok"] and c.get("/api/tracker").json == []
