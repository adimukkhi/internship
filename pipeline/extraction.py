"""Stage 3 — read each source with TinyFetch (cheap) and fall back to TinyAgent
only when the page needs clicking, filtering, scrolling or JavaScript.

The LLM only *reads* the fetched page text; it is told to copy values and to write
"not stated" when something is missing (FR-1.5).
"""
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urljoin

from tinyfish import TinyFishError

NOT_STATED = "not stated"
MAX_PAGE_CHARS = 30000
THIN_PAGE_CHARS = 1500  # less text than this on a careers page usually means JS rendering

POSTING_FIELDS = """{
  "company": "employer name as shown",
  "role_title": "title exactly as posted",
  "detail_url": "absolute or relative URL of this posting's own page, or null",
  "apply_url": "application link if shown, or null",
  "location": "as stated or 'not stated'",
  "work_mode": "on-site | hybrid | remote | not stated",
  "is_internship": true/false,
  "duration": "as stated or 'not stated'",
  "stipend": "as stated or 'not stated'",
  "eligibility": "EXACT source wording for degree/batch/year restrictions, or 'not stated'",
  "skills_required": ["skills listed or clearly required"],
  "posted_date": "as stated or 'not stated'",
  "deadline": "as stated, 'rolling', or 'not stated'"
}"""

EXTRACT_PROMPT = """You read a web page and extract internship postings from it.

Return JSON:
{{"page_kind": "posting" | "listing" | "blocked" | "other",
  "blocked_reason": string or null,
  "postings": [ {fields} ]}}

Rules:
- Copy ONLY what is written on the page. Never guess a deadline, stipend, eligibility or link.
  If a value is missing, write "not stated" (or null for URLs).
- page_kind "posting" = a single job's page; "listing" = a list of jobs; "blocked" = login wall,
  CAPTCHA or access denied; "other" = anything else.
- is_internship is true for intern / internship / trainee / apprentice / summer analyst /
  co-op style roles, and false for full-time roles that merely mention interns.
- Include at most 25 postings, internship-like ones first.
{company_line}{location_line}
Page URL: {url}
Page title: {title}

Page content (markdown):
{text}
"""

def agent_goal(country):
    return (
        "You are on a careers or jobs page. Find open internship roles (titles containing intern, "
        "internship, trainee, apprentice or similar). If there is a search box or filter for job type, "
        f"use it to show internships. If the site asks for a country, region or location, choose {country}. "
        "If results are paginated or load on scroll, load more until you "
        "have up to 20 roles or there are no more. Do NOT log in, apply, or fill in any form other "
        "than job search filters. If a login page or CAPTCHA appears, stop. "
        'Return JSON: {"blocked": false, "reason": null, "roles": [{"company": str, "role_title": str, '
        '"location": str, "detail_url": str}]}. If blocked, return {"blocked": true, "reason": str, "roles": []}.'
    )


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


_SHARED, _SHARED_LOCK, _SHARED_MAX = {}, threading.Lock(), 2000


