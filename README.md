# Internship Finder: TinyFish × GDG Build Day (Bounty 1)

A Flask web app that finds **currently open internships** that fit a student's profile by searching the live web
with TinyFish. Every result shows where it came from, when it was retrieved, why it matches, which skills are
missing, and whether its link was re-checked as **open**, **closed** or **unverified**.

The app only reads and reports. It never logs in, applies or bypasses a CAPTCHA.

---

## Contents

1. [Run it](#run-it)
2. [Features](#features)
3. [Architecture](#architecture)
4. [The pipeline, stage by stage](#the-pipeline-stage-by-stage)
5. [Routes](#routes)
6. [Configuration](#configuration)
7. [Trust and safety](#trust-and-safety)
8. [Tests](#tests)
9. [Known limitations](#known-limitations)

---

## Run it

**You need:** Python 3.10 or newer, a TinyFish API key (<https://agent.tinyfish.ai/api-keys>) and a Gemini API key
(<https://aistudio.google.com/apikey>).

### Windows (PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env      # then open .env and add TINYFISH_API_KEY and GEMINI_API_KEY
python app.py                    # open http://127.0.0.1:5000
```

### macOS / Linux

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env             # then add TINYFISH_API_KEY and GEMINI_API_KEY
python app.py                    # open http://127.0.0.1:5000
```

### Run the tests

```bash
python -m pytest
```

The tests use stubbed TinyFish and Gemini clients, so they need no keys and spend no credits.

### First search

1. Pick a gate (search mode). **Hybrid** is the best default.
2. Add skills, the roles you want, degree and graduation year (required).
3. Optionally add places, work mode, minimum stipend and duration, domains, target companies and resume text.
4. Press **Print pass & search** (or Ctrl+Enter). A search takes 1–4 minutes, and results appear as they arrive.

The SQLite database (`internships.db`) is created on first run. Columns added in later versions are added to an
existing database automatically.

---

## Features

### Search

- **Three search modes:**
  - **Gate A, Hybrid (default):** broad discovery, with your target companies ranked higher.
  - **Gate B, Discover:** the widest search across career sites, ATS boards and job platforms.
  - **Gate C, Targets only:** only the companies or careers URLs you list.
- **Profile from a form or a resume.** Resume text is reduced to job-relevant skills. Names, phone numbers and
  addresses are ignored, and the text itself is never sent for ranking.
- **Location understanding** (`pipeline/locations.py`):
  - City aliases are resolved while you type: Bangalore → Bengaluru, Gurgaon → Gurugram, Bombay → Mumbai.
  - A state covers its cities (Assam → Guwahati, Dibrugarh, Jorhat, Silchar), and Delhi covers the NCR.
  - Foreign places ("Seattle, WA, USA", "Americas", "EMEA") are recognised.
  - Roles only outside India lose 25 points, sort last, and are hidden behind a visible
    "show N outside India" toggle. They are never silently removed.
- **Search queries split by place.** Each place is searched alone or in pairs, every query names the country,
  and the queries are interleaved so a cap on queries doesn't drop your last cities.

### Results

- **Live search progress:** pipeline stages on a metro line, a running log, an elapsed-time counter and
  counters for roles, verified-open links, sources read, failures, TinyAgent runs and roles outside your places.
  Results stream in while the search runs.
- **A transparent score** with a full breakdown for each role: skills, role fit, eligibility,
  preferences, target-company boost, outside-location penalty and AI fit, plus the formula.
- **Matched and missing skills** on every result.
- **Status stamps:** open / closed / unverified, each with a confidence and the reason.
- **Provenance:** every source URL, the preferred (employer) link, the retrieval time and a note when listings
  were merged.
- **Filters:** status, source type, work mode, tracked, outside places, free-text search; sort by best match,
  closing soon or A–Z.
- **Two views:** boarding-pass cards, or a dense departures-board list (press `v`).
- **Coverage panel:** sources by type, how many were read, blocked or failed, and a full log.
- **Rerun** with a changed mode or preferences. The form opens pre-filled.

### Beyond the baseline

- **Follow-through to the employer's listing:** results from job platforms are traced to the employer's own
  careers page or ATS. The employer's page is used only if the same role is live there.
- **AI fit:** one batched Gemini call judges fit for the top roles and counts for 25% of the score. A claim
  that one of your skills covers a requirement is accepted only after it is checked against the real skill lists.
- **What to learn next:** the skills missing from most of your best live matches, including near-misses.
  Click a skill to filter to those roles.
- **Application tracker** (`/tracker`): six columns (saved, preparing, applied, interview, offer, rejected),
  drag and drop, notes, and a board of upcoming deadlines. It is your own record and nothing is submitted.
- **Exports:** CSV, JSON, and an iCalendar file of every dated deadline with a two-day reminder.
- **Cache across reruns:** successful page fetches and searches are reused for `PAGE_CACHE_TTL` seconds.
  Failures are never cached, and verification always fetches live.

### Interface

- An airport-wayfinding design: split-flap departure boards, gate signs and boarding-pass results.
- **Day and night themes:** the theme follows your system setting and loads without a flash. Switch it with
  the DAY/NIGHT button or Shift+D; the switch reveals the new theme in a circle.
- **Interactive check-in form:**
  - Tag inputs: a "split" button for skills typed with spaces, and a shake when you add a duplicate.
  - A live boarding-pass preview.
  - A clickable checklist that jumps to the fields still missing.
- **Tracker shortcut:** "Keep stub" tears the stub off a result and flies it into the Tracker sign.
- **Keyboard shortcuts on the results page:** `j`/`k` move between results, `Enter` expands one, `o` opens the
  application page, `s` saves to the tracker, `v` switches view, `/` filters, `Esc` clears.
- Works on phones, and animations turn off when the system asks for reduced motion.

---

## Architecture

```
Browser (templates/ + static/)
   │  form POST /search            ▲  polls GET /api/runs/<id> every 2 s
   ▼                               │
app.py (Flask routes) ──► SearchRun saved in SQLite ──► background thread
                                                         │
                                       pipeline/runner.py (orchestrates stages 2–6)
                                                         │
     ┌───────────────┬───────────────┬──────────────┬────┴─────────┬───────────────┐
 discovery.py   extraction.py    authority.py   normalise.py    ranking.py      verify.py
 (TinySearch)   (TinyFetch,      (employer      (dates, places, (rules + AI     (live re-check)
                 TinyAgent,       follow-        de-duplication) fit)
                 Gemini)          through)
     └───────────────┴──── tinyfish.py (REST client) · llm.py (Gemini, JSON) ────────┘
                         concurrency.py (bounded workers, per-task timeouts)
```

### Files

| Path | Role |
|---|---|
| `app.py` | Flask app factory, routes, exports, tracker API, schema check on start-up |
| `config.py` | All settings, read from `.env` |
| `models.py` | SQLAlchemy models: `SearchRun`, `Source`, `Posting`, `RunEvent`, `TrackedApplication`; export fields; `ensure_schema()` |
| `tinyfish.py` | Client for the TinyFish Search, Fetch and Agent REST APIs |
| `llm.py` | Gemini client (google-genai) that returns parsed JSON |
| `pipeline/profile.py` | Form validation into a typed `SearchRequest`; resume skill extraction |
| `pipeline/locations.py` | City aliases, states, Delhi NCR, foreign markers, preference matching |
| `pipeline/discovery.py` | Query building and source classification |
| `pipeline/extraction.py` | Page reading, LLM field extraction, TinyAgent fallback, detail pages, page cache |
| `pipeline/authority.py` | Employer-listing follow-through for job-platform results |
| `pipeline/normalise.py` | Dates, work mode, canonical locations, fuzzy de-duplication |
| `pipeline/ranking.py` | Rule score, stipend and duration parsing, AI fit judge, final ordering |
| `pipeline/verify.py` | Live open / closed / unverified check |
| `pipeline/insights.py` | Skill-gap analysis and iCalendar export |
| `pipeline/concurrency.py` | `bounded_run`: bounded concurrency with a real timeout per task |
| `pipeline/runner.py` | Runs the stages in a background thread and logs progress events |
| `templates/` | `base.html`, `index.html` (check-in form), `run.html` (results), `tracker.html` |
| `static/` | `style.css`, `common.js` (flap display, theme, helpers), `form.js`, `app.js` (results), `tracker.js` |
| `tests/` | Unit tests, regression tests for the fixes, end-to-end test with stubs |

### Concurrency and timeouts

`pipeline/runner.py` runs stages 2–6 in a background thread. `pipeline/concurrency.py` runs tasks with at most
`MAX_WORKERS` at a time, and gives each task its own deadline: `SOURCE_TIMEOUT` per source, and `PAGE_TIMEOUT`
for each search, detail page, follow-through and verification.

A task that runs past its deadline is abandoned and reported, so one slow source can't hold up the search. Its
thread ends on its own when the HTTP timeout in `tinyfish.py` expires. Workers return values and never change
shared data, so a late, abandoned task can't change a result.

---

## The pipeline, stage by stage

| Stage | File | What happens |
|---|---|---|
| 1. Input & profile | `profile.py`, `locations.py` | Validates the form into a typed `SearchRequest`. Resume text is reduced to job-relevant skills. Places are resolved. |
| 2. Discovery | `discovery.py` | **TinySearch** queries built from the profile, split by place and scoped to the country. Results are labelled official career site, employer ATS or job platform. Login-wall sites (LinkedIn, Glassdoor) are reported, never bypassed. |
| 3. Extraction | `extraction.py` | **TinyFetch** reads each page. Gemini copies fields from the page text and writes `not stated` when a value is missing. **TinyAgent** is used only when a page needs filters, pagination or JavaScript; it is capped by `MAX_AGENT_RUNS` and told to choose India when a site asks for a region. The most promising postings' own pages are opened for deadline, eligibility and skills. |
| 3c. Authority | `authority.py` | For the best job-platform results, one search looks for the employer's own listing. It is used only if TinyFetch shows the same role live there; the platform link is kept as well. |
| 4. Normalisation | `normalise.py` | ISO dates are read year-first (`2027-01-05`) and other dates day-first (`05/01/2027`). Work mode, canonical locations, internship-title detection, and fuzzy de-duplication that keeps every link and prefers the employer or ATS link. |
| 5. Ranking | `ranking.py` | Rule score out of 100: skills 50, role fit 20, eligibility 15, preferences 15, +8 for a target company, −25 for roles only outside India. Stipends are converted to ₹ per month (lakh, LPA, per week); other currencies are never converted with a guessed rate. Then AI fit for the top `AI_FIT_TOP_N`: final = 75% rules + 25% AI. |
| 6. Verification | `verify.py` | The top `VERIFY_TOP_N` links are re-fetched live and labelled open, closed or unverified with a confidence and a reason. A past deadline or a 404/410 response means closed. Closed roles sort below live ones. |
| 7. Presentation | `app.py`, `templates/`, `static/` | Results, filters, breakdowns, gaps, tracker and exports, as described under [Features](#features). |

---

## Routes

| Method & path | Purpose |
|---|---|
| `GET /` | Check-in form. `?from=<run id>` pre-fills it from an earlier search. |
| `POST /search` | Validates the form, starts a search and redirects to its results page |
| `GET /runs/<id>` | Results page |
| `GET /api/runs/<id>` | Search status, events, sources, postings, gaps and deadline count (polled by the page) |
| `GET /runs/<id>/export.csv` · `export.json` | Final results with source, status and reason fields |
| `GET /runs/<id>/deadlines.ics` | Deadlines as calendar events |
| `GET /api/locations/resolve?q=` | How a typed place was understood |
| `GET /tracker` | Application tracker page |
| `GET /api/tracker` | List tracked applications |
| `POST /api/tracker` | Track a result (`{posting_id, status}`), or update one (`{id, status, note}`). Status `remove` with `posting_id` untracks it. |
| `DELETE /api/tracker/<id>` | Remove a tracked application |

---

## Configuration

Set these in `.env` (see `.env.example`).

| Variable | Default | Meaning |
|---|---|---|
| `TINYFISH_API_KEY` | (none) | Required |
| `GEMINI_API_KEY` | (none) | Required |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Model used for extraction and AI fit |
| `FLASK_SECRET_KEY` | `dev-only-change-me` | Session signing key; change it |
| `DATABASE_URL` | `sqlite:///internships.db` | Database location |
| `SEARCH_LOCATION` | `IN` | Country code for TinySearch |
| `MAX_WORKERS` | `4` | Tasks run at the same time |
| `SOURCE_TIMEOUT` | `180` | Seconds allowed per source |
| `PAGE_TIMEOUT` | `90` | Seconds per search, detail page, follow-through or verification |
| `MAX_QUERIES` | `12` | TinySearch queries per search |
| `MAX_CANDIDATE_PAGES` | `20` | Source pages read per search |
| `MAX_AGENT_RUNS` | `3` | TinyAgent runs per search (these cost credits) |
| `MAX_DETAIL_PAGES` | `25` | Posting pages opened for details |
| `FOLLOW_THROUGH_N` | `8` | Job-platform results traced to the employer |
| `AI_FIT_TOP_N` | `20` | Results judged by the AI fit call |
| `VERIFY_TOP_N` | `15` | Results re-checked live |
| `PAGE_CACHE_TTL` | `1800` | Seconds a fetched page is reused across reruns (0 turns it off) |

---

## Trust and safety

- No company list or result is hardcoded. Companies come from live search or from your own list; the domain
  lists in `discovery.py` only label the *type* of a source.
- A missing deadline, stipend, eligibility condition or link is shown as `not stated`, never guessed.
- Login walls and CAPTCHAs are reported as `blocked` and never bypassed. The app never applies to anything.
- Keys live only in `.env`, which is git-ignored. Resume text is used only to extract skills; only the
  job-relevant profile is sent for the AI fit check.
- Each result carries `retrieved_at` and `source_domain`. Always confirm on the official page before applying.

---

## Tests

`python -m pytest` runs 28 tests:

- `tests/test_units.py`: each stage on its own (profile, discovery, normalisation, ranking, verification).
- `tests/test_fixes.py`:
  - Location resolution and matching, and roles abroad ranked last.
  - Year-first ISO dates, per-place query splitting, alias de-duplication.
  - Stipend and duration parsing.
  - Per-task timeouts, 404 → closed.
  - Follow-through accept and reject, AI-claim validation.
  - The shared cache, gap analysis and the calendar format.
- `tests/test_pipeline.py`:
  - A full search with stubbed TinyFish and Gemini clients.
  - Every route, including the exports, location resolution and the tracker API.

The stubs exist only in `tests/`.

---

## Known limitations

- Extraction quality depends on the LLM reading the page text. The original eligibility wording is kept so you
  can check it.
- Some employers list only on a job platform. When no employer listing is found, the result says so and keeps
  the platform link.
- Only the top `VERIFY_TOP_N` results are re-checked live; the rest are shown as `unverified`.
- Career pages that change content by visitor region are read as TinyFetch sees them; only TinyAgent runs are
  told to choose India.
- Location tables are tuned for India.
- TinyMonitor alerts are not implemented.
- Searches saved before an upgrade keep their old scores; rerun them to get breakdowns and location flags.
