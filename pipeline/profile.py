"""Stage 1 — capture, validate and normalise the student's input."""
from dataclasses import asdict, dataclass, field

MODES = {"discover", "target", "hybrid"}


def _split(text):
    if not text:
        return []
    parts = [p.strip() for p in text.replace("\n", ",").split(",")]
    seen, out = set(), []
    for p in parts:
        if p and p.lower() not in seen:
            seen.add(p.lower())
            out.append(p)
    return out


def _int_or_none(v):
    try:
        return int(str(v).strip()) if str(v).strip() else None
    except ValueError:
        return None


@dataclass
class SearchRequest:
    mode: str
    skills: list
    preferred_roles: list
    degree: str
    grad_year: int
    target_companies: list = field(default_factory=list)
    location: str = ""
    work_mode: str = ""          # "", remote, hybrid, on-site
    min_duration_months: int = None
    min_stipend: int = None
    domains: list = field(default_factory=list)
    resume_text: str = ""

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        return cls(**d)


def build_request(form):
    """Returns (SearchRequest | None, [error messages])."""
    errors = []
    mode = (form.get("mode") or "hybrid").strip().lower()
    if mode not in MODES:
        errors.append("Choose a valid search mode.")

    skills = _split(form.get("skills"))
    roles = _split(form.get("preferred_roles"))
    degree = (form.get("degree") or "").strip()
    grad_year = _int_or_none(form.get("grad_year"))
    targets = _split(form.get("target_companies"))

    if not skills and not (form.get("resume_text") or "").strip():
        errors.append("Add at least one skill (or paste resume text).")
    if not roles:
        errors.append("Add at least one preferred role.")
    if not degree:
        errors.append("Degree is required.")
    if not grad_year or not (2000 <= grad_year <= 2040):
        errors.append("Enter a valid graduation year.")
    if mode in {"target", "hybrid"} and not targets:
        if mode == "target":
            errors.append("'My target companies' mode needs at least one company or careers URL.")

    if errors:
        return None, errors

    work_mode = (form.get("work_mode") or "").strip().lower()
    if work_mode not in {"", "remote", "hybrid", "on-site"}:
        work_mode = ""

    return SearchRequest(
        mode=mode,
        skills=skills,
        preferred_roles=roles,
        degree=degree,
        grad_year=grad_year,
        target_companies=targets,
        location=(form.get("location") or "").strip(),
        work_mode=work_mode,
        min_duration_months=_int_or_none(form.get("min_duration_months")),
        min_stipend=_int_or_none(form.get("min_stipend")),
        domains=_split(form.get("domains")),
        resume_text=(form.get("resume_text") or "").strip()[:8000],
    ), []


RESUME_PROMPT = """Extract ONLY job-relevant technical and professional skills from this resume.
Ignore names, contact details, addresses and any personal information.
Return JSON: {{"skills": ["..."]}} with at most 25 short skill names.

Resume:
{resume}
"""


def skills_from_resume(llm, resume_text):
    if not resume_text:
        return []
    data = llm.json(RESUME_PROMPT.format(resume=resume_text[:8000]))
    return [s.strip() for s in data.get("skills", []) if isinstance(s, str) and s.strip()]
