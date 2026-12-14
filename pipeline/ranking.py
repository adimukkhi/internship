"""Stage 5 — transparent 0-100 score. Preferences change the ranking; they never
silently exclude a relevant role.

Rule score (every point is shown in the UI's breakdown):
    skills       50  share of the posting's required skills the student has
    role fit     20  similarity between the title and the preferred roles
    eligibility  15  batch year / degree check against the exact source wording
    preferences  15  location 5, work mode 5, stipend + duration 5
    + 8 target-company boost (hybrid / target modes)
    - 25 when the role is only outside India (it stays in the results, flagged and sorted last)

AI fit (optional, top results only): an LLM reads the extracted fields and judges fit 0-100.
It may also say that a student skill clearly covers a required one ("PyTorch" covers
"deep learning frameworks"); those claims are checked against the actual lists before use.
Final score = 75% rule score + 25% AI fit when an AI fit exists, else the rule score.
"""
import json
import re

from rapidfuzz import fuzz

from pipeline import locations

NOT_STATED = "not stated"
OUTSIDE_PENALTY = 25
AI_WEIGHT = 0.25

ALIASES = {
    "js": "javascript", "ts": "typescript", "py": "python", "reactjs": "react", "react.js": "react",
    "nodejs": "node.js", "node": "node.js", "ml": "machine learning", "dl": "deep learning",
    "ai": "artificial intelligence", "nlp": "natural language processing", "cv": "computer vision",
    "k8s": "kubernetes", "sklearn": "scikit-learn", "tf": "tensorflow", "cpp": "c++",
    "golang": "go", "postgres": "postgresql", "mongo": "mongodb", "dsa": "data structures and algorithms",
    "oops": "object oriented programming", "oop": "object oriented programming",
    "aws cloud": "aws", "gcp": "google cloud", "nextjs": "next.js", "vuejs": "vue",
}

DEGREE_TOKENS = {
    "btech": ["b.tech", "btech", "b. tech", "b.e", "be ", "bachelor", "engineering", "undergraduate"],
    "mtech": ["m.tech", "mtech", "m.e", "master", "postgraduate"],
    "mca": ["mca", "master of computer"], "bca": ["bca", "bachelor of computer"],
    "bsc": ["b.sc", "bsc", "bachelor of science"], "msc": ["m.sc", "msc", "master of science"],
    "mba": ["mba"],
}


def norm_skill(s):
    s = s.lower().strip()
    return ALIASES.get(s, s)


def skill_match(student, required, covered=None):
    """covered: {required skill (lower): student skill} accepted from the AI fit check."""
    have = {norm_skill(s) for s in student}
    covered = covered or {}
    matched, missing = [], []
    for r in required:
        rn = norm_skill(r)
        ok = rn in have or r.lower() in covered or any(
            fuzz.ratio(rn, h) >= 90 or (len(h) > 3 and re.search(rf"\b{re.escape(h)}\b", rn))
            for h in have)
        (matched if ok else missing).append(r)
    return matched, missing


def _degree_key(degree):
    d = re.sub(r"[^a-z]", "", degree.lower())
    for k in DEGREE_TOKENS:
        if k in d or (k == "btech" and d in {"be", "bachelorofengineering"}):
            return k
    return None


def eligibility_score(elig, req):
    """Returns (points out of 15, note)."""
    if not elig or elig == NOT_STATED:
        return 10, "eligibility not stated"
    text = elig.lower()
    years = {int(y) for y in re.findall(r"\b(20[2-4]\d)\b", text)}
    if years:
        if req.grad_year in years:
            return 15, f"batch {req.grad_year} is eligible"
        return 0, f"posting targets batch {', '.join(map(str, sorted(years)))}"
    key = _degree_key(req.degree)
    mentions = [k for k, toks in DEGREE_TOKENS.items() if any(t in text for t in toks)]
    if mentions:
        if key in mentions:
            return 15, f"{req.degree} matches eligibility"
        return 4, "degree may not match eligibility"
    return 10, "no batch or degree restriction found"


FOREIGN_CURRENCY = re.compile(r"\$|\busd\b|€|\beur\b|£|\bgbp\b|\bsgd\b|\baed\b|\bcad\b", re.I)


