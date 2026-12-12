/* V.A.L Extractor: text and pictures out of images, or an editable document laid out like the image.
   Reading happens in Python (val/modules/extractor), with Tesseract. Uses $, $$, esc, call, toast,
   navigate and S from app.js. */
"use strict";

const EX = (() => {
  const svg = (p, s = 16, w = 1.8) => `<svg aria-hidden="true" width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round">${p}</svg>`;
  const IC = {
    copy: svg('<rect x="8" y="8" width="12" height="12" rx="2.5"/><path d="M16 8V5.5A1.5 1.5 0 0 0 14.5 4h-9A1.5 1.5 0 0 0 4 5.5v9A1.5 1.5 0 0 0 5.5 16H8"/>', 15),
    down: svg('<path d="M12 4v11m0 0l-4.5-4.5M12 15l4.5-4.5"/><path d="M5 20h14"/>', 15, 2),
    x: svg('<path d="M6 6l12 12M18 6L6 18"/>', 16, 2),
    again: svg('<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/>', 15),
    tick: svg('<path d="M5 12.5l4.5 4.5L19 7.5"/>', 13, 3),
  };
  const FORMATS = [
    ["docx", "Word", "An editable Word document laid out like the image, with the pictures in place."],
    ["pdf", "Searchable PDF", "Looks exactly like the image, with text you can select, search and copy."],
    ["txt", "Text", "Just the words, as a plain .txt file."],
    ["md", "Markdown", "Just the words, as a .md file for notes apps."],
  ];
  const X = { jobs: [], key: "", langs: ["eng"], langNames: ["English"], auto: true, tesseract: true,
    open: null, res: null, tab: "text", boxes: true, fmt: "docx", saveTimer: null, copied: "",
    langsOpen: false, all: null, pick: new Set(), pickAuto: true, query: "" };

  /* ------------------------------------------------------------ list */
  const when = (t) => {
    const m = Math.round((Date.now() / 1000 - t) / 60);
    return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : m < 2880 ? "yesterday" : `${Math.round(m / 1440)} days ago`;
  };
  const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
  function renderList() {
    const busy = X.jobs.filter((j) => ["queued", "preparing", "reading"].includes(j.state)).length;
    $$(".ex-count").forEach((el) => { el.hidden = !busy; el.textContent = busy; });
    const key = JSON.stringify(X.jobs) + X.copied;
    if (key === X.key) return;
    X.key = key;
    const list = $("#exList");
    if (!X.jobs.length) { list.innerHTML = `<div class="empty">Images you read show up here.</div>`; return; }
    list.innerHTML = X.jobs.map((j) => {
      const live = ["queued", "preparing", "reading"].includes(j.state);
      const badge = j.state === "done" ? "Done" : j.state === "failed" ? "Didn't work" : j.state === "cancelled" ? "Cancelled"
        : j.state === "queued" ? "Waiting" : `Reading… ${Math.round(j.progress * 100)}%`;
      const meta = j.state === "done" ? `${esc(j.langs)} · ${plural(j.words, "word")} · ${j.pictures ? plural(j.pictures, "picture") : "no pictures"} · ${when(j.added)}`
        : live ? esc(j.message) : esc(j.error || "Cancelled");
      const thumb = j.thumb ? `<img src="${esc(j.thumb)}" alt="">` : "";
      const acts = j.state === "done"
        ? `<button class="btn small" data-copy="${j.id}">${IC.copy}${X.copied === j.id ? "Copied" : "Copy text"}</button><button class="btn small" data-open="${j.id}">Open</button>`
        : live ? `<button class="btn small ghost" data-cancel="${j.id}">Cancel</button>`
        : `<button class="btn small" data-again="${j.id}">${IC.again}Read again</button>`;
      return `<div class="ex-row${live ? " live" : ""}${j.state === "failed" ? " bad" : ""}">
        <div class="ex-thumb" aria-hidden="true">${thumb}</div>
        <div class="ex-main"><div class="ex-top"><b>${esc(j.name)}</b><span class="ex-badge">${badge}</span></div>
          ${live ? `<div class="ex-bar"><i style="width:${Math.round(j.progress * 100)}%"></i></div>` : ""}
          <div class="ex-meta">${meta}</div>${j.hint && j.state === "done" ? `<div class="ex-hint">${esc(j.hint)}</div>` : ""}</div>
        <div class="ex-acts">${acts}${live ? "" : `<button class="k-ib" data-remove="${j.id}" aria-label="Remove ${esc(j.name)} from the list" title="Remove">${IC.x}</button>`}</div>
      </div>`;
    }).join("");
  }
  function renderHead() {
    $("#exLangSum").textContent = X.langNames.map((n) => n.split(" (")[0]).join(", ") || "English";
    $("#exSetup").hidden = X.tesseract;
  }
  function apply(r) {
    if (!r) return;
    if (r.jobs) X.jobs = r.jobs;
    if (r.langs) { X.langs = r.langs; X.langNames = r.lang_names || X.langNames; X.auto = r.auto !== false; }
    if (typeof r.tesseract === "boolean") X.tesseract = r.tesseract;
    renderHead(); renderList();
  }

  /* ------------------------------------------------------------ result pop-up */
  async function openResult(id) {
    const r = await call("ex_result", id);
    if (!r.ok) { toast(r.error || "Couldn't open that", 4000); return; }
    X.open = id; X.res = r.result; X.tab = "text";
    renderResult();
  }
  function closeResult() {
    flushText();
    X.open = null; X.res = null;
    $("#exOverlay").hidden = true; $("#exOverlay").innerHTML = "";
  }
  function renderResult() {
    const r = X.res, ov = $("#exOverlay");
    if (!r) return;
    const W = r.width, H = r.height;
    const boxes = (r.lines || []).map((l) => `<rect x="${l.box[0]}" y="${l.box[1]}" width="${l.box[2]}" height="${l.box[3]}" rx="${Math.max(2, W / 300)}" class="bx-t"/>`).join("")
      + (r.pictures || []).map((p) => `<rect x="${p.box[0]}" y="${p.box[1]}" width="${p.box[2]}" height="${p.box[3]}" rx="${Math.max(3, W / 200)}" class="bx-p" style="stroke-width:${Math.max(2, W / 260)}px;stroke-dasharray:${W / 75} ${W / 100}"/>`).join("");
    const pics = (r.pictures || []).map((p) => `<div class="ex-pic"><div class="ex-pic-img"><img src="${esc(p.uri)}" alt="${esc(p.name)}"></div>
        <div class="ex-pic-name"><b>${esc(p.name)}</b><span>${p.w} × ${p.h}</span></div>
        <button class="btn small" data-savepic="${esc(p.file)}">${IC.down}Save PNG</button></div>`).join("");
    const fmt = FORMATS.find((f) => f[0] === X.fmt) || FORMATS[0];
    const sub = `Read in ${r.seconds} seconds · ${esc(r.langs || "")} · ${plural((r.lines || []).length, "line")}, ${plural(r.words || 0, "word")} · ${r.pictures.length ? plural(r.pictures.length, "picture") + " found" : "no pictures found"}`;
    ov.innerHTML = `<section class="dialog wide form-look ex-dialog" role="dialog" aria-modal="true" aria-labelledby="ex-h">
      <div class="f-head"><div><h2 id="ex-h">${esc(r.name)}</h2><div class="sub">${sub}</div></div>
        <button class="close" data-act="close" aria-label="Close">${IC.x}</button></div>
      ${r.hint ? `<div class="ex-hint big">${esc(r.hint)}</div>` : ""}
      <div class="ex-body">
        <div class="ex-left">
          <div class="ex-prev"><img src="${esc(r.page_uri)}" alt="The image that was read"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" ${X.boxes ? "" : "hidden"} aria-hidden="true">${boxes}</svg></div>
          <button class="switch-row" role="switch" aria-checked="${X.boxes}" data-act="boxes"><span class="switch" aria-hidden="true"></span>Show what was found</button>
          <div class="ex-legend"><span><i class="t"></i>Text</span><span><i class="p"></i>Pictures</span></div>
        </div>
        <div class="ex-right">
          <div class="segment" role="tablist" aria-label="What to see">
            <button role="tab" aria-selected="${X.tab === "text"}" data-tab="text">Text</button>
            <button role="tab" aria-selected="${X.tab === "pics"}" data-tab="pics">Pictures · ${r.pictures.length}</button>
          </div>
          <div ${X.tab === "text" ? "" : "hidden"} class="ex-tab">
            <label class="f-field"><span class="f-label">Text found (fix anything here before copying or saving)</span>
              <textarea class="text-in" id="exText" rows="15" spellcheck="false"></textarea></label>
            <div class="ex-row-acts">
              <button class="btn small" data-act="copy">${IC.copy}<span id="exCopyLbl">Copy text</span></button>
              ${r.edited ? `<button class="btn small ghost" data-act="reset">Undo my edits</button>` : ""}
              <span class="ex-note">${r.low ? `${r.low} ${r.low === 1 ? "word was" : "words were"} hard to read; ${r.low === 1 ? "it's" : "they're"} underlined with dots in the Word file. Your edits are used in the Word and text files.` : "Your edits are kept, and used in the Word and text files."}</span>
            </div>
          </div>
          <div ${X.tab === "pics" ? "" : "hidden"} class="ex-tab">
            ${pics ? `<div class="ex-pics">${pics}</div>
              <div class="ex-row-acts"><button class="btn small" data-act="zip">${IC.down}Save all ${r.pictures.length} (.zip)</button><span class="ex-note">PNG, at full size from the original image.</span></div>`
            : `<div class="empty">No pictures were found in this image.</div>`}
          </div>
        </div>
      </div>
      <div class="ex-foot">
        <div class="f-field" style="flex:0 1 auto"><span class="f-label">Download as</span>
          <div class="segment" role="radiogroup" aria-label="Download as">${FORMATS.map((f) => `<button role="radio" aria-checked="${f[0] === X.fmt}" data-fmt="${f[0]}" title="${esc(f[2])}">${f[1]}</button>`).join("")}</div>
          <span class="ex-note">${esc(fmt[2])}</span></div>
        <div class="ex-foot-btns"><button class="btn ghost" data-act="close">Close</button>
          <button class="btn primary" data-act="download">${IC.down}${X.fmt === "docx" ? "Download .docx" : X.fmt === "pdf" ? "Download PDF" : X.fmt === "md" ? "Download .md" : "Download .txt"}</button></div>
      </div>
    </section>`;
    $("#exText", ov).value = r.text || "";
    ov.hidden = false;
  }
  function flushText() {
    if (!X.saveTimer) return;
    clearTimeout(X.saveTimer); X.saveTimer = null;
    const t = $("#exText");
    if (t && X.open) { X.res.text = t.value; X.res.edited = true; call("ex_save_text", X.open, t.value); }
  }
  function savedToast(r) {
    if (!r.ok) { toast(r.error || "Couldn't save that", 5000); return; }
    const t = $("#toast");
    t.innerHTML = `<span class="dot e"></span>Saved ${esc(r.name)} <button class="linkbtn" id="exShow">Show in folder</button>`;
    t.hidden = false;
    $("#exShow").onclick = () => call("ex_show", r.path);
    clearTimeout(window.__exToast);
    window.__exToast = setTimeout(() => (t.hidden = true), 6000);
  }

  /* ------------------------------------------------------------ languages pop-up */
  async function openLangs() {
    X.langsOpen = true; X.pick = new Set(X.langs); X.pickAuto = X.auto; X.query = "";
    renderLangs();
    if (!X.all) {
      const r = await call("ex_languages");
      X.all = r.ok ? r.languages : [];
      if (!r.ok) toast(r.error || "Couldn't load the list of languages", 4000);
      if (X.langsOpen) renderLangs(true);
    }
  }
  const mb = (n) => (n ? `${(n / 1048576).toFixed(n > 10485760 ? 0 : 1)} MB` : "");
  function renderLangs(keepFocus) {
    const ov = $("#exLangOverlay");
    const q = X.query.trim().toLowerCase();
    const items = (X.all || []).filter((l) => !q || l.name.toLowerCase().includes(q) || l.code.includes(q));
    const rows = X.all == null ? `<div class="empty">Loading the list…</div>` : items.length ? items.map((l) => {
      const on = X.pick.has(l.code);
      const state = l.installed ? "On this PC" : `${on ? "Downloads when first used" : "Download"}${l.size ? " · " + mb(l.size) : ""}`;
      return `<button class="ex-lang" role="checkbox" aria-checked="${on}" data-lang="${l.code}"><span class="ex-box" aria-hidden="true">${IC.tick}</span><span class="n">${esc(l.name)}</span><span class="s${l.installed ? "" : on ? " on" : " off"}">${state}</span></button>`;
    }).join("") : `<div class="empty">No language matches "${esc(X.query)}".</div>`;
    if (keepFocus && !ov.hidden) { $("#exLangList", ov).innerHTML = rows; $("#exLangCount", ov).textContent = `${X.pick.size} chosen`; return; }
    ov.innerHTML = `<section class="dialog narrow form-look" role="dialog" aria-modal="true" aria-labelledby="exl-h">
      <div class="f-head"><div><h2 id="exl-h">Languages to read</h2><div class="sub">Tick every language your images might have. Over 100 are available; each is downloaded once, the first time it's used.</div></div>
        <button class="close" data-act="lclose" aria-label="Close">${IC.x}</button></div>
      <label class="f-field"><span class="f-label">Find a language <span id="exLangCount" class="ex-note">${X.pick.size} chosen</span></span>
        <input class="text-in" id="exLangQ" value="${esc(X.query)}" placeholder="e.g. Hindi, Arabic, Japanese" spellcheck="false"></label>
      <div class="ex-langs" id="exLangList">${rows}</div>
      <button class="switch-row" role="switch" aria-checked="${X.pickAuto}" data-act="auto"><span class="switch" aria-hidden="true"></span>
        <span class="sw-t"><span>Spot the writing system by itself</span><small>Turns sideways or upside-down pages upright first, and tells you if the writing needs another language</small></span></button>
      <div class="dialog-foot"><button class="btn ghost" data-act="lclose">Cancel</button><button class="btn primary" data-act="lsave">Save</button></div>
    </section>`;
    ov.hidden = false;
    $("#exLangQ", ov).focus();
  }
  function closeLangs() { X.langsOpen = false; $("#exLangOverlay").hidden = true; $("#exLangOverlay").innerHTML = ""; }

  /* ------------------------------------------------------------ events */
  function wire() {
    const page = $("#page-extractor");
    $("#exDrop").addEventListener("click", async () => apply(await call("ex_pick")));
    $("#exLangBtn").addEventListener("click", openLangs);
    $("#exClear").addEventListener("click", async () => apply(await call("ex_clear")));
    $("#exInstall").addEventListener("click", () => {
      navigate("settings");
      const b = document.querySelector('[data-update="tesseract"]');
      if (b && !b.disabled) b.click(); else toast("Find Tesseract under Tools & updates", 4000);
    });
    page.addEventListener("click", async (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      if (b.dataset.open) openResult(b.dataset.open);
      else if (b.dataset.copy) {
        const r = await call("ex_copy", b.dataset.copy, null);
        if (!r.ok && r.text) { try { await navigator.clipboard.writeText(r.text); r.ok = true; } catch (_) { /* ignore */ } }
        if (r.ok || r.text) { X.copied = b.dataset.copy; renderList(); setTimeout(() => { X.copied = ""; renderList(); }, 1600); }
        else toast(r.error || "Couldn't copy", 4000);
      } else if (b.dataset.cancel) apply(await call("ex_cancel", b.dataset.cancel));
      else if (b.dataset.again) apply(await call("ex_again", b.dataset.again));
      else if (b.dataset.remove) apply(await call("ex_remove", b.dataset.remove));
    });

    // a picture pasted anywhere while the Extractor is open
    document.addEventListener("paste", (e) => {
      if (S.page !== "extractor" || !$("#exOverlay").hidden || !$("#exLangOverlay").hidden) return;
      const items = [...(e.clipboardData ? e.clipboardData.items : [])].filter((i) => i.type.startsWith("image/"));
      if (!items.length) return;
      e.preventDefault();
      items.forEach((it, n) => {
        const f = it.getAsFile();
        if (!f) return;
        const rd = new FileReader();
        rd.onload = async () => {
          const ext = (f.type.split("/")[1] || "png").replace("jpeg", "jpg");
          const stamp = new Date().toLocaleString([], { dateStyle: "medium", timeStyle: "short" }).replace(/[\\/:*?"<>|]/g, ".");
          const r = await call("ex_paste", `Pasted ${stamp}${n ? " " + (n + 1) : ""}.${ext}`, rd.result);
          if (r.ok) apply(r); else toast(r.error || "Couldn't read the pasted picture", 5000);
        };
        rd.readAsDataURL(f);
      });
    });
    let depth = 0;
    document.addEventListener("dragenter", (e) => { if (S.page === "extractor" && e.dataTransfer && [...e.dataTransfer.types].includes("Files")) { depth++; $("#exDrop").classList.add("over"); } });
    document.addEventListener("dragleave", () => { if (S.page === "extractor" && --depth <= 0) { depth = 0; $("#exDrop").classList.remove("over"); } });
    document.addEventListener("drop", () => { depth = 0; $("#exDrop").classList.remove("over"); });

    const ov = $("#exOverlay");
    ov.addEventListener("click", async (e) => {
      if (e.target === ov) return closeResult();
      const b = e.target.closest("button");
      if (!b) return;
      if (b.dataset.tab) { flushText(); X.tab = b.dataset.tab; renderResult(); return; }
      if (b.dataset.fmt) { flushText(); X.fmt = b.dataset.fmt; renderResult(); return; }
      if (b.dataset.savepic) { savedToast(await call("ex_save_pictures", X.open, [b.dataset.savepic], false)); return; }
      switch (b.dataset.act) {
        case "close": closeResult(); break;
        case "boxes": X.boxes = !X.boxes; b.setAttribute("aria-checked", X.boxes); $(".ex-prev svg", ov).hidden = !X.boxes; break;
        case "zip": savedToast(await call("ex_save_pictures", X.open, X.res.pictures.map((p) => p.file), true)); break;
        case "copy": {
          const text = $("#exText", ov).value;
          const r = await call("ex_copy", X.open, text);
          if (!r.ok) { try { await navigator.clipboard.writeText(text); r.ok = true; } catch (_) { /* ignore */ } }
          $("#exCopyLbl", ov).textContent = r.ok ? "Copied" : "Couldn't copy";
          setTimeout(() => { const l = $("#exCopyLbl"); if (l) l.textContent = "Copy text"; }, 1600);
          break;
        }
        case "reset": {
          clearTimeout(X.saveTimer); X.saveTimer = null;
          const r = await call("ex_reset_text", X.open);
          if (r.ok) { X.res = r.result; renderResult(); }
          break;
        }
        case "download": {
          flushText();
          b.disabled = true;
          const r = await call("ex_download", X.open, X.fmt, null);
          b.disabled = false;
          savedToast(r);
          break;
        }
      }
    });
    ov.addEventListener("input", (e) => {
      if (e.target.id !== "exText") return;
      clearTimeout(X.saveTimer);
      X.saveTimer = setTimeout(flushText, 600);
    });
    const lov = $("#exLangOverlay");
    lov.addEventListener("input", (e) => { if (e.target.id === "exLangQ") { X.query = e.target.value; renderLangs(true); } });
    lov.addEventListener("click", async (e) => {
      if (e.target === lov) return closeLangs();
      const b = e.target.closest("button");
      if (!b) return;
      if (b.dataset.lang) {
        const c = b.dataset.lang;
        if (X.pick.has(c)) { if (X.pick.size > 1) X.pick.delete(c); else { toast("Keep at least one language", 2600); return; } }
        else if (X.pick.size >= 12) { toast("Up to 12 languages at once", 2600); return; }
        else X.pick.add(c);
        renderLangs(true);
        return;
      }
      switch (b.dataset.act) {
        case "lclose": closeLangs(); break;
        case "auto": X.pickAuto = !X.pickAuto; b.setAttribute("aria-checked", X.pickAuto); break;
        case "lsave": {
          const r = await call("ex_set_languages", [...X.pick], X.pickAuto);
          if (r.ok) { apply(r); closeLangs(); toast("Languages saved. They're used for the next images you read.", 3200); }
          else toast(r.error || "Couldn't save", 4000);
          break;
        }
      }
    });
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      if (!lov.hidden) { e.preventDefault(); closeLangs(); }
      else if (!ov.hidden) { e.preventDefault(); closeResult(); }
    });
  }

  wire();
  return {
    async show() { if (S.api) apply(await call("ex_state")); },
    onJobs(jobs) {
      const before = new Map(X.jobs.map((j) => [j.id, j.state]));
      X.jobs = jobs; renderList();
      jobs.forEach((j) => {
        if (j.state === "done" && before.get(j.id) && before.get(j.id) !== "done" && S.page === "extractor") toast(`${j.name} is ready`, 2600);
      });
    },
    _state: X,
  };
})();
window.EX = EX;
