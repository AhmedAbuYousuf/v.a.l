/* V.A.L web UI. Talks to Python through window.pywebview.api (see val/app/api.py). */
"use strict";

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const ICON = {
  tick: '<svg class="tick" aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#CDB8FA" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
  check: '<svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#1A1130" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
  down: '<svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/></svg>',
  up: '<svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 15l6-6 6 6"/></svg>',
  x: '<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>',
  dl: '<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v11m0 0l-4.5-4.5M12 15l4.5-4.5"/><path d="M5 20h14"/></svg>',
  scissors: '<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><circle cx="6" cy="6" r="2.5"/><circle cx="6" cy="18" r="2.5"/><path d="M8 7.5L20 17M8 16.5L20 7"/></svg>',
  models: '<svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="4" width="16" height="6" rx="2"/><rect x="4" y="14" width="16" height="6" rx="2"/><path d="M8 7h.01M8 17h.01"/></svg>',
};

const VIDEO_QUALITIES = [["Best available", "Highest the video has"], ["2160p", "4K"], ["1440p", "2K"], ["1080p", "Full HD"], ["720p", "HD"], ["480p", "Smaller file"]];
const AUDIO_QUALITIES = [["Best", "Highest the video has"], ["320 kbps", "Very high"], ["192 kbps", "High, smaller file"], ["128 kbps", "Smallest"]];
const VIDEO_FORMATS = [["MP4", "Plays everywhere"], ["MKV", "Keeps every stream as-is"]];
const AUDIO_FORMATS = [["MP3", "Plays everywhere"], ["M4A", "AAC, good for Apple devices"], ["Opus", "Smallest for its quality"], ["Original", "No conversion"]];
const TOOL_NAMES = { ytdlp: ["yt-dlp", "Downloads the videos. YouTube changes often break it, so update it regularly."], deno: ["Deno", "JavaScript runtime yt-dlp needs to solve YouTube's challenges."], ffmpeg: ["ffmpeg", "Merges video and audio, converts formats, cuts clips."], whisper: ["Whisper", "faster-whisper. Transcribes speech offline."] };

const S = {
  api: null, info: null, url: "",
  mode: "Video", vq: "Best available", vf: "MP4", aq: "Best", af: "MP3",
  subs: false, meta: true, transcribe: false,
  clip: { from: "", to: "" }, selected: new Set(), openMenu: null,
  settings: {}, models: [], tools: {}, logSeq: 0, expanded: new Set(), showError: new Set(),
  modelsOpen: false, busy: false, activity: {}, lastAct: "{}", modelDl: {},
};

/* ------------------------------------------------------------------ helpers */
function fmtDur(sec) {
  if (sec == null || isNaN(sec)) return "";
  sec = Math.round(sec);
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
}
function parseTime(t) {
  t = (t || "").trim();
  if (!t) return null;
  if (!/^\d+(:\d{1,2}){0,2}(\.\d+)?$/.test(t)) return NaN;
  return t.split(":").reduce((acc, p) => acc * 60 + parseFloat(p), 0);
}
let toastTimer = null;
function toast(msg, ms = 2600) {
  const t = $("#toast");
  t.innerHTML = `<span class="dot e"></span>${esc(msg)}`;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), ms);
}
function showError(el, msg) { el.textContent = msg || ""; el.hidden = !msg; }
async function call(name, ...args) {
  try { return await S.api[name](...args); }
  catch (e) { console.error(name, e); return { ok: false, error: String(e && e.message || e) }; }
}
function bgImg(url) { return url ? `background-image:url('${esc(url)}')` : ""; }

/* ------------------------------------------------------------------ navigation */
function navigate(page) {
  $$(".rail-btn[data-page]").forEach((b) => {
    const on = b.dataset.page === page;
    b.classList.toggle("active", on);
    on ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current");
  });
  ["downloader", "splitter", "settings"].forEach((p) => ($(`#page-${p}`).hidden = page !== p));
  if (page === "downloader" && S.jobsData) renderQueue(S.jobsData);
  if (page === "splitter" && SP.jobs) renderSplits(SP.jobs);
  if (page === "settings") renderSettings();
}

/* ------------------------------------------------------------------ look up */
async function lookUp() {
  const url = $("#url").value.trim();
  showError($("#lookupError"), "");
  if (!url) { $("#url").focus(); return; }
  const btn = $("#lookupBtn");
  btn.disabled = true;
  btn.innerHTML = '<span class="spin"></span>Looking up';
  const res = await call("look_up", url);
  btn.disabled = false;
  btn.textContent = "Look up";
  if (!res.ok) { showError($("#lookupError"), res.error || "Couldn't look up that link."); return; }
  S.info = res.info; S.url = url;
  S.clip = { from: "", to: "" };
  S.selected = new Set((S.info.entries || []).map((e) => e.index));
  openLookup();
}

function openLookup() {
  const i = S.info;
  const len = i.is_playlist ? `${i.count} videos` : fmtDur(i.duration);
  const meta = [i.uploader, i.is_playlist ? `${i.count} videos` : fmtDur(i.duration),
    i.is_playlist && i.total_duration ? `${fmtDur(i.total_duration)} total` : ""].filter(Boolean);
  $("#infoBlock").innerHTML = `
    <div class="cover ${i.is_playlist ? "stack" : ""}" style="${bgImg(i.thumbnail)}" role="img" aria-label="Thumbnail">
      ${len ? `<span class="len">${esc(len)}</span>` : ""}
    </div>
    <div class="info-text">
      ${i.is_playlist ? '<span class="badge">Playlist</span>' : ""}
      <div class="info-title">${esc(i.title)}</div>
      <div style="color:var(--muted)">${meta.map(esc).join(" · ")}</div>
    </div>`;
  $("#playlistBlock").hidden = !i.is_playlist;
  if (i.is_playlist) renderVideoList();
  showError($("#dlError"), "");
  renderControls();
  $("#lookupOverlay").hidden = false;
}

function closeLookup() { $("#lookupOverlay").hidden = true; S.openMenu = null; }

function renderVideoList() {
  const entries = S.info.entries || [];
  $("#selCount").textContent = `${S.selected.size} of ${entries.length} selected`;
  $("#vlist").innerHTML = entries.map((e) => {
    const on = S.selected.has(e.index);
    return `<div class="vrow ${on ? "on" : ""}">
      <button class="check" role="checkbox" aria-checked="${on}" aria-label="Include video ${e.index}" data-idx="${e.index}">${ICON.check}</button>
      <span class="n">${e.index}</span>
      <span class="vt" style="${bgImg(e.thumbnail)}" aria-hidden="true"></span>
      <span class="t" title="${esc(e.title)}">${esc(e.title)}</span>
      <span class="l">${esc(fmtDur(e.duration))}</span>
    </div>`;
  }).join("");
}