def stipend_monthly_inr(text):
    """'₹15,000/month' -> 15000, '1.2 LPA' -> 10000, '₹5k per week' -> 21667.
    Returns (amount or None, note). Other currencies are not converted (no guessed rates)."""
    if not text or text.strip().lower() == NOT_STATED:
        return None, None
    t = text.lower().replace(",", "")
    if re.search(r"\bunpaid\b|no stipend", t):
        return 0, "unpaid"
    if FOREIGN_CURRENCY.search(text):
        return None, "stipend not in INR, not compared"
    m = re.search(r"(\d+(?:\.\d+)?)\s*(k\b|lakhs?|lacs?|lpa|l\b)?", t)
    if not m:
        return None, None  # e.g. "performance based"
    n, unit = float(m.group(1)), m.group(2) or ""
    if unit == "k":
        n *= 1000
    elif unit:
        n *= 100000
    if unit == "lpa" or re.search(r"per annum|p\.?a\.?\b|/\s*(year|yr|annum)|per year|yearly|annual", t):
        n /= 12
    elif re.search(r"/\s*(week|wk)|per week|weekly", t):
        n = n * 52 / 12
    elif re.search(r"/\s*day|per day|daily", t):
        return None, "daily stipend, not compared"
    return int(round(n)), None


def duration_months(text):
    """'6 months' -> 6, '12-week' -> 2.8, '1 year' -> 12. None when not stated."""
    if not text or text.strip().lower() == NOT_STATED:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)[\s-]*(months?|mos?\b|weeks?|wks?\b|years?|yrs?\b|days?)", text.lower())
    if not m:
        return None
    n, u = float(m.group(1)), m.group(2)
    if u.startswith("w"):
        return round(n / 4.33, 1)
    if u.startswith("y"):
        return n * 12
    if u.startswith("d"):
        return round(n / 30, 1)
    return n


def preference_score(p, req):
    """Returns (points out of 15, notes, outside_locations)."""
    pts, notes = 0.0, []
    prefs = locations.parse_preferences(req.location or "")
    level, label = locations.match(p.get("location"), p.get("work_mode"), prefs)
    outside = level == "abroad"
    if level in {"match", "remote"}:
        pts += 5; notes.append(label)
    elif level == "home":
        pts += 2.5 if prefs.any else 5
        if prefs.any:
            notes.append(label)
    elif level == "unknown":
        pts += 2.5
    else:
        notes.append(label)

    if req.work_mode:
        wm = p.get("work_mode")
        if wm == req.work_mode:
            pts += 5; notes.append(f"{wm} as preferred")
        elif wm in (None, NOT_STATED):
            pts += 2.5
        else:
            notes.append(f"{wm}, not {req.work_mode}")
    else:
        pts += 5

    sub = 0.0
    if req.min_stipend:
        n, note = stipend_monthly_inr(p.get("stipend"))
        if n is None:
            sub += 1.25
            if note:
                notes.append(note)
        elif n >= req.min_stipend:
            sub += 2.5; notes.append(f"stipend ≈ ₹{n:,}/month meets your minimum")
        else:
            notes.append(f"stipend ≈ ₹{n:,}/month, below your minimum")
    else:
        sub += 2.5
    if req.min_duration_months:
        n = duration_months(p.get("duration"))
        if n is None:
            sub += 1.25
        elif n >= req.min_duration_months:
            sub += 2.5
        else:
            notes.append(f"{n:g} months, shorter than preferred")
    else:
        sub += 2.5
    return pts + sub, notes, outside


def score_posting(p, req):
    required = p.get("skills_required") or []
    covered = {k.lower(): v for k, v in (p.get("semantic_matches") or {}).items()}
    matched, missing = skill_match(req.skills, required, covered)
    skills_pts = 50 * len(matched) / len(required) if required else 25  # unknown: neutral
    role_pts = 20 * max((fuzz.token_set_ratio(p.get("role_title", "").lower(), r.lower()) / 100
                         for r in req.preferred_roles), default=0.5)
    elig_pts, elig_note = eligibility_score(p.get("eligibility"), req)
    pref_pts, pref_notes, outside = preference_score(p, req)
    boost = 8 if p.get("is_target_company") and req.mode in {"target", "hybrid"} else 0
    penalty = OUTSIDE_PENALTY if outside else 0

    rule = max(0.0, min(100.0, skills_pts + role_pts + elig_pts + pref_pts + boost - penalty))
    ai_fit = p.get("ai_fit")
    score = rule if ai_fit is None else (1 - AI_WEIGHT) * rule + AI_WEIGHT * ai_fit

    bits = [f"{len(matched)}/{len(required)} required skills matched" if required
            else "posting lists no specific skills"]
    if covered:
        bits.append("covered by your related skills: " +
                    ", ".join(f"{k} ← {v}" for k, v in (p.get("semantic_matches") or {}).items()))
    bits.append(elig_note)
    bits += pref_notes
    if boost:
        bits.append("on your target-company list")
    rationale = "; ".join(bits) + "."
    if p.get("ai_reason"):
        rationale += f" AI read: {p['ai_reason']}"

    p.update(
        match_score=int(round(score)), matched_skills=matched, missing_skills=missing,
        match_rationale=rationale, outside_locations=outside,
        score_breakdown={
            "skills": round(skills_pts, 1), "role": round(role_pts, 1), "eligibility": elig_pts,
            "preferences": round(pref_pts, 1), "target_boost": boost, "outside_penalty": -penalty,
            "rule_total": round(rule, 1), "ai_fit": ai_fit,
            "formula": "rules" if ai_fit is None else f"{int((1 - AI_WEIGHT) * 100)}% rules + {int(AI_WEIGHT * 100)}% AI fit",
        })
    return p