class PageCache:
    """Per-run cache, backed by a process-wide cache of *successful* results that lives for
    `ttl` seconds, so rerunning with changed preferences does not fetch the same pages again.
    Failures are cached only for the current run (they may be transient). Verification always
    bypasses the cache (live fetch)."""

    def __init__(self, ttl=0):
        self._d, self._lock, self.ttl = {}, threading.Lock(), ttl

    def get(self, key):
        with self._lock:
            if key in self._d:
                return self._d[key]
        if self.ttl:
            with _SHARED_LOCK:
                hit = _SHARED.get(key)
                if hit and time.time() - hit[0] < self.ttl:
                    return hit[1]
        return None

    def put(self, key, value, share=True):
        with self._lock:
            self._d[key] = value
        if self.ttl and share:
            with _SHARED_LOCK:
                if len(_SHARED) >= _SHARED_MAX:
                    for k in sorted(_SHARED, key=lambda k: _SHARED[k][0])[: _SHARED_MAX // 4]:
                        del _SHARED[k]
                _SHARED[key] = (time.time(), value)

    def remember(self, key, fn):
        v = self.get(key)
        if v is None:
            v = fn()
            self.put(key, v, share=bool(v))
        return v


def fetch_page(tf, cache, url):
    """Returns (page_dict | None, error_code | None)."""
    cached = cache.get(url)
    if cached is not None:
        return cached
    results, errors = tf.fetch([url])
    if results and (results[0].get("text") or "").strip():
        out = (results[0], None)
    elif errors:
        e = errors[0]
        out = (None, e.get("code") or e.get("error") or e.get("message") or "fetch_error")
    else:
        out = (None, "empty_content")
    cache.put(url, out, share=out[0] is not None)
    return out


def _clean_posting(p, page_url, base_url, company_hint):
    if not isinstance(p, dict) or not (p.get("role_title") or "").strip():
        return None

    def s(key):
        v = p.get(key)
        return v.strip() if isinstance(v, str) and v.strip() else NOT_STATED

    def link(key):
        v = p.get(key)
        if isinstance(v, str) and v.strip() and v.strip().lower() not in {"null", NOT_STATED}:
            return urljoin(base_url, v.strip())
        return None

    skills = p.get("skills_required") or []
    return {
        "company": s("company") if s("company") != NOT_STATED else (company_hint or NOT_STATED),
        "role_title": p["role_title"].strip(),
        "detail_url": link("detail_url"),
        "apply_url": link("apply_url"),
        "location": s("location"),
        "work_mode": s("work_mode"),
        "is_internship": bool(p.get("is_internship", True)),
        "duration": s("duration"),
        "stipend": s("stipend"),
        "eligibility": s("eligibility"),
        "skills_required": [x.strip() for x in skills if isinstance(x, str) and x.strip()][:30],
        "posted_date": s("posted_date"),
        "deadline": s("deadline"),
        "source_url": page_url,
    }


def llm_extract(llm, page, page_url, company_hint=None, ctx=None):
    text = (page.get("text") or "")[:MAX_PAGE_CHARS]
    ctx = ctx or {}
    company_line = f"- The employer is probably: {company_hint}\n" if company_hint else ""
    location_line = ""
    if ctx.get("country"):
        places = ctx.get("places") or ctx["country"]
        location_line = (f"- The student wants roles in: {places} ({ctx['country']}). If the page lists more "
                         "than 25 roles, list those located there first. Still copy every location exactly.\n")
    data = llm.json(EXTRACT_PROMPT.format(
        fields=POSTING_FIELDS, url=page.get("final_url") or page_url,
        title=page.get("title") or "", text=text, company_line=company_line, location_line=location_line))
    base = page.get("final_url") or page_url
    postings = [c for c in (_clean_posting(p, page_url, base, company_hint)
                            for p in data.get("postings", []) or []) if c]
    return data.get("page_kind", "other"), data.get("blocked_reason"), postings


def agent_extract(tf, url, company_hint, stealth=False, country="India"):
    result = tf.agent(url, agent_goal(country), browser_profile="stealth" if stealth else "lite")
    if not isinstance(result, dict):
        return "other", None, []
    if result.get("blocked"):
        return "blocked", result.get("reason") or "login or CAPTCHA", []
    postings = []
    for r in result.get("roles", []) or []:
        c = _clean_posting(r, url, url, company_hint)
        if c:
            postings.append(c)
    return "listing", None, postings


def extract_source(tf, llm, cache, budget, cand, ctx=None):
    """Worker: read one source. Returns a result dict; never raises."""
    url, hint = cand["url"], cand.get("company_hint")
    res = {"cand": cand, "postings": [], "method": "fetch", "status": "ok", "error": None}
    if cand["source_type"] == "login_wall":
        res.update(status="blocked", method="none",
                   error="Requires login; reported and skipped (never bypassed).")
        return res
    try:
        page, err = fetch_page(tf, cache, url)
        kind, reason, postings = ("other", None, [])
        if page:
            kind, reason, postings = llm_extract(llm, page, url, hint, ctx)

        thin = page is not None and len(page.get("text") or "") < THIN_PAGE_CHARS
        needs_agent = (page is None and err in {"bot_blocked", "empty_content", "timeout"}) or \
                      (kind == "listing" and not postings) or (thin and not postings)
        if needs_agent and kind != "blocked":
            if budget.take():
                res["method"] = "agent"
                kind, reason, postings = agent_extract(tf, url, hint, stealth=(err == "bot_blocked"),
                                                       country=(ctx or {}).get("country", "India"))
            elif page is None:
                res.update(status="failed", error=f"fetch failed ({err}); agent budget used up")
                return res

        if kind == "blocked":
            res.update(status="blocked", error=reason or "login wall or CAPTCHA")
        elif page is None and res["method"] == "fetch":
            res.update(status="failed", error=f"fetch failed: {err}")
        elif not postings:
            res["status"] = "empty"
        retrieved = now_iso()
        for p in postings:
            p.update(source_type=cand["source_type"], source_domain=cand["domain"], retrieved_at=retrieved,
                     origin=cand["origin"], company_hint=hint)
        res["postings"] = postings
    except TinyFishError as e:
        res.update(status="failed", error=str(e))
    except Exception as e:  # LLM failure etc. — one bad source must not stop the search
        res.update(status="failed", error=f"{type(e).__name__}: {e}")
    return res


def enrich_detail(tf, llm, cache, posting, ctx=None):
    """Stage 3b — open the posting's own page to get deadline, eligibility, skills...
    Works on (and returns) a copy so an abandoned, timed-out call can't change shared data."""
    posting = dict(posting)
    url = posting.get("detail_url")
    if not url or url == posting.get("source_url"):
        return posting
    try:
        page, err = fetch_page(tf, cache, url)
        if not page:
            posting["detail_error"] = err
            return posting
        kind, _, found = llm_extract(llm, page, url, posting.get("company"), ctx)
        if not found:
            return posting
        d = found[0]
        for k, v in d.items():
            if k in {"source_url"}:
                continue
            if k == "skills_required":
                if v:
                    posting[k] = v
            elif v and v != NOT_STATED and (posting.get(k) in (None, NOT_STATED, "") or k in {"eligibility", "deadline", "stipend", "duration"}):
                posting[k] = v
        posting["detail_checked"] = True
        posting["retrieved_at"] = now_iso()
    except Exception as e:
        posting["detail_error"] = f"{type(e).__name__}: {e}"
    return posting
