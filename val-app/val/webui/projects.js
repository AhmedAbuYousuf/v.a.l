/* V.A.L Projects: a projects window, and a kanban board per project.
   The whole document lives here and is saved through Python (val/modules/projects/store.py) a moment
   after each change. Uses $, $$, esc, call and toast from app.js. */
"use strict";

const PJ = (() => {
  const COLOURS = ["#B79CF0", "#8FB8F7", "#F3F0FA", "#E9A8D8", "#7C6BD6", "#F2C57C"];
  const COL_DOTS = ["#8F89A3", "#B79CF0", "#8FB8F7", "#F3F0FA", "#E9A8D8", "#F2C57C"];
  const PRIOS = ["Low", "Medium", "High"];
  const STD = ["To do", "In progress", "Review", "Done", "Later", "Ideas", "Blocked", "Archive"];
  const MAX_COLS = 12;
  const svg = (p, s = 16, w = 1.8) => `<svg aria-hidden="true" width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round">${p}</svg>`;
  const IC = {
    plus: svg('<path d="M12 5v14M5 12h14"/>', 16, 2.2),
    left: svg('<path d="M15 6l-6 6 6 6"/>', 14, 2.2),
    prev: svg('<path d="M15 6l-6 6 6 6"/>', 14, 2.2),
    next: svg('<path d="M9 6l6 6-6 6"/>', 14, 2.2),
    more: svg('<circle cx="6" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="18" cy="12" r="1.2"/>', 16, 2.4),
    grip: svg('<circle cx="9" cy="7" r="1"/><circle cx="15" cy="7" r="1"/><circle cx="9" cy="12" r="1"/><circle cx="15" cy="12" r="1"/><circle cx="9" cy="17" r="1"/><circle cx="15" cy="17" r="1"/>', 14, 2),
    x: svg('<path d="M6 6l12 12M18 6L6 18"/>', 16, 2),
    clip: svg('<path d="M20 11.5l-8.2 8.2a5 5 0 0 1-7.1-7.1l8.5-8.5a3.3 3.3 0 0 1 4.7 4.7l-8.5 8.5a1.7 1.7 0 0 1-2.4-2.4l7.8-7.8"/>', 15),
    cal: svg('<rect x="4" y="5" width="16" height="15" rx="2.5"/><path d="M8 3v4M16 3v4M4 10h16"/>', 13),
    edit: svg('<path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16z"/>', 15),
  };
  const P = { doc: null, loading: false, at: null, menu: null, drag: null, dlg: null, saveTimer: null, confirm: null };

  /* ------------------------------------------------------------ data */
  const id = () => Math.random().toString(16).slice(2, 14);
  const now = () => new Date().toISOString().slice(0, 19);
  const proj = () => (P.doc ? P.doc.projects.find((p) => p.id === P.at) : null);
  function touch(p) { if (p) p.updated = now(); save(); }
  function save() {
    clearTimeout(P.saveTimer);
    P.saveTimer = setTimeout(async () => {
      const r = await call("projects_save", P.doc);
      if (!r || !r.ok) toast((r && r.error) || "Couldn't save your projects", 5000);
    }, 350);
  }
  async function load() {
    if (P.doc || P.loading || !S.api) return;            // app.js sets S.api once Python is ready
    P.loading = true;
    const r = await call("projects_load");
    P.loading = false;
    P.doc = r && r.ok ? r.data : { version: 1, projects: [] };
    if (!r || !r.ok) toast((r && r.error) || "Couldn't open your projects", 5000);
    render();
  }

  /* ------------------------------------------------------------ helpers */
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  function dueText(d) {
    if (!d) return "No date";
    const [y, m, day] = d.split("-").map(Number);
    return `${MONTHS[m - 1]} ${day}` + (y !== new Date().getFullYear() ? `, ${y}` : "");
  }
  function ago(iso) {
    const t = Date.parse(iso || "");
    if (isNaN(t)) return "";
    const days = Math.floor((new Date().setHours(0, 0, 0, 0) - new Date(t).setHours(0, 0, 0, 0)) / 864e5);
    if (days <= 0) {
      const mins = Math.max(0, Math.round((Date.now() - t) / 6e4));
      return mins < 1 ? "Updated just now" : mins < 60 ? `Updated ${mins} min ago` : `Updated ${Math.round(mins / 60)} h ago`;
    }
    return days === 1 ? "Updated yesterday" : days < 30 ? `Updated ${days} days ago` : `Updated ${dueText(String(iso).slice(0, 10))}`;
  }
  const baseName = (f) => String(f).split(/[\\/]/).pop();
  const total = (p) => p.cols.reduce((a, c) => a + c.cards.length, 0);
  const prioClass = (x) => ({ High: "hi", Medium: "md", Low: "lo" }[x] || "md");

  /* ------------------------------------------------------------ views */
  function render() {
    const root = $("#page-projects");
    if (!root) return;
    if (!P.doc) {
      root.innerHTML = `<header class="page-head"><div><h1>Projects</h1><p>Open a project to see its board.</p></div></header><div class="empty">Loading your projects…</div>`;
      return;
    }
    if (P.at && !proj()) P.at = null;
    root.innerHTML = P.at ? boardView(proj()) : listView();
    renderDialog();
  }

  function listView() {
    const cards = P.doc.projects.map((p) => {
      const n = total(p), done = p.cols.length > 1 ? p.cols[p.cols.length - 1].cards.length : 0;
      const pct = n ? Math.round((done / n) * 100) : 0;
      const counts = p.cols.map((c, ci) => `<span class="pj-count"><i style="background:${COL_DOTS[ci % COL_DOTS.length]}"></i>${c.cards.length} ${esc(c.name)}</span>`).join("");
      return `<button class="glass pj-card" data-open="${esc(p.id)}" aria-label="Open ${esc(p.name)}">
        <span class="pj-top"><span class="pj-init" style="background:${esc(p.color)}">${esc((p.name.trim()[0] || "?").toUpperCase())}</span>
          <span class="pj-name"><b>${esc(p.name)}</b><small>${esc(ago(p.updated))}</small></span></span>
        <span class="pj-desc">${esc(p.desc || "No description")}</span>
        <span class="pj-prog"><span><span>${done} of ${n} done</span><span>${pct}%</span></span><span class="pj-bar"><i style="width:${pct}%"></i></span></span>
        <span class="pj-counts">${counts}</span>
      </button>`;
    }).join("");
    return `<header class="page-head">
        <div><h1>Projects</h1><p>Open a project to see its board.</p></div>
        <button class="btn primary" data-act="new-project">${IC.plus}New project</button>
      </header>
      <div class="pj-grid">${cards}<button class="pj-new" data-act="new-project">${IC.plus}<span>New project</span></button></div>`;
  }

  function boardView(p) {
    const only = p.cols.length === 1;
    const cols = p.cols.map((c, ci) => {
      const cards = c.cards.map((k, ki) => {
        const tags = (k.tags || []).map((t) => `<span class="k-tag">${esc(t)}</span>`).join("");
        const files = (k.files || []).length ? `<span class="k-files" title="${esc(k.files.map(baseName).join(", "))}">${IC.clip}${k.files.length}</span>` : "";
        return `<article class="kcard" draggable="true" data-ci="${ci}" data-k="${ki}" aria-roledescription="Draggable card" tabindex="0" aria-label="${esc(k.title)}. Press Enter to edit">
          <span class="k-top"><span class="k-grip" title="Drag to move">${IC.grip}</span><b class="k-title">${esc(k.title)}</b><span class="k-due${k.due ? "" : " none"}">${esc(dueText(k.due))}</span></span>
          ${k.desc ? `<span class="k-desc">${esc(k.desc)}</span>` : ""}
          <span class="k-foot">${tags}<span class="k-prio ${prioClass(k.prio)}">${esc(k.prio)}</span>${files}
            <span class="k-move"><button class="k-mv" data-move="-1" aria-label="Move to the previous column" ${ci === 0 ? "disabled" : ""}>${IC.prev}</button><button class="k-mv" data-move="1" aria-label="Move to the next column" ${ci === p.cols.length - 1 ? "disabled" : ""}>${IC.next}</button></span></span>
        </article>`;
      }).join("");
      const menu = P.menu === c.id ? `<div class="k-menu" role="menu">
          <button role="menuitem" data-act="col-add-after" data-ci="${ci}" ${p.cols.length >= MAX_COLS ? "disabled" : ""}>${IC.plus}Add a column after</button>
          <button role="menuitem" class="danger" data-act="col-delete" data-ci="${ci}" ${only ? "disabled" : ""}>${IC.x}${only ? "Can't delete the only column" : ci === 0 ? "Delete column (cards move right)" : "Delete column (cards move left)"}</button>
        </div>` : "";
      return `<section class="kcol" data-ci="${ci}" aria-label="${esc(c.name)}">
        <div class="kcol-head">
          <i class="kdot" style="background:${COL_DOTS[ci % COL_DOTS.length]}"></i>
          <input class="col-name" data-ci="${ci}" value="${esc(c.name)}" maxlength="40" aria-label="Column name" spellcheck="false">
          <span class="kcount">${c.cards.length}</span>
          <button class="k-ib" data-act="task-in" data-ci="${ci}" aria-label="Add a task to ${esc(c.name)}" title="Add a task">${IC.plus}</button>
          <button class="k-ib" data-act="col-menu" data-ci="${ci}" aria-label="Column options" aria-haspopup="menu" aria-expanded="${P.menu === c.id}">${IC.more}</button>
          ${menu}
        </div>
        <div class="kcards">${cards || `<div class="k-empty">Drop tasks here</div>`}</div>
      </section>`;
    }).join("");
    return `<div class="kb-head">
        <div style="min-width:0">
          <button class="kb-back" data-act="back">${IC.left}Projects</button>
          <h1><i class="pj-dot" style="background:${esc(p.color)}"></i>${esc(p.name)}</h1>
          ${p.desc ? `<p>${esc(p.desc)}</p>` : ""}
        </div>
        <div class="kb-actions">
          <button class="btn ghost" data-act="edit-project">${IC.edit}Edit project</button>
          <button class="btn primary" data-act="task-in" data-ci="0">${IC.plus}Create task</button>
        </div>
      </div>
      <div class="kboard">${cols}${p.cols.length < MAX_COLS ? `<button class="k-addcol" data-act="col-add">${IC.plus}Add column</button>` : ""}</div>`;
  }

  /* ------------------------------------------------------------ dialogs (the "Create task" form style) */
  function field(label, inner, extra = "") { return `<div class="f-field" ${extra}><span class="f-label">${label}</span>${inner}</div>`; }
  function shell(title, sub, body, submit, left = "") {
    return `<section class="dialog form" role="dialog" aria-modal="true" aria-labelledby="pj-dlg-h">
      <div class="f-head"><div><h2 id="pj-dlg-h">${title}</h2><div class="sub">${sub}</div></div>
        <button class="close" data-act="dlg-close" aria-label="Close">${IC.x}</button></div>
      <div class="f-body">${body}</div>
      <div class="error" id="pjErr" hidden></div>
      <div class="f-foot">${left}<span style="flex:1"></span><button class="btn ghost" data-act="dlg-close">Cancel</button><button class="btn primary" data-act="dlg-ok">${submit}</button></div>
    </section>`;
  }
  function renderDialog() {
    const ov = $("#pjOverlay");
    const d = P.dlg;
    if (!d) { ov.hidden = true; ov.innerHTML = ""; return; }
    let html = "";
    if (d.kind === "project") {
      const swatches = COLOURS.map((c) => `<button class="f-swatch" data-color="${c}" style="background:${c}" aria-label="Colour ${c}" aria-pressed="${d.color === c}"></button>`).join("");
      const colsPart = d.edit ? "" : field("Columns",
        `<div class="f-stepper"><button class="btn small" data-act="np-less" aria-label="Fewer columns" ${d.names.length <= 1 ? "disabled" : ""}>−</button><b id="npCount">${d.names.length}</b><button class="btn small" data-act="np-more" aria-label="More columns" ${d.names.length >= 8 ? "disabled" : ""}>+</button><span class="sub" style="margin:0">You can rename, add or delete columns later on the board.</span></div>
         <div class="f-cols">${d.names.map((n, i) => `<input class="text-in np-col" data-i="${i}" value="${esc(n)}" maxlength="40" aria-label="Column ${i + 1} name">`).join("")}</div>`);
      html = shell(d.edit ? "Edit project" : "New project", d.edit ? "Change the name, description or colour." : "Give it a name and choose how many columns its board starts with.",
        field("Project name", `<input class="text-in" id="npName" value="${esc(d.name)}" maxlength="80" placeholder="e.g. Reading Goals" spellcheck="false">`)
        + field("Description", `<textarea class="text-in" id="npDesc" rows="3" maxlength="600" placeholder="What's this project about?">${esc(d.desc)}</textarea>`)
        + field("Colour", `<div class="f-swatches">${swatches}</div>`) + colsPart,
        d.edit ? "Save" : "Create project",
        d.edit ? `<button class="btn red ghost" data-act="del-project">${P.confirm === "project" ? "Click again to delete" : "Delete project"}</button>` : "");
    } else {
      const p = proj();
      const opts = p.cols.map((c, ci) => `<option value="${ci}" ${ci === d.ci ? "selected" : ""}>${esc(c.name)}</option>`).join("");
      const prios = PRIOS.map((x) => `<button class="f-chip ${prioClass(x)}" role="radio" data-prio="${x}" aria-checked="${d.prio === x}">${x}</button>`).join("");
      const files = d.files.map((f, i) => `<span class="f-file"><button class="linkbtn" data-open-file="${i}" title="${esc(f)}">${IC.clip}${esc(baseName(f))}</button><button class="k-ib" data-rm-file="${i}" aria-label="Remove ${esc(baseName(f))}">${IC.x}</button></span>`).join("");
      html = shell(d.edit ? "Edit task" : "Create task", d.edit ? `In ${esc(p.name)}` : `Add a task to ${esc(p.name)}`,
        field("Task name", `<input class="text-in" id="ctTitle" value="${esc(d.title)}" maxlength="160" placeholder="What needs doing?" spellcheck="false">`)
        + field("Description", `<textarea class="text-in" id="ctDesc" rows="3" maxlength="4000" placeholder="Add details, links or notes">${esc(d.desc)}</textarea>`)
        + `<div class="f-row">${field("Project", `<div class="text-in f-ro">${esc(p.name)}</div>`)}${field("Column", `<select class="text-in" id="ctCol">${opts}</select>`)}</div>`
        + `<div class="f-row">${field("Due date", `<input class="text-in" id="ctDue" type="date" value="${esc(d.due)}">`)}${field("Priority", `<div class="f-chips" role="radiogroup" aria-label="Priority">${prios}</div>`)}</div>`
        + field("Tags", `<input class="text-in" id="ctTags" value="${esc(d.tags)}" maxlength="200" placeholder="Comma separated, e.g. V.A.L, Design" spellcheck="false">`)
        + field("Attachments", `<div class="f-files">${files}</div><button class="f-drop" data-act="pick-files">${IC.clip}Drop files here or click to add</button>`),
        d.edit ? "Save task" : "Create task",
        d.edit ? `<button class="btn red ghost" data-act="del-task">${P.confirm === "task" ? "Click again to delete" : "Delete task"}</button>` : "");
    }
    const focus = document.activeElement && document.activeElement.id;
    ov.innerHTML = html;
    ov.hidden = false;
    const again = focus && $("#" + focus, ov);
    (again || $("input, textarea", ov)).focus();
  }
  function readDialog() {
    // copy typed values into the dialog state before a re-render
    const d = P.dlg, ov = $("#pjOverlay");
    if (!d) return;
    if (d.kind === "project") {
      d.name = $("#npName", ov).value; d.desc = $("#npDesc", ov).value;
      $$(".np-col", ov).forEach((el) => (d.names[+el.dataset.i] = el.value));
    } else {
      d.title = $("#ctTitle", ov).value; d.desc = $("#ctDesc", ov).value; d.ci = +$("#ctCol", ov).value;
      d.due = $("#ctDue", ov).value; d.tags = $("#ctTags", ov).value;
    }
  }
  function err(msg) { const e = $("#pjErr"); if (e) { e.textContent = msg; e.hidden = !msg; } }
  function closeDialog() { P.dlg = null; P.confirm = null; renderDialog(); }

  function openProjectForm(edit) {
    const p = edit ? proj() : null;
    P.confirm = null;
    P.dlg = p ? { kind: "project", edit: true, name: p.name, desc: p.desc, color: p.color }
      : { kind: "project", edit: false, name: "", desc: "", color: COLOURS[P.doc.projects.length % COLOURS.length], names: ["To do", "In progress", "Done"] };
    renderDialog();
  }
  function openTaskForm(ci, ki) {
    const p = proj();
    P.confirm = null;
    if (ki != null) {
      const k = p.cols[ci].cards[ki];
      P.dlg = { kind: "task", edit: true, ci, ki, from: ci, cardId: k.id, title: k.title, desc: k.desc, due: k.due, prio: k.prio, tags: (k.tags || []).join(", "), files: [...(k.files || [])] };
    } else {
      P.dlg = { kind: "task", edit: false, ci: ci || 0, title: "", desc: "", due: "", prio: "Medium", tags: "", files: [] };
    }
    renderDialog();
  }
  function submit() {
    readDialog();
    const d = P.dlg;
    if (d.kind === "project") {
      const name = d.name.trim();
      if (!name) return err("Give the project a name.");
      if (d.edit) {
        const p = proj(); Object.assign(p, { name, desc: d.desc.trim(), color: d.color }); touch(p);
      } else {
        const p = { id: id(), name, desc: d.desc.trim(), color: d.color, updated: now(),
          cols: d.names.map((n, i) => ({ id: id(), name: n.trim() || STD[i] || `Column ${i + 1}`, cards: [] })) };
        P.doc.projects.push(p); P.at = p.id; save();
      }
    } else {
      const title = d.title.trim();
      if (!title) return err("Give the task a name.");
      const p = proj();
      const tags = d.tags.split(",").map((t) => t.trim()).filter(Boolean).slice(0, 8);
      const card = { id: d.cardId || id(), title, desc: d.desc.trim(), due: d.due, prio: d.prio, tags, files: d.files, created: now() };
      if (d.edit) {
        const old = p.cols[d.from].cards[d.ki];
        card.created = old.created || card.created;
        if (d.ci === d.from) p.cols[d.ci].cards[d.ki] = card;
        else { p.cols[d.from].cards.splice(d.ki, 1); p.cols[d.ci].cards.push(card); }
      } else p.cols[d.ci].cards.push(card);
      touch(p);
    }
    P.dlg = null;
    render();
  }

  /* ------------------------------------------------------------ board changes */
  function moveCard(fromCi, fromK, toCi, toK) {
    const p = proj(), cols = p.cols;
    const card = cols[fromCi].cards.splice(fromK, 1)[0];
    if (!card) return;
    let idx = toK == null ? cols[toCi].cards.length : toK;
    if (fromCi === toCi && fromK < idx) idx -= 1;             // the card left a gap above where it lands
    cols[toCi].cards.splice(Math.max(0, idx), 0, card);
    touch(p);
    render();
  }
  function addColumn(after) {
    const p = proj();
    if (p.cols.length >= MAX_COLS) return;
    const at = after == null ? p.cols.length : after + 1;
    const used = new Set(p.cols.map((c) => c.name));
    const name = STD.find((n) => !used.has(n)) || `Column ${p.cols.length + 1}`;
    p.cols.splice(at, 0, { id: id(), name, cards: [] });
    P.menu = null;
    touch(p); render();
    const input = $(`.col-name[data-ci="${at}"]`);
    if (input) { input.focus(); input.select(); }
  }
  function deleteColumn(ci) {
    const p = proj();
    if (p.cols.length <= 1) return;
    const [gone] = p.cols.splice(ci, 1);
    const to = p.cols[Math.max(0, ci - 1)];                  // its cards move one column left (right for the first)
    to.cards.push(...gone.cards);
    P.menu = null;
    touch(p); render();
    if (gone.cards.length) toast(`${gone.cards.length} task${gone.cards.length > 1 ? "s" : ""} moved to ${to.name}`);
  }

  /* ------------------------------------------------------------ events */
  function wire() {
    const root = $("#page-projects"), ov = $("#pjOverlay");
    root.addEventListener("click", (e) => {
      const open = e.target.closest("[data-open]");
      if (open) { P.at = open.dataset.open; P.menu = null; render(); $("#panel").scrollTop = 0; return; }
      const mv = e.target.closest("[data-move]");
      if (mv) {
        const c = mv.closest(".kcard"), ci = +c.dataset.ci, k = +c.dataset.k, to = ci + +mv.dataset.move;
        if (to >= 0 && to < proj().cols.length) moveCard(ci, k, to, null);
        return;
      }
      const act = e.target.closest("[data-act]");
      if (!act) {
        if (e.target.closest(".col-name, .k-menu")) return;
        const card = e.target.closest(".kcard");
        if (card) { openTaskForm(+card.dataset.ci, +card.dataset.k); return; }
        if (P.menu) { P.menu = null; render(); }
        return;
      }
      const ci = act.dataset.ci == null ? null : +act.dataset.ci;
      switch (act.dataset.act) {
        case "new-project": openProjectForm(false); break;
        case "edit-project": openProjectForm(true); break;
        case "back": P.at = null; P.menu = null; render(); break;
        case "task-in": openTaskForm(ci, null); break;
        case "col-menu": { const c = proj().cols[ci]; P.menu = P.menu === c.id ? null : c.id; render(); break; }
        case "col-add-after": addColumn(ci); break;
        case "col-add": addColumn(null); break;
        case "col-delete": deleteColumn(ci); break;
      }
    });
    root.addEventListener("keydown", (e) => {
      const card = e.target.closest && e.target.closest(".kcard");
      if (card && e.target === card && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); openTaskForm(+card.dataset.ci, +card.dataset.k); }
      if (e.target.classList.contains("col-name") && e.key === "Enter") e.target.blur();
      if (e.key === "Escape" && P.menu) { P.menu = null; render(); }
    });
    // renaming a column: saved as you type, without redrawing (so the text box keeps its focus)
    root.addEventListener("input", (e) => {
      if (!e.target.classList.contains("col-name")) return;
      const p = proj(), c = p.cols[+e.target.dataset.ci];
      c.name = e.target.value.slice(0, 40);
      const sec = e.target.closest(".kcol"); if (sec) sec.setAttribute("aria-label", c.name);
      touch(p);
    });
    root.addEventListener("focusout", (e) => {
      if (!e.target.classList.contains("col-name")) return;
      const p = proj(), c = p && p.cols[+e.target.dataset.ci];
      if (c && !c.name.trim()) { c.name = "Untitled"; e.target.value = c.name; touch(p); }
    });

    // drag and drop: onto a card puts it just above that card; onto a column's empty space, last.
    // Only classes change while dragging: redrawing would remove the card being dragged.
    let target = null;
    const clearMarks = () => { $$(".kcol.hot, .kcard.before", root).forEach((el) => el.classList.remove("hot", "before")); };
    root.addEventListener("dragstart", (e) => {
      const card = e.target.closest && e.target.closest(".kcard");
      if (!card) return;
      P.drag = { ci: +card.dataset.ci, k: +card.dataset.k };
      e.dataTransfer.effectAllowed = "move";
      try { e.dataTransfer.setData("text/plain", card.getAttribute("aria-label") || ""); } catch (_) { /* ignore */ }
      requestAnimationFrame(() => card.classList.add("dragging"));
      if (P.menu) { P.menu = null; $$(".k-menu", root).forEach((m) => m.remove()); }
    });
    root.addEventListener("dragover", (e) => {
      if (!P.drag) return;
      const col = e.target.closest(".kcol");
      if (!col) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "move";
      const card = e.target.closest(".kcard");
      const t = { ci: +col.dataset.ci, k: card && !card.classList.contains("dragging") ? +card.dataset.k : null };
      if (target && target.ci === t.ci && target.k === t.k) return;
      target = t;
      clearMarks();
      col.classList.add("hot");
      if (card && t.k != null) card.classList.add("before");
    });
    root.addEventListener("drop", (e) => {
      if (!P.drag) return;
      e.preventDefault();
      e.stopPropagation();
      const from = P.drag, to = target;
      P.drag = null; target = null; clearMarks();
      if (to) moveCard(from.ci, from.k, to.ci, to.k);
    });
    root.addEventListener("dragend", () => {
      if (!P.drag) return;
      P.drag = null; target = null; clearMarks();
      $$(".kcard.dragging", root).forEach((c) => c.classList.remove("dragging"));
    });
    root.addEventListener("dragleave", (e) => { if (P.drag && !root.contains(e.relatedTarget)) { target = null; clearMarks(); } });

    // dialogs
    ov.addEventListener("click", async (e) => {
      if (e.target === ov) return closeDialog();
      const sw = e.target.closest("[data-color]");
      if (sw) { readDialog(); P.dlg.color = sw.dataset.color; renderDialog(); return; }
      const pr = e.target.closest("[data-prio]");
      if (pr) { readDialog(); P.dlg.prio = pr.dataset.prio; renderDialog(); return; }
      const rm = e.target.closest("[data-rm-file]");
      if (rm) { readDialog(); P.dlg.files.splice(+rm.dataset.rmFile, 1); renderDialog(); return; }
      const of = e.target.closest("[data-open-file]");
      if (of) { const r = await call("projects_open_file", P.dlg.files[+of.dataset.openFile]); if (!r.ok) err(r.error); return; }
      const act = e.target.closest("[data-act]");
      if (!act) return;
      switch (act.dataset.act) {
        case "dlg-close": closeDialog(); break;
        case "dlg-ok": submit(); break;
        case "np-more": {
          readDialog();
          const used = new Set(P.dlg.names.map((n) => n.trim()));
          if (P.dlg.names.length < 8) P.dlg.names.push(STD.find((n) => !used.has(n)) || `Column ${P.dlg.names.length + 1}`);
          renderDialog(); break;
        }
        case "np-less": readDialog(); if (P.dlg.names.length > 1) P.dlg.names.pop(); renderDialog(); break;
        case "pick-files": {
          readDialog();
          const r = await call("projects_pick_files");
          if (r && r.files && P.dlg) { addFiles(r.files); }
          break;
        }
        case "del-project":
          if (P.confirm !== "project") { readDialog(); P.confirm = "project"; renderDialog(); break; }
          P.doc.projects = P.doc.projects.filter((p) => p.id !== P.at); P.at = null; P.dlg = null; P.confirm = null; save(); render(); break;
        case "del-task": {
          if (P.confirm !== "task") { readDialog(); P.confirm = "task"; renderDialog(); break; }
          const p = proj(); p.cols[P.dlg.from].cards.splice(P.dlg.ki, 1); P.dlg = null; P.confirm = null; touch(p); render(); break;
        }
      }
    });
    ov.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.preventDefault(); closeDialog(); }
      if (e.key === "Enter" && e.target.tagName === "INPUT" && e.target.type !== "date") { e.preventDefault(); submit(); }
    });
  }

  function addFiles(files) {
    if (!P.dlg || P.dlg.kind !== "task") { if (S.page === "projects") toast("Open a task to attach files to it"); return; }
    readDialog();
    files.forEach((f) => { if (f && !P.dlg.files.includes(f) && P.dlg.files.length < 20) P.dlg.files.push(f); });
    renderDialog();
  }

  wire();
  render();
  if (S.api && !$("#page-projects").hidden) load();  // Python was ready before this file loaded
  return { show() { render(); load(); }, addFiles, _state: P, _move: moveCard };
})();
window.PJ = PJ;
