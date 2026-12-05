"""Settings > Tools & updates.

One row per tool (installed / latest / status / action), a "Check all" button,
the yt-dlp release channel, a progress area, and a Whisper models manager.

All network and install work runs on a background thread; results come back
through a queue that the Tk main loop polls, because Tk isn't thread-safe.
"""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk
from typing import Callable

from val.config import Settings, models_dir
from val.tools import whisper_models
from val.tools.components import CheckResult, Component, Status, default_components

STATUS_COLORS = {
    Status.UP_TO_DATE: "#1a7f37",
    Status.UPDATE_AVAILABLE: "#b35900",
    Status.NOT_INSTALLED: "#b42318",
    Status.ERROR: "#b42318",
    Status.CUSTOM_BUILD: "#555555",
    Status.NOT_CHECKED: "#777777",
}

# Ask before these, since they're large downloads.
CONFIRM_BEFORE_INSTALL = {"ffmpeg": "Download ffmpeg (about 100 MB)?"}


class _Row:
    def __init__(self, comp: Component):
        self.comp = comp
        self.installed = tk.StringVar(value="—")
        self.latest = tk.StringVar(value="—")
        self.status = tk.StringVar(value=Status.NOT_CHECKED.value)
        self.detail = tk.StringVar(value=comp.description)
        self.status_label: ttk.Label
        self.button: ttk.Button
        self.result: CheckResult | None = None


