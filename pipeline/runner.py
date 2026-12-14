"""Runs stages 2-6 in a background thread and streams progress into the database.

Worker threads only call TinyFish/LLM and return plain values; this runner thread is the
only one that writes to the DB or changes a posting (keeps SQLAlchemy sessions simple, and
means a timed-out worker can never change data after it was abandoned).
"""
import threading
import traceback
from datetime import datetime, timezone
from functools import partial

from llm import LLM
from models import Posting, RunEvent, SearchRun, Source, db
from pipeline import authority, discovery, extraction, locations, normalise, ranking, verify
from pipeline.concurrency import TaskTimeout, bounded_run
from pipeline.profile import SearchRequest, skills_from_resume
from tinyfish import AgentBudget, TinyFish

POSTING_COLUMNS = {c.name for c in Posting.__table__.columns}

# The UI's progress track keys off these stage names.
STAGES = ["Reading profile", "Discovering sources", "Reading sources", "Opening posting pages",
          "Normalising", "Ranking", "Verifying", "Done"]


def start_run(app, run_id):
    t = threading.Thread(target=_run_safe, args=(app, run_id), daemon=True)
    t.start()
    return t


def _run_safe(app, run_id):
    with app.app_context():
        run = db.session.get(SearchRun, run_id)
        try:
            Pipeline(app, run).execute()
        except Exception as e:
            db.session.rollback()
            run = db.session.get(SearchRun, run_id)
            run.status, run.error = "failed", f"{type(e).__name__}: {e}"
            run.finished_at = datetime.now(timezone.utc)
            db.session.add(RunEvent(run_id=run_id, level="error", message=run.error))
            db.session.commit()
            traceback.print_exc()


