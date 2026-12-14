"""Tests for location handling, date parsing, timeouts, follow-through, AI fit validation,
verification of dead links, stipend parsing, gap analysis and the calendar export."""
import time

from pipeline import authority, discovery, extraction, insights, locations, normalise, ranking, verify
from pipeline.concurrency import TaskTimeout, bounded_run
from pipeline.profile import SearchRequest

USER_LOCS = "Chennai, Kolkata, Delhi, Bangalore, Mumbai, Assam"


def req(**kw):
    base = dict(mode="hybrid", skills=["Python", "React", "SQL"], preferred_roles=["Software Engineer Intern"],
                degree="B.Tech", grad_year=2027, location=USER_LOCS)
    base.update(kw)
    return SearchRequest(**base)


def posting(loc, **kw):
    p = {"company": "Acme", "role_title": "Software Engineer Intern", "location": loc, "work_mode": "not stated",
         "skills_required": ["Python"], "eligibility": "not stated", "deadline": "not stated",
         "posted_date": "not stated", "stipend": "not stated", "duration": "not stated",
         "source_type": "employer_ats", "source_url": "https://jobs.lever.co/acme/1"}
    p.update(kw)
    return normalise.normalise_posting(p)


# ---------- dates ----------
def test_iso_dates_are_not_day_first():
    assert normalise.parse_date("2027-01-05") == "2027-01-05"
    assert normalise.parse_date("Deadline: 2027/12/31") == "2027-12-31"
    assert normalise.parse_date("2027-02-30") == "not stated"
    assert normalise.parse_date("05/01/2027") == "2027-01-05"  # day-first still applies to Indian formats


# ---------- locations ----------
def test_location_aliases_and_scope():
    assert locations.analyse("Bangalore").cities == ["Bengaluru"]
    assert locations.analyse("Seattle, WA, USA").scope == "abroad"
    assert locations.analyse("United States, Washington, Redmond").scope == "abroad"
    assert locations.analyse("Americas").scope == "abroad"
    assert locations.analyse("Chennai, TN").scope == "india"          # TN is Tamil Nadu here
    assert locations.analyse("Taipei; Sunnyvale, CA, USA; Bengaluru").scope == "mixed"
    assert locations.analyse("Remote").scope == "remote"
    assert locations.analyse("not stated").scope == "unknown"


def test_user_locations_match_aliases_states_and_ncr():
    prefs = locations.parse_preferences(USER_LOCS)
    assert {"Bengaluru", "Chennai", "Kolkata", "Delhi", "Mumbai"} <= prefs.cities and "Assam" in prefs.states
    assert locations.match("Bengaluru, Karnataka", None, prefs)[0] == "match"
    assert locations.match("Guwahati", None, prefs)[0] == "match"       # via Assam
    assert locations.match("Gurgaon, Haryana", None, prefs)[0] == "match"  # Delhi NCR
    assert locations.match("Pune", None, prefs)[0] == "home"
    assert locations.match("Seattle, WA, USA", None, prefs)[0] == "abroad"
    assert locations.match("Taipei; Mumbai", None, prefs)[0] == "match"


def test_abroad_roles_rank_last_but_are_kept():
    india, us = posting("Bangalore"), posting("Seattle, WA, USA")
    ranked = ranking.rank([us, india], req())
    assert ranked[0]["location"] == "Bangalore" and len(ranked) == 2
    assert ranked[1]["outside_locations"] and "outside India" in ranked[1]["match_rationale"]
    assert ranked[1]["score_breakdown"]["outside_penalty"] == -ranking.OUTSIDE_PENALTY


def test_queries_split_places_and_name_country():
    qs = discovery.build_discover_queries(req(preferred_roles=["SDE Intern", "ML Intern"]), 20, "India")
    assert all(USER_LOCS not in q for q in qs)
    assert all("India" in q or "site:internshala" in q for q in qs)
    joined = " ".join(qs)
    for place in ["Chennai", "Kolkata", "Delhi", "Bengaluru", "Mumbai", "Assam"]:
        assert place in joined
    assert discovery.build_target_queries(req(target_companies=["Google"]), "India") == \
        [("Google careers internship India", "Google")]