function selectField(key, label, value, options) {
  const open = S.openMenu === key;
  return `<div class="field">
    <span id="lbl-${key}">${esc(label)}</span>
    <button class="select ${open ? "open" : ""}" data-menu="${key}" aria-haspopup="listbox" aria-expanded="${open}" aria-labelledby="lbl-${key}">
      <span class="v">${esc(value)}</span>${open ? ICON.up : ICON.down}
    </button>
    <div class="menu" role="listbox" aria-labelledby="lbl-${key}" ${open ? "" : "hidden"}>
      ${options.map(([v, hint]) => `<button class="opt ${v === value ? "on" : ""}" role="option" aria-selected="${v === value}" data-key="${key}" data-value="${esc(v)}">
        <span>${esc(v)}<small>${esc(hint)}</small></span>${ICON.tick}</button>`).join("")}
    </div>
  </div>`;
}

function renderControls() {
  const video = S.mode === "Video";
  const isPl = S.info && S.info.is_playlist;
  const clipSet = S.clip.from || S.clip.to;
  let html = selectField("mode", "What to save", S.mode, [["Video", "Picture and sound"], ["Audio only", "Just the sound"]]);
  let vqs = VIDEO_QUALITIES;
  const top = !isPl && S.info && S.info.heights && S.info.heights.length ? Math.max(...S.info.heights) : 0;
  if (top) {
    vqs = VIDEO_QUALITIES.filter(([v]) => v === "Best available" || parseInt(v, 10) <= top);
    vqs = vqs.map(([v, h]) => (v === "Best available" ? [v, `Up to ${top}p here`] : [v, h]));
    if (!vqs.some(([v]) => v === S.vq)) S.vq = "Best available";
  }
  html += video ? selectField("vq", "Video quality", S.vq, vqs) : selectField("aq", "Audio quality", S.aq, AUDIO_QUALITIES);
  html += video ? selectField("vf", "Format", S.vf, VIDEO_FORMATS) : selectField("af", "Format", S.af, AUDIO_FORMATS);
  if (!isPl) {
    html += `<div class="field"><span>Part of it</span>
      <button class="select ${clipSet ? "set" : ""}" id="clipBtn">${ICON.scissors}<span class="v">${clipSet ? esc(`${S.clip.from || "0:00"} – ${S.clip.to || "end"}`) : "Clip"}</span></button></div>`;
  }
  $("#controls").innerHTML = html;

  const model = S.settings.whisper_model || "small";
  const haveModel = S.models.some((m) => m.downloaded && m.name === model);
  const toggles = [
    ["subs", "Subtitles", S.settings.sub_langs || "en"],
    ["meta", "Title, thumbnail & chapters", ""],
    ["transcribe", "Transcribe", haveModel ? `Whisper · ${model}` : "needs a Whisper model"],
  ];
  const count = S.selected.size;
  const q = video ? S.vq : S.aq, f = video ? S.vf : S.af;
  const label = isPl
    ? (count ? `Download ${count} ${count === 1 ? "video" : "videos"} · ${f}` : "Select videos to download")
    : `Download ${q.startsWith("Best") ? "" : q + " "}${f}${clipSet ? " clip" : ""}`;
  $("#toggles").innerHTML = toggles.map(([k, t, hint]) => `
    <button class="toggle" role="switch" aria-checked="${!!S[k]}" data-toggle="${k}"><span class="dot"></span>${esc(t)}${hint ? ` <span class="hint">${esc(hint)}</span>` : ""}</button>`).join("")
    + `<span style="flex:1"></span><button class="btn primary big" id="dlBtn" ${isPl && !count ? "disabled" : ""}>${ICON.dl}${esc(label)}</button>`;
}

async function startDownload() {
  const video = S.mode === "Video";
  const req = {
    url: S.url, mode: S.mode,
    quality: video ? S.vq : S.aq, format: video ? S.vf : S.af,
    clip_start: S.clip.from, clip_end: S.clip.to,
    subs: S.subs, meta: S.meta, transcribe: S.transcribe,
    selected: S.info.is_playlist ? [...S.selected] : null,
  };
  const btn = $("#dlBtn");
  btn.disabled = true;
  const res = await call("start_download", req);
  btn.disabled = false;
  if (!res.ok) { showError($("#dlError"), res.error); return; }
  closeLookup();
  $("#url").value = "";
  toast("Added to the queue");
  poll();
}

/* ------------------------------------------------------------------ clip */
function openClip() {
  $("#clipFrom").value = S.clip.from;
  $("#clipTo").value = S.clip.to;
  const d = S.info.duration || 0;
  $("#tickMid").textContent = d ? fmtDur(d / 2) : "";
  $("#tickEnd").textContent = d ? fmtDur(d) : "end";
  $("#timeline").style.backgroundImage = S.info.thumbnail ? `linear-gradient(rgba(11,9,18,.35),rgba(11,9,18,.35)), url('${S.info.thumbnail}')` : "";
  showError($("#clipError"), "");
  drawClip();
  $("#clipOverlay").hidden = false;
  $("#clipFrom").focus();
}
function drawClip() {
  const d = S.info.duration || 0;
  let a = parseTime($("#clipFrom").value), b = parseTime($("#clipTo").value);
  a = a == null || isNaN(a) ? 0 : a;
  b = b == null || isNaN(b) ? d : b;
  const pa = d ? Math.max(0, Math.min(100, (a / d) * 100)) : 0;
  const pb = d ? Math.max(pa, Math.min(100, (b / d) * 100)) : 100;
  $("#shadeL").style.cssText = `left:0;width:${pa}%`;
  $("#selBox").style.cssText = `left:${pa}%;width:${pb - pa}%`;
  $("#shadeR").style.cssText = `left:${pb}%;right:0`;
  $("#clipLen").textContent = b > a ? `${fmtDur(b - a)} long` : "";
}
function saveClip() {
  const from = $("#clipFrom").value.trim(), to = $("#clipTo").value.trim();
  const a = parseTime(from), b = parseTime(to), d = S.info.duration || Infinity;
  if (Number.isNaN(a) || Number.isNaN(b)) return showError($("#clipError"), "Use seconds or m:ss / h:mm:ss, e.g. 1:30.");
  if (a != null && b != null && b <= a) return showError($("#clipError"), "The end must be after the start.");
  if ((a != null && a >= d) || (b != null && b > d + 1)) return showError($("#clipError"), `The video is only ${fmtDur(d)} long.`);
  S.clip = { from, to };
  $("#clipOverlay").hidden = true;
  renderControls();
}

/* ------------------------------------------------------------------ queue */
function stateClass(j) {
  return { running: "running", processing: "running", transcribing: "running", queued: "", done: "done", failed: "failed", cancelled: "" }[j.state] || "";
}
/* Keyed list rendering. Each row keeps its element between updates: when only its
   numbers change (progress, speed, item states) the existing element is patched;
   it is rebuilt only when its structure changes (state, buttons, expanded…).
   Rebuilding whole lists several times a second was what made the window stutter
   and could swallow a click on a button that was being replaced. */
