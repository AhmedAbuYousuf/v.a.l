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
const TOOL_NAMES = { ytdlp: ["yt-dlp", "Downloads the videos. YouTube changes often break it, so update it regularly."], deno: ["Deno", "JavaScript runtime yt-dlp needs to solve YouTube's challenges."], ffmpeg: ["ffmpeg", "Merges video and audio, converts formats, cuts clips."], whisper: ["Whisper", "faster-whisper. Transcribes speech offline."], tesseract: ["Tesseract", "Reads the text in images for the Extractor. Over 100 languages."] };

const S = {
  api: null, info: null, url: "",
  mode: "Video", vq: "Best available", vf: "MP4", aq: "Best", af: "MP3",
  subs: false, meta: true, transcribe: false,
  clip: { from: "", to: "" }, selected: new Set(), openMenu: null,
  settings: {}, models: [], tools: {}, logSeq: 0, expanded: new Set(), showError: new Set(),
  modelsOpen: false, busy: false, activity: {}, lastAct: "{}", modelDl: {}, page: "downloader",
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
const PAGE_NAMES = { projects: "Projects", downloader: "Downloader", splitter: "Splitter", share: "Share", extractor: "Extractor", settings: "Settings" };
function navigate(page) {
  if (!PAGE_NAMES[page]) page = "projects";
  $$(".nav-item[data-page]").forEach((b) => {
    const on = b.dataset.page === page;
    b.classList.toggle("active", on);
    on ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current");
  });
  Object.keys(PAGE_NAMES).forEach((p) => ($(`#page-${p}`).hidden = page !== p));
  $("#crumbPage").textContent = PAGE_NAMES[page];
  $("#panel").scrollTop = 0;
  if (S.page !== page && S.api) call("set_setting", "last_page", page);
  S.page = page;
  call("set_page", page);                    // so a file dropped on the window goes to this page's module
  if (page === "projects" && window.PJ) PJ.show();
  if (page === "extractor" && window.EX) EX.show();
  if (page === "downloader" && S.jobsData) renderQueue(S.jobsData);
  if (page === "splitter" && SP.jobs) renderSplits(SP.jobs);
  if (page === "share") { SH.sig = {}; if (SH.data) renderShare(SH.data); }
  if (page === "settings") renderSettings();
}

/* ------------------------------------------------------------------ look up */
async function lookUp() {
  const url = $("#url").value.trim();
  showError($("#lookupError"), "");
  if (!url) { $("#url").focus(); return; }
  const btn = $("#lookupBtn");
  btn.disabled = true;
  btn.innerHTML = '<span class="spin"></span>Fetching';
  const res = await call("look_up", url);
  btn.disabled = false;
  btn.textContent = "Fetch";
  if (!res.ok) { showError($("#lookupError"), res.error || "Couldn't look up that link."); return; }
  S.info = res.info; S.url = url;
  S.clip = { from: "", to: "" };
  S.selected = new Set((S.info.entries || []).map((e) => e.index));
  openLookup();
}

function openLookup() {
  const i = S.info;
  $("#dlNameLabel").textContent = i.is_playlist ? "Folder name" : "File name";
  $("#dlName").value = i.title || "";
  $("#dlNameExt").textContent = i.is_playlist ? "The videos are saved inside a folder with this name." : "";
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
    name: $("#dlName").value,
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
  $$(".dl-count").forEach((el) => { el.hidden = !active; el.textContent = active; });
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
        else if (j.state === "done" && j.error) actions.push(`<button class="btn red" data-why="${j.id}">What failed?</button>`);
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
          </div>${items}${showErr ? `<div class="error" style="margin:0 12px 12px;white-space:pre-wrap;user-select:text">${esc(j.error)}</div>` : ""}</div>`;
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
  }), '<div class="empty">Nothing here yet. Paste a link above and press Fetch.</div>');
}

/* ------------------------------------------------------------------ settings */
const SEC_DEFAULT = { dl: true, tl: true, sh: true, lk: true };
function renderSections() {
  const open = Object.assign({}, SEC_DEFAULT, S.settings.settings_open || {});
  $$("section.coll").forEach((sec) => {
    const on = !!open[sec.dataset.sec];
    sec.classList.toggle("open", on);
    $(".coll-btn", sec).setAttribute("aria-expanded", String(on));
  });
  const st = S.settings, tools = Object.values(S.tools || {});
  const updates = tools.filter((t) => t.status === "update_available").length;
  const missing = tools.filter((t) => t.status === "not_installed" || t.status === "error").length;
  $("#dlSum").textContent = (st.download_dir || "").split(/[\\/]/).filter(Boolean).pop() || "downloads";
  $("#tlSum").textContent = !tools.length ? "Not checked yet" : missing ? `${missing} need attention` : updates ? `${updates} update${updates > 1 ? "s" : ""} available` : "All up to date";
  $("#shSum").textContent = (SH.data && SH.data.visible ? "Visible as " : "Hidden · ") + (st.share_alias || "") + (st.share_pin_on ? " · PIN on" : "");
  $("#lkSum").textContent = st.reduce_effects ? "Effects reduced" : "Full effects";
}

function renderShareSettings() {
  const st = S.settings;
  if (document.activeElement !== $("#shAlias")) $("#shAlias").value = st.share_alias || "";
  $("#shStart").setAttribute("aria-checked", String(!!st.share_visible_at_start));
  $("#shPinSw").setAttribute("aria-checked", String(!!st.share_pin_on));
  $("#shPinRow").hidden = !st.share_pin_on;
  if (document.activeElement !== $("#shPin")) $("#shPin").value = st.share_pin || "";
  $("#shAuto").setAttribute("aria-checked", String(!!st.share_auto_accept));
  const n = st.share_trusted || 0;
  $("#shForget").hidden = !n;
  $("#shForget").textContent = `Forget ${n} device${n === 1 ? "" : "s"}`;
  $("#shFolderPath").textContent = st.share_folder || "";
  const d = SH.data || {};
  $("#shPort").textContent = d.port || 53317;
  $("#shProto").textContent = d.protocol === "http" ? "not encrypted (install the cryptography package)" : "encrypted";
}

function renderSettings() {
  renderSections();
  renderShareSettings();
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
    } else if (r && status === "error") {
      action = `<button class="btn" data-recheck="1" ${anyBusy ? "disabled" : ""}>Check again</button>`;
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

const TOOL_ORDER = ["ytdlp", "ffmpeg", "deno", "whisper", "tesseract"];
function renderStatusDot() {
  // the sidebar's Tools list: green when a tool is up to date, red when it needs attention
  const rs = TOOL_ORDER.map((k) => S.tools[k]).filter(Boolean);
  const works = (r) => r.status === "up_to_date" || (r.status === "error" && !!r.installed);
  const bad = rs.filter((r) => !works(r));
  const sum = !rs.length ? "Not checked" : bad.length ? `${bad.length} need${bad.length === 1 ? "s" : ""} attention` : "All up to date";
  $("#toolsSum").textContent = sum;
  const short = (v) => String(v || "").split(/[\s-]/)[0].slice(0, 14);
  $("#sideTools").innerHTML = rs.length ? rs.map((r) => {
    const ok = works(r);
    const name = (TOOL_NAMES[r.key] || [r.name])[0];
    const ver = ok ? short(r.installed)
      : r.status === "update_available" ? `Update to ${short(r.latest)}`
      : r.status === "not_installed" ? "Not installed" : r.status === "error" ? "Problem" : "Unknown";
    const hint = ok ? (r.status === "error" ? `${name} ${r.installed} works. Couldn't check for a newer version just now` : `${name} ${r.installed} is up to date`) : `${name}: ${r.status_text || ver}. Open Settings to fix it`;
    return `<button class="tool-line${ok ? "" : " bad"}" data-goto="settings" title="${esc(hint)}"><span class="tl-dot" aria-hidden="true"></span><span class="tl-n">${esc(name)}</span><span class="tl-v">${esc(ver)}</span></button>`;
  }).join("") : `<button class="tool-line idle" data-goto="settings" title="Check for updates in Settings"><span class="tl-dot" aria-hidden="true"></span><span class="tl-n">Check in Settings</span></button>`;
  const dot = $("#railToolsDot");
  dot.className = "tdot" + (!rs.length ? "" : bad.length ? " bad" : " ok");
  $("#railTools").dataset.tip = `Tools: ${sum.toLowerCase()}`;
  $("#railTools").setAttribute("aria-label", `Tools: ${sum.toLowerCase()}`);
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
    || Object.keys(res.activity || {}).length > 0 || !!(res.model_dl && res.model_dl.active)
    || !!(res.share && (res.share.busy || res.share.ask || res.share.searching || res.share.starting))
    || (res.extractor || []).some((j) => ["queued", "preparing", "reading"].includes(j.state));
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
  if (res.share) onShare(res.share);
  if (res.dropped) handleVideoResult(res.dropped);
  if (res.project_files && res.project_files.length && window.PJ) PJ.addFiles(res.project_files);
  if (res.extractor && window.EX) EX.onJobs(res.extractor);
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
  wireShare();
  $$(".nav-item[data-page]").forEach((b) => b.addEventListener("click", () => navigate(b.dataset.page)));
  $$(".share-vis").forEach((b) => b.addEventListener("click", toggleVisible));
  $("#sideTools").addEventListener("click", (e) => { if (e.target.closest("[data-goto]")) navigate("settings"); });
  $("#railTools").addEventListener("click", () => navigate("settings"));
  const side = (collapsed) => {
    document.body.classList.toggle("side-collapsed", collapsed);
    $("#tip").hidden = true;
    if (S.api) call("set_setting", "sidebar_collapsed", collapsed);
  };
  $("#sideCollapse").addEventListener("click", () => side(true));
  $("#sideExpand").addEventListener("click", () => side(false));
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
    if (c) {
      const k = c.dataset.close;
      if (k === "clip") $("#clipOverlay").hidden = true;
      else if (k === "split") closeSplit();
      else if (k === "shtext") $("#shTextOverlay").hidden = true;
      else if (k === "ship") $("#shIpOverlay").hidden = true;
      else if (k === "shpin") $("#shPinOverlay").hidden = true;
      else closeLookup();
    }
  });
  $("#lookupOverlay").addEventListener("mousedown", (e) => { if (e.target.id === "lookupOverlay") closeLookup(); });
  $("#clipOverlay").addEventListener("mousedown", (e) => { if (e.target.id === "clipOverlay") $("#clipOverlay").hidden = true; });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (S.openMenu) { S.openMenu = null; renderControls(); }
    else if (!$("#shTextOverlay").hidden) $("#shTextOverlay").hidden = true;
    else if (!$("#shIpOverlay").hidden) $("#shIpOverlay").hidden = true;
    else if (!$("#shPinOverlay").hidden) $("#shPinOverlay").hidden = true;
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
  $$("[data-sec-toggle]").forEach((b) => b.addEventListener("click", () => {
    const key = b.dataset.secToggle;
    const open = Object.assign({}, SEC_DEFAULT, S.settings.settings_open || {});
    open[key] = !open[key];
    S.settings.settings_open = open;
    renderSections();
    call("set_setting", "settings_open", open);
  }));
  const saveShare = async (key, value, msg) => {
    const r = await call("set_setting", key, value);
    if (r.ok) { S.settings = r.settings; renderSettings(); if (msg) toast(msg); }
    else { toast(r.error || "Couldn't save"); renderSettings(); }
  };
  $("#shAlias").addEventListener("change", (e) => saveShare("share_alias", e.target.value, "Name saved"));
  $("#shStart").addEventListener("click", () => saveShare("share_visible_at_start", !S.settings.share_visible_at_start));
  $("#shPinSw").addEventListener("click", () => saveShare("share_pin_on", !S.settings.share_pin_on));
  $("#shPin").addEventListener("change", (e) => saveShare("share_pin", e.target.value, "PIN saved"));
  $("#shAuto").addEventListener("click", () => saveShare("share_auto_accept", !S.settings.share_auto_accept));
  $("#shForget").addEventListener("click", async () => {
    const r = await call("share_forget_trusted");
    if (r.ok) { S.settings = r.settings; renderSettings(); toast("Trusted devices forgotten"); }
  });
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
    if (b.dataset.recheck) { checkTools(); return; }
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
  $("#splitNameIn").value = info.name.replace(/\.[^.]+$/, "");
  previewSplitName();
  $("#splitLen").textContent = fmtDur(info.duration);
  const meta = [fmtSize(info.size), fmtDur(info.duration)];
  if (info.height) meta.push(`${info.height}p${info.fps ? " · " + Math.round(info.fps) + " fps" : ""}`);
  if (info.vcodec) meta.push(info.vcodec.toUpperCase());
  $("#splitMeta").innerHTML = meta.map((m) => `<span>${esc(m)}</span>`).join("");
  const v = $("#pv");
  $("#pvNote").hidden = true;
  $("#pvThumb").hidden = true; $("#pvThumb").removeAttribute("data-n");
  SP.thumbs = null; SCRUB.pending = null; SCRUB.waiting = false;
  v.src = info.uri;
  call("split_thumbs_start", info.path, info.duration).then((r) => {
    if (!r || !r.ok || !SP.info || SP.info.path !== info.path) return;
    SP.thumbs = r;
    if (r.state === "running") setTimeout(() => pollThumbs(info.path), 700);
  });
  showError($("#splitGoError"), "");
  renderSplit();
  $("#splitOverlay").hidden = false;
}

