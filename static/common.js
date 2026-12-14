// Shared helpers: split-flap display, theme switch, clock, toasts, barcode, "fly to tracker",
// and small formatting utilities used by every page.
(function () {
  const root = document.documentElement;
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ---------- split-flap display ---------- */
  // Each character is a cell; on change a cell rattles through the drum before settling,
  // like a station departures board. Fast mode flips once (for clocks and sliders).
  const DRUM = " ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789:.-/+%&',·";
  // Alternating between two identical animations restarts the flip without forcing a reflow.
  function bump(cell) {
    const a = cell.classList.contains("flip");
    cell.classList.toggle("flip", !a);
    cell.classList.toggle("flop", a);
  }
  // One shared animation loop drives every rattling cell (hundreds can run at once).
  const active = new Map();
  let looping = false;
  function loop(now) {
    for (const [cell, s] of active) {
      if (now < s.next) continue;
      if (!cell.isConnected) { active.delete(cell); continue; }
      s.n++;
      s.idx = s.n >= s.max ? s.end : (s.idx + 1) % DRUM.length;
      cell.textContent = DRUM[s.idx] === " " && s.idx !== s.end ? "·" : DRUM[s.idx];
      bump(cell);
      s.next = now + 48;
      if (s.idx === s.end) active.delete(cell);
    }
    looping = active.size > 0;
    if (looping) requestAnimationFrame(loop);
  }
  function spin(cell, target, fast, delay) {
    if (cell._t === target) return;
    cell._t = target;
    active.delete(cell);
    const idx = DRUM.indexOf(cell.textContent), end = DRUM.indexOf(target);
    if (reduced || fast || idx < 0 || end < 0) {
      cell.textContent = target;
      if (!reduced) bump(cell);
      return;
    }
    active.set(cell, { idx, end, n: 0, max: 5 + Math.floor(Math.random() * 7), next: performance.now() + (delay || 0) });
    if (!looping) { looping = true; requestAnimationFrame(loop); }
  }
  function flap(el, text, opts) {
    if (!el) return;
    opts = opts || {};
    let s = String(text ?? "").toUpperCase().replace(/[₹№]/g, "");
    const len = opts.len || +el.dataset.len || s.length;
    s = opts.right ? s.padStart(len).slice(-len) : s.padEnd(len).slice(0, len);
    while (el.children.length < len) {
      const c = document.createElement("span");
      c.className = "sf";
      c.textContent = " ";
      el.appendChild(c);
    }
    while (el.children.length > len) el.lastChild.remove();
    [...el.children].forEach((c, i) => spin(c, s[i], opts.fast, opts.stagger === false ? 0 : i * 22));
    el.setAttribute("role", "img");
    el.setAttribute("aria-label", s.trim());
  }
  // Cells already rendered with their final characters: rattle them in from blank.
  function flapIn(el, delay) {
    if (!el || reduced) return;
    [...el.children].forEach((c, i) => {
      const t = c.textContent;
      c.textContent = " ";
      c._t = " ";
      spin(c, t, false, (delay || 0) + i * 40);
    });
  }
  // Static markup: <span class="flaps" data-flap="TEXT" data-len="12"></span>
  function flapAll(scope) {
    (scope || document).querySelectorAll("[data-flap]").forEach((el, i) => {
      if (el._done) return;
      el._done = true;
      el.dataset.len = el.dataset.len || el.dataset.flap.length;
      flap(el, " ".repeat(+el.dataset.len), { fast: true });
      setTimeout(() => flap(el, el.dataset.flap), 120 + i * 70);
    });
  }

  /* ---------- theme ---------- */
  const toggle = document.querySelector("[data-theme-toggle]");
  function syncToggle(animate) {
    if (!toggle) return;
    const dark = root.dataset.theme === "dark";
    toggle.setAttribute("aria-pressed", String(dark));
    document.getElementById("theme-sr").textContent = dark ? "Switch to day theme" : "Switch to night theme";
    flap(document.getElementById("theme-flap"), dark ? "NIGHT" : " DAY", { len: 5, fast: !animate });
  }
  function setTheme(t, origin) {
    const apply = () => { root.dataset.theme = t; localStorage.setItem("theme", t); syncToggle(true); };
    if (!document.startViewTransition || reduced) { apply(); return; }
    // reveal the new theme as a circle growing out of the switch
    const r = (origin || toggle).getBoundingClientRect();
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    const rad = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
    root.classList.add("theme-vt");
    const vt = document.startViewTransition(apply);
    vt.ready.then(() => root.animate(
      { clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${rad}px at ${x}px ${y}px)`] },
      { duration: 620, easing: "cubic-bezier(.65,0,.25,1)", pseudoElement: "::view-transition-new(root)" }));
    vt.finished.finally(() => root.classList.remove("theme-vt"));
  }
  const flip = () => setTheme(root.dataset.theme === "dark" ? "light" : "dark");
  toggle && toggle.addEventListener("click", flip);
  document.addEventListener("keydown", (e) => {
    if (e.shiftKey && e.key.toLowerCase() === "d" && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) flip();
  });
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", (e) => {
    if (!localStorage.getItem("theme")) { root.dataset.theme = e.matches ? "dark" : "light"; syncToggle(true); }
  });
  syncToggle(false);

  /* ---------- clock ---------- */
  const clock = document.getElementById("clock-now");
  function tick() {
    const d = new Date();
    flap(clock, `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`, { len: 5, fast: true });
  }
  if (clock) { tick(); setInterval(tick, 5000); }

  /* ---------- helpers ---------- */
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function toast(msg, kind) {
    const box = document.getElementById("toasts");
    if (!box) return;
    const el = document.createElement("div");
    el.className = "toast" + (kind === "bad" ? " bad" : "");
    el.innerHTML = `<b>${kind === "bad" ? "!" : "✓"}</b><span></span>`;
    el.querySelector("span").textContent = msg;
    box.appendChild(el);
    setTimeout(() => { el.classList.add("out"); setTimeout(() => el.remove(), 260); }, 2800);
  }

  const ISO = /^\d{4}-\d{2}-\d{2}$/;
  function daysUntil(iso) {
    if (!ISO.test(iso || "")) return null;
    const [y, m, d] = iso.split("-").map(Number);
    const now = new Date();
    const a = Date.UTC(y, m - 1, d), b = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
    return Math.round((a - b) / 86400000);
  }
  function deadlineLabel(iso) {
    const n = daysUntil(iso);
    if (n === null) return { text: iso === "rolling" ? "Rolling" : "Not stated", short: iso === "rolling" ? "ROLLING" : "—", cls: "" };
    const date = new Date(iso + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
    if (n < 0) return { text: `Closed ${date}`, short: "PAST", cls: "hot" };
    if (n === 0) return { text: "Closes today", short: "TODAY", cls: "hot" };
    return { text: `${date} · ${n}d left`, short: `${n}D`, cls: n <= 3 ? "hot" : n <= 10 ? "warm" : "" };
  }
  // SQLite returns naive UTC timestamps; treat timezone-less ISO strings as UTC.
  const parseTs = (s) => (s ? new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(s) ? s : s + "Z") : null);

  async function api(url, opts) {
    const r = await fetch(url, Object.assign({ headers: { "Content-Type": "application/json" } }, opts || {}));
    const body = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(body.error || `HTTP ${r.status}`);
    return body;
  }
  function bumpTracked(delta) {
    const el = document.getElementById("tracked-count");
    if (!el) return;
    el.textContent = Math.max(0, (+el.textContent || 0) + delta);
    const link = document.getElementById("tracker-link");
    if (link && !reduced) { link.classList.remove("ping"); void link.offsetWidth; link.classList.add("ping"); }
  }

  // Deterministic barcode from any string: purely decorative, changes as the input changes.
  function barcode(seed, w, h) {
    let x = 2166136261;
    for (const ch of String(seed)) { x ^= ch.charCodeAt(0); x = Math.imul(x, 16777619) >>> 0; }
    let bars = "", pos = 0;
    while (pos < w - 2) {
      x ^= x << 13; x >>>= 0; x ^= x >>> 17; x ^= x << 5; x >>>= 0;
      const bw = 1 + (x % 3), gap = 1 + ((x >>> 3) % 3);
      bars += `<rect x="${pos}" y="0" width="${bw}" height="${h}"/>`;
      pos += bw + gap;
    }
    return `<svg class="barcode" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">${bars}</svg>`;
  }

  // A ticket stub that tears off an element and flies into the Tracker sign.
  function flyToTracker(fromEl, label) {
    const target = document.getElementById("tracked-count");
    if (!fromEl || !target || reduced) return;
    const a = fromEl.getBoundingClientRect(), b = target.getBoundingClientRect();
    const g = document.createElement("div");
    g.className = "flyer";
    g.textContent = label;
    document.body.appendChild(g);
    const sx = a.left + a.width / 2 - 60, sy = a.top + a.height / 2 - 18;
    const ex = b.left + b.width / 2 - 60, ey = b.top + b.height / 2 - 18;
    g.animate([
      { transform: `translate(${sx}px,${sy}px) rotate(0deg) scale(1)`, opacity: 1 },
      { transform: `translate(${sx + 10}px,${sy - 14}px) rotate(8deg) scale(1.05)`, opacity: 1, offset: 0.18 },
      { transform: `translate(${(sx + ex) / 2}px,${Math.min(sy, ey) - 70}px) rotate(-14deg) scale(.8)`, opacity: 1, offset: 0.6 },
      { transform: `translate(${ex}px,${ey}px) rotate(-24deg) scale(.15)`, opacity: 0.3 },
    ], { duration: 820, easing: "cubic-bezier(.45,0,.25,1)" }).onfinish = () => g.remove();
  }

  window.UI = { esc, toast, daysUntil, deadlineLabel, parseTs, api, bumpTracked, reduced,
                flap, flapIn, flapAll, barcode, flyToTracker };
  flapAll();
})();