function renderList(container, rows, emptyHTML) {
  if (!rows.length) {
    if (container._mode !== "empty") { container.innerHTML = emptyHTML; container._mode = "empty"; container._els = new Map(); }
    return;
  }
  if (container._mode !== "rows") {
    container.innerHTML = '<div class="rows"></div>';
    container._mode = "rows";
    container._els = new Map();
  }
  const list = container.firstElementChild, els = container._els, seen = new Set();
  let prev = null;
  for (const r of rows) {
    seen.add(r.key);
    let rec = els.get(r.key);
    if (!rec || rec.shape !== r.shape) {
      const tmp = document.createElement("div");
      tmp.innerHTML = r.html().trim();
      const el = tmp.firstElementChild;
      if (rec) rec.el.replaceWith(el);
      rec = { el, shape: r.shape, sig: null };
      els.set(r.key, rec);
    }
    if (rec.sig !== r.sig) { r.patch(rec.el); rec.sig = r.sig; }
    const want = prev ? prev.nextElementSibling : list.firstElementChild;
    if (want !== rec.el) list.insertBefore(rec.el, want);
    prev = rec.el;
  }
  for (const [k, rec] of els) if (!seen.has(k)) { rec.el.remove(); els.delete(k); }
}

const LIVE = ["running", "processing", "transcribing"];
const ITEM_TEXT = { waiting: "Waiting", downloading: "Downloading", done: "Done", failed: "Failed" };
const ITEM_DOT = { done: "e", failed: "c", downloading: "w" };

function jobView(j) {
  const live = LIVE.includes(j.state);
  let status = j.state_text;
  if (j.is_playlist && live) status = j.item || status;
  let meta = j.detail || "";
  if (live && j.fraction != null && j.state === "running") meta = `${Math.round(j.fraction * 100)}%${meta ? " · " + meta : ""}`;
  if (j.is_playlist) {
    const parts = [`${j.done_count} of ${j.items.length} done`];
    if (j.failed_count) parts.push(`${j.failed_count} failed`);
    meta = parts.join(" · ") + (meta && live ? " · " + meta : "");
  }
  return { live, status, meta, open: S.expanded.has(j.id) };
}

function renderQueue(jobs) {
  S.jobsData = jobs;
  const active = jobs.filter((j) => j.state === "queued" || LIVE.includes(j.state)).length;
  $("#queueChip").hidden = !active;
  $("#queueCount").textContent = `${active} in queue`;
  if ($("#page-downloader").hidden) return;           // drawn when the page is opened
  renderList($("#queue"), jobs.map((j) => {
    const v = jobView(j);
    const showErr = S.showError.has(j.id) && !!j.error;
    return {
      key: j.id,
      shape: JSON.stringify([j.state, j.is_playlist, v.open, showErr, j.has_files, j.title, j.label, j.thumbnail, j.items.length]),
      sig: JSON.stringify([v.status, j.fraction, v.meta, v.open ? j.items.map((i) => i.state).join() : ""]),
      html: () => {
        const actions = [];
        if (j.is_playlist) actions.push(`<button class="btn small" data-expand="${j.id}" aria-expanded="${v.open}">${v.open ? "Hide videos" : "Show videos"}${v.open ? ICON.up : ICON.down}</button>`);
        if (j.has_files) actions.push(`<button class="btn green" data-show="${j.id}">Show file</button>`);
        if (j.state === "failed") actions.push(`<button class="btn red" data-why="${j.id}">Why did it fail?</button>`);
        if (j.state === "queued" || v.live) actions.push(`<button class="btn red icon" data-cancel="${j.id}" aria-label="Cancel">${ICON.x}</button>`);
        const chip = { done: "e", failed: "c", cancelled: "", queued: "" }[j.state] ?? "w";
        const items = j.is_playlist && v.open ? `<div class="job-items">${j.items.map((it) => `
          <div class="job-item"><span class="dot"></span><span class="n">${it.index}</span><span class="t">${esc(it.title)}</span><span class="s"></span></div>`).join("")}</div>` : "";
        return `<div class="job ${stateClass(j)}">
          <div class="job-row">
            <div class="thumb" style="${bgImg(j.thumbnail)}" aria-hidden="true"></div>
            <div class="job-main">
              <div class="job-title"><b title="${esc(j.title)}">${esc(j.title)}${j.label ? " · " + esc(j.label) : ""}</b><span class="chip ${chip}" data-f="status"></span></div>
              ${v.live ? '<div class="bar" data-f="bar"><i></i></div>' : ""}
              <div class="job-meta" data-f="meta"></div>
            </div>
            ${actions.join("")}
          </div>${items}${showErr ? `<div class="error" style="margin:0 12px 12px">${esc(j.error)}</div>` : ""}</div>`;
      },
      patch: (el) => {
        $('[data-f="status"]', el).textContent = v.status;
        const meta = $('[data-f="meta"]', el);
        meta.textContent = v.meta;
        meta.hidden = !v.meta;
        const bar = $('[data-f="bar"]', el);
        if (bar) {
          bar.classList.toggle("busy", j.fraction == null);
          bar.firstElementChild.style.setProperty("--p", (j.fraction || 0).toFixed(3));
        }
        if (j.is_playlist && v.open) {
          const rows = el.querySelectorAll(".job-item");
          j.items.forEach((it, i) => {
            const row = rows[i];
            if (!row || row.dataset.state === it.state) return;
            row.dataset.state = it.state;
            row.firstElementChild.className = `dot ${ITEM_DOT[it.state] || ""}`;
            const st = row.lastElementChild;
            st.className = `s ${it.state}`;
            st.textContent = ITEM_TEXT[it.state] || it.state;
          });
        }
      },
    };
  }), '<div class="empty">Nothing here yet. Paste a link above and press Look up.</div>');
}

/* ------------------------------------------------------------------ settings */
function renderSettings() {
  const st = S.settings;
  $("#dlPath").textContent = st.download_dir || "";
  $("#subSwitch").setAttribute("aria-checked", String(!!st.subfolder_per_module));
  $("#liteSwitch").setAttribute("aria-checked", String(!!st.reduce_effects));
  if (document.activeElement !== $("#subLangs")) $("#subLangs").value = st.sub_langs || "en";
  $("#checkedText").textContent = st.last_checked ? `Last checked ${new Date(st.last_checked).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}` : "Never checked";
  renderTools();
}

