from datetime import datetime, timezone

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import event, inspect, text
from sqlalchemy.engine import Engine

db = SQLAlchemy()


def utcnow():
    return datetime.now(timezone.utc)


@event.listens_for(Engine, "connect")
def _sqlite_wal(dbapi_conn, _record):
    # WAL lets the UI read while the background job writes.
    if dbapi_conn.__class__.__module__.startswith("sqlite3"):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()


class SearchRun(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    mode = db.Column(db.String(10), nullable=False)          # discover | target | hybrid
    profile = db.Column(db.JSON, nullable=False)              # normalised SearchRequest
    status = db.Column(db.String(20), default="queued")      # queued | running | done | failed
    stage = db.Column(db.String(40), default="")
    error = db.Column(db.Text)
    summary = db.Column(db.JSON)                              # coverage, counts, notes
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)
    finished_at = db.Column(db.DateTime(timezone=True))


class RunEvent(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    run_id = db.Column(db.Integer, db.ForeignKey("search_run.id"), index=True)
    ts = db.Column(db.DateTime(timezone=True), default=utcnow)
    level = db.Column(db.String(10), default="info")
    message = db.Column(db.Text)


class Source(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    run_id = db.Column(db.Integer, db.ForeignKey("search_run.id"), index=True)
    url = db.Column(db.Text)
    domain = db.Column(db.String(255))
    source_type = db.Column(db.String(30))   # official_career_site | employer_ats | job_platform
    origin = db.Column(db.String(10))        # discover | target
    company_hint = db.Column(db.String(255))
    method = db.Column(db.String(20))        # fetch | agent
    status = db.Column(db.String(20), default="pending")  # pending | ok | empty | blocked | failed | skipped
    error = db.Column(db.Text)
    postings_found = db.Column(db.Integer, default=0)


class Posting(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    run_id = db.Column(db.Integer, db.ForeignKey("search_run.id"), index=True)
    final = db.Column(db.Boolean, default=False)  # False = streamed preliminary row

    search_mode = db.Column(db.String(10))
    company = db.Column(db.String(255))
    role_title = db.Column(db.String(500))
    source_type = db.Column(db.String(30))
    source_url = db.Column(db.Text)
    location = db.Column(db.String(255))
    work_mode = db.Column(db.String(20))
    duration = db.Column(db.String(120))
    stipend = db.Column(db.String(200))
    eligibility = db.Column(db.Text)
    skills_required = db.Column(db.JSON)
    deadline = db.Column(db.String(40))
    posted_date = db.Column(db.String(40))
    apply_url = db.Column(db.Text)
    preferred_source = db.Column(db.Text)
    all_source_urls = db.Column(db.JSON)
    retrieved_at = db.Column(db.String(40))
    match_score = db.Column(db.Integer)
    matched_skills = db.Column(db.JSON)
    missing_skills = db.Column(db.JSON)
    match_rationale = db.Column(db.Text)
    status = db.Column(db.String(20))        # open | closed | unverified
    confidence = db.Column(db.Float)
    status_reason = db.Column(db.Text)
    is_target_company = db.Column(db.Boolean, default=False)
    source_domain = db.Column(db.String(255))
    location_resolved = db.Column(db.String(500))
    location_scope = db.Column(db.String(20))      # india | abroad | mixed | remote | unknown
    outside_locations = db.Column(db.Boolean, default=False)
    provenance_note = db.Column(db.Text)
    score_breakdown = db.Column(db.JSON)
    rank_pos = db.Column(db.Integer)

    EXPORT_FIELDS = [
        "search_mode", "company", "role_title", "source_type", "source_domain", "source_url", "location",
        "location_resolved", "work_mode", "duration", "stipend", "eligibility", "skills_required", "deadline",
        "apply_url", "preferred_source", "all_source_urls", "retrieved_at", "match_score",
        "matched_skills", "missing_skills", "match_rationale", "status", "confidence", "status_reason",
        "outside_locations", "provenance_note",
    ]

    def to_dict(self):
        d = {f: getattr(self, f) for f in self.EXPORT_FIELDS}
        d.update(id=self.id, is_target_company=self.is_target_company, final=self.final,
                 posted_date=self.posted_date, location_scope=self.location_scope,
                 score_breakdown=self.score_breakdown)
        return d


TRACK_STATUSES = ["saved", "preparing", "applied", "interview", "offer", "rejected"]


class TrackedApplication(db.Model):
    """The student's own application tracker. The app never applies on their behalf."""
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(1000), unique=True, index=True)   # normalised apply link
    company = db.Column(db.String(255))
    role_title = db.Column(db.String(500))
    apply_url = db.Column(db.Text)
    deadline = db.Column(db.String(40))
    match_score = db.Column(db.Integer)
    run_id = db.Column(db.Integer)
    status = db.Column(db.String(20), default="saved")
    note = db.Column(db.Text, default="")
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    @staticmethod
    def key_for(url):
        return (url or "").split("#")[0].rstrip("/").lower()

    def to_dict(self):
        return {"id": self.id, "company": self.company, "role_title": self.role_title,
                "apply_url": self.apply_url, "deadline": self.deadline, "match_score": self.match_score,
                "run_id": self.run_id, "status": self.status, "note": self.note or "",
                "updated_at": self.updated_at.isoformat() if self.updated_at else None}


def ensure_schema():
    """create_all() never adds columns to existing tables; add any that are missing so an
    older internships.db keeps working after an upgrade."""
    db.create_all()
    insp = inspect(db.engine)
    for table in db.metadata.sorted_tables:
        have = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name not in have:
                ddl = col.type.compile(db.engine.dialect)
                db.session.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {ddl}'))
    db.session.commit()
