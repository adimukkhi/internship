"""Stage 4 — canonical dates/titles/modes and cross-source de-duplication."""
import re
from datetime import date

from dateutil import parser as dparser
from rapidfuzz import fuzz

from pipeline import locations

NOT_STATED = "not stated"

INTERN_TITLE = re.compile(
    r"\bintern(ship)?s?\b|\btrainee\b|\bapprentice(ship)?\b|summer\s+(analyst|associate)|"
    r"\bco-?op\b|graduate\s+engineer\s+trainee|industrial\s+training", re.I)
FULLTIME_HINT = re.compile(r"\b(senior|sr\.?|lead|manager|principal|staff|director)\b", re.I)

ISO_DATE = re.compile(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b")
MONTHS = r"jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
DATE_LIKE = re.compile(rf"\d{{4}}-\d{{1,2}}-\d{{1,2}}|\d{{1,2}}[/.-]\d{{1,2}}[/.-]\d{{2,4}}|({MONTHS})[a-z]*\.?\s+\d|\d\s*({MONTHS})", re.I)

LEGAL_SUFFIX = re.compile(r"\b(private|pvt|limited|ltd|inc|llc|llp|corp(oration)?|co)\b\.?", re.I)


def looks_like_internship(title, flagged=True):
    if not title:
        return False
    if INTERN_TITLE.search(title):
        return True
    # e.g. "Software Engineer - Summer 2027": trust the extractor's flag unless the title looks senior.
    return bool(flagged) and not FULLTIME_HINT.search(title)


def parse_date(text):
    """'15 Jan 2027' -> '2027-01-15'; 'Rolling' -> 'rolling'; else 'not stated'."""
    if not text or not isinstance(text, str):
        return NOT_STATED
    t = text.strip()
    if re.search(r"rolling|ongoing|until filled|open until", t, re.I):
        return "rolling"
    iso = ISO_DATE.search(t)
    if iso:  # year-first is never day-first: 2027-01-05 is 5 January
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3))).isoformat()
        except ValueError:
            return NOT_STATED
    if not DATE_LIKE.search(t):
        return NOT_STATED
    try:
        return dparser.parse(t, fuzzy=True, dayfirst=True).date().isoformat()
    except (ValueError, OverflowError):
        return NOT_STATED


def normalise_work_mode(mode, location=""):
    blob = f"{mode or ''} {location or ''}".lower()
    if "hybrid" in blob:
        return "hybrid"
    if re.search(r"remote|work from home|wfh|anywhere", blob):
        return "remote"
    if re.search(r"on-?site|in-?office|office", blob):
        return "on-site"
    if location and location != NOT_STATED:
        return "on-site"
    return NOT_STATED


def canonical_company(name):
    if not name:
        return ""
    n = LEGAL_SUFFIX.sub("", name.lower())
    return re.sub(r"[^a-z0-9 ]+", " ", n).strip()


def normalise_posting(p):
    p["deadline"] = parse_date(p.get("deadline"))
    p["posted_date"] = parse_date(p.get("posted_date"))
    p["work_mode"] = normalise_work_mode(p.get("work_mode"), p.get("location"))
    p["location"] = re.sub(r"\s+", " ", p.get("location") or NOT_STATED).strip() or NOT_STATED
    p["location_resolved"] = locations.resolved_label(p["location"])
    p["location_scope"] = locations.analyse(p["location"]).scope
    p["company_key"] = canonical_company(p.get("company"))
    return p


AUTHORITY = {"employer_ats": 0, "official_career_site": 1, "job_platform": 2}


def _is_dup(a, b):
    if a["company_key"] and b["company_key"]:
        if fuzz.token_set_ratio(a["company_key"], b["company_key"]) < 90:
            return False
    elif a["company_key"] != b["company_key"]:
        return False
    return fuzz.token_set_ratio(a["role_title"].lower(), b["role_title"].lower()) >= 90


def dedupe(postings):
    """Merge cross-posted / multi-location duplicates; keep every link, prefer authoritative."""
    groups = []
    for p in postings:
        for g in groups:
            if _is_dup(g[0], p):
                g.append(p)
                break
        else:
            groups.append([p])

    merged = []
    for g in groups:
        g.sort(key=lambda x: AUTHORITY.get(x.get("source_type"), 9))
        best = dict(g[0])
        urls, places = [], []
        for x in g:
            for u in (x.get("apply_url"), x.get("detail_url"), x.get("source_url")):
                if u and u not in urls:
                    urls.append(u)
            loc = x.get("location")
            if loc and loc != NOT_STATED and loc not in places:
                # 'Bangalore' and 'Bengaluru' are one place: compare canonical names
                if not any(locations.resolved_label(loc) == locations.resolved_label(o) for o in places):
                    places.append(loc)
            for k, v in x.items():  # fill gaps from other sources
                if best.get(k) in (None, NOT_STATED, "", []) and v not in (None, NOT_STATED, "", []):
                    best[k] = v
        if len(places) > 1:
            best["location"] = "; ".join(places)
            best["location_resolved"] = "; ".join(locations.resolved_label(x) for x in places)
            best["location_scope"] = locations.analyse(best["location"]).scope
        best["all_source_urls"] = urls
        best["preferred_source"] = best.get("detail_url") or best.get("source_url")
        best["apply_url"] = best.get("apply_url") or best.get("detail_url") or best.get("source_url")
        best["is_target_company"] = any(x.get("origin") == "target" for x in g)
        domains = sorted({x.get("source_domain") for x in g if x.get("source_domain")})
        if len(g) > 1:
            best["provenance_note"] = (f"Listed on {len(g)} pages ({', '.join(domains)}); "
                                       f"preferred link is the most authoritative one ({best.get('source_type')}).")
        merged.append(best)
    return merged


def deadline_passed(iso, today=None):
    if not iso or iso in (NOT_STATED, "rolling"):
        return False
    try:
        return date.fromisoformat(iso) < (today or date.today())
    except ValueError:
        return False