function renderTools() {
  const anyBusy = Object.keys(S.activity).length > 0;
  const rows = Object.keys(TOOL_NAMES).map((key) => {
    const r = S.tools[key];
    const [name, desc] = TOOL_NAMES[key];
    const status = r ? r.status : "not_checked";
    const chip = { up_to_date: "e", update_available: "w", not_installed: "c", error: "c" }[status] || "";
    const act = S.activity[key];
    let action = "";
    if (act && act.cancel) {
      action = `<button class="btn red" data-cancel-act="${act.cancel}">${ICON.x}Cancel</button>`;
    } else if (act) {
      action = `<button class="btn" disabled>${act.text === "Installing…" ? "Installing" : "Working"}</button>`;
    } else if (r && ["update_available", "not_installed", "custom_build"].includes(status)) {
      action = r.can_update
        ? `<button class="btn ${status === "not_installed" ? "red" : "primary"}" data-update="${key}" ${anyBusy ? "disabled" : ""}>${status === "not_installed" ? "Install" : "Update"}</button>`
        : `<button class="btn" disabled title="${esc(r.why_not)}">Update</button>`;
    } else {
      action = `<button class="btn" disabled>${r ? "Up to date" : "Not checked"}</button>`;
    }

    let extra = "";
    if (key === "ytdlp") {
      const ch = S.settings.ytdlp_channel || "stable";
      extra = `<div class="segment sm" role="group" aria-label="yt-dlp release channel" title="Nightly gets YouTube fixes days sooner, but is less tested.">
        <button data-channel="stable" aria-pressed="${ch === "stable"}" ${anyBusy ? "disabled" : ""}>Stable</button>
        <button data-channel="nightly" aria-pressed="${ch === "nightly"}" ${anyBusy ? "disabled" : ""}>Nightly</button></div>`;
    }
    if (key === "whisper") {
      const have = S.models.filter((m) => m.downloaded).length;
      const using = S.models.find((m) => m.downloaded && m.name === S.settings.whisper_model);
      extra = `<div class="models-wrap">
        <button class="mini-select" id="modelsBtn" aria-haspopup="menu" aria-expanded="${S.modelsOpen}">${ICON.models}${esc(using ? using.name : "No model")} · ${have} on PC${S.modelsOpen ? ICON.up : ICON.down}</button>
        <div class="models-menu" role="menu" aria-label="Whisper models" ${S.modelsOpen ? "" : "hidden"}>
          <div style="padding:8px 10px 10px;display:flex;justify-content:space-between;align-items:baseline"><b style="font-family:var(--display)">Whisper models</b><button class="btn small ghost" id="openModels" style="border:0;color:var(--wisteria-text)">Open folder</button></div>
          ${S.models.map((m) => {
            const inUse = m.downloaded && m.name === S.settings.whisper_model;
            return `<div class="mrow" role="menuitem">
              <span class="dot ${m.downloaded ? "e" : ""}"></span>
              <div class="mt"><b>${esc(m.name)}</b> <span style="font-size:12px;color:var(--muted)">· ${esc(m.downloaded ? m.on_disk : m.size)}</span>
                <small>${esc(m.notes)}</small>
                ${S.modelDl.name === m.name && S.modelDl.error ? `<small style="color:var(--crimson-text)">Download failed: ${esc(S.modelDl.error)}</small>` : ""}
                ${m.downloaded ? (inUse ? '<span class="use">Used for transcripts</span>' : `<button class="btn small ghost" data-use="${esc(m.name)}" style="min-height:28px;padding:0;border:0;color:var(--wisteria-text)">Use for transcripts</button>`) : ""}</div>
              ${modelAction(m, anyBusy)}
            </div>`;
          }).join("")}
        </div></div>`;
    }

    const state = act
      ? `<div class="actbox ${act.text === "Waiting to check" ? "waiting" : ""}" role="status" aria-live="polite">
           <div class="txt"><span class="ring" aria-hidden="true"></span><span>${esc(act.text)}</span></div>
           <div class="bar ${act.frac == null ? "busy" : ""}"><i style="--p:${(act.frac || 0).toFixed(3)}"></i></div></div>`
      : `<div class="vers"><div><small>Installed</small><b title="${esc((r && r.installed) || "")}">${esc((r && r.installed) || "—")}</b></div><div><small>Latest</small><b title="${esc((r && r.latest) || "")}">${esc((r && r.latest) || "—")}</b></div></div>`;
    const msg = r && r.message ? `<div class="sub">${esc(r.message)}</div>` : "";
    const why = r && !r.can_update && ["update_available", "not_installed"].includes(status) ? `<div class="sub">${esc(r.why_not)}</div>` : "";
    return `<div class="tool">
      <div class="tool-ic ${status}">${esc(name[0].toUpperCase())}</div>
      <div class="tool-main">
        <div class="name-line"><span class="name">${esc(name)}</span><span class="chip ${chip}">${esc(r ? r.status_text : "Not checked")}</span>${extra}</div>
        <div class="sub">${esc(desc)}</div>${msg}${why}
      </div>
      <div class="tool-state">${state}</div>
      <div class="tool-actions">${action}</div>
    </div>`;
  });
  $("#toolRows").innerHTML = rows.join("");
  $("#checkBtn").disabled = anyBusy;
  renderStatusDot();
}

function modelAction(m, anyBusy) {
  const dl = S.modelDl;
  if (dl.active && dl.name === m.name) {
    const pct = Math.round((dl.frac || 0) * 100);
    return `<div style="display:flex;gap:6px;align-items:center">
      <div class="model-prog" role="status" aria-label="Downloading ${esc(m.name)}: ${pct}%">
        <span>${pct ? pct + "%" : "Starting…"}</span><div class="bar"><i style="--p:${pct / 100}"></i></div></div>
      <button class="btn small red icon" data-cancel-act="model" aria-label="Cancel download" title="Cancel download" style="width:32px;min-height:32px">${ICON.x}</button></div>`;
  }
  const failed = dl.error && dl.name === m.name && !m.downloaded;
  const label = m.downloaded ? "Delete" : failed ? "Try again" : "Download";
  return `<button class="btn small ${m.downloaded ? "red" : ""}" data-model="${esc(m.name)}" data-has="${m.downloaded}" style="min-width:92px" ${anyBusy || dl.active ? "disabled" : ""}>${label}</button>`;
}

function renderStatusDot() {
  const rs = Object.values(S.tools);
  const dot = $("#statusDot");
  let cls = "", text = "Tools not checked yet";
  if (rs.length) {
    if (rs.some((r) => ["not_installed", "error"].includes(r.status))) { cls = "bad"; text = "A tool is missing. See Settings"; }
    else if (rs.some((r) => r.status === "update_available")) { cls = "update"; text = "An update is available"; }
    else { cls = "ok"; text = "Tools ready"; }
  }
  dot.className = "status-dot " + cls;
  dot.title = text;
  dot.setAttribute("aria-label", text);
}

async function checkTools() {
  $("#checkBtn").disabled = true;
  const res = await call("check_tools");
  if (res.ok) { S.tools = res.tools; S.settings = res.settings; }
  else toast(res.error || "Couldn't check");
  S.activity = {}; S.lastAct = "{}";
  renderSettings();
}

/* ------------------------------------------------------------------ polling */
/* Polling adapts to what's happening: every 0.4 s while something is downloading,
   splitting or updating, every 1.5 s when idle, every 5 s while V.A.L is minimised.
   A new request is never sent while the previous one is still waiting. */
