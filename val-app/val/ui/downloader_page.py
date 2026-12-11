"""The YouTube downloader page: paste a link, pick what you want, watch the queue."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from val.config import Settings, project_root
from val.modules.downloader import engine
from val.modules.downloader.engine import Job, JobState, LinkInfo
from val.modules.downloader.options import (AUDIO_FORMATS, CONTAINERS, VIDEO_QUALITIES, DownloadOptions,
                                            OptionsError, validate)
from val.modules.downloader.transcribe import transcribe_job
from val.tools import whisper_models
from val.ui.updates_section import _open_folder

QUALITY_LABELS = {"best": "Best available", **{q: f"{q}p" for q in VIDEO_QUALITIES if q != "best"}}
AUDIO_LABELS = {"mp3": "MP3", "m4a": "M4A (AAC)", "opus": "Opus", "original": "Original (no conversion)"}
FINISHED = (JobState.DONE, JobState.FAILED, JobState.CANCELLED)


def _fmt_duration(sec) -> str:
    if not sec:
        return ""
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class DownloaderPage(ttk.Frame):
    def __init__(self, master, settings: Settings):
        super().__init__(master, padding=16)
        self.settings = settings
        self.ui_q: queue.Queue = queue.Queue()
        self.work_q: queue.Queue = queue.Queue()
        self.jobs: dict[int, Job] = {}
        self.info: LinkInfo | None = None
        self.looking_up = False
        saved = settings.get("downloader") or {}
        self.opts = DownloadOptions.from_dict({"output_dir": str(project_root() / "downloads"), **saved})
        self._build()
        self._load_options_into_ui()
        threading.Thread(target=self._worker, daemon=True).start()
        self.after(100, self._poll)

    # ================================================================== layout
    def _build(self) -> None:
        self.columnconfigure(0, weight=1)
        ttk.Label(self, text="YouTube downloader", style="Title.TLabel").grid(row=0, column=0, sticky="w")

        # ---- link
        link = ttk.Frame(self)
        link.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        link.columnconfigure(0, weight=1)
        self.url = tk.StringVar()
        entry = ttk.Entry(link, textvariable=self.url)
        entry.grid(row=0, column=0, sticky="ew")
        entry.bind("<Return>", lambda e: self.look_up())
        ttk.Button(link, text="Paste", command=self._paste).grid(row=0, column=1, padx=(6, 0))
        self.lookup_btn = ttk.Button(link, text="Look up", command=self.look_up)
        self.lookup_btn.grid(row=0, column=2, padx=(6, 0))

        # ---- what the link is
        card = ttk.Frame(self)
        card.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.info_title = tk.StringVar(value="Paste a YouTube link (video, Short or playlist) and press Look up.")
        self.info_meta = tk.StringVar()
        ttk.Label(card, textvariable=self.info_title, style="Name.TLabel", wraplength=820).pack(anchor="w")
        ttk.Label(card, textvariable=self.info_meta, style="Muted.TLabel").pack(anchor="w")
        pl = ttk.Frame(card)
        pl.pack(anchor="w", pady=(4, 0))
        self.whole_playlist = tk.BooleanVar()
        self.playlist_chk = ttk.Checkbutton(pl, text="Download the whole playlist", variable=self.whole_playlist,
                                            command=self._sync_states)
        self.playlist_chk.pack(side="left")
        ttk.Label(pl, text="   Only items:").pack(side="left")
        self.playlist_items = tk.StringVar()
        self.items_entry = ttk.Entry(pl, textvariable=self.playlist_items, width=12)
        self.items_entry.pack(side="left", padx=4)
        ttk.Label(pl, text="e.g. 1-5,8 (empty = all)", style="Muted.TLabel").pack(side="left")
        self.playlist_row = pl

        # ---- options: two columns
        opts = ttk.Frame(self)
        opts.grid(row=3, column=0, sticky="ew", pady=(12, 0))
        opts.columnconfigure(0, weight=1)
        opts.columnconfigure(1, weight=1)

        fmt = ttk.LabelFrame(opts, text="What to save", padding=10)
        fmt.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        self.mode = tk.StringVar(value="video")
        ttk.Radiobutton(fmt, text="Video", value="video", variable=self.mode, command=self._sync_states
                        ).grid(row=0, column=0, sticky="w")
        ttk.Label(fmt, text="Quality").grid(row=1, column=0, sticky="w", padx=(20, 6))
        self.quality = tk.StringVar()
        self.quality_box = ttk.Combobox(fmt, textvariable=self.quality, state="readonly", width=16,
                                        values=list(QUALITY_LABELS.values()))
        self.quality_box.grid(row=1, column=1, sticky="w", pady=2)
        ttk.Label(fmt, text="File type").grid(row=2, column=0, sticky="w", padx=(20, 6))
        self.container = tk.StringVar()
        self.container_box = ttk.Combobox(fmt, textvariable=self.container, state="readonly", width=16,
                                          values=CONTAINERS)
        self.container_box.grid(row=2, column=1, sticky="w", pady=2)
        ttk.Radiobutton(fmt, text="Audio only", value="audio", variable=self.mode, command=self._sync_states
                        ).grid(row=3, column=0, sticky="w", pady=(8, 0))
        ttk.Label(fmt, text="Format").grid(row=4, column=0, sticky="w", padx=(20, 6))
        self.audio_format = tk.StringVar()
        self.audio_box = ttk.Combobox(fmt, textvariable=self.audio_format, state="readonly", width=22,
                                      values=list(AUDIO_LABELS.values()))
        self.audio_box.grid(row=4, column=1, sticky="w", pady=2)

        ex = ttk.LabelFrame(opts, text="Extras", padding=10)
        ex.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        self.clip = tk.BooleanVar()
        ttk.Checkbutton(ex, text="Only part of it:", variable=self.clip, command=self._sync_states
                        ).grid(row=0, column=0, sticky="w")
        clip = ttk.Frame(ex)
        clip.grid(row=0, column=1, sticky="w")
        self.clip_start, self.clip_end = tk.StringVar(), tk.StringVar()
        ttk.Label(clip, text="from").pack(side="left")
        self.start_entry = ttk.Entry(clip, textvariable=self.clip_start, width=9)
        self.start_entry.pack(side="left", padx=3)
        ttk.Label(clip, text="to").pack(side="left")
        self.end_entry = ttk.Entry(clip, textvariable=self.clip_end, width=9)
        self.end_entry.pack(side="left", padx=3)
        ttk.Label(clip, text="m:ss", style="Muted.TLabel").pack(side="left")

        self.subtitles = tk.BooleanVar()
        ttk.Checkbutton(ex, text="YouTube subtitles, languages:", variable=self.subtitles,
                        command=self._sync_states).grid(row=1, column=0, sticky="w", pady=(6, 0))
        subs = ttk.Frame(ex)
        subs.grid(row=1, column=1, sticky="w", pady=(6, 0))
        self.sub_langs = tk.StringVar()
        self.sub_entry = ttk.Entry(subs, textvariable=self.sub_langs, width=10)
        self.sub_entry.pack(side="left", padx=3)
        self.embed_subs = tk.BooleanVar()
        self.embed_subs_chk = ttk.Checkbutton(subs, text="put inside video", variable=self.embed_subs)
        self.embed_subs_chk.pack(side="left")

        self.embed_metadata = tk.BooleanVar()
        ttk.Checkbutton(ex, text="Add title, thumbnail and chapters to the file", variable=self.embed_metadata
                        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))

        self.transcribe = tk.BooleanVar()
        self.transcribe_chk = ttk.Checkbutton(ex, text="Transcribe with Whisper:", variable=self.transcribe,
                                              command=self._sync_states)
        self.transcribe_chk.grid(row=3, column=0, sticky="w", pady=(6, 0))
        wh = ttk.Frame(ex)
        wh.grid(row=3, column=1, sticky="w", pady=(6, 0))
        self.whisper_model = tk.StringVar()
        self.model_box = ttk.Combobox(wh, textvariable=self.whisper_model, state="readonly", width=9)
        self.model_box.pack(side="left", padx=3)
        ttk.Label(wh, text="language").pack(side="left")
        self.whisper_language = tk.StringVar()
        self.lang_entry = ttk.Entry(wh, textvariable=self.whisper_language, width=6)
        self.lang_entry.pack(side="left", padx=3)
        ttk.Label(wh, text="empty = auto", style="Muted.TLabel").pack(side="left")
        self.whisper_hint = tk.StringVar()
        ttk.Label(ex, textvariable=self.whisper_hint, style="Muted.TLabel").grid(row=4, column=0, columnspan=2,
                                                                                sticky="w")

        # ---- save to + go
        save = ttk.Frame(self)
        save.grid(row=4, column=0, sticky="ew", pady=(12, 0))
        save.columnconfigure(1, weight=1)
        ttk.Label(save, text="Save to").grid(row=0, column=0, padx=(0, 6))
        self.output_dir = tk.StringVar()
        ttk.Entry(save, textvariable=self.output_dir).grid(row=0, column=1, sticky="ew")
        ttk.Button(save, text="Browse…", command=self._browse).grid(row=0, column=2, padx=(6, 0))
        ttk.Button(save, text="Open", command=lambda: self._open_dir(self.output_dir.get())
                   ).grid(row=0, column=3, padx=(6, 0))
        self.download_btn = ttk.Button(save, text="Download", style="Accent.TButton", command=self.download)
        self.download_btn.grid(row=0, column=4, padx=(12, 0))

        # ---- queue
        qf = ttk.LabelFrame(self, text="Downloads", padding=8)
        qf.grid(row=5, column=0, sticky="nsew", pady=(14, 0))
        self.rowconfigure(5, weight=1)
        qf.columnconfigure(0, weight=1)
        qf.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(qf, columns=("status", "progress", "detail"), show="tree headings", height=6,
                                 selectmode="browse")
        self.tree.heading("#0", text="Title")
        self.tree.heading("status", text="Status")
        self.tree.heading("progress", text="Progress")
        self.tree.heading("detail", text="Details")
        self.tree.column("#0", width=360)
        self.tree.column("status", width=100)
        self.tree.column("progress", width=80, anchor="e")
        self.tree.column("detail", width=280)
        self.tree.grid(row=0, column=0, sticky="nsew")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._sync_queue_buttons())
        self.tree.bind("<Double-1>", lambda e: self._open_selected())
        btns = ttk.Frame(qf)
        btns.grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.cancel_btn = ttk.Button(btns, text="Cancel", state="disabled", command=self._cancel_selected)
        self.cancel_btn.pack(side="left")
        self.show_btn = ttk.Button(btns, text="Show file", state="disabled", command=self._open_selected)
        self.show_btn.pack(side="left", padx=6)
        self.error_btn = ttk.Button(btns, text="Why did it fail?", state="disabled", command=self._show_error)
        self.error_btn.pack(side="left")
        ttk.Button(btns, text="Clear finished", command=self._clear_finished).pack(side="left", padx=6)

        log = ttk.Frame(self)
        log.grid(row=6, column=0, sticky="ew", pady=(8, 0))
        log.columnconfigure(0, weight=1)
        self.log = tk.Text(log, height=5, wrap="word", state="disabled", font="TkFixedFont", relief="flat",
                           background="#f6f6f6")
        self.log.grid(row=0, column=0, sticky="ew")
        sb = ttk.Scrollbar(log, command=self.log.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.log["yscrollcommand"] = sb.set

    # ================================================================== options <-> UI
    def _load_options_into_ui(self) -> None:
        o = self.opts
        self.mode.set(o.mode)
        self.quality.set(QUALITY_LABELS.get(o.quality, "1080p"))
        self.container.set(o.container)
        self.audio_format.set(AUDIO_LABELS.get(o.audio_format, "MP3"))
        self.clip.set(False)
        self.subtitles.set(o.subtitles)
        self.sub_langs.set(o.sub_langs)
        self.embed_subs.set(o.embed_subs)
        self.embed_metadata.set(o.embed_metadata)
        self.transcribe.set(o.transcribe)
        self.whisper_language.set(o.whisper_language)
        self.output_dir.set(o.output_dir)
        self.on_show()

    def _options_from_ui(self) -> DownloadOptions:
        q = {v: k for k, v in QUALITY_LABELS.items()}.get(self.quality.get(), "1080")
        a = {v: k for k, v in AUDIO_LABELS.items()}.get(self.audio_format.get(), "mp3")
        is_pl = bool(self.info and self.info.is_playlist)
        return DownloadOptions(
            output_dir=self.output_dir.get().strip(), mode=self.mode.get(), quality=q,
            container=self.container.get() or "mp4", audio_format=a,
            clip_start=self.clip_start.get() if self.clip.get() else "",
            clip_end=self.clip_end.get() if self.clip.get() else "",
            subtitles=self.subtitles.get(), sub_langs=self.sub_langs.get(), embed_subs=self.embed_subs.get(),
            embed_metadata=self.embed_metadata.get(),
            whole_playlist=is_pl and self.whole_playlist.get(),
            playlist_items=self.playlist_items.get() if is_pl and self.whole_playlist.get() else "",
            transcribe=self.transcribe.get() and bool(self.whisper_model.get()),
            whisper_model=self.whisper_model.get() or "small",
            whisper_language=self.whisper_language.get().strip())

    def _remember(self, o: DownloadOptions) -> None:
        keep = o.to_dict()
        for k in ("clip_start", "clip_end", "whole_playlist", "playlist_items"):  # per-link choices
            keep.pop(k, None)
        self.settings.set("downloader", keep)

    def on_show(self) -> None:
        """Called when the page is shown, e.g. after models were downloaded in Settings."""
        models = [m.name for m in whisper_models.list_models() if m.downloaded]
        self.model_box["values"] = models
        if models:
            want = self.opts.whisper_model
            self.whisper_model.set(want if want in models else models[0])
            self.whisper_hint.set("Saves a .txt transcript and .whisper.srt subtitles next to the file.")
        else:
            self.whisper_model.set("")
            self.transcribe.set(False)
            self.whisper_hint.set("To transcribe, download a Whisper model in Settings > Tools & updates.")
        self._sync_states()

    def _sync_states(self) -> None:
        def st(widget, on):
            widget.configure(state=("readonly" if isinstance(widget, ttk.Combobox) else "normal") if on else "disabled")
        video = self.mode.get() == "video"
        st(self.quality_box, video)
        st(self.container_box, video)
        st(self.audio_box, not video)
        st(self.start_entry, self.clip.get())
        st(self.end_entry, self.clip.get())
        st(self.sub_entry, self.subtitles.get())
        st(self.embed_subs_chk, self.subtitles.get() and video)
        has_models = bool(self.model_box["values"])
        st(self.transcribe_chk, has_models)
        st(self.model_box, has_models and self.transcribe.get())
        st(self.lang_entry, has_models and self.transcribe.get())
        is_pl = bool(self.info and self.info.is_playlist)
        st(self.playlist_chk, is_pl and self.info.has_single_video)
        st(self.items_entry, is_pl and self.whole_playlist.get())
        if is_pl:
            self.playlist_row.pack(anchor="w", pady=(4, 0))
        else:
            self.playlist_row.pack_forget()

    # ================================================================== look up
    def _paste(self) -> None:
        try:
            self.url.set(self.clipboard_get().strip())
        except tk.TclError:
            return
        self.look_up()

    def look_up(self, then_download: bool = False) -> None:
        url = self.url.get().strip()
        if not url or self.looking_up:
            return
        self.looking_up = True
        self.lookup_btn.configure(state="disabled")
        self.info_title.set("Looking up…")
        self.info_meta.set(url)

        def work():
            try:
                self.ui_q.put(("info", engine.fetch_info(url), None, then_download))
            except Exception as e:  # noqa: BLE001
                self.ui_q.put(("info", None, engine._clean_error(str(e)), False))
        threading.Thread(target=work, daemon=True).start()

    def _show_info(self, info: LinkInfo | None, error: str | None, then_download: bool) -> None:
        self.looking_up = False
        self.lookup_btn.configure(state="normal")
        self.info = info
        if error or not info:
            self.info_title.set("Couldn't look up that link.")
            self.info_meta.set((error or "").splitlines()[0][:200])
            self._log("Error: " + (error or "unknown"))
            self._sync_states()
            return
        self.info_title.set(info.title)
        if info.is_playlist:
            self.info_meta.set(" · ".join(p for p in (info.uploader, f"Playlist of {info.count} videos") if p))
            self.whole_playlist.set(True)
            self.playlist_chk.configure(text=f"Download the whole playlist ({info.count} videos)")
        else:
            subs = "YouTube subtitles" if info.sub_langs else ("auto subtitles" if info.auto_sub_langs else "")
            best = f"up to {info.heights[0]}p" if info.heights else ""
            self.info_meta.set(" · ".join(p for p in (info.uploader, _fmt_duration(info.duration), best, subs) if p))
            self._limit_qualities(info.heights)
        self._sync_states()
        if then_download:
            self.download()

    def _limit_qualities(self, heights: list[int]) -> None:
        values = ["best"] + [q for q in VIDEO_QUALITIES[1:] if not heights or int(q) <= max(heights)]
        self.quality_box["values"] = [QUALITY_LABELS[v] for v in values]
        if self.quality.get() not in self.quality_box["values"]:
            self.quality.set(QUALITY_LABELS["best"])

    # ================================================================== download
    def download(self) -> None:
        url = self.url.get().strip()
        if not url:
            messagebox.showinfo("V.A.L", "Paste a link first.", parent=self)
            return
        if not self.info or self.info.url != url:
            self.look_up(then_download=True)
            return
        o = self._options_from_ui()
        try:
            validate(o)
            Path(o.output_dir).mkdir(parents=True, exist_ok=True)
        except (OptionsError, OSError) as e:
            messagebox.showerror("V.A.L", str(e), parent=self)
            return
        self._remember(o)
        self.opts = o
        title = self.info.title
        if o.whole_playlist:
            title += f"  (playlist{', items ' + o.playlist_items if o.playlist_items else ''})"
        if o.clip_start or o.clip_end:
            title += f"  [{o.clip_start or '0:00'}–{o.clip_end or 'end'}]"
        job = Job(url=url, title=title, options=o)
        self.jobs[job.id] = job
        self.tree.insert("", "end", iid=str(job.id), text=job.title, values=(job.state.value, "", "Waiting"))
        self.work_q.put(job)

    def _worker(self) -> None:
        """One download at a time, in order."""
        while True:
            job = self.work_q.get()
            if job.cancelled:
                job.state = JobState.CANCELLED
                job.detail = "Cancelled"
                self.ui_q.put(("job", job.id))
                continue
            engine.run_job(job, on_change=lambda j: self.ui_q.put(("job", j.id)),
                           on_log=lambda line: self.ui_q.put(("log", line)),
                           transcriber=transcribe_job)

    # ================================================================== queue UI
    def _poll(self) -> None:
        try:
            changed: set[int] = set()
            for _ in range(500):
                item = self.ui_q.get_nowait()
                if item[0] == "job":
                    changed.add(item[1])
                elif item[0] == "log":
                    self._log(item[1])
                elif item[0] == "info":
                    self._show_info(item[1], item[2], item[3])
        except queue.Empty:
            pass
        finally:
            for jid in changed:
                self._render_job(self.jobs[jid])
            if changed:
                self._sync_queue_buttons()
            self.after(150, self._poll)

    def _render_job(self, job: Job) -> None:
        iid = str(job.id)
        if not self.tree.exists(iid):
            return
        if job.state in (JobState.DONE,):
            prog = "100%"
        elif job.state in FINISHED or job.state == JobState.QUEUED:
            prog = ""
        else:
            prog = "…" if job.fraction is None else f"{job.fraction:.0%}"
        status = job.state.value
        detail = " · ".join(p for p in (job.item, job.detail) if p)
        self.tree.item(iid, values=(status, prog, detail))

    def _selected_job(self) -> Job | None:
        sel = self.tree.selection()
        return self.jobs.get(int(sel[0])) if sel else None

    def _sync_queue_buttons(self) -> None:
        job = self._selected_job()
        self.cancel_btn.configure(state="normal" if job and job.state not in FINISHED else "disabled")
        self.show_btn.configure(state="normal" if job and job.files else "disabled")
        self.error_btn.configure(state="normal" if job and job.state == JobState.FAILED else "disabled")

    def _cancel_selected(self) -> None:
        job = self._selected_job()
        if job:
            job.cancel()
            if job.state == JobState.QUEUED:
                job.state = JobState.CANCELLED
                job.detail = "Cancelled"
            self._render_job(job)
            self._sync_queue_buttons()

    def _open_selected(self) -> None:
        job = self._selected_job()
        if job and job.files:
            self._open_dir(str(Path(job.files[0]).parent))

    def _show_error(self) -> None:
        job = self._selected_job()
        if job and job.error:
            messagebox.showerror("Download failed", job.error, parent=self)

    def _clear_finished(self) -> None:
        for jid, job in list(self.jobs.items()):
            if job.state in FINISHED:
                self.tree.delete(str(jid))
                del self.jobs[jid]
        self._sync_queue_buttons()

    # ================================================================== misc
    def _browse(self) -> None:
        d = filedialog.askdirectory(parent=self, initialdir=self.output_dir.get() or str(project_root()))
        if d:
            self.output_dir.set(d)

    def _open_dir(self, path: str) -> None:
        p = Path(path)
        if not p.exists():
            p.mkdir(parents=True, exist_ok=True)
        _open_folder(p)

    def _log(self, line: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", line + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")
