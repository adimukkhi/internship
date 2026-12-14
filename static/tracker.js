// Tracker: stubs grouped by gate (status), drag and drop between gates, notes,
// and a split-flap board of the next deadlines.
(function () {
  const { esc, toast, deadlineLabel, daysUntil, api, bumpTracked, flap, reduced } = UI;
  const STATUSES = window.TRACK_STATUSES;
  let items = [], justMoved = null;

  function cardHtml(t) {
    const dl = deadlineLabel(t.deadline);
    return `<article class="tcard ${t.id === justMoved ? "landed" : ""}" draggable="true" data-id="${t.id}">
      <div class="tc-top"><b>${esc(t.company)}</b>${t.match_score != null ? `<span class="tc-score">${t.match_score}</span>` : ""}</div>
      <h4>${esc(t.role_title)}</h4>
      <div class="tc-dl ${dl.cls}">${esc(dl.text)}</div>
      <textarea placeholder="notes: referral, recruiter, prep…" aria-label="Notes for ${esc(t.role_title)}">${esc(t.note)}</textarea>
      <div class="tc-row">
        <select class="track-select" aria-label="Status">${STATUSES.map((s) => `<option value="${s}" ${s === t.status ? "selected" : ""}>${s}</option>`).join("")}</select>
        ${t.apply_url ? `<a href="${esc(t.apply_url)}" target="_blank" rel="noopener">open ↗</a>` : ""}
        <button class="del" type="button" title="Remove" aria-label="Remove ${esc(t.role_title)}">×</button>
      </div>
    </article>`;
  }

  function render() {
    document.getElementById("tracker-empty").hidden = items.length > 0;
    document.getElementById("board").hidden = items.length === 0;
    document.querySelectorAll(".col").forEach((col) => {
      const mine = items.filter((t) => t.status === col.dataset.status);
      col.querySelector("[data-n]").textContent = mine.length;
      col.querySelector(".cards").innerHTML = mine.map(cardHtml).join("") +
        (mine.length ? "" : '<div class="drop-hint">drop a stub here</div>');
    });
    justMoved = null;
    const soon = items.filter((t) => t.status !== "rejected" && t.status !== "offer" && daysUntil(t.deadline) !== null && daysUntil(t.deadline) >= 0)
      .sort((a, b) => daysUntil(a.deadline) - daysUntil(b.deadline)).slice(0, 6);
    document.getElementById("upcoming-wrap").hidden = !soon.length;
    const up = document.getElementById("upcoming");
    up.innerHTML = soon.map((t) => {
      const n = daysUntil(t.deadline);
      return `<a class="brow up ${n <= 3 ? "hot" : ""}" href="${esc(t.apply_url || "#")}" target="_blank" rel="noopener" aria-label="${esc(t.role_title)} at ${esc(t.company)}: ${n} days left">
        <span class="flaps" data-v="${n === 0 ? "NOW" : String(n).padStart(2, "0") + "D"}"></span>
        <span class="flaps" data-v="${esc((t.role_title || "").slice(0, 18))}" data-l="18"></span>
        <span class="flaps" data-v="${esc((t.company || "").slice(0, 10))}" data-l="10"></span>
        <span class="flaps rmk" data-v="${esc(t.status.slice(0, 5))}" data-l="5"></span></a>`;
    }).join("");
    up.querySelectorAll("[data-v]").forEach((el, i) => {
      flap(el, "", { len: +el.dataset.l || 3, fast: true });
      setTimeout(() => flap(el, el.dataset.v, { len: +el.dataset.l || 3 }), reduced ? 0 : 80 + i * 50);
    });
  }

  async function update(id, body, msg) {
    try {
      const t = await api("/api/tracker", { method: "POST", body: JSON.stringify(Object.assign({ id }, body)) });
      if (body.status && items.find((x) => x.id === id).status !== body.status) justMoved = id;
      items = items.map((x) => (x.id === id ? t : x));
      if (msg) toast(msg);
      render();
    } catch (e) { toast(`Could not save: ${e.message}`, "bad"); }
  }
  const byId = (el) => items.find((t) => t.id === +el.closest(".tcard").dataset.id);

  const board = document.getElementById("board");
  board.addEventListener("change", (e) => {
    if (!e.target.matches(".track-select")) return;
    const t = byId(e.target);
    update(t.id, { status: e.target.value }, `${t.role_title} → ${e.target.value}`);
  });
  board.addEventListener("focusout", (e) => {
    if (!e.target.matches("textarea")) return;
    const t = byId(e.target);
    if (e.target.value !== (t.note || "")) update(t.id, { status: t.status, note: e.target.value }, "Note saved");
  });
  board.addEventListener("click", async (e) => {
    if (!e.target.matches(".del")) return;
    const t = byId(e.target);
    if (!confirm(`Remove “${t.role_title}” from your tracker?`)) return;
    try {
      const card = e.target.closest(".tcard");
      card.classList.add("shred");
      await api(`/api/tracker/${t.id}`, { method: "DELETE" });
      items = items.filter((x) => x.id !== t.id);
      bumpTracked(-1);
      toast("Stub removed");
      setTimeout(render, reduced ? 0 : 260);
    } catch (err) { toast(`Could not remove: ${err.message}`, "bad"); render(); }
  });

  // drag and drop between gates
  board.addEventListener("dragstart", (e) => {
    const c = e.target.closest(".tcard");
    if (!c) return;
    e.dataTransfer.setData("text/plain", c.dataset.id);
    e.dataTransfer.effectAllowed = "move";
    board.classList.add("dragging-on");
    requestAnimationFrame(() => c.classList.add("dragging"));
  });
  board.addEventListener("dragend", (e) => {
    const c = e.target.closest(".tcard");
    c && c.classList.remove("dragging");
    board.classList.remove("dragging-on");
    document.querySelectorAll(".col.over").forEach((x) => x.classList.remove("over"));
  });
  board.addEventListener("dragover", (e) => {
    const col = e.target.closest(".col");
    if (!col) return;
    e.preventDefault();
    document.querySelectorAll(".col.over").forEach((c) => c !== col && c.classList.remove("over"));
    col.classList.add("over");
  });
  board.addEventListener("dragleave", (e) => {
    const col = e.target.closest(".col");
    if (col && !col.contains(e.relatedTarget)) col.classList.remove("over");
  });
  board.addEventListener("drop", (e) => {
    const col = e.target.closest(".col");
    if (!col) return;
    e.preventDefault();
    col.classList.remove("over");
    const id = +e.dataTransfer.getData("text/plain");
    const t = items.find((x) => x.id === id);
    if (t && t.status !== col.dataset.status) update(id, { status: col.dataset.status }, `${t.role_title} → ${col.dataset.status}`);
  });

  api("/api/tracker").then((list) => { items = list; render(); }).catch((e) => toast(e.message, "bad"));
})();