const POLL = { timer: null, inflight: false, busy: false };
function isBusy(res) {
  const jobs = res.jobs || [], splits = res.splits || [];
  return jobs.some((j) => j.state === "queued" || LIVE.includes(j.state))
    || splits.some((j) => j.state === "queued" || j.state === "running")
    || Object.keys(res.activity || {}).length > 0 || !!(res.model_dl && res.model_dl.active);
}
function schedulePoll(ms) {
  clearTimeout(POLL.timer);
  POLL.timer = setTimeout(pollLoop, ms);
}
async function pollLoop() {
  await poll();
  schedulePoll(document.hidden ? 5000 : POLL.busy ? 400 : 1500);
}
async function poll() {
  if (POLL.inflight) { POLL.again = true; return; }    // ask again as soon as the current one returns
  POLL.inflight = true;
  let res;
  try { res = await call("poll", S.logSeq); } finally {
    POLL.inflight = false;
    if (POLL.again) { POLL.again = false; schedulePoll(0); }
  }
  if (!res || !res.jobs) return;
  const wasBusy = POLL.busy;
  POLL.busy = isBusy(res);
  if (POLL.busy && !wasBusy) schedulePoll(400);
  renderQueue(res.jobs);
  renderSplits(res.splits || []);
  if (res.dropped) handleVideoResult(res.dropped);
  if (res.log.length) {
    res.log.forEach((l) => console.log(`[V.A.L ${l.time}] ${l.text}`));   // visible with python main.py --debug
    S.logSeq = res.log[res.log.length - 1].seq;
  }
  const act = JSON.stringify([res.activity || {}, res.model_dl || {}]);
  const toolsJson = JSON.stringify(res.tools || {});
  if (act !== S.lastAct || toolsJson !== S.lastTools) {
    S.lastAct = act; S.lastTools = toolsJson;
    S.activity = res.activity || {}; S.modelDl = res.model_dl || {};
    if (res.tools) S.tools = res.tools;
    if (!$("#page-settings").hidden) renderTools(); else renderStatusDot();
  }
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) schedulePoll(0); });

/* ------------------------------------------------------------------ events */
function wireTips() {
  // Hover labels live in their own top-level layer, so no panel can cover them.
  const tip = $("#tip");
  $$("[data-tip]").forEach((el) => {
    el.addEventListener("mouseenter", () => {
      const r = el.getBoundingClientRect();
      tip.textContent = el.dataset.tip;
      tip.style.left = `${r.right + 10}px`;
      tip.style.top = `${r.top + r.height / 2}px`;
      tip.hidden = false;
    });
    el.addEventListener("mouseleave", () => (tip.hidden = true));
  });
}

function wire() {
  wireTips();
  wireSplitter();
  $$(".rail-btn[data-page]").forEach((b) => b.addEventListener("click", () => navigate(b.dataset.page)));
  $("#linkForm").addEventListener("submit", (e) => { e.preventDefault(); lookUp(); });
  $("#pasteBtn").addEventListener("click", async () => {
    let text = "";
    try { text = await navigator.clipboard.readText(); } catch (_) { /* fall back to Python */ }
    if (!text) text = await call("read_clipboard");
    if (text && typeof text === "string") { $("#url").value = text.trim(); lookUp(); }
    else $("#url").focus();
  });
  $("#clearBtn").addEventListener("click", async () => { await call("clear_finished"); poll(); });

  // queue buttons
  $("#queue").addEventListener("click", async (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.cancel) { await call("cancel", Number(b.dataset.cancel)); poll(); }
    else if (b.dataset.show) call("show_file", Number(b.dataset.show));
    else if (b.dataset.why) { const id = Number(b.dataset.why); S.showError.has(id) ? S.showError.delete(id) : S.showError.add(id); renderQueue(S.jobsData || []); }
    else if (b.dataset.expand) { const id = Number(b.dataset.expand); S.expanded.has(id) ? S.expanded.delete(id) : S.expanded.add(id); renderQueue(S.jobsData || []); }
  });

  // look-up dialog
  $("#lookupDialog").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.menu) { S.openMenu = S.openMenu === b.dataset.menu ? null : b.dataset.menu; renderControls(); }
    else if (b.dataset.key) {
      S[b.dataset.key] = b.dataset.value; S.openMenu = null;
      renderControls();
    } else if (b.dataset.toggle) { S[b.dataset.toggle] = !S[b.dataset.toggle]; renderControls(); }
    else if (b.id === "clipBtn") { S.openMenu = null; openClip(); }
    else if (b.id === "dlBtn") startDownload();
    else if (b.dataset.idx) {
      const i = Number(b.dataset.idx);
      S.selected.has(i) ? S.selected.delete(i) : S.selected.add(i);
      renderVideoList(); renderControls();
    } else if (b.id === "selAll") { S.selected = new Set(S.info.entries.map((x) => x.index)); renderVideoList(); renderControls(); }
    else if (b.id === "selNone") { S.selected = new Set(); renderVideoList(); renderControls(); }
  });
  document.addEventListener("click", (e) => {
    if (S.openMenu && !e.target.closest(".field")) { S.openMenu = null; renderControls(); }
    if (S.modelsOpen && !e.target.closest(".models-wrap")) { S.modelsOpen = false; renderTools(); }
    const c = e.target.closest("[data-close]");
    if (c) c.dataset.close === "clip" ? ($("#clipOverlay").hidden = true) : c.dataset.close === "split" ? closeSplit() : closeLookup();
  });
  $("#lookupOverlay").addEventListener("mousedown", (e) => { if (e.target.id === "lookupOverlay") closeLookup(); });
  $("#clipOverlay").addEventListener("mousedown", (e) => { if (e.target.id === "clipOverlay") $("#clipOverlay").hidden = true; });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (S.openMenu) { S.openMenu = null; renderControls(); }
    else if (!$("#clipOverlay").hidden) $("#clipOverlay").hidden = true;
    else if (!$("#splitOverlay").hidden) closeSplit();
    else if (!$("#lookupOverlay").hidden) closeLookup();
    else if (S.modelsOpen) { S.modelsOpen = false; renderTools(); }
  });

  // clip
  ["#clipFrom", "#clipTo"].forEach((s) => $(s).addEventListener("input", () => { showError($("#clipError"), ""); drawClip(); }));
  $("#clipSave").addEventListener("click", saveClip);
  $("#clipClear").addEventListener("click", () => { S.clip = { from: "", to: "" }; $("#clipOverlay").hidden = true; renderControls(); });
  $("#clipTo").addEventListener("keydown", (e) => { if (e.key === "Enter") saveClip(); });

  // settings
  $("#browseBtn").addEventListener("click", async () => {
    const p = await call("browse_folder");
    if (p) { const r = await call("set_setting", "download_dir", p); if (r.ok) { S.settings = r.settings; renderSettings(); toast("Download folder changed"); } }
  });
  $("#openDlBtn").addEventListener("click", () => call("open_folder", "downloads"));
  $("#liteSwitch").addEventListener("click", async () => {
    const on = !S.settings.reduce_effects;
    document.body.classList.toggle("lite", on);          // instant; saved below
    const r = await call("set_setting", "reduce_effects", on);
    if (r.ok) { S.settings = r.settings; renderSettings(); }
  });
  $("#subSwitch").addEventListener("click", async () => {
    const r = await call("set_setting", "subfolder_per_module", !S.settings.subfolder_per_module);
    if (r.ok) { S.settings = r.settings; renderSettings(); }
  });
  $("#subLangs").addEventListener("change", async (e) => {
    const v = e.target.value.replace(/\s+/g, "") || "en";
    const r = await call("set_setting", "sub_langs", v);
    if (r.ok) { S.settings = r.settings; toast("Subtitle languages saved"); }
  });
  $("#checkBtn").addEventListener("click", checkTools);
  $("#toolRows").addEventListener("click", async (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.id === "modelsBtn") { S.modelsOpen = !S.modelsOpen; renderTools(); return; }
    if (b.dataset.cancelAct) {
      b.disabled = true;
      await call(b.dataset.cancelAct === "model" ? "cancel_model" : "cancel_update");
      return;
    }
    if (b.dataset.channel) {
      if (b.dataset.channel === S.settings.ytdlp_channel) return;
      S.settings.ytdlp_channel = b.dataset.channel; renderTools();
      const r = await call("set_channel", b.dataset.channel);
      if (r.ok) S.tools = r.tools;
      renderTools();
      return;
    }
    if (b.id === "openModels") { call("open_folder", "models"); return; }
    if (b.dataset.use) {
      const r = await call("set_setting", "whisper_model", b.dataset.use);
      if (r.ok) { S.settings = r.settings; renderTools(); }
      return;
    }
    if (b.dataset.model) {
      const name = b.dataset.model;
      if (b.dataset.has === "true") {
        if (!confirm(`Delete the Whisper '${name}' model from this PC?`)) return;
        const r = await call("delete_model", name);
        S.models = r.models || S.models;
      } else {
        S.modelDl = { name, frac: 0, active: true, error: "" };
        renderTools();                                   // keep the menu open: progress shows on this row
        const r = await call("download_model", name);
        S.models = r.models || S.models;
        if (r.settings) S.settings = r.settings;
        S.modelDl = r.ok || r.cancelled ? {} : { name, active: false, error: r.error || "Download failed" };
        if (r.cancelled) toast("Download cancelled");
        S.lastAct = "";
        if (r.ok) toast(`The ${name} model is ready`, 4000);
      }
      renderTools();
      return;
    }
    if (b.dataset.update) {
      const key = b.dataset.update;
      const r = await call("update_tool", key);
      S.activity = {}; S.lastAct = "{}";
      if (r.ok) { S.tools = r.tools; toast(r.message, 4000); }
      else toast(r.cancelled ? "Update cancelled" : (r.error || "Update failed"), r.cancelled ? 2600 : 5000);
      renderTools();
    }
  });
}