function closeSplit() {
  $("#splitOverlay").hidden = true;
  const v = $("#pv"); v.pause(); v.removeAttribute("src"); v.load();
  $("#pvThumb").hidden = true;
  SCRUB.pending = null; SCRUB.waiting = false;
  call("split_thumbs_stop");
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

const SCRUB = { active: false, pending: null, waiting: false, target: null };

/* Show the frame at t in the preview, live while the mouse or a key moves.
   1. At once: the nearest scrub picture (val/modules/splitter/thumbs.py), drawn over the video.
   2. Then the exact frame: seeks are chained, and each next seek waits until the last one's frame
      is on screen (starting a new seek straight away threw that frame away, so nothing showed
      until you stopped). When the exact frame for the latest time is shown, the picture hides. */
function seekPreview(t) {
  const v = $("#pv");
  if (!$("#pvNote").hidden) return;
  SCRUB.target = t;
  showThumb(t);
  if (v.readyState < 1) { SCRUB.pending = t; return; }
  if (v.seeking || SCRUB.waiting) { SCRUB.pending = t; return; }
  v.currentTime = t;
}

function showThumb(t) {
  const th = SP.thumbs, img = $("#pvThumb");
  if (!th || !th.count || !th.base) return;
  const n = Math.min(th.count, Math.max(1, Math.round(t / th.every) + 1));
  const src = `${th.base}t${String(n).padStart(5, "0")}.jpg`;
  if (img.dataset.n !== String(n)) { img.src = src; img.dataset.n = String(n); }
  img.hidden = false;
}

function afterFramePainted(v, fn) {
  let done = false;
  const go = () => { if (!done) { done = true; fn(); } };
  if (v.requestVideoFrameCallback) v.requestVideoFrameCallback(go);
  requestAnimationFrame(() => requestAnimationFrame(go));     // fallback, and a cap on the wait
}

async function pollThumbs(path) {
  if ($("#splitOverlay").hidden || !SP.info || SP.info.path !== path) return;
  const r = await call("split_thumbs", path);
  if (!SP.info || SP.info.path !== path) return;
  if (r && r.ok && r.state !== "none") SP.thumbs = r;
  if (r && r.state === "running") setTimeout(() => pollThumbs(path), 1000);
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

function previewSplitName() {
  if (!SP.info) return;
  const ext = (SP.info.name.match(/\.[^.]+$/) || [""])[0];
  const name = $("#splitNameIn").value.replace(/[<>:"/\\|?*]/g, " ").replace(/\s+/g, " ").trim().replace(/[ .]+$/, "") || SP.info.name.replace(/\.[^.]+$/, "");
  $("#splitNamePreview").textContent = `Saved as ${name}\\${name} - part 01${ext}, part 02…`;
}

async function startSplit() {
  const req = { path: SP.info.path, mode: SP.mode, max_mb: SP.size, save: SP.save, name: $("#splitNameIn").value };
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
  $$(".sp-count").forEach((el) => { el.hidden = !active; el.textContent = active; });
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
  $("#splitNameIn").addEventListener("input", previewSplitName);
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
    if (!$("#pv").seeking && !SCRUB.waiting && SCRUB.pending == null) $("#pvThumb").hidden = true;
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
  // Keys work wherever you clicked in the Split pop-up (the video, a button, the parts list),
  // except while typing in a text box, where the arrows move the text cursor.
  // ←/→ 1 s, ↑/↓ 5 s, Page Up/Down 1 min, Home/End, S splits here.
  document.addEventListener("keydown", (e) => {
    if (!SP.info || $("#splitOverlay").hidden || $("#manualPane").hidden) return;
    if (!$("#clipOverlay").hidden || !$("#askOverlay").hidden) return;
    if (e.ctrlKey || e.altKey || e.metaKey) return;
    const el = e.target;
    const typing = el && (el.isContentEditable || el.tagName === "TEXTAREA" || el.tagName === "SELECT"
      || (el.tagName === "INPUT" && !["checkbox", "radio", "range", "button"].includes(el.type)));
    if (typing) return;
    const moves = { ArrowLeft: -1, ArrowRight: 1, ArrowDown: -5, ArrowUp: 5, PageDown: -60, PageUp: 60 };
    let t = null;
    if (e.key in moves) t = SP.pos + moves[e.key];
    else if (e.key === "Home") t = 0;
    else if (e.key === "End") t = SP.info.duration;
    else if ((e.key === "s" || e.key === "S") && !e.repeat) { e.preventDefault(); e.stopPropagation(); splitHere(); return; }
    else return;
    e.preventDefault();
    e.stopPropagation();                       // the video's own arrow keys would jump 5 s and fight this
    $("#pv").pause();
    SP.pos = Math.max(0, Math.min(SP.info.duration, t));
    movePlayhead(false);
    seekPreview(SP.pos);
    clearTimeout(SCRUB.keyTimer);              // redraw the parts list once the key is let go
    SCRUB.keyTimer = setTimeout(renderSplit, 160);
  }, true);
  const v = $("#pv");
  v.addEventListener("seeked", () => {
    SCRUB.waiting = true;
    afterFramePainted(v, () => {
      SCRUB.waiting = false;
      if (SCRUB.pending != null) { const t = SCRUB.pending; SCRUB.pending = null; v.currentTime = t; }
      else $("#pvThumb").hidden = true;      // the exact frame for the latest time is showing now
    });
  });
  v.addEventListener("loadedmetadata", () => {
    if (SCRUB.pending != null && !v.seeking) { const t = SCRUB.pending; SCRUB.pending = null; v.currentTime = t; }
  });
  v.addEventListener("play", () => { $("#pvThumb").hidden = true; SCRUB.pending = null; });
  v.addEventListener("timeupdate", () => {
    if (!SP.info || SCRUB.active || SCRUB.pending != null || SCRUB.waiting || v.seeking || v.paused) return;
    if (Math.abs(v.currentTime - SP.pos) > 0.2) { SP.pos = v.currentTime; movePlayhead(false); }
  });
  v.addEventListener("error", () => { if (v.getAttribute("src")) $("#pvNote").hidden = false; });
  $("#splitOverlay").addEventListener("mousedown", (e) => { if (e.target.id === "splitOverlay") closeSplit(); });
}

/* ------------------------------------------------------------------ share (LocalSend) */
const SH = { data: null, device: null, always: false, askId: null, pinFor: null, sig: {} };
const ICON_PHONE = '<svg aria-hidden="true" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><rect x="7" y="3" width="10" height="18" rx="2.5"/><path d="M11 18h2"/></svg>';
const ICON_PC = '<svg aria-hidden="true" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4.5" width="18" height="12" rx="2"/><path d="M8 20h8M12 16.5V20"/></svg>';
const ICON_UP = '<svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 12l16-8-6 16-2.5-6.5z"/></svg>';
const ICON_IN = '<svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v11m0 0l-4.5-4.5M12 15l4.5-4.5"/><path d="M5 20h14"/></svg>';
const ICON_MSG = '<svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 5h14a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H10l-5 4V6a1 1 0 0 1 1-1z"/></svg>';
const VID = ["MP4", "MKV", "MOV", "WEBM", "M4V", "AVI", "TS"];

function changed(key, value) {
  const sig = JSON.stringify(value);
  if (SH.sig[key] === sig) return false;
  SH.sig[key] = sig;
  return true;
}

/* Called with every poll: the incoming pop-up and notices show on any page; the page itself
   is only drawn while it's open. */
function onShare(d) {
  if (!d || d.visible === undefined) return;
  SH.data = d;
  (d.events || []).forEach((ev) => { if (ev.kind === "message") toast(`Message from ${ev.from} · see Share`, 4000); });
  renderAsk(d.ask);
  const live = (d.transfers || []).some((t) => ["waiting", "sending", "receiving"].includes(t.state));
  $$(".share-badge").forEach((el) => (el.hidden = !(live || d.ask)));
  renderSideVis(d);
  const pinRow = (d.transfers || []).find((t) => t.need_pin);
  if (pinRow && SH.pinFor !== pinRow.id && $("#shPinOverlay").hidden) openPin(pinRow);
  if (S.page === "share") renderShare(d);
  if (S.page === "settings" && changed("settings", [d.visible, d.port, d.protocol])) renderSections();
}

function renderSideVis(d) {
  const text = d.starting ? "Starting…" : d.visible ? `Visible as ${d.alias}` : "Hidden on the network";
  $$(".share-vis").forEach((b) => {
    b.classList.toggle("on", !!d.visible);
    b.disabled = !!d.starting;
    b.setAttribute("aria-label", d.visible ? `${text}. Click to hide this PC` : `${text}. Click to be visible to LocalSend devices`);
    if (b.dataset.tip !== undefined) b.dataset.tip = text;
  });
  $$(".vis-text").forEach((t) => (t.textContent = text));
  $("#headDevice").textContent = d.alias || "";
}
async function toggleVisible() {
  const on = !(SH.data && SH.data.visible);
  $$(".share-vis").forEach((b) => (b.disabled = true));
  const r = await call("share_set_visible", on);
  if (r.share) onShare(r.share);
  if (!r.ok) toast(r.error || "Couldn't change that", 5000);
  $$(".share-vis").forEach((b) => (b.disabled = false));
  schedulePoll(0);
}

function renderShare(d) {
  // header
  if (changed("head", [d.visible, d.starting, d.alias, d.error])) {
    $("#shVis").setAttribute("aria-checked", String(d.visible));
    $("#shVis").disabled = d.starting;
    $("#shVisText").textContent = d.starting ? "Starting…" : d.visible ? "Visible as" : "Hidden ·";
    $("#shVisName").textContent = d.alias;
    $("#shVisDot").className = "dot" + (d.visible ? " e" : "");
    showError($("#shError"), d.error);
  }
  // what to send
  if (changed("items", d.items)) {
    $("#shItems").innerHTML = d.items.map((it, i) => {
      const k = it.kind === "folder" ? "d" : VID.includes(it.kind) ? "v" : "";
      const label = it.kind === "folder" ? "DIR" : it.kind;
      const size = it.kind === "folder" ? `${it.count} file${it.count === 1 ? "" : "s"} · ${it.size}` : it.size;
      return `<div class="frow"><span class="k ${k}" aria-hidden="true">${esc(label)}</span><span class="n" title="${esc(it.name)}">${esc(it.name)}</span><span class="z">${esc(size)}</span><button class="x" data-rm="${i}" aria-label="Remove ${esc(it.name)}">${ICON.x}</button></div>`;
    }).join("");
    const n = d.items.length;
    $("#shItemsSum").textContent = n ? `${n} item${n === 1 ? "" : "s"} · ${d.items_total}` : "Nothing added yet";
    $("#shClearItems").hidden = !n;
  }
  // devices
  if (SH.device && !d.devices.some((x) => x.fp === SH.device)) SH.device = null;
  if (changed("devices", [d.devices, SH.device, d.visible])) {
    $("#shDevices").innerHTML = !d.visible
      ? '<div class="devempty">Switch on <b>Visible</b> above to find nearby devices.</div>'
      : d.devices.length ? d.devices.map((x) => `<button class="devcard" data-dev="${esc(x.fp)}" aria-pressed="${x.fp === SH.device}" title="${esc(x.ip)}"><span class="ic">${x.phone ? ICON_PHONE : ICON_PC}</span><b>${esc(x.alias)}</b><small>${esc(x.model)}</small></button>`).join("")
        : '<div class="devempty">No devices yet. Open LocalSend on your phone or other computer.</div>';
  }
  if (changed("look", [d.visible, d.searching, d.ips])) {
    $("#shPing").classList.toggle("off", !d.visible);
    $("#shLooking").textContent = !d.visible ? "Not searching" : d.searching ? "Searching the network…" : "Looking for devices";
    $("#shRefresh").disabled = !d.visible || d.searching;
    $("#shMyIp").textContent = d.ips && d.ips.length ? ` · This PC is ${d.ips[0]}` : "";
  }
  // send button
  const dev = d.devices.find((x) => x.fp === SH.device);
  const ready = d.visible && dev && d.items.length;
  $("#shSend").disabled = !ready;
  $("#shSendLabel").textContent = dev ? `Send to ${dev.alias}` : "Send";
  $("#shHint").textContent = !d.visible ? "Switch on Visible to send and receive."
    : !d.items.length ? "Add something to send first." : dev ? `Sends to ${dev.alias}. They'll be asked to accept.` : "Pick a device above.";
  // transfers
  renderList($("#shTransfers"), d.transfers.map((t) => {
    const pct = t.frac != null ? Math.round(t.frac * 100) : null;
    const chip = { done: "e", message: "e", failed: "c", declined: "c", missed: "c", busy: "c", sending: "w", receiving: "w", waiting: "w", pin: "w" }[t.state] || "";
    const cls = { done: "done", message: "done", failed: "failed", declined: "failed", missed: "failed", sending: "running", receiving: "running", waiting: "running", pin: "running" }[t.state] || "";
    return {
      key: t.id,
      shape: JSON.stringify([t.state, t.can_cancel, t.can_show, t.can_copy, t.can_retry, t.title]),
      sig: JSON.stringify([t.state_text, pct, t.meta]),
      html: () => {
        const a = [];
        if (t.can_show) a.push(`<button class="btn green" data-tx-show="${t.id}">Show files</button>`);
        if (t.can_copy) a.push(`<button class="btn" data-tx-copy="${t.id}">Copy</button>`);
        if (t.need_pin) a.push(`<button class="btn" data-tx-pin="${t.id}">Enter PIN</button>`);
        if (t.can_retry) a.push(`<button class="btn" data-tx-retry="${t.id}">Try again</button>`);
        if (t.can_cancel) a.push(`<button class="btn red icon" data-tx-cancel="${t.id}" aria-label="Cancel">${ICON.x}</button>`);
        const ic = t.state === "message" ? ICON_MSG : t.dir === "in" ? ICON_IN : ICON_UP;
        const bar = t.state === "sending" || t.state === "receiving" ? '<div class="bar" data-f="bar"><i></i></div>' : t.state === "waiting" ? '<div class="bar busy"><i></i></div>' : "";
        return `<div class="job ${cls}"><div class="job-row">
          <span class="tx-ic ${t.dir === "in" ? "in" : ""}" aria-hidden="true">${ic}</span>
          <div class="job-main">
            <div class="job-title"><b title="${esc(t.title)}">${esc(t.title)}</b><span class="chip ${chip}" data-f="status"></span></div>
            ${bar}
            <div class="job-meta ${t.state === "message" ? "msg" : ""}" data-f="meta"></div>
          </div>${a.join("")}</div></div>`;
      },
      patch: (el) => {
        $('[data-f="status"]', el).textContent = t.state_text;
        $('[data-f="meta"]', el).textContent = t.meta || "";
        const bar = $('[data-f="bar"]', el);
        if (bar) bar.firstElementChild.style.setProperty("--p", (pct || 0) / 100);
      },
    };
  }), '<div class="empty">Nothing sent or received yet.</div>');
}

function renderAsk(ask) {
  const ov = $("#askOverlay");
  if (!ask) { ov.hidden = true; SH.askId = null; return; }
  if (SH.askId === ask.id && !ov.hidden) return;
  SH.askId = ask.id; SH.always = false;
  $("#ask-h").textContent = `${ask.from} wants to send you ${ask.count === 1 ? "a file" : ask.count + " files"}`;
  $("#askMeta").textContent = [ask.size + " in all", ask.model].filter(Boolean).join(" · ");
  $("#askFiles").innerHTML = ask.files.map((f) => {
    const ext = (f.name.split(".").pop() || "").toUpperCase().slice(0, 4);
    return `<div class="frow"><span class="k ${VID.includes(ext) ? "v" : ""}" aria-hidden="true">${esc(ext || "FILE")}</span><span class="n" title="${esc(f.name)}">${esc(f.name)}</span><span class="z">${esc(f.size)}</span></div>`;
  }).join("") + (ask.more ? `<div class="frow"><span class="n sub">…and ${ask.more} more</span></div>` : "");
  $("#askDest").textContent = `Saves to ${ask.dest}`;
  $("#askAlways").setAttribute("aria-checked", "false");
  ov.hidden = false;
  $("#askYes").focus();
}

async function answerAsk(accept) {
  $("#askOverlay").hidden = true;
  await call("share_respond", accept, accept && SH.always);
  if (accept && SH.always) { const r = await call("init"); if (r.settings) S.settings = r.settings; }
  schedulePoll(0);
}

function openPin(row) {
  SH.pinFor = row.id;
  $("#shPinTo").textContent = row.meta;
  $("#shPinIn").value = "";
  $("#shPinOverlay").hidden = false;
  $("#shPinIn").focus();
}

function wireShare() {
  const applyState = (st) => { if (st && st.visible !== undefined) { SH.sig.items = null; onShare(st); } };
  $("#shVis").addEventListener("click", async () => {
    const on = !(SH.data && SH.data.visible);
    $("#shVis").disabled = true;
    const r = await call("share_set_visible", on);
    if (r.share) onShare(r.share);
    if (!r.ok) toast(r.error || "Couldn't change that", 5000);
    schedulePoll(0);
  });
  $("#shDrop").addEventListener("click", async () => applyState(await call("share_choose_files")));
  $("#shFolder").addEventListener("click", async () => applyState(await call("share_choose_folder")));
  $("#shClearItems").addEventListener("click", async () => applyState(await call("share_clear_items")));
  $("#shItems").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-rm]"); if (!b) return;
    applyState(await call("share_remove_item", Number(b.dataset.rm)));
  });
  $("#shDevices").addEventListener("click", (e) => {
    const b = e.target.closest("[data-dev]"); if (!b) return;
    SH.device = SH.device === b.dataset.dev ? null : b.dataset.dev;
    renderShare(SH.data);
  });
  $("#shRefresh").addEventListener("click", async () => { await call("share_refresh"); schedulePoll(0); });
  $("#shSend").addEventListener("click", async () => {
    $("#shSend").disabled = true;
    const r = await call("share_send", SH.device, null);
    if (!r.ok) toast(r.error || "Couldn't send", 5000);
    schedulePoll(0);
  });
  // text
  $("#shTextBtn").addEventListener("click", () => {
    const dev = SH.data && SH.data.devices.find((x) => x.fp === SH.device);
    $("#shTextTo").textContent = dev ? `To ${dev.alias}` : "Pick a device on the Share page first.";
    showError($("#shTextErr"), "");
    $("#shTextOverlay").hidden = false;
    $("#shText").focus();
  });
  $("#shTextSend").addEventListener("click", async () => {
    const text = $("#shText").value;
    if (!SH.device) return showError($("#shTextErr"), "Pick a device on the Share page first.");
    if (!text.trim()) return showError($("#shTextErr"), "Type something to send.");
    const r = await call("share_send", SH.device, text);
    if (!r.ok) return showError($("#shTextErr"), r.error || "Couldn't send");
    $("#shText").value = "";
    $("#shTextOverlay").hidden = true;
    schedulePoll(0);
  });
  // add by IP
  $("#shAddIp").addEventListener("click", () => { showError($("#shIpErr"), ""); $("#shIpOverlay").hidden = false; $("#shIp").focus(); });
  const addIp = async () => {
    $("#shIpAdd").disabled = true;
    const r = await call("share_add_device", $("#shIp").value);
    $("#shIpAdd").disabled = false;
    if (!r.ok) return showError($("#shIpErr"), r.error);
    SH.device = r.device.fp;
    $("#shIpOverlay").hidden = true;
    toast(`Added ${r.device.alias}`);
    schedulePoll(0);
  };
  $("#shIpAdd").addEventListener("click", addIp);
  $("#shIp").addEventListener("keydown", (e) => { if (e.key === "Enter") addIp(); });
  // PIN
  const sendPin = async () => {
    const id = SH.pinFor;
    $("#shPinOverlay").hidden = true;
    const r = await call("share_pin", id, $("#shPinIn").value);
    if (!r.ok) toast(r.error || "Couldn't send");
    SH.pinFor = null;
    schedulePoll(0);
  };
  $("#shPinSend").addEventListener("click", sendPin);
  $("#shPinIn").addEventListener("keydown", (e) => { if (e.key === "Enter") sendPin(); });
  // transfers
  $("#shClear").addEventListener("click", async () => { await call("share_clear_finished"); schedulePoll(0); });
  $("#shOpenFolder").addEventListener("click", () => call("share_show", null));
  $("#shTransfers").addEventListener("click", async (e) => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.txShow) call("share_show", Number(b.dataset.txShow));
    else if (b.dataset.txCancel) { await call("share_cancel", Number(b.dataset.txCancel)); schedulePoll(0); }
    else if (b.dataset.txRetry) { const r = await call("share_retry", Number(b.dataset.txRetry)); if (!r.ok) toast(r.error || "Couldn't send", 5000); schedulePoll(0); }
    else if (b.dataset.txPin) { const row = SH.data.transfers.find((t) => t.id === Number(b.dataset.txPin)); if (row) openPin(row); }
    else if (b.dataset.txCopy) {
      const r = await call("share_copy", Number(b.dataset.txCopy));
      let ok = r.ok;
      if (!ok && r.text) { try { await navigator.clipboard.writeText(r.text); ok = true; } catch (_) { /* ignore */ } }
      toast(ok ? "Copied" : "Couldn't copy");
    }
  });
  // incoming pop-up
  $("#askAlways").addEventListener("click", () => { SH.always = !SH.always; $("#askAlways").setAttribute("aria-checked", String(SH.always)); });
  $("#askYes").addEventListener("click", () => answerAsk(true));
  $("#askNo").addEventListener("click", () => answerAsk(false));
  // drag & drop onto the Share page (Python gets the paths from pywebview)
  const dz = $("#shDrop");
  ["dragenter", "dragover"].forEach((ev) => document.addEventListener(ev, () => { if (S.page === "share") dz.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => document.addEventListener(ev, (e) => {
    if (ev === "drop" || !e.relatedTarget) dz.classList.remove("over");
    if (ev === "drop" && S.page === "share") { SH.sig.items = null; setTimeout(() => schedulePoll(0), 200); }
  }));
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
  document.body.classList.toggle("side-collapsed", !!S.settings.sidebar_collapsed);
  $("#headDevice").textContent = S.settings.share_alias || "";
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
  navigate(S.settings.last_page || "projects");
  onShare(await call("share_state"));
  poll();
  pollLoop();
}
wire();
window.addEventListener("pywebviewready", start);
start();
