// Check-in page: tag inputs (with live location resolution), gate (mode) picker, live boarding
// pass preview with a tilt, clickable "sharpen your ranking" checklist, stipend flap display,
// and the route map.
(function () {
  const { esc, flap, barcode, reduced } = UI;
  const form = document.getElementById("search-form");
  if (!form) return;
  const $ = (id) => document.getElementById(id);

  /* ---------- tag inputs ---------- */
  const splitter = /[,\n]+/;
  const resolveCache = new Map();
  function resolvePlace(text) {
    if (!resolveCache.has(text)) {
      resolveCache.set(text, fetch(`/api/locations/resolve?q=${encodeURIComponent(text)}`).then((r) => r.json()).catch(() => null));
    }
    return resolveCache.get(text);
  }

  function TagInput(box) {
    const hidden = box.querySelector("input[type=hidden]");
    const entry = document.createElement("input");
    entry.type = "text";
    entry.placeholder = box.dataset.placeholder || "";
    entry.setAttribute("aria-label", box.closest(".field").querySelector(".label span").textContent.replace("*", "").trim());
    box.appendChild(entry);
    let items = hidden.value.split(splitter).map((s) => s.trim()).filter(Boolean);
    const resolved = new Map();

    function sync() {
      hidden.value = items.join(", ");
      entry.placeholder = items.length ? "" : box.dataset.placeholder || "";
      form.dispatchEvent(new Event("tags-changed"));
    }
    function chip(text) {
      const el = document.createElement("span");
      el.className = "tag";
      el.innerHTML = `<span class="t">${esc(text)}</span><button type="button" class="x" aria-label="Remove ${esc(text)}">×</button>`;
      el.querySelector(".x").addEventListener("click", (e) => { e.stopPropagation(); remove(text, el); });
      box.insertBefore(el, entry);
      // "Python React SQL Docker" typed with spaces is one item; offer to split it
      const words = text.split(/\s+/);
      if (box.dataset.tags === "skills" && words.length >= 4 && !/^https?:/i.test(text)) {
        el.classList.add("long");
        const b = document.createElement("button");
        b.type = "button"; b.className = "split"; b.textContent = "split";
        b.title = "This looks like several skills separated by spaces. Split it into one skill per word?";
        b.addEventListener("click", (e) => { e.stopPropagation(); remove(text, el); add(words.join(",")); });
        el.insertBefore(b, el.querySelector(".x"));
      }
      if (box.dataset.resolve && !/^https?:/i.test(text)) {
        resolvePlace(text).then((r) => {
          if (!r || !r.name) return;
          resolved.set(text, r);
          const sub = document.createElement("span");
          sub.className = "sub" + (r.kind === "text" ? " unknown" : "");
          const renamed = r.name.toLowerCase() !== text.toLowerCase() ? `→ ${r.name} · ` : "";
          sub.textContent = `${renamed}${r.kind === "text" ? "matched as written" : r.note || r.kind}`;
          el.insertBefore(sub, el.querySelector(".x"));
          form.dispatchEvent(new Event("tags-changed"));
        });
      }
    }
    function add(raw) {
      raw.split(splitter).map((s) => s.trim()).filter(Boolean).forEach((t) => {
        if (items.some((x) => x.toLowerCase() === t.toLowerCase())) {
          const dup = [...box.querySelectorAll(".tag")].find((c) => c.querySelector(".t").textContent.toLowerCase() === t.toLowerCase());
          if (dup) { dup.classList.remove("nudge"); void dup.offsetWidth; dup.classList.add("nudge"); }
          return;
        }
        items.push(t);
        chip(t);
      });
      sync();
    }
    function remove(text, el) {
      items = items.filter((x) => x !== text);
      el.classList.add("out");
      setTimeout(() => el.remove(), 180);
      sync();
    }

    items.forEach(chip);
    box.addEventListener("click", () => entry.focus());
    entry.addEventListener("keydown", (e) => {
      if ((e.key === "Enter" || e.key === ",") && entry.value.trim()) {
        e.preventDefault(); add(entry.value); entry.value = "";
      } else if (e.key === "Enter") {
        e.preventDefault();
      } else if (e.key === "Backspace" && !entry.value && items.length) {
        const last = box.querySelectorAll(".tag");
        remove(items[items.length - 1], last[last.length - 1]);
      }
    });
    entry.addEventListener("paste", (e) => {
      const t = (e.clipboardData || window.clipboardData).getData("text");
      if (splitter.test(t)) { e.preventDefault(); add(t); }
    });
    entry.addEventListener("blur", () => { if (entry.value.trim()) { add(entry.value); entry.value = ""; } });
    sync();
    return {
      get count() { return items.length; },
      get items() { return items.slice(); },
      label(t) { const r = resolved.get(t); return r && r.name ? r.name : t; },
      focus() { entry.focus(); },
    };
  }
  const tags = {};
  form.querySelectorAll("[data-tags]").forEach((b) => (tags[b.dataset.tags] = TagInput(b)));

  /* ---------- gates (modes) ---------- */
  const EXPLAIN = {
    hybrid: "Gate A casts a wide net and gives your listed companies a visible boost. The best default.",
    discover: "Gate B ignores any company list and searches everywhere: more results, more noise.",
    target: "Gate C reads only the companies you list. Precise, but good roles elsewhere are missed.",
  };
  const GATE = { hybrid: "A", discover: "B", target: "C" };
  const targetsField = $("targets-field"), targetsNote = $("targets-note");
  const modeVal = () => form.querySelector("input[name=mode]:checked").value;
  function onMode() {
    const m = modeVal();
    $("mode-explain").textContent = EXPLAIN[m];
    targetsField.classList.toggle("dimmed", m === "discover");
    targetsField.classList.toggle("needed", m === "target" && !tags.target_companies.count);
    targetsNote.textContent = m === "target" ? "required at this gate" : m === "discover" ? "ignored at Gate B" : "optional · boosted in ranking";
  }

  /* ---------- year stepper ---------- */
  const year = $("grad_year"), yearNote = $("year-note");
  form.querySelectorAll("[data-step]").forEach((b) => b.addEventListener("click", () => {
    year.value = (+year.value || new Date().getFullYear() + 1) + +b.dataset.step;
    year.dispatchEvent(new Event("input", { bubbles: true }));
  }));
  year.addEventListener("input", () => {
    const y = +year.value, now = new Date().getFullYear();
    yearNote.textContent = y ? (y < now ? "graduated" : y === now ? "final year" : `${y - now} yr${y - now > 1 ? "s" : ""} to go`) : "";
  });
  year.dispatchEvent(new Event("input"));

  /* ---------- stipend slider ---------- */
  const range = $("stipend-range"), hiddenStipend = $("min_stipend"), sflap = $("stipend-flap");
  let dragging = false;
  function onRange() {
    const v = +range.value;
    hiddenStipend.value = v || "";
    range.style.setProperty("--p", (v / range.max) * 100 + "%");
    flap(sflap, v ? v.toLocaleString("en-IN") : "ANY", { len: 7, right: true, fast: dragging });
  }
  range.addEventListener("pointerdown", () => (dragging = true));
  range.addEventListener("pointerup", () => { dragging = false; onRange(); });
  range.addEventListener("input", onRange);
  flap(sflap, "", { len: 7, fast: true });
  onRange();

  /* ---------- resume counter ---------- */
  const resume = $("resume_text"), rcount = $("resume-count"), rbase = rcount.textContent;
  resume.addEventListener("input", () => {
    rcount.textContent = resume.value ? `${resume.value.length.toLocaleString()} / 8,000 characters` : rbase;
  });

  /* ---------- live boarding pass ---------- */
  const radio = (n) => form.querySelector(`input[name=${n}]:checked`);
  const more = (list, n, fmt) => (list.length ? list.slice(0, n).map(fmt || esc).join(" · ") + (list.length > n ? ` <span class="muted">+${list.length - n}</span>` : "") : "");
  function setText(id, html) {
    const el = $(id);
    if (el.innerHTML === html) return;
    el.innerHTML = html;
    if (!reduced) { el.classList.remove("ink"); void el.offsetWidth; el.classList.add("ink"); }
  }
  let lastSeed = "";
  function updatePass() {
    const m = modeVal();
    setText("pv-mode", `Gate ${GATE[m]} · ${m === "target" ? "Targets" : m[0].toUpperCase() + m.slice(1)}`);
    const deg = form.degree.value.trim(), y = year.value;
    setText("pv-who", deg || y ? `${esc(deg || "Student")}${y ? ` '${esc(String(y).slice(-2))}` : ""}` : "—");
    setText("pv-roles", more(tags.preferred_roles.items, 2) || "Any internship");
    setText("pv-places", more(tags.location.items, 2, (t) => esc(tags.location.label(t))) || "anywhere");
    const wm = radio("work_mode");
    setText("pv-work", wm && wm.value ? esc(wm.value) : "any mode");
    setText("pv-stipend", hiddenStipend.value ? `₹${(+hiddenStipend.value).toLocaleString("en-IN")}` : "any");
    const du = radio("min_duration_months");
    setText("pv-dur", du && du.value ? `${esc(du.value)}+ months` : "any");
    const sk = tags.skills.items;
    setText("pv-skills", sk.length ? sk.slice(0, 8).map((s) => `<span>${esc(s)}</span>`).join("") + (sk.length > 8 ? `<span class="muted">+${sk.length - 8}</span>` : "") : '<span class="muted">no skills yet</span>');
    const seed = [...new FormData(form).values()].join("|");
    if (seed !== lastSeed) { lastSeed = seed; $("pv-barcode").innerHTML = barcode(seed, 300, 46); }
  }

  /* ---------- checklist (ranking sharpness) ---------- */
  const fieldOf = (name) => form.querySelector(`[name=${name}]`).closest(".field");
  const CHECKS = [
    { label: "Add 3 or more skills", ok: () => tags.skills.count >= 3, go: () => tags.skills.focus() },
    { label: "Name a role", ok: () => tags.preferred_roles.count >= 1, go: () => tags.preferred_roles.focus() },
    { label: "Degree", ok: () => !!form.degree.value.trim(), go: () => form.degree.focus() },
    { label: "Graduation year", ok: () => !!year.value, go: () => year.focus() },
    { label: "At least one place", ok: () => tags.location.count >= 1, go: () => tags.location.focus() },
    { label: "Work mode", ok: () => !!(radio("work_mode") || {}).value, go: () => fieldOf("work_mode").querySelector("input").focus() },
    { label: "Minimum stipend", ok: () => !!hiddenStipend.value, go: () => range.focus() },
    { label: "Minimum duration", ok: () => !!(radio("min_duration_months") || {}).value, go: () => fieldOf("min_duration_months").querySelector("input").focus() },
    { label: "A domain", ok: () => tags.domains.count >= 1, go: () => tags.domains.focus() },
    { label: "Paste your resume", ok: () => resume.value.trim().length > 200, go: () => resume.focus() },
  ];
  const list = $("checklist");
  list.innerHTML = CHECKS.map((c, i) => `<li><button type="button" data-i="${i}"><i aria-hidden="true"></i><span>${esc(c.label)}</span></button></li>`).join("");
  list.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    CHECKS[+b.dataset.i].go();
    const field = document.activeElement.closest(".field");
    if (field) {
      field.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "center" });
      field.classList.remove("beckon"); void field.offsetWidth; field.classList.add("beckon");
    }
  });
  const pct = $("pv-pct"), bar = $("ci-bar").children;
  let lastN = -1;
  function sharpness() {
    const states = CHECKS.map((c) => c.ok());
    const n = states.filter(Boolean).length;
    [...list.querySelectorAll("button")].forEach((b, i) => {
      b.classList.toggle("ok", states[i]);
      b.setAttribute("aria-label", `${CHECKS[i].label}: ${states[i] ? "done" : "not yet, jump to field"}`);
    });
    [...bar].forEach((i, k) => i.classList.toggle("on", k < n));
    $("todo-n").textContent = n === 10 ? "all set" : `${10 - n} to go`;
    list.closest(".todo").classList.toggle("complete", n === 10);
    if (n !== lastN) {
      const from = Math.max(0, lastN) * 10, to = n * 10;
      lastN = n;
      if (reduced) pct.textContent = to;
      else {
        const t0 = performance.now();
        (function step(t) {
          const k = Math.min(1, (t - t0) / 400);
          pct.textContent = Math.round(from + (to - from) * (1 - Math.pow(1 - k, 3)));
          if (k < 1) requestAnimationFrame(step);
        })(t0);
      }
    }
    onMode();
    updatePass();
  }
  ["tags-changed", "input", "change"].forEach((ev) => form.addEventListener(ev, sharpness));
  sharpness();

  /* ---------- tilt + glare on the pass ---------- */
  const stage = $("pass-stage"), pass = $("pass");
  if (!reduced && matchMedia("(hover: hover)").matches) {
    let raf = 0;
    stage.addEventListener("pointermove", (e) => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        const r = stage.getBoundingClientRect();
        const x = (e.clientX - r.left) / r.width - 0.5, y = (e.clientY - r.top) / r.height - 0.5;
        pass.style.setProperty("--rx", `${(-y * 8).toFixed(2)}deg`);
        pass.style.setProperty("--ry", `${(x * 10).toFixed(2)}deg`);
        pass.style.setProperty("--gx", `${((x + 0.5) * 100).toFixed(1)}%`);
        pass.style.setProperty("--gy", `${((y + 0.5) * 100).toFixed(1)}%`);
      });
    });
    stage.addEventListener("pointerleave", () => ["--rx", "--ry"].forEach((p) => pass.style.setProperty(p, "0deg")));
  }

  /* ---------- route map ---------- */
  const route = $("route"), desc = $("route-desc");
  function showStop(li) {
    const stops = [...route.children], i = stops.indexOf(li);
    stops.forEach((s, k) => { s.className = k < i ? "done" : k === i ? "now" : ""; });
    route.style.setProperty("--p", i / (stops.length - 1));
    desc.innerHTML = `<b>${String(i + 1).padStart(2, "0")} · ${esc(li.querySelector(".name").textContent)}</b>${esc(li.dataset.desc)}`;
  }
  let auto = 0;
  const stopAuto = () => { clearInterval(auto); auto = 0; };
  route.addEventListener("pointerover", (e) => { const li = e.target.closest("li"); if (li) { stopAuto(); showStop(li); } });
  route.addEventListener("focusin", (e) => { const li = e.target.closest("li"); if (li) { stopAuto(); showStop(li); } });
  showStop(route.children[0]);
  if (!reduced) {
    // gently auto-advance until the visitor interacts
    auto = setInterval(() => {
      const stops = [...route.children], cur = stops.findIndex((s) => s.className === "now");
      showStop(stops[(cur + 1) % stops.length]);
    }, 3400);
  }

  /* ---------- submit ---------- */
  const go = $("go");
  form.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) form.requestSubmit(); });
  form.addEventListener("submit", () => {
    form.querySelectorAll(".tags input[type=text]").forEach((i) => i.blur());
    go.classList.add("busy");
    go.querySelector(".go-label").textContent = "Checking you in";
    pass.classList.add("printed");
  });
})();