/* ------------------------------------------------------------------ splitter */
const SP = { info: null, mode: "size", size: 350, save: "next", cuts: [], skip: new Set(), pos: 0, valFolder: "", last: "" };
const SIZE_CHIPS = [100, 200, 350, 500];

function fmtSize(b) { return b >= 1073741824 ? `${(b / 1073741824).toFixed(2)} GB` : `${Math.round(b / 1048576)} MB`; }
function dirOf(p) { const i = Math.max(p.lastIndexOf("\\"), p.lastIndexOf("/")); return i > 0 ? p.slice(0, i) : p; }
function stemOf(n) { const i = n.lastIndexOf("."); return i > 0 ? n.slice(0, i) : n; }

function handleVideoResult(res) {
  showError($("#splitError"), "");
  if (!res) return;
  if (!res.ok) { if (!res.cancelled) { navigate("splitter"); showError($("#splitError"), res.error || "Couldn't open that file."); } return; }
  navigate("splitter");
  openSplit(res.info);
}

function openSplit(info) {
  SP.info = info; SP.cuts = []; SP.skip = new Set(); SP.pos = 0;
  $("#splitName").textContent = info.name;
  $("#splitLen").textContent = fmtDur(info.duration);
  const meta = [fmtSize(info.size), fmtDur(info.duration)];
  if (info.height) meta.push(`${info.height}p${info.fps ? " · " + Math.round(info.fps) + " fps" : ""}`);
  if (info.vcodec) meta.push(info.vcodec.toUpperCase());
  $("#splitMeta").innerHTML = meta.map((m) => `<span>${esc(m)}</span>`).join("");
  const v = $("#pv");
  $("#pvNote").hidden = true;
  v.src = info.uri;
  showError($("#splitGoError"), "");
  renderSplit();
  $("#splitOverlay").hidden = false;
}

function closeSplit() {
  $("#splitOverlay").hidden = true;
  const v = $("#pv"); v.pause(); v.removeAttribute("src"); v.load();
}

function sizePlan() {
  const n = Math.max(1, Math.ceil(SP.info.size / (SP.size * 1048576 * 0.95)));
  const each = SP.info.duration / n;
  return { n, each, parts: Array.from({ length: n }, (_, i) => [i * each, (i + 1) * each]) };
}
function manualParts() {
  const b = [0, ...SP.cuts, SP.info.duration];
  return b.slice(0, -1).map((a, i) => [a, b[i + 1]]);
}