class UpdatesSection(ttk.Frame):
    def __init__(self, master, settings: Settings, components: list[Component] | None = None):
        super().__init__(master, padding=16)
        self.settings = settings
        self.components = components or default_components(settings)
        self.rows: dict[str, _Row] = {}
        self.q: queue.Queue = queue.Queue()
        self.busy = False
        self._build()
        self._refresh_models()
        self.after(100, self._poll)

    # ------------------------------------------------------------------ layout
    def _build(self) -> None:
        self.columnconfigure(0, weight=1)

        header = ttk.Frame(self)
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text="Tools & updates", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(header, text="The downloader relies on these tools. Check for updates whenever downloads start failing.",
                  style="Muted.TLabel").grid(row=1, column=0, sticky="w")
        self.last_checked = tk.StringVar(value=self._last_checked_text())
        ttk.Label(header, textvariable=self.last_checked, style="Muted.TLabel").grid(row=0, column=1, sticky="e", padx=(0, 8))
        self.check_btn = ttk.Button(header, text="Check all", command=self.check_all)
        self.check_btn.grid(row=0, column=2, rowspan=2, sticky="e")

        table = ttk.Frame(self)
        table.grid(row=1, column=0, sticky="ew", pady=(14, 4))
        table.columnconfigure(0, weight=1)
        for col, text in enumerate(["Component", "Installed", "Latest", "Status", ""]):
            ttk.Label(table, text=text, style="Head.TLabel").grid(row=0, column=col, sticky="w", padx=6, pady=(0, 4))
        ttk.Separator(table).grid(row=1, column=0, columnspan=5, sticky="ew")

        r = 2
        for comp in self.components:
            row = _Row(comp)
            self.rows[comp.key] = row
            name_box = ttk.Frame(table)
            name_box.grid(row=r, column=0, sticky="w", padx=6, pady=6)
            ttk.Label(name_box, text=comp.name, style="Name.TLabel").pack(anchor="w")
            ttk.Label(name_box, textvariable=row.detail, style="Muted.TLabel", wraplength=360,
                      justify="left").pack(anchor="w")
            ttk.Label(table, textvariable=row.installed).grid(row=r, column=1, sticky="w", padx=6)
            ttk.Label(table, textvariable=row.latest).grid(row=r, column=2, sticky="w", padx=6)
            row.status_label = ttk.Label(table, textvariable=row.status, foreground=STATUS_COLORS[Status.NOT_CHECKED])
            row.status_label.grid(row=r, column=3, sticky="w", padx=6)
            row.button = ttk.Button(table, text="Update", width=10, state="disabled",
                                    command=lambda k=comp.key: self.update_component(k))
            row.button.grid(row=r, column=4, sticky="e", padx=6)
            ttk.Separator(table).grid(row=r + 1, column=0, columnspan=5, sticky="ew")
            r += 2

        # yt-dlp release channel
        chan = ttk.Frame(self)
        chan.grid(row=2, column=0, sticky="w", pady=(6, 0))
        ttk.Label(chan, text="yt-dlp release channel:").pack(side="left")
        self.channel = tk.StringVar(value=self.settings.get("ytdlp_channel", "stable"))
        box = ttk.Combobox(chan, textvariable=self.channel, values=["stable", "nightly"], width=9, state="readonly")
        box.pack(side="left", padx=6)
        box.bind("<<ComboboxSelected>>", self._channel_changed)
        ttk.Label(chan, text="Nightly gets YouTube fixes days sooner, but is less tested.",
                  style="Muted.TLabel").pack(side="left", padx=6)

        # progress + log
        prog = ttk.LabelFrame(self, text="Activity", padding=8)
        prog.grid(row=3, column=0, sticky="nsew", pady=(14, 0))
        prog.columnconfigure(0, weight=1)
        self.progress_text = tk.StringVar(value="Idle")
        ttk.Label(prog, textvariable=self.progress_text).grid(row=0, column=0, sticky="w")
        self.progress = ttk.Progressbar(prog, mode="determinate", maximum=100)
        self.progress.grid(row=1, column=0, sticky="ew", pady=4)
        log_box = ttk.Frame(prog)
        log_box.grid(row=2, column=0, sticky="nsew")
        log_box.columnconfigure(0, weight=1)
        self.log = tk.Text(log_box, height=6, wrap="word", state="disabled", font="TkFixedFont",
                           relief="flat", background="#f6f6f6")
        self.log.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(log_box, command=self.log.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.log["yscrollcommand"] = sb.set

        # whisper models
        models = ttk.LabelFrame(self, text="Whisper models", padding=8)
        models.grid(row=4, column=0, sticky="nsew", pady=(14, 0))
        models.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(models, columns=("size", "notes", "state"), show="tree headings",
                                 height=len(whisper_models.MODELS), selectmode="browse")
        self.tree.heading("#0", text="Model")
        self.tree.heading("size", text="Download size")
        self.tree.heading("notes", text="Good for")
        self.tree.heading("state", text="On this PC")
        self.tree.column("#0", width=110)
        self.tree.column("size", width=110)
        self.tree.column("notes", width=260)
        self.tree.column("state", width=120)
        self.tree.grid(row=0, column=0, sticky="nsew")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._update_model_buttons())
        btns = ttk.Frame(models)
        btns.grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.dl_model_btn = ttk.Button(btns, text="Download", state="disabled", command=self.download_model)
        self.dl_model_btn.pack(side="left")
        self.rm_model_btn = ttk.Button(btns, text="Delete", state="disabled", command=self.delete_model)
        self.rm_model_btn.pack(side="left", padx=6)
        ttk.Button(btns, text="Open models folder", command=lambda: _open_folder(models_dir())).pack(side="left")

    # ------------------------------------------------------------------ actions
    def check_all(self) -> None:
        def work(progress):
            for comp in self.components:
                progress(f"Checking {comp.name}…", None)
                self.q.put(("result", comp.key, comp.check()))
        self._run("Checking for updates", work, on_done=self._after_check_all)

    def _after_check_all(self, _result) -> None:
        self.settings.set("last_checked", datetime.now().isoformat(timespec="minutes"))
        self.last_checked.set(self._last_checked_text())
        n = sum(1 for r in self.rows.values() if r.result and r.result.status == Status.UPDATE_AVAILABLE)
        self._finish(f"{n} update{'s' if n != 1 else ''} available." if n else "Everything is up to date.")

    def update_component(self, key: str) -> None:
        row = self.rows[key]
        question = CONFIRM_BEFORE_INSTALL.get(key)
        if question and not messagebox.askyesno("V.A.L", question, parent=self):
            return

        def work(progress):
            msg = row.comp.update(progress)
            progress(f"Re-checking {row.comp.name}…", None)
            self.q.put(("result", key, row.comp.check()))
            return msg
        self._run(f"Updating {row.comp.name}", work, on_done=lambda msg: self._finish(msg))

    def _channel_changed(self, _event=None) -> None:
        self.settings.set("ytdlp_channel", self.channel.get())
        row = self.rows.get("ytdlp")
        if row and not self.busy:
            self._run("Checking yt-dlp", lambda p: self.q.put(("result", "ytdlp", row.comp.check())),
                      on_done=lambda _: self._finish("Checked yt-dlp."))

    def download_model(self) -> None:
        name = self._selected_model()
        if not name:
            return
        size = dict((n, s) for n, s, _ in whisper_models.MODELS)[name]
        if not messagebox.askyesno("V.A.L", f"Download the Whisper '{name}' model ({size})?", parent=self):
            return

        def work(progress):
            progress(f"Downloading Whisper '{name}' model ({size})… this can take a while", None)
            whisper_models.download(name)
            return f"Whisper '{name}' model downloaded."
        self._run("Downloading model", work, on_done=lambda msg: (self._refresh_models(), self._finish(msg)))

    def delete_model(self) -> None:
        name = self._selected_model()
        if name and messagebox.askyesno("V.A.L", f"Delete the Whisper '{name}' model from this PC?", parent=self):
            whisper_models.delete(name)
            self._refresh_models()
            self._log(f"Deleted Whisper '{name}' model.")

    # ------------------------------------------------------------------ background plumbing
    def _run(self, title: str, work: Callable, on_done: Callable) -> None:
        if self.busy:
            return
        self._set_busy(True)
        self._log(f"— {title} —")

        def progress(msg: str, frac: float | None = None):
            self.q.put(("progress", msg, frac))

        def target():
            try:
                self.q.put(("done", on_done, work(progress), None))
            except Exception as e:
                self.q.put(("done", on_done, None, e))
        threading.Thread(target=target, daemon=True).start()

    def _poll(self) -> None:
        try:
            self._drain_queue()
        finally:
            self.after(100, self._poll)

    def _drain_queue(self) -> None:
        try:
            while True:
                item = self.q.get_nowait()
                kind = item[0]
                if kind == "progress":
                    self._show_progress(item[1], item[2])
                elif kind == "result":
                    self._apply_result(item[1], item[2])
                elif kind == "done":
                    _, on_done, result, error = item
                    if error:
                        self._finish(f"Failed: {error}", error=True)
                    else:
                        on_done(result)
        except queue.Empty:
            pass

    def _show_progress(self, msg: str, frac: float | None) -> None:
        if frac is None:
            if str(self.progress["mode"]) != "indeterminate":
                self.progress.configure(mode="indeterminate")
                self.progress.start(12)
            if msg != self.progress_text.get():
                self._log(msg)
        else:
            if str(self.progress["mode"]) != "determinate":
                self.progress.stop()
                self.progress.configure(mode="determinate")
            self.progress["value"] = frac * 100
            msg = f"{msg}  {frac:.0%}"
        self.progress_text.set(msg)

    def _apply_result(self, key: str, res: CheckResult) -> None:
        row = self.rows[key]
        row.result = res
        row.installed.set(res.installed.version or "—")
        row.latest.set(res.latest or "—")
        row.status.set(res.status.value)
        row.status_label.configure(foreground=STATUS_COLORS[res.status])
        detail = [row.comp.description]
        if res.installed.path:
            detail.append(res.installed.path)
        for extra in (res.installed.note, res.message):
            if extra:
                detail.append(extra)
        supported, why = row.comp.update_supported()
        if not supported and res.status in (Status.UPDATE_AVAILABLE, Status.NOT_INSTALLED):
            detail.append(why)
        row.detail.set("\n".join(detail))
        self._update_row_button(row)

    def _update_row_button(self, row: _Row) -> None:
        res = row.result
        supported, _ = row.comp.update_supported()
        label = "Install" if res and res.status == Status.NOT_INSTALLED else "Update"
        actionable = bool(res) and res.status in (Status.UPDATE_AVAILABLE, Status.NOT_INSTALLED, Status.CUSTOM_BUILD)
        row.button.configure(text=label, state="normal" if (supported and actionable and not self.busy) else "disabled")

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.check_btn.configure(state="disabled" if busy else "normal")
        for row in self.rows.values():
            self._update_row_button(row)
        self._update_model_buttons()

    def _finish(self, msg: str, error: bool = False) -> None:
        self.progress.stop()
        self.progress.configure(mode="determinate")
        self.progress["value"] = 0 if error else 100
        self.progress_text.set(msg)
        self._log(msg)
        self._set_busy(False)
        if error:
            messagebox.showerror("V.A.L", msg, parent=self)

    def _log(self, line: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", line + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    # ------------------------------------------------------------------ models list
    def _refresh_models(self) -> None:
        selected = self._selected_model()
        self.tree.delete(*self.tree.get_children())
        for m in whisper_models.list_models():
            state = whisper_models.human_size(m.size_on_disk) if m.downloaded else "Not downloaded"
            self.tree.insert("", "end", iid=m.name, text=m.name, values=(m.approx_size, m.notes, state))
        if selected:
            self.tree.selection_set(selected)
        self._update_model_buttons()

    def _selected_model(self) -> str | None:
        sel = self.tree.selection()
        return sel[0] if sel else None

    def _update_model_buttons(self) -> None:
        name = self._selected_model()
        have = bool(name) and whisper_models.is_downloaded(name)
        self.dl_model_btn.configure(state="normal" if name and not have and not self.busy else "disabled")
        self.rm_model_btn.configure(state="normal" if have and not self.busy else "disabled")

    def _last_checked_text(self) -> str:
        ts = self.settings.get("last_checked")
        if not ts:
            return "Never checked"
        try:
            return "Last checked " + datetime.fromisoformat(ts).strftime("%d %b %Y, %H:%M")
        except ValueError:
            return "Last checked " + ts


def _open_folder(path) -> None:
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])
