"""Stage 7 extras: skill-gap analysis across the best-fit roles, and an iCalendar export of
deadlines. Both are computed only from the run's own results."""
from datetime import date, datetime, timedelta, timezone


def skill_gaps(postings, top_n=20, limit=12):
    """Which missing skills would unlock the most of your best live matches?

    postings: dicts in ranked order. Closed roles and roles outside your locations are ignored.
    """
    pool = [p for p in postings if p.get("status") != "closed" and not p.get("outside_locations")][:top_n]
    agg = {}
    for p in pool:
        missing = p.get("missing_skills") or []
        for s in missing:
            k = s.strip().lower()
            if not k:
                continue
            g = agg.setdefault(k, {"skill": s.strip(), "roles": 0, "close_calls": 0, "score_sum": 0, "examples": []})
            g["roles"] += 1
            g["score_sum"] += p.get("match_score") or 0
            if len(missing) <= 2:
                g["close_calls"] += 1   # one of at most two gaps: learning it nearly completes the match
            if len(g["examples"]) < 3:
                g["examples"].append(f"{p.get('role_title')} · {p.get('company')}")
    skills = sorted(agg.values(), key=lambda g: (g["roles"], g["close_calls"], g["score_sum"]), reverse=True)
    for g in skills:
        g["avg_score"] = round(g.pop("score_sum") / g["roles"])
    return {"considered": len(pool), "skills": skills[:limit]}


def _esc(text):
    return (str(text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n"))


def _fold(line):
    """RFC 5545: lines longer than 75 octets continue on the next line after a space."""
    out, cur = [], b""
    for ch in line:
        b = ch.encode("utf-8")
        if len(cur) + len(b) > (75 if not out else 74):
            out.append(cur.decode("utf-8"))
            cur = b""
        cur += b
    out.append(cur.decode("utf-8"))
    return "\r\n ".join(out)


def deadlines_ics(postings, run_id, now=None):
    """Returns (ics_text, events_count). Only ISO deadlines of roles not known to be closed."""
    now = now or datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Internship Finder//TinyFish x GDG//EN",
             "CALSCALE:GREGORIAN", "METHOD:PUBLISH", "X-WR-CALNAME:Internship deadlines"]
    count = 0
    for p in postings:
        if p.get("status") == "closed":
            continue
        try:
            d = date.fromisoformat(p.get("deadline") or "")
        except ValueError:
            continue
        count += 1
        desc = (f"Match {p.get('match_score')}/100 · status {p.get('status')} · "
                f"retrieved {p.get('retrieved_at')}. Confirm on the official page before applying.")
        lines += [
            "BEGIN:VEVENT",
            f"UID:run{run_id}-posting{p.get('id')}@internship-finder",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{d.strftime('%Y%m%d')}",
            f"DTEND;VALUE=DATE:{(d + timedelta(days=1)).strftime('%Y%m%d')}",
            f"SUMMARY:{_esc('Apply by: ' + (p.get('role_title') or '') + ' — ' + (p.get('company') or ''))}",
            f"DESCRIPTION:{_esc(desc)}",
        ]
        if p.get("apply_url"):
            lines.append(f"URL:{p['apply_url']}")
        lines += ["BEGIN:VALARM", "TRIGGER:-P2D", "ACTION:DISPLAY",
                  "DESCRIPTION:Internship deadline in 2 days", "END:VALARM", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(x) for x in lines) + "\r\n", count
