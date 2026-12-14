// Results page: polls the run, drives the departures board (split-flap stage, clock and counters,
// metro-line pipeline), renders each role as a boarding pass with keyed re-rendering (unfolded
// passes, focus and filters survive each poll), a dense "board" view, gaps and the tracker.
(function () {
  const { esc, toast, deadlineLabel, daysUntil, parseTs, api, bumpTracked, reduced, flap, flapIn, barcode, flyToTracker } = UI;
  const $ = (id) => document.getElementById(id);
  const STAGES = window.STAGES, STATUSES = window.TRACK_STATUSES;
  const TYPE = { employer_ats: "Employer ATS", official_career_site: "Official site", job_platform: "Job platform", login_wall: "Login wall" };

  let data = null, lastText = "", firstTs = null, doneTs = null;
  const seen = new Set(), expanded = new Set();
  const f = { q: "", sort: "rank", status: new Set(), type: new Set(), mode: new Set(), tracked: false, outside: false, missing: null };
  const final = () => data && (data.status === "done" || data.status === "failed");

  /* ---------- departures board ---------- */
  function stageIndex() {
    if (data.status === "done") return STAGES.length - 1;
    const key = (data.stage || "").split(":")[0].trim();
    const i = STAGES.indexOf(key);
    return i < 0 ? 0 : i;
  }
  function renderTrack() {
    const cur = stageIndex(), failed = data.status === "failed", done = data.status === "done";
    const track = $("track");
    track.style.setProperty("--p", cur / (STAGES.length - 1));
    track.classList.toggle("failed", failed);
    track.innerHTML = STAGES.map((s, i) => {
      const cls = i < cur || done ? "done" : i === cur ? (failed ? "failed now" : "now") : "";
      return `<li class="${cls}"><span class="stop"></span><span class="name">${esc(s)}</span></li>`;
    }).join("");
    const label = failed ? "FAILED" : done ? "ARRIVED · DONE" : (STAGES[cur] || "QUEUED");
    flap($("stage-flap"), label, { len: 21 });
    document.body.classList.toggle("running", !final());
  }

  let wireTarget = "", wireTimer = null;
  function setWire(text) {
    if (text === wireTarget) return;
    wireTarget = text;
    const el = $("wire");
    clearInterval(wireTimer);
    if (reduced) { el.textContent = text; return; }
    let i = 0;
    wireTimer = setInterval(() => {
      i += Math.max(1, Math.ceil(text.length / 45));
      el.innerHTML = esc(text.slice(0, i)) + (i < text.length || !final() ? '<span class="caret"></span>' : "");
      if (i >= text.length) clearInterval(wireTimer);
    }, 18);
  }
  function tickClock() {
    if (!firstTs) { flap($("clock-flap"), "00:00", { len: 5, fast: true }); return; }
    const end = doneTs || new Date();
    const s = Math.max(0, Math.round((end - firstTs) / 1000));
    flap($("clock-flap"), `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`, { len: 5, fast: true, stagger: false });
  }
  setInterval(tickClock, 1000);

  function renderStats() {
    const ps = data.postings, srcs = data.sources;
    const vals = {
      results: ps.length,
      open: ps.filter((p) => p.status === "open").length,
      read: srcs.filter((s) => s.status === "ok" || s.status === "empty").length,
      failed: srcs.filter((s) => s.status === "failed" || s.status === "blocked").length,
      agent: data.summary ? data.summary.agent_runs : srcs.filter((s) => s.method === "agent").length,
      outside: ps.filter((p) => p.outside_locations).length,
    };
    document.querySelectorAll("[data-stat]").forEach((el) => {
      const v = vals[el.dataset.stat] || 0;
      flap(el.querySelector(".flaps"), String(Math.min(v, 999)).padStart(3, "0"), { len: 3 });
      el.classList.toggle("lit", v > 0);
    });
  }

  /* ---------- aside ---------- */
  function renderAside() {
    $("log").innerHTML = data.events.map((e) => {
      const t = parseTs(e.ts);
      return `<li class="${esc(e.level)}"><time>${t ? t.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : ""}</time>${esc(e.message)}</li>`;
    }).join("");
    $("src-n").textContent = data.sources.length;
    $("sources").innerHTML = data.sources.map((s) => `<tr class="${esc(s.status)}">
      <td><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.domain)}</a><br><span class="muted">${esc(TYPE[s.type] || s.type)} · ${esc(s.method || "–")}</span>
      ${s.error ? `<br><span class="muted">${esc(s.error)}</span>` : ""}</td>
      <td class="st"><span class="dot"></span>${esc(s.status)}${s.postings ? ` · ${s.postings}` : ""}</td></tr>`).join("");
    const cov = data.summary && data.summary.coverage;
    if (cov) {
      const max = Math.max(1, ...Object.values(cov).map((v) => v.sources));
      $("coverage").innerHTML = Object.entries(cov).map(([k, v]) =>
        `<div class="cov-row"><b>${esc(TYPE[k] || k)}</b><span>${v.ok}/${v.sources} read · ${v.postings} roles</span>
         <span class="cov-bar"><i style="width:${(v.sources / max) * 100}%"></i><i class="ok" style="width:${(v.ok / max) * 100}%"></i></span></div>`).join("") +
        `<div class="cov-row"><b>Blocked / failed</b><span>${(data.summary.failed_sources || []).length}</span></div>` +
        (data.summary.note ? `<p class="pnote">${esc(data.summary.note)}</p>` : "");
    } else if (data.sources.length) {
      const by = {};
      data.sources.forEach((s) => (by[s.type] = (by[s.type] || 0) + 1));
      $("coverage").innerHTML = Object.entries(by).map(([k, n]) =>
        `<div class="cov-row"><b>${esc(TYPE[k] || k)}</b><span>${n} queued</span></div>`).join("");
    }
    const g = data.gaps;
    $("gaps-box").hidden = !(g && g.skills.length);
    if (g && g.skills.length) {
      const max = g.skills[0].roles;
      $("gaps").innerHTML = g.skills.map((s, i) => `
        <li data-skill="${esc(s.skill.toLowerCase())}" class="${f.missing === s.skill.toLowerCase() ? "on" : ""}" tabindex="0" role="button" aria-pressed="${f.missing === s.skill.toLowerCase()}" style="--w:${(s.roles / max) * 100}%;--i:${i}">
          <span class="g-name">${esc(s.skill)}</span><span class="g-n">${s.roles}</span>
          <span class="g-meta">missing in ${s.roles} of your top ${g.considered}${s.close_calls ? ` · ${s.close_calls} near-miss${s.close_calls > 1 ? "es" : ""}` : ""} · avg ${s.avg_score}</span>
        </li>`).join("");
    }
    const n = data.deadlines || 0;
    $("ics-n").textContent = n ? `· ${n}` : "";
    $("ics").title = n ? `${n} deadline${n > 1 ? "s" : ""} as calendar events with a 2-day reminder` : "No dated deadlines yet";
  }

  /* ---------- filters ---------- */
  function chip(group, value, label, n, extra) {
    const on = group === "tracked" ? f.tracked : group === "outside" ? f.outside : f[group].has(value);
    return `<button type="button" class="chip-btn ${extra || ""} ${n === 0 ? "zero" : ""}" data-group="${group}" data-value="${esc(value)}" aria-pressed="${on}">${esc(label)}${n != null ? `<span class="n">${n}</span>` : ""}</button>`;
  }
  function renderChips() {
    const ps = data.postings, cnt = (fn) => ps.filter(fn).length;
    const outsideN = cnt((p) => p.outside_locations);
    let h = '<span class="chip-group">' + ["open", "unverified", "closed"].map((s) => chip("status", s, s, cnt((p) => p.status === s), "st-" + s)).join("") + "</span>";
    h += '<span class="chip-group">' + Object.keys(TYPE).filter((t) => t !== "login_wall")
      .map((t) => chip("type", t, TYPE[t], cnt((p) => p.source_type === t))).join("") + "</span>";
    h += '<span class="chip-group">' + ["remote", "hybrid", "on-site"].map((m) => chip("mode", m, m, cnt((p) => p.work_mode === m))).join("") + "</span>";
    h += '<span class="chip-group">' + chip("tracked", "1", "★ tracked", cnt((p) => p.tracked));
    if (outsideN) h += chip("outside", "1", `show ${outsideN} outside ${(data.summary && data.summary.country) || "your places"}`, null, "accent");
    if (f.missing) h += `<button type="button" class="chip-btn accent" data-group="missing" aria-pressed="true">missing: ${esc(f.missing)} ×</button>`;
    $("chips").innerHTML = h + "</span>";
  }
  $("chips").addEventListener("click", (e) => {
    const b = e.target.closest(".chip-btn");
    if (!b) return;
    const g = b.dataset.group, v = b.dataset.value;
    if (g === "tracked") f.tracked = !f.tracked;
    else if (g === "outside") f.outside = !f.outside;
    else if (g === "missing") f.missing = null;
    else f[g].has(v) ? f[g].delete(v) : f[g].add(v);
    render();
  });
  $("q").addEventListener("input", (e) => { f.q = e.target.value.toLowerCase(); renderResults(); });
  document.querySelectorAll("input[name=sort]").forEach((r) => r.addEventListener("change", () => { f.sort = r.value; renderResults(); }));
  function toggleGap(li) {
    const s = li.dataset.skill;
    f.missing = f.missing === s ? null : s;
    render();
    if (f.missing) $("toolbar").scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "start" });
  }
  $("gaps").addEventListener("click", (e) => { const li = e.target.closest("li"); if (li) toggleGap(li); });
  $("gaps").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); const li = e.target.closest("li"); li && toggleGap(li); } });

  /* ---------- view: passes or departures board ---------- */
  let view = localStorage.getItem("view") === "board" ? "board" : "passes";
  function setView(v) {
    view = v;
    localStorage.setItem("view", v);
    document.querySelector(`input[name=view][value=${v}]`).checked = true;
    $("results").classList.toggle("as-board", v === "board");
    if (data) renderResults();
  }
  document.querySelectorAll("input[name=view]").forEach((r) => r.addEventListener("change", () => setView(r.value)));
  setView(view);

  function visible() {
    let rows = data.postings.filter((p) =>
      (f.outside || !p.outside_locations) &&
      (!f.status.size || f.status.has(p.status)) && (!f.type.size || f.type.has(p.source_type)) &&
      (!f.mode.size || f.mode.has(p.work_mode)) && (!f.tracked || p.tracked) &&
      (!f.missing || (p.missing_skills || []).some((s) => s.toLowerCase() === f.missing)) &&
      (!f.q || [p.company, p.role_title, p.location, p.location_resolved, (p.skills_required || []).join(" ")].join(" ").toLowerCase().includes(f.q)));
    if (f.sort === "deadline") {
      const key = (p) => { const d = daysUntil(p.deadline); return d === null ? (p.deadline === "rolling" ? 1e5 : 1e6) : d < 0 ? 2e6 : d; };
      rows = rows.slice().sort((a, b) => key(a) - key(b) || b.match_score - a.match_score);
    } else if (f.sort === "company") {
      rows = rows.slice().sort((a, b) => (a.company || "").localeCompare(b.company || ""));
    }
    return rows;
  }

  /* ---------- boarding passes ---------- */
  function bars(b) {
    if (!b) return '<p class="pnote">This search was saved before score breakdowns existed. Rerun it to see one.</p>';
    const row = (label, v, max, cls) => `<div class="brk ${cls || ""}"><span>${label}</span><span class="bar"><i style="--w:${Math.min(100, (Math.abs(v) / max) * 100)}%"></i></span><b>${v}<small>/${max}</small></b></div>`;
    let h = row("Skills", b.skills, 50) + row("Role fit", b.role, 20) + row("Eligibility", b.eligibility, 15) + row("Preferences", b.preferences, 15);
    if (b.target_boost) h += `<div class="brk"><span>Target co.</span><span class="bar"><i style="--w:100%"></i></span><b>+${b.target_boost}</b></div>`;
    if (b.outside_penalty) h += `<div class="brk neg"><span>Outside</span><span class="bar"><i style="--w:100%"></i></span><b>${b.outside_penalty}</b></div>`;
    if (b.ai_fit != null) h += row("AI fit", b.ai_fit, 100, "ai");
    return `<div class="bars">${h}</div><p class="formula">Rule score ${b.rule_total}/100 · final = ${esc(b.formula)}</p>`;
  }
  function trackControl(p) {
    if (!p.tracked) return `<button type="button" class="tear" data-id="${p.id}" title="Save to your tracker (s)">★ Keep stub</button>`;
    return `<select class="track-select" data-id="${p.id}" aria-label="Tracker status for ${esc(p.role_title)}">
      ${STATUSES.map((s) => `<option value="${s}" ${p.tracked === s ? "selected" : ""}>★ ${s}</option>`).join("")}
      <option value="">✕ untrack</option></select>`;
  }
  function card(p, i) {
    const dl = deadlineLabel(p.deadline);
    const isNew = !seen.has(p.id);
    seen.add(p.id);
    const open = expanded.has(p.id);
    const st = p.status || "pending";
    const score = p.match_score == null ? "–" : String(p.match_score);
    const cells = score.padStart(3, " ").split("").map((c) => `<span class="sf">${esc(c)}</span>`).join("");
    const segs = Array.from({ length: 10 }, (_, k) => `<i class="${k < Math.round((p.match_score || 0) / 10) ? "on" : ""}"></i>`).join("");
    const loc = p.location_resolved || p.location;
    const mode = p.work_mode && p.work_mode !== "not stated" ? ` · ${esc(p.work_mode)}` : "";
    const matched = (p.matched_skills || []).map((s) => `<span class="have">${esc(s)}</span>`).join("");
    const missing = (p.missing_skills || []).map((s) => `<span class="lack ${f.missing === s.toLowerCase() ? "focus" : ""}">${esc(s)}</span>`).join("");
    const urls = p.all_source_urls && p.all_source_urls.length ? p.all_source_urls : [p.source_url].filter(Boolean);
    const conf = p.confidence != null ? `<small>${Math.round(p.confidence * 100)}%</small>` : "";
    return `<article class="pass ${isNew ? "enter" : ""} st-${esc(st)} ${open ? "open" : ""}" style="--i:${Math.min(i, 10)}" data-id="${p.id}" tabindex="0" aria-expanded="${open}" aria-label="${esc(p.role_title)} at ${esc(p.company)}, match ${score}, ${esc(st)}">
      <div class="pass-main">
        <div class="p-kicker"><b>${esc(p.company)}</b><span>${esc(TYPE[p.source_type] || p.source_type || "")}</span>${p.source_domain ? `<span class="dom">${esc(p.source_domain)}</span>` : ""}
          ${p.is_target_company ? '<span class="flag target">target</span>' : ""}${p.outside_locations ? '<span class="flag out">outside your places</span>' : ""}</div>
        <h3 class="p-title">${esc(p.role_title)}</h3>
        <dl class="p-fields">
          <div><dt>Via</dt><dd>${esc(loc)}${mode}</dd></div>
          <div><dt>Duration</dt><dd>${esc(p.duration)}</dd></div>
          <div><dt>Stipend</dt><dd>${esc(p.stipend)}</dd></div>
          <div class="dl ${dl.cls}"><dt>Deadline</dt><dd>${esc(dl.text)}</dd></div>
        </dl>
        <p class="why">${esc(p.match_rationale)}</p>
        <div class="sk">${matched}${missing}${!matched && !missing ? '<span class="muted">no skills listed on the posting</span>' : ""}</div>
        <span class="unfold" aria-hidden="true">${open ? "fold ▴" : "unfold ▾"}</span>
      </div>
      <div class="perf v" aria-hidden="true"></div>
      <div class="pass-stub">
        <span class="board-label">Match</span>
        <span class="flaps score" aria-hidden="true">${cells}</span>
        <span class="seg10" aria-hidden="true">${segs}</span>
        <span class="stamp ${esc(st)}" title="${esc(p.status_reason)}">${esc(st)}${conf}</span>
        ${p.final ? trackControl(p) : '<span class="board-label pending-l">ranking…</span>'}
        ${barcode(p.id + (p.company || "") + (p.role_title || ""), 120, 26)}
      </div>
      ${open ? `<div class="more">
        <div><h4>Why this score</h4>${bars(p.score_breakdown)}</div>
        <div><h4>Eligibility, as written</h4><blockquote>${esc(p.eligibility)}</blockquote>
          <h4>Status check</h4><p class="pnote">${esc(p.status_reason || "not checked yet")}</p></div>
        <div class="prov"><h4>Provenance</h4>${p.provenance_note ? `<p class="pnote">${esc(p.provenance_note)}</p>` : ""}
          <p class="pnote">Retrieved ${esc(p.retrieved_at ? parseTs(p.retrieved_at).toLocaleString() : "–")}</p>
          <ul>${urls.map((u) => `<li class="${u === p.preferred_source ? "pref" : ""}"><a href="${esc(u)}" target="_blank" rel="noopener">${esc(u)}</a></li>`).join("")}</ul></div>
        <div class="apply-row">
          ${p.apply_url ? `<a class="btn" href="${esc(p.apply_url)}" target="_blank" rel="noopener">Open application page <span class="arr">↗</span></a>` : '<span class="muted">No application link was found.</span>'}
          <span class="pnote">Confirm the details on the official page before applying.</span>
        </div>
      </div>` : ""}
    </article>`;
  }

  function renderResults() {
    const res = $("results");
    if (!data) return;
    const active = document.activeElement && document.activeElement.closest && document.activeElement.closest(".pass");
    const activeId = active ? active.dataset.id : null;
    const rows = visible();
    const total = data.postings.length;
    const hiddenOutside = f.outside ? 0 : data.postings.filter((p) => p.outside_locations).length;
    $("count").innerHTML = total ? `<span><b>${rows.length}</b> of ${total} shown${hiddenOutside ? ` · ${hiddenOutside} outside your places hidden` : ""}</span><span class="${data.status === "done" ? "" : "live"}">${data.status === "done" ? "final ranking" : "live · updating"}</span>` : "";

    if (!total) {
      res.innerHTML = final()
        ? `<div class="empty"><div class="big">No internships on this board.</div><p>${esc((data.summary && data.summary.note) || data.error || "The flight log and source list explain what happened.")}</p><a class="btn ghost" href="/?from=${data.id}">Try broader roles or more places</a></div>`
        : '<div class="skeleton"></div><div class="skeleton"></div><div class="skeleton"></div>';
      return;
    }
    const prelim = data.status !== "done" ? '<p class="prelim"><span class="caret"></span>Preliminary: still reading sources, then de-duplicating, ranking and re-checking links.</p>' : "";
    const head = view === "board" ? '<div class="board-cols" aria-hidden="true"><span>Role · company</span><span>Via · duration · stipend · deadline</span><span>Match · status</span></div>' : "";
    res.innerHTML = prelim + (rows.length ? head + rows.map(card).join("")
      : `<div class="empty"><div class="big">Nothing matches these filters.</div><p>${hiddenOutside ? `${hiddenOutside} roles outside your places are hidden. ` : ""}Clear a filter to see more.</p></div>`);
    res.querySelectorAll(".pass.enter .flaps.score").forEach((el, i) => flapIn(el, 150 + Math.min(i, 10) * 60));
    if (activeId) { const el = res.querySelector(`.pass[data-id="${activeId}"]`); el && el.focus({ preventScroll: true }); }
  }

  function render() { renderChips(); renderResults(); renderAside(); }

  /* ---------- interactions ---------- */
  function toggleCard(el) {
    const id = +el.dataset.id;
    expanded.has(id) ? expanded.delete(id) : expanded.add(id);
    renderResults();
  }
  $("results").addEventListener("click", (e) => {
    const tear = e.target.closest(".tear");
    if (tear) { track(+tear.dataset.id, "saved"); return; }
    if (e.target.closest("a, button, select, option, input, textarea, .more")) return;
    const el = e.target.closest(".pass");
    if (el) toggleCard(el);
  });
  async function track(id, status) {
    const p = data.postings.find((x) => x.id === id);
    if (!p) return;
    const card = document.querySelector(`.pass[data-id="${id}"]`);
    const stub = card && card.querySelector(".pass-stub");
    try {
      await api("/api/tracker", { method: "POST", body: JSON.stringify({ posting_id: id, status: status || "remove" }) });
      const wasTracked = !!p.tracked;
      p.tracked = status || null;
      lastText = "";
      if (!wasTracked && status) {
        if (stub && !reduced) {
          stub.classList.add("tearing");
          flyToTracker(stub, `★ ${p.company}`);
          setTimeout(() => bumpTracked(1), 760);
          setTimeout(render, 380);
        } else { bumpTracked(1); render(); }
        toast(`Stub kept: ${p.role_title} → ${status}`);
      } else {
        if (wasTracked && !status) bumpTracked(-1);
        toast(status ? `${p.role_title} → ${status}` : `Removed ${p.role_title} from tracker`);
        render();
      }
    } catch (err) { toast(`Could not update tracker: ${err.message}`, "bad"); }
  }
  $("results").addEventListener("change", (e) => {
    const s = e.target.closest(".track-select");
    if (s) track(+s.dataset.id, s.value);
  });

  // a subtle magnetic lean toward the pointer on the pass you are reading
  if (!reduced && matchMedia("(hover: hover)").matches) {
    $("results").addEventListener("pointermove", (e) => {
      const c = e.target.closest(".pass");
      if (!c || c.classList.contains("open") || view === "board") return;
      const r = c.getBoundingClientRect();
      c.style.setProperty("--mx", `${((e.clientX - r.left) / r.width) * 100}%`);
      c.style.setProperty("--my", `${((e.clientY - r.top) / r.height) * 100}%`);
    });
  }

  document.addEventListener("keydown", (e) => {
    const tag = document.activeElement.tagName;
    if (e.key === "Escape") {
      if (tag === "INPUT") document.activeElement.blur();
      if (f.q || f.missing) { f.q = ""; $("q").value = ""; f.missing = null; render(); }
      return;
    }
    if (/INPUT|TEXTAREA|SELECT/.test(tag) || e.ctrlKey || e.metaKey || e.altKey) return;
    const cards = [...document.querySelectorAll(".pass")];
    const cur = document.activeElement.closest ? document.activeElement.closest(".pass") : null;
    const idx = cur ? cards.indexOf(cur) : -1;
    if (e.key === "/") { e.preventDefault(); $("q").focus(); }
    else if (e.key === "v") setView(view === "board" ? "passes" : "board");
    else if (e.key === "j" || e.key === "k") {
      e.preventDefault();
      const next = cards[Math.max(0, Math.min(cards.length - 1, idx + (e.key === "j" ? 1 : -1)))];
      if (next) { next.focus({ preventScroll: true }); next.scrollIntoView({ block: "center", behavior: reduced ? "auto" : "smooth" }); }
    } else if (cur && e.key === "Enter") { e.preventDefault(); toggleCard(cur); }
    else if (cur && e.key === "o") {
      const p = data.postings.find((x) => x.id === +cur.dataset.id);
      if (p && p.apply_url) window.open(p.apply_url, "_blank", "noopener");
    } else if (cur && e.key === "s") {
      const p = data.postings.find((x) => x.id === +cur.dataset.id);
      if (p && p.final) track(p.id, p.tracked ? null : "saved");
    }
  });

  /* ---------- polling ---------- */
  async function poll() {
    try {
      const r = await fetch(`/api/runs/${window.RUN_ID}`);
      const text = await r.text();
      if (text !== lastText) {
        lastText = text;
        data = JSON.parse(text);
        if (data.events.length) {
          firstTs = parseTs(data.events[0].ts);
          if (final()) doneTs = parseTs(data.events[data.events.length - 1].ts);
        }
        renderTrack();
        const last = data.events[data.events.length - 1];
        setWire(data.status === "failed" ? `Failed: ${data.error || ""}` : last ? last.message : "Queued…");
        renderStats();
        render();
        tickClock();
      }
      if (!final()) setTimeout(poll, 2000);
      else document.title = `✓ ${document.title.replace(/^✓ /, "")}`;
    } catch (e) {
      setTimeout(poll, 4000);
    }
  }
  poll();
})();