class Pipeline:
    def __init__(self, app, run, tf=None, llm=None):
        cfg = app.config
        self.cfg, self.run = cfg, run
        self.req = SearchRequest.from_dict(run.profile)
        self.tf = tf or TinyFish(cfg["TINYFISH_API_KEY"])
        self.llm = llm or LLM(cfg["GEMINI_API_KEY"], cfg["GEMINI_MODEL"])
        self.cache = extraction.PageCache(ttl=cfg.get("PAGE_CACHE_TTL", 0))
        self.budget = AgentBudget(cfg["MAX_AGENT_RUNS"])
        self.sources = {}  # url -> Source row
        self.country = locations.country_name(cfg["SEARCH_LOCATION"])
        places = locations.query_places(self.req.location)
        self.ctx = {"country": self.country, "places": ", ".join(places)}

    # ---------- helpers ----------
    def log(self, msg, level="info"):
        db.session.add(RunEvent(run_id=self.run.id, level=level, message=msg))
        db.session.commit()

    def stage(self, key, detail=""):
        self.run.stage = key + (f": {detail}" if detail else "")
        db.session.commit()
        self.log(self.run.stage)

    def bounded(self, fn, items, timeout=None):
        return bounded_run(fn, items, self.cfg["MAX_WORKERS"], timeout or self.cfg["PAGE_TIMEOUT"])

    def search(self, q):
        loc = self.cfg["SEARCH_LOCATION"]
        return self.cache.remember(("search", q, loc), lambda: self.tf.search(q, loc))

    def _save_posting(self, p, final, rank_pos=None):
        row = Posting(run_id=self.run.id, final=final, search_mode=self.req.mode, rank_pos=rank_pos,
                      **{k: v for k, v in p.items()
                         if k in POSTING_COLUMNS and k not in {"id", "run_id", "final", "search_mode", "rank_pos"}})
        db.session.add(row)

    # ---------- stages ----------
    def execute(self):
        self.run.status = "running"
        db.session.commit()
        req = self.req

        self.stage("Reading profile")
        prefs = locations.parse_preferences(req.location or "")
        if prefs.display:
            self.log(f"Locations understood as: {', '.join(prefs.display)}")
        if req.resume_text:
            try:
                extra = skills_from_resume(self.llm, req.resume_text)
                known = {s.lower() for s in req.skills}
                req.skills += [s for s in extra if s.lower() not in known]
                self.log(f"Skills used for matching: {', '.join(req.skills[:30])}")
            except Exception as e:
                self.log(f"Could not read resume ({e}); using typed skills only", "warn")

        cands = self.discover()
        if not cands:
            return self.finish([], "No candidate sources were found for this profile. Try broader roles, "
                                   "another location, or add target companies.")

        raw = self.extract(cands)
        raw = self.enrich(raw)

        self.stage("Normalising", "dates, locations, duplicates")
        for p in raw:
            normalise.normalise_posting(p)
        internships = [p for p in raw if normalise.looks_like_internship(p["role_title"], p.get("is_internship"))]
        dropped = len(raw) - len(internships)
        if dropped:
            self.log(f"Dropped {dropped} listings that are not internships (e.g. full-time roles).")
        merged = normalise.dedupe(internships)
        self.log(f"{len(internships)} internship listings → {len(merged)} after de-duplication.")

        self.stage("Ranking", "scoring against your profile")
        ranked = ranking.rank(merged, req)
        outside = sum(bool(p.get("outside_locations")) for p in ranked)
        if outside:
            self.log(f"{outside} roles are only outside {self.country}. They are kept but ranked last "
                     "and hidden by default (toggle them in the results).")
        self.follow_through(ranked)
        self.ai_fit(ranked)
        ranked = ranking.final_order(ranked)

        self.verify(ranked)
        ranked = ranking.final_order(ranked)

        note = None if ranked else "Sources were read, but no open internship matched. See the source list for failures."
        return self.finish(ranked, note, dropped=dropped)

    def discover(self):
        req, cfg = self.req, self.cfg
        self.stage("Discovering sources", "TinySearch")
        jobs = []  # (query, origin, company)
        if req.mode in {"discover", "hybrid"}:
            jobs += [(q, "discover", None)
                     for q in discovery.build_discover_queries(req, cfg["MAX_QUERIES"], self.country)]
        direct = []
        if req.mode in {"target", "hybrid"}:
            jobs += [(q, "target", c) for q, c in discovery.build_target_queries(req, self.country)]
            for c in req.target_companies:
                if c.startswith("http"):
                    st = discovery.classify_source(c)
                    direct.append({"url": c, "domain": discovery.domain_of(c),
                                   "source_type": "official_career_site" if st == "irrelevant" else st,
                                   "origin": "target", "company_hint": discovery.domain_of(c).split(".")[0]})

        cands = list(direct)
        for (q, origin, company), results, err in self.bounded(lambda job: self.search(job[0]), jobs):
            if err:
                self.log(f"Search “{q}” failed: {err}", "warn")
                continue
            found = discovery.candidates_from_results(results, origin, company, require_company=(origin == "target"))
            if origin == "target":
                found = found[:2]  # best 2 pages per target company
            cands += found
            self.log(f"Search “{q}” → {len(results)} results, {len(found)} usable sources")

        cands = discovery.order_candidates(discovery.dedupe_candidates(cands))
        if len(cands) > cfg["MAX_CANDIDATE_PAGES"]:
            self.log(f"Keeping the {cfg['MAX_CANDIDATE_PAGES']} most authoritative of {len(cands)} sources (credit economy).")
            cands = cands[: cfg["MAX_CANDIDATE_PAGES"]]
        for c in cands:
            row = Source(run_id=self.run.id, url=c["url"], domain=c["domain"], source_type=c["source_type"],
                         origin=c["origin"], company_hint=c.get("company_hint"))
            db.session.add(row)
            self.sources[c["url"]] = row
        db.session.commit()
        missing_targets = [c for c in req.target_companies if not c.startswith("http")
                           and not any(x.get("company_hint") == c for x in cands)]
        for c in missing_targets:
            self.log(f"No careers page found for target company “{c}”. Try pasting its careers URL.", "warn")
        return cands

    def extract(self, cands):
        self.stage("Reading sources", f"{len(cands)} pages, TinyFetch first, TinyAgent only when needed")
        work = partial(extraction.extract_source, self.tf, self.llm, self.cache, self.budget, ctx=self.ctx)
        raw = []
        for cand, res, err in self.bounded(work, cands, timeout=self.cfg["SOURCE_TIMEOUT"]):
            src = self.sources[cand["url"]]
            if err:
                src.status = "failed"
                src.error = str(err) if isinstance(err, TaskTimeout) else f"{type(err).__name__}: {err}"
                db.session.commit()
                self.log(f"{src.domain}: failed — {src.error}", "warn")
                continue
            src.method, src.status, src.error = res["method"], res["status"], res["error"]
            src.postings_found = len(res["postings"])
            raw += res["postings"]
            for p in res["postings"]:  # stream preliminary rows so the UI fills in while we work
                prelim = dict(p)
                normalise.normalise_posting(prelim)
                ranking.score_posting(prelim, self.req)
                prelim.update(status="unverified", status_reason="still processing")
                self._save_posting(prelim, final=False)
            db.session.commit()
            self.log(f"{src.domain}: {src.status}"
                     + (f", {src.postings_found} postings" if src.postings_found else "")
                     + (f" — {src.error}" if src.error else ""),
                     "warn" if src.status in {"failed", "blocked"} else "info")
        self.log(f"TinyAgent runs used: {self.budget.used}/{self.budget.limit}")
        return raw

    def enrich(self, raw):
        """Open only the most promising postings' own pages (deadline, eligibility, skills)."""
        likely = [p for p in raw if p.get("detail_url") and p["detail_url"] != p["source_url"]
                  and normalise.looks_like_internship(p["role_title"], p.get("is_internship"))]
        for p in likely:
            ranking.score_posting(p, self.req)
        likely.sort(key=lambda p: (bool(p.get("outside_locations")), -p["match_score"]))
        todo = likely[: self.cfg["MAX_DETAIL_PAGES"]]
        if not todo:
            return raw
        self.stage("Opening posting pages", f"{len(todo)} detail pages")
        work = partial(extraction.enrich_detail, self.tf, self.llm, self.cache, ctx=self.ctx)
        timeouts = 0
        for p, updated, err in self.bounded(work, todo):
            if err:
                timeouts += isinstance(err, TaskTimeout)
                p["detail_error"] = str(err)
            else:
                p.update(updated)
        if timeouts:
            self.log(f"{timeouts} posting pages timed out; their listing-page details are kept.", "warn")
        return raw

    def follow_through(self, ranked):
        """Trace the best platform-only results to the employer's own listing (free calls)."""
        todo = [p for p in ranked if p.get("source_type") == "job_platform" and not p.get("outside_locations")]
        todo = todo[: self.cfg["FOLLOW_THROUGH_N"]]
        if not todo:
            return
        self.stage("Ranking", f"looking for the employer's own listing for {len(todo)} job-platform results")
        work = lambda p: authority.find_employer_listing(  # noqa: E731
            self.tf, self.cache, p, self.country, self.cfg["SEARCH_LOCATION"])
        confirmed = 0
        for p, found, err in self.bounded(work, todo):
            authority.apply_follow_through(p, None if err else found)
            confirmed += bool(found and not err)
        self.log(f"Employer listing confirmed for {confirmed}/{len(todo)} job-platform results.")

    def ai_fit(self, ranked):
        top = [p for p in ranked if not p.get("outside_locations")][: self.cfg["AI_FIT_TOP_N"]]
        if not top:
            return
        self.stage("Ranking", f"AI reading fit for the top {len(top)}")
        try:
            judgments = ranking.ai_judge(self.llm, top, self.req)
            ranking.apply_ai_judgments(top, judgments, self.req)
            self.log(f"AI fit added for {len(judgments)} roles (25% of their score; the rest is the rule score).")
        except Exception as e:
            self.log(f"AI fit unavailable ({type(e).__name__}); using rule scores only.", "warn")

    def verify(self, ranked):
        n = self.cfg["VERIFY_TOP_N"]
        top, rest = ranked[:n], ranked[n:]
        self.stage("Verifying", f"re-opening the top {len(top)} links live")
        for p, upd, err in self.bounded(lambda p: verify.verify_posting(self.tf, p), top):
            p.update(upd if not err else dict(status="unverified", confidence=0.2,
                                              status_reason=f"verification {err}"))
        for p in rest:
            if normalise.deadline_passed(p.get("deadline")):
                p.update(status="closed", confidence=0.95, status_reason="deadline has passed")
            else:
                p.update(status="unverified", confidence=0.3, status_reason="not in the verified shortlist")

    def finish(self, ranked, note=None, dropped=0):
        Posting.query.filter_by(run_id=self.run.id, final=False).delete()
        for i, p in enumerate(ranked):
            self._save_posting(p, final=True, rank_pos=i)
        srcs = list(self.sources.values())
        by_type = {}
        for s in srcs:
            t = by_type.setdefault(s.source_type, {"sources": 0, "ok": 0, "postings": 0})
            t["sources"] += 1
            t["ok"] += s.status in {"ok", "empty"}
            t["postings"] += s.postings_found or 0
        self.run.summary = {
            "coverage": by_type,
            "failed_sources": [{"url": s.url, "status": s.status, "error": s.error}
                               for s in srcs if s.status in {"failed", "blocked"}],
            "total_results": len(ranked),
            "open": sum(p.get("status") == "open" for p in ranked),
            "outside_locations": sum(bool(p.get("outside_locations")) for p in ranked),
            "non_internships_dropped": dropped,
            "agent_runs": self.budget.used,
            "country": self.country,
            "note": note,
        }
        self.run.status, self.run.stage = "done", "Done"
        self.run.finished_at = datetime.now(timezone.utc)
        db.session.commit()
        self.log(note or f"Done: {len(ranked)} internships ranked.")