function renderSplit() {
  const i = SP.info;
  if (!i) return;
  $$("#splitDialog [data-mode]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.mode === SP.mode)));
  $$("#splitDialog [data-save]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.save === SP.save)));
  $("#sizePane").hidden = SP.mode !== "size";
  $("#manualPane").hidden = SP.mode !== "manual";
  const folder = SP.save === "next" ? dirOf(i.path) : SP.valFolder;
  const sep = folder.includes("/") && !folder.includes("\\") ? "/" : "\\";
  const sub = `${folder}${sep}${stemOf(i.name).replace(/[ .]+$/, "") || "Split"}`;
  $("#savePath").textContent = `${sub}${sep} · ${stemOf(i.name)} - part 01${i.ext}, part 02…`;
  $("#savePath").title = `Each video gets its own folder: ${sub}`;
  const go = $("#splitGo");

  if (SP.mode === "size") {
    const { n, each, parts } = sizePlan();
    $("#sizeChips").innerHTML = SIZE_CHIPS.map((v) => `<button class="size-chip" data-size="${v}" aria-pressed="${SP.size === v}">${v} MB</button>`).join("");
    if (document.activeElement !== $("#sizeCustom")) $("#sizeCustom").value = SIZE_CHIPS.includes(SP.size) ? "" : SP.size;
    $("#sizeSummary").textContent = n === 1 ? "Already small enough: 1 part" : `${n} parts`;
    $("#sizeSub").textContent = `about ${Math.round(i.size / n / 1048576)} MB and ${fmtDur(each)} each`;
    $("#sizeBar").innerHTML = n <= 40 ? parts.map((_, k) => `<div class="tint${k % 2}">${n <= 12 ? k + 1 : ""}</div>`).join("") : `<div class="tint0">${n} parts</div>`;
    $("#sizeParts").innerHTML = parts.map(([a, b], k) => `<div><b>Part ${k + 1}</b><span class="sz">~${Math.round(i.size / n / 1048576)} MB</span><div class="rg">${fmtDur(a)} – ${fmtDur(b)}</div></div>`).join("");
    go.textContent = n === 1 ? "Save as 1 part" : `Split into ${n} parts`;
    go.disabled = false;
  } else {
    const parts = manualParts();
    const kept = parts.filter((_, k) => !SP.skip.has(k + 1)).length;
    $("#manualParts").innerHTML = parts.map(([a, b], k) => {
      const n = k + 1, on = !SP.skip.has(n);
      return `<div class="prow ${on ? "on" : "off"}">
        <button class="check" role="checkbox" aria-checked="${on}" aria-label="Keep part ${n}" data-keep="${n}">${ICON.check}</button>
        <span class="sw tint${k % 2}"></span>
        <div class="t"><b>Part ${n}</b><small>${fmtDur(a)} – ${fmtDur(b)} · ${fmtDur(b - a)} long</small></div>
        <span class="sz">~${fmtSize(i.size * (b - a) / i.duration)}</span>
        ${parts.length > 1 ? `<button class="rm" data-join="${n}" aria-label="Join part ${n} with the part before" title="${n === 1 ? "Join with the next part" : "Join with the part before"}">${ICON.x}</button>` : ""}
      </div>`;
    }).join("") + (parts.length === 1 ? '<div class="sub" style="padding:12px">Move to a point in the video and press Split here to add a cut.</div>' : "");
    $("#manualBar").innerHTML = parts.map(([a, b], k) => `<div class="seg ${SP.skip.has(k + 1) ? "off" : "k" + (k % 2)} ${k ? "cut" : ""}" style="left:${(a / i.duration) * 100}%;width:${((b - a) / i.duration) * 100}%"></div>`).join("")
      + `<div class="hover-line" hidden></div><div class="ph" style="left:calc(${(SP.pos / i.duration) * 100}% - 1px)"></div>`;
    $("#manualBar").setAttribute("aria-valuemax", String(Math.round(i.duration)));
    $("#manualBar").setAttribute("aria-valuenow", String(Math.round(SP.pos)));
    $("#manualBar").setAttribute("aria-valuetext", fmtDur(SP.pos));
    $("#manualTicks").innerHTML = [0, 0.25, 0.5, 0.75, 1].map((f) => `<span>${fmtDur(i.duration * f)}</span>`).join("");
    if (document.activeElement !== $("#posBox")) $("#posBox").value = fmtDur(SP.pos);
    go.textContent = kept ? `Save ${kept} ${kept === 1 ? "part" : "parts"}` : "Tick a part to save";
    go.disabled = !kept;
  }
}

const SCRUB = { active: false, pending: null };

/* Show the frame at t in the preview. Seeks are chained: while one is still loading,
   only the latest requested time is kept, so dragging stays smooth on long videos. */
function seekPreview(t) {
  const v = $("#pv");
  if (!$("#pvNote").hidden || v.readyState < 1) return;
  if (v.seeking) { SCRUB.pending = t; return; }
  v.currentTime = t;
}

/* Cheap update while dragging: move the playhead, bubble and time box without redrawing the parts. */
function movePlayhead(showTip = true) {
  const i = SP.info, bar = $("#manualBar");
  const pct = (SP.pos / i.duration) * 100;
  const ph = $(".ph", bar);
  if (ph) ph.style.left = `calc(${pct}% - 1px)`;
  bar.setAttribute("aria-valuenow", String(Math.round(SP.pos)));
  bar.setAttribute("aria-valuetext", fmtDur(SP.pos));
  if (document.activeElement !== $("#posBox")) $("#posBox").value = fmtDur(SP.pos);
  const tip = $("#scrubTip");
  if (showTip) {
    tip.textContent = fmtDur(SP.pos);
    tip.classList.add("live");
    tip.style.left = `${pct}%`;
    tip.hidden = false;
  }
}

function setPos(t, seekVideo = true) {
  SP.pos = Math.max(0, Math.min(SP.info.duration, t));
  if (seekVideo) seekPreview(SP.pos);
  renderSplit();
}

function splitHere() {
  const t = Math.round(SP.pos * 1000) / 1000;
  if (t <= 0.5 || t >= SP.info.duration - 0.5) return toast("Move into the video first, then split");
  if (SP.cuts.some((c) => Math.abs(c - t) < 0.5)) return toast("There's already a cut here");
  const before = SP.cuts.filter((c) => c < t).length + 1;        // part being split
  const skip = new Set();
  SP.skip.forEach((n) => { if (n < before) skip.add(n); else if (n === before) { skip.add(n); skip.add(n + 1); } else skip.add(n + 1); });
  SP.cuts = [...SP.cuts, t].sort((a, b) => a - b);
  SP.skip = skip;
  renderSplit();
}

function joinPart(n) {
  if (!SP.cuts.length) return;
  const idx = n === 1 ? 0 : n - 2;            // cut to remove
  SP.cuts.splice(idx, 1);
  const merged = idx + 1;                     // part number that remains
  const skip = new Set();
  SP.skip.forEach((k) => { if (k < merged) skip.add(k); else if (k > merged + 1) skip.add(k - 1); });
  if (SP.skip.has(merged) && SP.skip.has(merged + 1)) skip.add(merged);
  SP.skip = skip;
  renderSplit();
}

async function startSplit() {
  const req = { path: SP.info.path, mode: SP.mode, max_mb: SP.size, save: SP.save };
  if (SP.mode === "manual") {
    req.cuts = SP.cuts;
    req.keep = manualParts().map((_, k) => k + 1).filter((n) => !SP.skip.has(n));
  }
  const go = $("#splitGo"); go.disabled = true;
  const r = await call("start_split", req);
  go.disabled = false;
  if (!r.ok) return showError($("#splitGoError"), r.error || "Couldn't start");
  closeSplit();
  toast("Splitting… see Recent splits");
  poll();
}

function renderSplits(jobs) {
  SP.jobs = jobs;
  const active = jobs.filter((j) => ["queued", "running"].includes(j.state)).length;
  $("#splitChip").hidden = !active;
  $("#splitCount").textContent = `${active} splitting`;
  if ($("#page-splitter").hidden) return;
  renderList($("#splits"), jobs.map((j) => {
    const live = j.state === "running";
    const pct = Math.round((j.fraction || 0) * 100);
    const status = live && j.part ? j.part : j.state_text;
    const meta = (j.state === "failed" ? j.error.split("\n")[0] : live ? `${pct}%${j.detail && j.detail !== "Starting" ? " · " + j.detail : ""}` : j.detail)
      + (j.state === "done" ? " · " + j.out_dir : "");
    return {
      key: j.id,
      shape: JSON.stringify([j.state, j.has_files, j.title, j.label]),
      sig: JSON.stringify([status, pct, meta]),
      html: () => {
        const chip = { done: "e", failed: "c", cancelled: "", queued: "" }[j.state] ?? "w";
        const actions = [];
        if (j.has_files) actions.push(`<button class="btn green" data-split-show="${j.id}">Show files</button>`);
        if (["queued", "running"].includes(j.state)) actions.push(`<button class="btn red icon" data-split-cancel="${j.id}" aria-label="Cancel">${ICON.x}</button>`);
        return `<div class="job ${{ running: "running", done: "done", failed: "failed" }[j.state] || ""}"><div class="job-row">
          <div class="thumb" aria-hidden="true" style="background:linear-gradient(140deg,#1E5848,#3B2A66)"></div>
          <div class="job-main">
            <div class="job-title"><b title="${esc(j.title)}">${esc(j.title)} · ${esc(j.label)}</b><span class="chip ${chip}" data-f="status"></span></div>
            ${live ? '<div class="bar" data-f="bar"><i></i></div>' : ""}
            <div class="job-meta" data-f="meta"></div>
          </div>${actions.join("")}</div></div>`;
      },
      patch: (el) => {
        $('[data-f="status"]', el).textContent = status;
        $('[data-f="meta"]', el).textContent = meta;
        const bar = $('[data-f="bar"]', el);
        if (bar) bar.firstElementChild.style.setProperty("--p", pct / 100);
      },
    };
  }), '<div class="empty">No splits yet. Drop a video above to start.</div>');
}

function wireSplitter() {
  $("#dropzone").addEventListener("click", async () => handleVideoResult(await call("choose_video")));
  $("#clearSplits").addEventListener("click", async () => { await call("clear_split_finished"); poll(); });
  $("#splits").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.splitShow) call("show_split", Number(b.dataset.splitShow));
    if (b.dataset.splitCancel) call("cancel_split", Number(b.dataset.splitCancel)).then(poll);
  });
  // drag & drop: Python receives the full path (pywebview); here we only stop the browser opening the file
  const dz = $("#dropzone");
  ["dragenter", "dragover"].forEach((ev) => document.addEventListener(ev, (e) => { e.preventDefault(); if (!$("#page-splitter").hidden) dz.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => document.addEventListener(ev, (e) => { if (ev === "drop") e.preventDefault(); if (ev === "drop" || !e.relatedTarget) dz.classList.remove("over"); }));

  $("#splitDialog").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.mode) { SP.mode = b.dataset.mode; renderSplit(); }
    else if (b.dataset.save) { SP.save = b.dataset.save; renderSplit(); }
    else if (b.dataset.size) { SP.size = Number(b.dataset.size); renderSplit(); }
    else if (b.dataset.keep) { const n = Number(b.dataset.keep); SP.skip.has(n) ? SP.skip.delete(n) : SP.skip.add(n); renderSplit(); }
    else if (b.dataset.join) joinPart(Number(b.dataset.join));
    else if (b.id === "splitHere") splitHere();
    else if (b.id === "pvBack") setPos(SP.pos - 10);
    else if (b.id === "pvFwd") setPos(SP.pos + 10);
    else if (b.id === "splitGo") startSplit();
  });
  $("#sizeCustom").addEventListener("input", (e) => { const v = parseFloat(e.target.value); if (v >= 5) { SP.size = v; renderSplit(); } });
  $("#posBox").addEventListener("change", (e) => {
    const t = parseTime(e.target.value);
    if (t == null || Number.isNaN(t)) { e.target.value = fmtDur(SP.pos); return; }
    setPos(t);
  });
  const bar = $("#manualBar"), tip = $("#scrubTip");
  const timeAt = (e) => {
    const r = bar.getBoundingClientRect();
    return Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * SP.info.duration;
  };
  const dragTo = (e) => { SP.pos = timeAt(e); movePlayhead(); seekPreview(SP.pos); };
  bar.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || !SP.info) return;
    e.preventDefault();
    bar.setPointerCapture(e.pointerId);
    bar.focus({ preventScroll: true });
    SCRUB.active = true;
    bar.classList.add("dragging");
    const line = $(".hover-line", bar);
    if (line) line.hidden = true;
    $("#pv").pause();
    dragTo(e);
  });
  bar.addEventListener("pointermove", (e) => {
    if (!SP.info) return;
    if (SCRUB.active) { dragTo(e); return; }
    // hover: a faint line and the time under the mouse, without moving anything
    const t = timeAt(e), pct = (t / SP.info.duration) * 100;
    const line = $(".hover-line", bar);
    if (line) { line.hidden = false; line.style.left = `${pct}%`; }
    tip.classList.remove("live");
    tip.textContent = fmtDur(t);
    tip.style.left = `${pct}%`;
    tip.hidden = false;
  });
  const endDrag = () => {
    if (!SCRUB.active) return;
    SCRUB.active = false;
    bar.classList.remove("dragging");
    tip.hidden = true;
    renderSplit();
  };
  bar.addEventListener("pointerup", endDrag);
  bar.addEventListener("pointercancel", endDrag);
  bar.addEventListener("pointerleave", () => {
    if (SCRUB.active) return;
    tip.hidden = true;
    const line = $(".hover-line", bar);
    if (line) line.hidden = true;
  });
  bar.addEventListener("keydown", (e) => {
    if (!SP.info) return;
    const step = e.shiftKey ? 10 : 1;
    const moves = { ArrowLeft: -step, ArrowRight: step, PageDown: -60, PageUp: 60 };
    if (e.key in moves) { e.preventDefault(); setPos(SP.pos + moves[e.key]); }
    else if (e.key === "Home") { e.preventDefault(); setPos(0); }
    else if (e.key === "End") { e.preventDefault(); setPos(SP.info.duration); }
    else if (e.key === "s" || e.key === "S") { e.preventDefault(); splitHere(); }
  });
  const v = $("#pv");
  v.addEventListener("seeked", () => {
    if (SCRUB.pending != null) { const t = SCRUB.pending; SCRUB.pending = null; v.currentTime = t; }
  });
  v.addEventListener("timeupdate", () => {
    if (!SP.info || SCRUB.active || SCRUB.pending != null || v.seeking) return;
    if (Math.abs(v.currentTime - SP.pos) > 0.2) { SP.pos = v.currentTime; movePlayhead(false); }
  });
  v.addEventListener("error", () => { if (v.getAttribute("src")) $("#pvNote").hidden = false; });
  $("#splitOverlay").addEventListener("mousedown", (e) => { if (e.target.id === "splitOverlay") closeSplit(); });
}

/* ------------------------------------------------------------------ start */
let started = false;
async function start() {
  if (started || !window.pywebview || !window.pywebview.api) return;
  started = true;
  S.api = window.pywebview.api;
  const init = await call("init");
  S.settings = init.settings || {};
  document.body.classList.toggle("lite", !!S.settings.reduce_effects);
  S.models = init.models || [];
  S.tools = init.tools || {};
  const ui = S.settings.downloader || {};
  if (ui.mode) {
    S.mode = ui.mode;
    if (ui.mode === "Video") { S.vq = ui.quality || S.vq; S.vf = ui.format || S.vf; }
    else { S.aq = ui.quality || S.aq; S.af = ui.format || S.af; }
    S.subs = !!ui.subs; S.meta = ui.meta !== false; S.transcribe = !!ui.transcribe;
  }
  renderQueue([]);
  renderSplits([]);
  const sp = await call("splitter_settings");
  if (sp) {
    SP.valFolder = sp.val_folder || "";
    const u = sp.ui || {};
    SP.mode = u.mode || SP.mode; SP.size = u.max_mb || SP.size; SP.save = u.save || SP.save;
  }
  renderStatusDot();
  poll();
  pollLoop();
}
wire();
window.addEventListener("pywebviewready", start);
start();
