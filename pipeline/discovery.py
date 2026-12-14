"""Stage 2 — discover candidate sources with TinySearch (free within the daily allowance).

Nothing here is a hardcoded company list: companies come from live search results or
from the student's own target list. The domain tables below only classify *source type*.
"""
import re
from urllib.parse import urlparse

from pipeline import locations

ATS_DOMAINS = (
    "greenhouse.io", "lever.co", "myworkdayjobs.com", "workday.com", "smartrecruiters.com",
    "ashbyhq.com", "workable.com", "icims.com", "jobvite.com", "recruitee.com",
    "breezy.hr", "teamtailor.com", "darwinbox.in", "keka.com", "zohorecruit.com",
)
PLATFORM_DOMAINS = (
    "internshala.com", "naukri.com", "indeed.com", "wellfound.com", "unstop.com",
    "foundit.in", "instahyre.com", "cutshort.io", "hirist.tech", "apna.co",
)
# Sites that put listings behind a login wall: we report them, never bypass.
LOGIN_WALL_DOMAINS = ("linkedin.com", "glassdoor.com", "glassdoor.co.in")

CAREER_HINT = re.compile(r"career|jobs?\b|/jobs|join-?us|work-?with-?us|opportunit|intern|hiring|vacanc", re.I)


def domain_of(url):
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _matches(host, domains):
    return any(host == d or host.endswith("." + d) for d in domains)


def classify_source(url):
    """official_career_site | employer_ats | job_platform | login_wall | irrelevant"""
    host = domain_of(url)
    if _matches(host, LOGIN_WALL_DOMAINS):
        return "login_wall"
    if _matches(host, ATS_DOMAINS):
        return "employer_ats"
    if _matches(host, PLATFORM_DOMAINS):
        return "job_platform"
    if CAREER_HINT.search(host) or CAREER_HINT.search(urlparse(url).path):
        return "official_career_site"
    return "irrelevant"


def _company_tokens(name):
    name = re.sub(r"https?://", "", name.lower())
    return [t for t in re.split(r"[^a-z0-9]+", name) if len(t) > 2 and t not in {"www", "com", "the", "inc", "ltd", "pvt"}]


def url_mentions_company(url, company):
    low = url.lower()
    return any(t in low for t in _company_tokens(company))


def _interleave(*lists):
    out = []
    for i in range(max((len(x) for x in lists), default=0)):
        out += [x[i] for x in lists if i < len(x)]
    return out


def build_discover_queries(req, max_queries, country="India"):
    """Each place is searched on its own or in pairs (never the whole list as one phrase),
    and every query names the country so global career pages don't swamp the results."""
    places = locations.query_places(req.location)
    roles = req.preferred_roles[:3] or ["software"]
    general = [f"{role} internship {country} {req.grad_year} batch" for role in roles]
    pairs = [places[i:i + 2] for i in range(0, len(places), 2)]
    by_place = [f"{roles[i % len(roles)]} internship in {' OR '.join(pair)} {country}"
                for i, pair in enumerate(pairs)]
    ats = [f"{role} intern {country} site:boards.greenhouse.io OR site:jobs.lever.co" for role in roles]
    platform = [f"{role} internship in {places[i % len(places)] if places else country} site:internshala.com"
                for i, role in enumerate(roles)]
    domains = [f"{' '.join(req.domains[:2])} internship {country}"] if req.domains else []
    return _interleave(general, by_place, ats, platform, domains)[:max_queries]


def build_target_queries(req, country="India"):
    """Returns [(query, company)] for names; URLs are used directly."""
    return [(f"{c} careers internship {country}", c)
            for c in req.target_companies if not c.startswith("http")]


def candidates_from_results(results, origin, company_hint=None, require_company=False):
    cands = []
    for r in results:
        url = r.get("url") or ""
        if not url.startswith("http"):
            continue
        stype = classify_source(url)
        if stype == "irrelevant":
            continue
        if require_company and company_hint and not url_mentions_company(url, company_hint):
            continue
        cands.append({
            "url": url, "domain": domain_of(url), "source_type": stype,
            "origin": origin, "company_hint": company_hint,
            "search_title": r.get("title", ""),
        })
    return cands


def dedupe_candidates(cands):
    seen, out = set(), []
    for c in cands:
        key = c["url"].split("#")[0].rstrip("/")
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out


def order_candidates(cands):
    """Targets first, then authoritative sources (official/ATS) before platforms."""
    rank = {"employer_ats": 0, "official_career_site": 1, "job_platform": 2, "login_wall": 3}
    return sorted(cands, key=lambda c: (c["origin"] != "target", rank.get(c["source_type"], 9)))