def rank(postings, req):
    for p in postings:
        score_posting(p, req)
    return final_order(postings)


STATUS_ORDER = {"open": 0, "unverified": 1, None: 1, "closed": 2}


def final_order(postings):
    """Roles outside your locations last, closed roles after live ones, then by score."""
    return sorted(postings, key=lambda x: (bool(x.get("outside_locations")),
                                           STATUS_ORDER.get(x.get("status"), 1),
                                           -(x.get("match_score") or 0)))


# ---------------- AI fit ----------------

JUDGE_PROMPT = """You are judging how well internship postings fit one student.
Use ONLY the information below. Do not invent requirements, deadlines or facts.

Student:
{student}

For each posting return an object:
  "id": the posting id,
  "fit": integer 0-100 (how well this student fits the role as described),
  "reason": one concrete sentence naming the deciding factors,
  "covered": list of {{"required": <an exact string from that posting's "missing" list>,
                       "by": <an exact string from the student's skills>}}
Only put a skill in "covered" when the student's skill clearly implies it
(e.g. "PyTorch" covers "deep learning frameworks", "React" covers "frontend frameworks").
Related-but-different skills are NOT covered (e.g. "Java" does not cover "Kotlin").

Return JSON: {{"judgments": [ ... ]}}

Postings:
{postings}
"""


def ai_judge(llm, postings, req):
    """Returns {index: {"fit", "reason", "covered"}} with every claim validated."""
    if not postings:
        return {}
    student = json.dumps({
        "skills": req.skills, "preferred_roles": req.preferred_roles, "degree": req.degree,
        "graduation_year": req.grad_year, "preferred_domains": req.domains,
        "locations": req.location or "any", "work_mode": req.work_mode or "any"}, ensure_ascii=False)
    items = [{"id": i, "title": p.get("role_title"), "company": p.get("company"),
              "skills_required": p.get("skills_required") or [], "missing": p.get("missing_skills") or [],
              "eligibility": p.get("eligibility"), "location": p.get("location"),
              "work_mode": p.get("work_mode"), "duration": p.get("duration")}
             for i, p in enumerate(postings)]
    data = llm.json(JUDGE_PROMPT.format(student=student, postings=json.dumps(items, ensure_ascii=False)))
    skills_lower = {s.lower(): s for s in req.skills}
    out = {}
    for j in (data or {}).get("judgments", []) or []:
        try:
            i, fit = int(j["id"]), int(j["fit"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (0 <= i < len(postings)):
            continue
        missing = {m.lower(): m for m in postings[i].get("missing_skills") or []}
        covered = {}
        for c in j.get("covered") or []:
            if not isinstance(c, dict):
                continue
            req_s, by = str(c.get("required", "")).lower(), str(c.get("by", "")).lower()
            if req_s in missing and by in skills_lower:   # reject anything not in the real lists
                covered[missing[req_s]] = skills_lower[by]
        reason = str(j.get("reason") or "").strip()[:300]
        out[i] = {"fit": max(0, min(100, fit)), "reason": reason, "covered": covered}
    return out


def apply_ai_judgments(postings, judgments, req):
    for i, j in judgments.items():
        p = postings[i]
        p.update(ai_fit=j["fit"], ai_reason=j["reason"], semantic_matches=j["covered"])
        score_posting(p, req)
    return postings
