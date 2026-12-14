import csv
import io
import json

from flask import Flask, Response, abort, flash, jsonify, redirect, render_template, request, url_for

from config import Config
from models import (TRACK_STATUSES, Posting, RunEvent, SearchRun, Source, TrackedApplication, db,
                    ensure_schema)
from pipeline import insights, locations
from pipeline.profile import build_request
from pipeline.runner import STAGES, start_run


def create_app(config=Config):
    app = Flask(__name__)
    app.config.from_object(config)
    db.init_app(app)
    with app.app_context():
        ensure_schema()

    def keys_missing():
        return [k for k in ("TINYFISH_API_KEY", "GEMINI_API_KEY") if not app.config.get(k)]

    def recent_runs():
        return SearchRun.query.order_by(SearchRun.id.desc()).limit(6).all()

    @app.context_processor
    def globals_():
        return {"tracked_count": TrackedApplication.query.count()}

    @app.get("/")
    def index():
        prefill = {}
        from_id = request.args.get("from", type=int)
        if from_id:
            run = db.session.get(SearchRun, from_id)
            if run:
                prefill = {k: (", ".join(v) if isinstance(v, list) else (v if v is not None else ""))
                           for k, v in run.profile.items()}
        return render_template("index.html", prefill=prefill, missing=keys_missing(), recent=recent_runs())

    @app.post("/search")
    def search():
        if keys_missing():
            flash("Set " + " and ".join(keys_missing()) + " in your .env first.", "error")
            return redirect(url_for("index"))
        req, errors = build_request(request.form)
        if errors:
            for e in errors:
                flash(e, "error")
            return render_template("index.html", prefill=request.form, missing=[], recent=recent_runs()), 400
        run = SearchRun(mode=req.mode, profile=req.to_dict(), status="queued")
        db.session.add(run)
        db.session.commit()
        start_run(app, run.id)
        return redirect(url_for("run_page", run_id=run.id))

    @app.get("/api/locations/resolve")
    def resolve_location():
        q = (request.args.get("q") or "").strip()
        return jsonify(locations.describe_input(q) if q else {})

    @app.get("/runs/<int:run_id>")
    def run_page(run_id):
        run = db.session.get(SearchRun, run_id) or abort(404)
        return render_template("run.html", run=run, stages=STAGES, statuses=TRACK_STATUSES)

    def _postings(run_id, final):
        q = Posting.query.filter_by(run_id=run_id, final=final)
        order = (Posting.rank_pos.asc(), Posting.match_score.desc()) if final else (Posting.match_score.desc(),)
        return q.order_by(*order).all()

    @app.get("/api/runs/<int:run_id>")
    def run_api(run_id):
        run = db.session.get(SearchRun, run_id) or abort(404)
        final = run.status == "done"
        postings = [p.to_dict() for p in _postings(run_id, final)]
        tracked = {TrackedApplication.key_for(t.apply_url): t.status for t in TrackedApplication.query.all()}
        for p in postings:
            p["tracked"] = tracked.get(TrackedApplication.key_for(p.get("apply_url")))
        events = RunEvent.query.filter_by(run_id=run_id).order_by(RunEvent.id).all()
        sources = Source.query.filter_by(run_id=run_id).all()
        return jsonify({
            "id": run.id, "mode": run.mode, "status": run.status, "stage": run.stage,
            "error": run.error, "summary": run.summary, "profile": run.profile,
            "events": [{"ts": e.ts.isoformat() if e.ts else "", "level": e.level, "message": e.message} for e in events],
            "sources": [{"url": s.url, "domain": s.domain, "type": s.source_type, "origin": s.origin,
                         "method": s.method, "status": s.status, "error": s.error,
                         "postings": s.postings_found} for s in sources],
            "postings": postings,
            "gaps": insights.skill_gaps(postings) if final else None,
            "deadlines": sum(1 for p in postings if p.get("status") != "closed"
                             and len(p.get("deadline") or "") == 10 and p["deadline"][4] == "-"),
        })

    def _final_postings(run_id):
        db.session.get(SearchRun, run_id) or abort(404)
        return _postings(run_id, True)

    @app.get("/runs/<int:run_id>/export.json")
    def export_json(run_id):
        rows = [{k: p.to_dict()[k] for k in Posting.EXPORT_FIELDS} for p in _final_postings(run_id)]
        return Response(json.dumps(rows, indent=2, ensure_ascii=False), mimetype="application/json",
                        headers={"Content-Disposition": f"attachment; filename=internships_run{run_id}.json"})

    @app.get("/runs/<int:run_id>/export.csv")
    def export_csv(run_id):
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=Posting.EXPORT_FIELDS)
        w.writeheader()
        for p in _final_postings(run_id):
            d = p.to_dict()
            w.writerow({k: "; ".join(d[k]) if isinstance(d[k], list) else d[k] for k in Posting.EXPORT_FIELDS})
        return Response(buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename=internships_run{run_id}.csv"})

    @app.get("/runs/<int:run_id>/deadlines.ics")
    def export_ics(run_id):
        text, _ = insights.deadlines_ics([p.to_dict() for p in _final_postings(run_id)], run_id)
        return Response(text, mimetype="text/calendar",
                        headers={"Content-Disposition": f"attachment; filename=internship_deadlines_run{run_id}.ics"})

    # ---------- application tracker (the student's own notes; nothing is submitted anywhere) ----------
    @app.get("/tracker")
    def tracker_page():
        return render_template("tracker.html", statuses=TRACK_STATUSES)

    @app.get("/api/tracker")
    def tracker_list():
        rows = TrackedApplication.query.order_by(TrackedApplication.updated_at.desc()).all()
        return jsonify([t.to_dict() for t in rows])

    @app.post("/api/tracker")
    def tracker_upsert():
        data = request.get_json(silent=True) or {}
        status = data.get("status", "saved")
        if status == "remove" and data.get("posting_id"):
            p = db.session.get(Posting, int(data["posting_id"])) or abort(404)
            TrackedApplication.query.filter_by(key=TrackedApplication.key_for(p.apply_url)).delete()
            db.session.commit()
            return jsonify({"ok": True, "status": None})
        if status not in TRACK_STATUSES:
            return jsonify({"error": "unknown status"}), 400
        if data.get("id"):
            t = db.session.get(TrackedApplication, int(data["id"])) or abort(404)
        else:
            p = db.session.get(Posting, int(data.get("posting_id") or 0)) or abort(404)
            if not p.apply_url:
                return jsonify({"error": "this result has no link to track"}), 400
            key = TrackedApplication.key_for(p.apply_url)
            t = TrackedApplication.query.filter_by(key=key).first()
            if not t:
                t = TrackedApplication(key=key, company=p.company, role_title=p.role_title,
                                       apply_url=p.apply_url, deadline=p.deadline,
                                       match_score=p.match_score, run_id=p.run_id)
                db.session.add(t)
        t.status = status
        if "note" in data:
            t.note = str(data["note"])[:2000]
        db.session.commit()
        return jsonify(t.to_dict())

    @app.delete("/api/tracker/<int:tid>")
    def tracker_delete(tid):
        t = db.session.get(TrackedApplication, tid) or abort(404)
        db.session.delete(t)
        db.session.commit()
        return jsonify({"ok": True})

    return app


app = create_app()

if __name__ == "__main__":
    # threaded=True so the page can poll while a search runs
    app.run(debug=True, threaded=True, use_reloader=False)