def test_dedupe_merges_alias_locations():
    a = posting("Bangalore", source_type="job_platform", source_url="https://internshala.com/a")
    b = posting("Bengaluru")
    merged = normalise.dedupe([a, b])
    assert len(merged) == 1 and merged[0]["location"] in {"Bangalore", "Bengaluru"}


# ---------- stipend / duration ----------
def test_stipend_parsing():
    assert ranking.stipend_monthly_inr("₹15,000 /month")[0] == 15000
    assert ranking.stipend_monthly_inr("1.2 LPA")[0] == 10000
    assert ranking.stipend_monthly_inr("₹5k per week")[0] == 21667
    assert ranking.stipend_monthly_inr("$4000/month") == (None, "stipend not in INR, not compared")
    assert ranking.stipend_monthly_inr("Unpaid")[0] == 0
    assert ranking.stipend_monthly_inr("not stated") == (None, None)
    assert ranking.duration_months("6-month internship") == 6
    assert ranking.duration_months("12 weeks") == 2.8
    assert ranking.duration_months("1 year") == 12


# ---------- timeouts ----------
def test_bounded_run_abandons_slow_tasks():
    def work(x):
        time.sleep(x)
        return x
    t0 = time.monotonic()
    out = {item: (res, err) for item, res, err in bounded_run(work, [0.05, 3, 0.05], max_workers=2, timeout=0.4)}
    assert time.monotonic() - t0 < 1.5
    assert out[0.05] == (0.05, None)
    assert isinstance(out[3][1], TaskTimeout)


def test_bounded_run_reports_errors():
    def boom(x):
        raise ValueError("bad")
    [(item, res, err)] = list(bounded_run(boom, [1], 2, 5))
    assert res is None and isinstance(err, ValueError)


# ---------- verification ----------
class FetchStub:
    def __init__(self, results=None, errors=None, search=None):
        self.results, self.errors, self.search_results, self.calls = results or {}, errors or {}, search or [], []

    def fetch(self, urls, live=False):
        u = urls[0]
        self.calls.append(u)
        if u in self.results:
            return [{"url": u, "text": self.results[u]}], []
        return [], [self.errors.get(u, {"url": u, "code": "fetch_error"})]

    def search(self, q, location="IN"):
        return self.search_results


def test_dead_link_is_closed():
    tf = FetchStub(errors={"https://x/1": {"url": "https://x/1", "code": "target_http_error", "message": "HTTP 404"}})
    upd = verify.verify_posting(tf, {"apply_url": "https://x/1", "role_title": "Intern", "deadline": "not stated"})
    assert upd["status"] == "closed" and "404" in upd["status_reason"]
    tf = FetchStub()
    assert verify.verify_posting(tf, {"apply_url": "https://x/2", "role_title": "Intern"})["status"] == "unverified"


# ---------- follow-through ----------
def test_follow_through_prefers_employer_listing():
    p = posting("Chennai", source_type="job_platform", source_url="https://internshala.com/i/1",
                source_domain="internshala.com", all_source_urls=["https://internshala.com/i/1"])
    tf = FetchStub(results={"https://jobs.lever.co/acme/9": "Software Engineer Intern — apply now"},
                   search=[{"url": "https://blog.other.com/acme"}, {"url": "https://jobs.lever.co/acme/9"}])
    found = authority.find_employer_listing(tf, extraction.PageCache(), p, "India", "IN")
    assert found and found["source_type"] == "employer_ats"
    authority.apply_follow_through(p, found)
    assert p["apply_url"] == "https://jobs.lever.co/acme/9"
    assert p["all_source_urls"] == ["https://jobs.lever.co/acme/9", "https://internshala.com/i/1"]
    assert "confirmed live" in p["provenance_note"]


def test_follow_through_rejects_unconfirmed_pages():
    p = posting("Chennai", source_type="job_platform", source_url="https://internshala.com/i/1")
    tf = FetchStub(results={"https://jobs.lever.co/acme/9": "Senior Staff Engineer"},
                   search=[{"url": "https://jobs.lever.co/acme/9"}])
    assert authority.find_employer_listing(tf, extraction.PageCache(), p, "India", "IN") is None


# ---------- AI fit ----------
class JudgeLLM:
    def json(self, prompt):
        return {"judgments": [
            {"id": 0, "fit": 140, "reason": "Strong React match.",
             "covered": [{"required": "Frontend frameworks", "by": "React"},
                         {"required": "Kotlin", "by": "Java"},          # Java isn't a student skill
                         {"required": "Invented skill", "by": "React"}]},  # not in the missing list
            {"id": 7, "fit": 50, "reason": "out of range"}]}


def test_ai_fit_is_validated_and_blended():
    p = posting("Mumbai", skills_required=["React", "Frontend frameworks", "Kotlin"])
    ranking.score_posting(p, req())
    rule = p["score_breakdown"]["rule_total"]
    judged = ranking.ai_judge(JudgeLLM(), [p], req())
    assert list(judged) == [0] and judged[0]["fit"] == 100
    assert judged[0]["covered"] == {"Frontend frameworks": "React"}
    ranking.apply_ai_judgments([p], judged, req())
    assert "Frontend frameworks" in p["matched_skills"] and "Kotlin" in p["missing_skills"]
    assert p["score_breakdown"]["ai_fit"] == 100 and p["score_breakdown"]["rule_total"] > rule
    assert "AI read: Strong React match." in p["match_rationale"]


def test_closed_results_sort_after_live_ones():
    a = {"match_score": 90, "status": "closed"}
    b = {"match_score": 40, "status": "open"}
    c = {"match_score": 95, "status": "open", "outside_locations": True}
    assert ranking.final_order([a, b, c]) == [b, a, c]


# ---------- extraction helpers ----------
def test_clean_posting_resolves_links_and_missing_values():
    p = extraction._clean_posting({"role_title": " ML Intern ", "detail_url": "/jobs/1", "apply_url": "null",
                                   "stipend": ""}, "https://x.com/careers", "https://x.com/careers", "X")
    assert p["detail_url"] == "https://x.com/jobs/1" and p["apply_url"] is None
    assert p["stipend"] == "not stated" and p["company"] == "X"
    assert extraction._clean_posting({"role_title": ""}, "u", "u", None) is None


def test_page_cache_shares_only_successes():
    c1, c2 = extraction.PageCache(ttl=60), extraction.PageCache(ttl=60)
    c1.put("https://ok", ({"text": "hi"}, None), share=True)
    c1.put("https://bad", (None, "timeout"), share=False)
    assert c2.get("https://ok") == ({"text": "hi"}, None)
    assert c2.get("https://bad") is None and c1.get("https://bad") == (None, "timeout")


# ---------- insights ----------
def test_skill_gaps_and_ics():
    ps = [
        {"id": 1, "role_title": "A", "company": "X", "match_score": 80, "status": "open",
         "missing_skills": ["Docker"], "deadline": "2099-01-05", "apply_url": "https://x/1", "retrieved_at": "t"},
        {"id": 2, "role_title": "B", "company": "Y", "match_score": 60, "status": "unverified",
         "missing_skills": ["Docker", "Go", "AWS"], "deadline": "rolling"},
        {"id": 3, "role_title": "C", "company": "Z", "match_score": 90, "status": "closed",
         "missing_skills": ["Rust"], "deadline": "2099-02-01"},
    ]
    gaps = insights.skill_gaps(ps)
    assert gaps["skills"][0]["skill"] == "Docker" and gaps["skills"][0]["roles"] == 2
    assert all(g["skill"] != "Rust" for g in gaps["skills"])
    text, n = insights.deadlines_ics(ps, 5)
    assert n == 1 and "DTSTART;VALUE=DATE:20990105" in text and "\r\n" in text
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))
