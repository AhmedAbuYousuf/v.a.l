"""The bridge between the web UI and V.A.L's Python code.

pywebview exposes every public method of `Api` to JavaScript as
`window.pywebview.api.<name>(...)`, returning a Promise. Each call runs on its own
thread, so slow work (look-ups, update checks) never freezes the window.

Downloads run one at a time on a worker thread. The UI asks for changes with
`poll()` a few times a second instead of being pushed to, which keeps this
simple and robust.
"""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
from collections import deque
from datetime import datetime
from pathlib import Path

from val.config import Settings, app_home, download_dir, models_dir, safe_name
from val.modules.share.service import ShareService, human
from val.modules.projects.store import ProjectStore
from val.modules.splitter.thumbs import ThumbMaker
from val.modules.extractor.engine import Extractor
from val.modules.extractor import export as ex_export, langs as ex_langs
from val.tools.components import find_tesseract
from val.modules.downloader import engine
from val.modules.downloader.engine import Job, JobState
from val.modules.downloader.options import DownloadOptions, OptionsError, validate
from val.modules.downloader.transcribe import transcribe_job
from val.app.workers import DownloadWorker
from val.modules.splitter import engine as splitter
from val.modules.splitter.engine import SplitJob, SplitState
from val.tools import whisper_models
from val.tools.components import INSTALLING, Status, UpdateCancelled, default_components

FINISHED = (JobState.DONE, JobState.FAILED, JobState.CANCELLED)
SPLIT_FINISHED = (SplitState.DONE, SplitState.FAILED, SplitState.CANCELLED)
VIDEO_TYPES = ("Video files (*.mp4;*.mkv;*.mov;*.webm;*.m4v;*.avi;*.ts;*.flv;*.wmv)", "All files (*.*)")

VIDEO_QUALITY = {"Best available": "best", "2160p": "2160", "1440p": "1440", "1080p": "1080",
                 "720p": "720", "480p": "480"}
AUDIO_QUALITY = {"Best": "best", "320 kbps": "320", "192 kbps": "192", "128 kbps": "128"}


def open_path(path: Path) -> None:
    path = Path(path)
    if not path.exists():
        path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


class Api:
    # Downloads run in a separate worker process in the real app (see val/app/workers.py).
    # Tests switch this off so they can fake yt-dlp inside the test process.
    PROCESS_DOWNLOADS = True
    # Share (LocalSend) starts with the app when "Visible on the network when V.A.L starts" is on.
    # Tests switch this off so they never open network ports by accident.
    AUTO_START_SHARE = True

    def __init__(self, settings: Settings | None = None):
        self._settings = settings or Settings()
        self._components = {c.key: c for c in default_components(self._settings)}
        self._jobs: dict[int, Job] = {}
        self._order: list[int] = []
        self._work: queue.Queue = queue.Queue()
        self._log: deque = deque(maxlen=400)
        self._log_seq = 0
        self._lock = threading.Lock()
        self._tool_results: dict[str, dict] = {}
        self._activity: dict[str, dict] = {}   # tool key -> {text, frac} while it's being checked/updated
        self._model_dl: dict = {}               # {name, frac, active, error} for the Whisper model being downloaded
        self._model_cancel = threading.Event()
        self._tool_cancel = threading.Event()
        self._infos: dict[str, engine.LinkInfo] = {}
        self._window = None
        self._busy_tool = False
        self._splits: dict[int, SplitJob] = {}
        self._split_order: list[int] = []
        self._split_work: queue.Queue = queue.Queue()
        self._dropped: dict | None = None
        self._downloads = DownloadWorker(self._say, use_process=self.PROCESS_DOWNLOADS)
        self._page = "downloader"
        self._share = ShareService(self._settings, app_home() / "share",
                                   lambda: download_dir(self._settings, "LocalSend"), self._say)
        self._share_items: list[dict] = []      # what's queued on the Share page's "What to send"
        self._projects = ProjectStore(app_home() / "projects")
        self._thumbs = ThumbMaker(app_home() / "cache" / "thumbs")
        self._extractor = Extractor(app_home() / "extractor", find_tesseract)
        self._project_files: list[str] = []     # files dropped on the Projects page, for a task's attachments
        if self.AUTO_START_SHARE and self._settings.get("share_visible_at_start", True):
            threading.Thread(target=self._share.start, daemon=True).start()
        threading.Thread(target=self._worker, daemon=True).start()
        threading.Thread(target=self._split_worker, daemon=True).start()
        if self.PROCESS_DOWNLOADS:
            threading.Thread(target=self._warm_up, daemon=True).start()

    def _warm_up(self) -> None:
        """Pay the slow one-time costs in the background at startup, not on the first click:
        start the download worker, and load yt-dlp here too for Look up."""
        try:
            self._downloads.start()
            import yt_dlp  # noqa: F401
        except Exception:  # noqa: BLE001
            pass

    def _attach(self, window) -> None:
        """Called by the launcher; not part of the JS API (leading underscore)."""
        self._window = window

    def _setup_drop(self) -> None:
        """Let videos be dropped onto the window. pywebview adds the full file path to drop events."""
        try:
            from webview.dom import DOMEventHandler
            doc = self._window.dom.document
            doc.events.dragover += DOMEventHandler(lambda e: None, True, True)
            doc.events.drop += DOMEventHandler(self._on_drop, True, True)
        except Exception as e:  # noqa: BLE001 — older pywebview: the Choose button still works
            self._say(f"Drag and drop isn't available here ({e}). Use Choose a video.")

    def set_page(self, page: str) -> None:
        """The UI says which page is showing, so a dropped file goes to the right module."""
        self._page = str(page)

    def _on_drop(self, event: dict) -> None:
        files = ((event or {}).get("dataTransfer") or (event or {}).get("domTransfer") or {}).get("files") or []
        if not files:
            return
        if self._page == "extractor":
            paths = [p for p in (f.get("pywebviewFullPath") if isinstance(f, dict) else f for f in files) if p]
            self._ex_add(paths)
            return
        if self._page in ("share", "projects"):
            paths = [p for p in (f.get("pywebviewFullPath") if isinstance(f, dict) else f for f in files) if p]
            if self._page == "share":
                self._add_share_paths(paths)
            else:
                with self._lock:
                    self._project_files += [str(p) for p in paths]
            return
        f = files[0]
        path = f.get("pywebviewFullPath") if isinstance(f, dict) else f
        if not path:
            self._dropped = {"ok": False, "error": "Couldn't read where that file is. Use Choose a video instead."}
            return
        self._dropped = self.probe_video(path)

    # ------------------------------------------------------------------ helpers
    def _say(self, line: str) -> None:
        with self._lock:
            self._log_seq += 1
            self._log.append((self._log_seq, datetime.now().strftime("%H:%M:%S"), line))

    def _act(self, key: str, text: str | None = None, frac: float | None = None, cancellable: bool | str = False) -> None:
        """Live status shown in a tool's row. cancellable: True (an update), "model" (a model download) or False."""
        with self._lock:
            if text is None:
                self._activity.pop(key, None)
            else:
                kind = "update" if cancellable is True else (cancellable or None)
                self._activity[key] = {"text": text, "frac": frac, "cancel": kind}

    def cancel_update(self) -> None:
        """Stop the running tool update if it's still downloading."""
        self._tool_cancel.set()

    def cancel_model(self) -> None:
        """Stop the running Whisper model download."""
        self._model_cancel.set()

    def _settings_dict(self) -> dict:
        s = self._settings
        return {"download_dir": str(download_dir(s)), "subfolder_per_module": s.get("subfolder_per_module", True),
                "ytdlp_channel": s.get("ytdlp_channel", "stable"), "sub_langs": s.get("sub_langs", "en"),
                "whisper_model": s.get("whisper_model", "small"), "last_checked": s.get("last_checked"),
                "reduce_effects": bool(s.get("reduce_effects", False)),
                "share_alias": self._share.alias, "share_visible_at_start": bool(s.get("share_visible_at_start", True)),
                "share_pin_on": bool(s.get("share_pin_on", False)), "share_pin": str(s.get("share_pin") or ""),
                "share_auto_accept": bool(s.get("share_auto_accept", True)),
                "share_trusted": len(s.get("share_trusted") or {}),
                "share_folder": str(download_dir(s, "LocalSend")),
                "downloader": s.get("downloader_ui") or {}, "settings_open": s.get("settings_open") or {},
                "sidebar_collapsed": bool(s.get("sidebar_collapsed", False)),
                "extractor_langs": s.get("extractor_langs") or ["eng"], "extractor_auto": s.get("extractor_auto", True) is not False, "last_page": s.get("last_page") or "projects"}

    # ------------------------------------------------------------------ start-up
    def init(self) -> dict:
        return {"settings": self._settings_dict(), "models": self.models(), "tools": self._tool_results}

    # ------------------------------------------------------------------ settings
    def set_setting(self, key: str, value) -> dict:
        allowed = {"download_dir", "subfolder_per_module", "ytdlp_channel", "sub_langs", "whisper_model",
                   "downloader_ui", "reduce_effects", "share_alias", "share_visible_at_start", "share_pin_on",
                   "share_pin", "share_auto_accept", "settings_open", "sidebar_collapsed", "last_page", "extractor_langs", "extractor_auto"}
        if key not in allowed:
            return {"ok": False, "error": f"Unknown setting {key}"}
        if key == "share_alias":
            value = " ".join(str(value or "").split())[:40]
            if not value:
                return {"ok": False, "error": "Give this PC a name."}
        if key == "share_pin":
            value = str(value or "").strip()
            if not (4 <= len(value) <= 12 and value.isdigit()):
                return {"ok": False, "error": "Use 4 to 12 digits for the PIN."}
        if key == "share_pin_on" and value and not str(self._settings.get("share_pin") or "").isdigit():
            import secrets
            self._settings.set("share_pin", f"{secrets.randbelow(1000000):06d}")
        self._settings.set(key, value)
        if key == "share_alias":
            self._share.renamed()
        return {"ok": True, "settings": self._settings_dict()}

    def browse_folder(self) -> str | None:
        if not self._window:
            return None
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "FOLDER", None) or getattr(webview, "FOLDER_DIALOG")
        picked = self._window.create_file_dialog(kind, directory=str(download_dir(self._settings)))
        if not picked:
            return None
        path = picked[0] if isinstance(picked, (list, tuple)) else picked
        self._settings.set("download_dir", path)
        return path

    def open_folder(self, which: str = "downloads") -> None:
        open_path(models_dir() if which == "models" else download_dir(self._settings, "Downloader"))

    def read_clipboard(self) -> str:
        try:
            import tkinter
            r = tkinter.Tk()
            r.withdraw()
            try:
                return r.clipboard_get().strip()
            finally:
                r.destroy()
        except Exception:
            return ""

    # ------------------------------------------------------------------ look up
    def look_up(self, url: str) -> dict:
        url = (url or "").strip()
        if not url:
            return {"ok": False, "error": "Paste a link first."}
        try:
            info = engine.fetch_info(url)
        except Exception as e:  # noqa: BLE001
            msg = engine._clean_error(str(e))
            self._say("Look-up failed: " + msg.splitlines()[0])
            return {"ok": False, "error": msg}
        self._infos[url] = info
        return {"ok": True, "info": info.to_dict()}

    # ------------------------------------------------------------------ downloads
    @staticmethod
    def _download_name(typed, info) -> str:
        """The name typed in the pop-up, unless it's still the title it was filled in with
        (then yt-dlp's own naming, with the video ID, is kept)."""
        name = safe_name(typed or "")
        return "" if not name or name == safe_name(info.title) else name

    def start_download(self, req: dict) -> dict:
        """req: url, mode ('Video'|'Audio only'), quality, format, clip_start, clip_end,
        subs, meta, transcribe, selected (playlist indexes, or None for a single video)."""
        url = (req.get("url") or "").strip()
        info = self._infos.get(url)
        if not info:
            return {"ok": False, "error": "Look the link up first."}
        video = req.get("mode", "Video") == "Video"
        fmt = (req.get("format") or ("MP4" if video else "MP3"))
        quality = req.get("quality") or ("Best available" if video else "Best")
        selected = sorted({int(i) for i in (req.get("selected") or [])})
        if info.is_playlist and not selected:
            return {"ok": False, "error": "Tick at least one video."}
        whole = info.is_playlist
        if whole and len(selected) == len(info.entries):
            items = ""
        else:
            items = ",".join(str(i) for i in selected)
        o = DownloadOptions(
            output_dir=str(download_dir(self._settings, "Downloader")),
            mode="video" if video else "audio",
            quality=VIDEO_QUALITY.get(quality, "best"), container=fmt.lower() if video else "mp4",
            audio_format=(fmt.lower() if not video else "mp3"),
            audio_quality=AUDIO_QUALITY.get(quality, "best"),
            clip_start="" if whole else (req.get("clip_start") or ""),
            clip_end="" if whole else (req.get("clip_end") or ""),
            subtitles=bool(req.get("subs")), sub_langs=self._settings.get("sub_langs", "en"),
            embed_metadata=bool(req.get("meta", True)),
            whole_playlist=whole, playlist_items=items,
            transcribe=bool(req.get("transcribe")),
            whisper_model=self._settings.get("whisper_model", "small"),
            file_name=self._download_name(req.get("name"), info))
        if o.transcribe and not whisper_models.is_downloaded(o.whisper_model):
            return {"ok": False, "error": f"The Whisper '{o.whisper_model}' model isn't downloaded. "
                                          "Get it in Settings > Whisper models."}
        try:
            validate(o)
            Path(o.output_dir).mkdir(parents=True, exist_ok=True)
        except (OptionsError, OSError) as e:
            return {"ok": False, "error": str(e)}

        label = f"{'' if quality in ('Best available', 'Best') else quality + ' '}{fmt}".strip()
        if o.clip_start or o.clip_end:
            label += f" · clip {o.clip_start or '0:00'}–{o.clip_end or 'end'}"
        job = Job(url=url, title=info.title, options=o, thumbnail=info.thumbnail, label=label)
        if whole:
            chosen = set(selected)
            job.entries = [{"index": e["index"], "title": e["title"]} for e in info.entries if e["index"] in chosen]
        with self._lock:
            self._jobs[job.id] = job
            self._order.append(job.id)
        self._remember(req)
        self._work.put(job)
        self._say(f"Queued: {info.title}")
        return {"ok": True, "job_id": job.id}

    def _remember(self, req: dict) -> None:
        keep = {k: req.get(k) for k in ("mode", "quality", "format", "subs", "meta", "transcribe")}
        self._settings.set("downloader_ui", keep)

    def _worker(self) -> None:
        while True:
            job = self._work.get()
            if job.cancelled:
                job.state, job.detail = JobState.CANCELLED, "Cancelled"
                continue
            self._downloads.run(job)
            self._say(f"{job.state.value}: {job.title}" + (f" — {job.detail}" if job.detail else ""))

    def cancel(self, job_id: int) -> None:
        job = self._jobs.get(int(job_id))
        if job and job.state not in FINISHED:
            job.cancel()
            self._downloads.cancel(job.id)
            if job.state == JobState.QUEUED:
                job.state, job.detail = JobState.CANCELLED, "Cancelled"

    def clear_finished(self) -> None:
        with self._lock:
            for jid in [j for j in self._order if self._jobs[j].state in FINISHED]:
                self._order.remove(jid)
                del self._jobs[jid]

    def show_file(self, job_id: int) -> None:
        job = self._jobs.get(int(job_id))
        if job and job.files:
            open_path(Path(job.files[0]).parent)

    def poll(self, since: int = 0) -> dict:
        with self._lock:
            jobs = [self._jobs[j].snapshot() for j in reversed(self._order)]
            log = [{"seq": n, "time": t, "text": x} for n, t, x in self._log if n > int(since or 0)]
            activity = dict(self._activity)
            splits = [self._splits[j].snapshot() for j in reversed(self._split_order)]
            dropped, self._dropped = self._dropped, None
            project_files, self._project_files = self._project_files, []
        return {"jobs": jobs, "log": log, "tools": self._tool_results, "busy_tool": self._busy_tool,
                "activity": activity, "model_dl": dict(self._model_dl), "splits": splits, "dropped": dropped, "project_files": project_files,
                "share": self.share_state(), "extractor": self._extractor.jobs()}

    # ------------------------------------------------------------------ tools & updates
    def _result_dict(self, key: str, res) -> dict:
        comp = self._components[key]
        ok, why = comp.update_supported()
        return {"key": key, "name": comp.name, "description": comp.description,
                "installed": res.installed.version, "latest": res.latest, "path": res.installed.path,
                "status": res.status.name.lower(), "status_text": res.status.value,
                "message": " ".join(x for x in (res.installed.note, res.message) if x),
                "can_update": ok, "why_not": why}

    def check_tools(self) -> dict:
        if self._busy_tool:
            return {"ok": False, "error": "Busy with another update."}
        self._busy_tool = True
        try:
            self._say("Checking for updates…")
            for key in self._components:
                self._act(key, "Waiting to check", 0.0)
            for key, comp in self._components.items():
                self._act(key, "Checking for updates…")
                try:
                    self._tool_results[key] = self._result_dict(key, comp.check())
                finally:
                    self._act(key)
            self._settings.set("last_checked", datetime.now().isoformat(timespec="minutes"))
            n = sum(1 for r in self._tool_results.values() if r["status"] == "update_available")
            self._say(f"{n} update{'s' if n != 1 else ''} available." if n else "Everything is up to date.")
            return {"ok": True, "tools": self._tool_results, "settings": self._settings_dict()}
        finally:
            self._busy_tool = False

    def update_tool(self, key: str) -> dict:
        comp = self._components.get(key)
        if not comp:
            return {"ok": False, "error": "Unknown tool"}
        if self._busy_tool:
            return {"ok": False, "error": "Busy with another update."}
        self._busy_tool = True
        try:
            self._say(f"Updating {comp.name}…")
            last = {"t": ""}

            def progress(msg, frac=None):
                text = msg if frac is None else f"{msg} {frac:.0%}"
                self._act(key, text, frac, cancellable=msg != INSTALLING)
                if frac is None or int(frac * 100) % 10 == 0 and text != last["t"]:
                    last["t"] = text
                    self._say(text)
            self._tool_cancel = threading.Event()
            self._act(key, "Starting…", cancellable=True)
            try:
                msg = comp.update(progress, cancel=self._tool_cancel)
            except UpdateCancelled:
                self._say(f"{comp.name} update cancelled.")
                return {"ok": False, "cancelled": True, "error": "Update cancelled.", "tools": self._tool_results}
            self._say(msg)
            self._act(key, "Re-checking…")
            self._tool_results[key] = self._result_dict(key, comp.check())
            return {"ok": True, "message": msg, "tools": self._tool_results}
        except Exception as e:  # noqa: BLE001
            self._say(f"Update failed: {e}")
            return {"ok": False, "error": str(e)}
        finally:
            self._act(key)
            self._busy_tool = False

    def set_channel(self, channel: str) -> dict:
        self._settings.set("ytdlp_channel", "nightly" if channel == "nightly" else "stable")
        return self.check_one("ytdlp")

    def check_one(self, key: str) -> dict:
        self._act(key, "Checking for updates…")
        try:
            self._tool_results[key] = self._result_dict(key, self._components[key].check())
        finally:
            self._act(key)
        return {"ok": True, "tools": self._tool_results}

    # ------------------------------------------------------------------ whisper models
    def models(self) -> list[dict]:
        return [{"name": m.name, "size": m.approx_size, "notes": m.notes, "downloaded": m.downloaded,
                 "on_disk": whisper_models.human_size(m.size_on_disk)} for m in whisper_models.list_models()]

    def download_model(self, name: str) -> dict:
        if self._model_dl.get("active"):
            return {"ok": False, "error": "Another model is already downloading.", "models": self.models()}
        self._say(f"Downloading Whisper '{name}' model… this can take a while")
        self._model_dl = {"name": name, "frac": 0.0, "active": True, "error": ""}
        self._model_cancel = threading.Event()
        self._act("whisper", f"Downloading the {name} model…", 0.0, cancellable="model")
        total = whisper_models.APPROX_BYTES.get(name)
        done = threading.Event()

        def watch():
            # faster-whisper gives no progress callback, so count the bytes arriving on disk.
            while not done.wait(0.5):
                if total:
                    frac = min(whisper_models.bytes_on_disk(name) / total, 0.99)
                    self._model_dl["frac"] = frac
                    if self._model_dl.get("active"):
                        self._act("whisper", f"Downloading the {name} model {frac:.0%}", frac, cancellable="model")
        threading.Thread(target=watch, daemon=True).start()
        try:
            whisper_models.download(name, cancel=self._model_cancel)
        except whisper_models.ModelDownloadCancelled:
            self._say(f"Whisper '{name}' model download cancelled.")
            self._model_dl = {}
            return {"ok": False, "cancelled": True, "models": self.models()}
        except Exception as e:  # noqa: BLE001
            msg = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
            self._say(f"Model download failed: {e}")
            whisper_models.delete(name)          # don't leave a half-downloaded model behind
            self._model_dl = {"name": name, "frac": 0.0, "active": False, "error": msg}
            return {"ok": False, "error": msg, "models": self.models()}
        finally:
            done.set()
            self._act("whisper")
        self._model_dl = {"name": name, "frac": 1.0, "active": False, "error": ""}
        self._say(f"Whisper '{name}' model downloaded.")
        if not whisper_models.is_downloaded(self._settings.get("whisper_model", "small")):
            self._settings.set("whisper_model", name)
        return {"ok": True, "models": self.models(), "settings": self._settings_dict()}

    def delete_model(self, name: str) -> dict:
        whisper_models.delete(name)
        self._say(f"Deleted Whisper '{name}' model.")
        return {"ok": True, "models": self.models()}

    # ------------------------------------------------------------------ splitter
    def choose_video(self) -> dict:
        if not self._window:
            return {"ok": False, "error": "No window"}
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "OPEN", None) or getattr(webview, "OPEN_DIALOG")
        picked = self._window.create_file_dialog(kind, file_types=VIDEO_TYPES)
        if not picked:
            return {"ok": False, "cancelled": True}
        return self.probe_video(picked[0] if isinstance(picked, (list, tuple)) else picked)

    def probe_video(self, path: str) -> dict:
        try:
            return {"ok": True, "info": splitter.probe(path).to_dict()}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    # ------------------------------------------------------------------ extractor
    def _ex_langs(self) -> tuple[list[str], bool]:
        langs = [c for c in (self._settings.get("extractor_langs") or ["eng"]) if isinstance(c, str)] or ["eng"]
        return langs, self._settings.get("extractor_auto", True) is not False

    def _ex_add(self, paths: list[str]) -> list[str]:
        langs, auto = self._ex_langs()
        errors = []
        for p in paths:
            try:
                self._extractor.add_file(str(p), langs, auto)
            except (ValueError, OSError) as e:
                errors.append(str(e))
        if errors:
            self._say("Extractor: " + " ".join(errors))
        return errors

    def ex_state(self) -> dict:
        langs, auto = self._ex_langs()
        return {"ok": True, "jobs": self._extractor.jobs(), "langs": langs, "auto": auto,
                "lang_names": [ex_langs.name(c) for c in langs], "tesseract": bool(find_tesseract())}

    def ex_pick(self) -> dict:
        errors = self._ex_add([str(p) for p in self._pick(False)])
        return {"ok": not errors, "error": " ".join(errors), **self.ex_state()}

    def ex_paste(self, name: str, b64: str) -> dict:
        import base64
        try:
            data = base64.b64decode(str(b64).split(",")[-1])
            if len(data) > 80 * 1024 * 1024:
                raise ValueError("That picture is too big to paste (over 80 MB).")
            langs, auto = self._ex_langs()
            self._extractor.add_bytes(str(name or "Pasted image.png"), data, langs, auto)
            return {"ok": True, **self.ex_state()}
        except (ValueError, OSError) as e:
            return {"ok": False, "error": str(e)}

    def ex_result(self, jid: str) -> dict:
        try:
            return {"ok": True, "result": self._extractor.result(str(jid))}
        except (ValueError, OSError) as e:
            return {"ok": False, "error": str(e)}

    def ex_save_text(self, jid: str, text: str) -> dict:
        try:
            _job, folder = self._extractor.job_folder(str(jid))
            (folder / "edited.txt").write_text(str(text), encoding="utf-8")
            return {"ok": True}
        except (ValueError, OSError) as e:
            return {"ok": False, "error": str(e)}

    def ex_reset_text(self, jid: str) -> dict:
        try:
            _job, folder = self._extractor.job_folder(str(jid))
            (folder / "edited.txt").unlink(missing_ok=True)
            return self.ex_result(jid)
        except (ValueError, OSError) as e:
            return {"ok": False, "error": str(e)}

    def _ex_dest(self, job) -> Path:
        from val.config import safe_name
        return download_dir(self._settings, "Extractor") / (safe_name(Path(job.name).stem) or "Extracted")

    def ex_download(self, jid: str, fmt: str, text: str | None = None) -> dict:
        try:
            job, folder = self._extractor.job_folder(str(jid))
            dest = self._ex_dest(job)
            if text is not None:
                (folder / "edited.txt").write_text(str(text), encoding="utf-8")
            r = self._extractor.result(str(jid))
            edited = r.get("edited")
            if fmt == "docx":
                path = ex_export.build_docx(r, folder, dest, r["text"] if edited else None)
            elif fmt == "pdf":
                path = ex_export.save_pdf(folder, dest)
            elif fmt in ("txt", "md"):
                path = ex_export.save_text(r["text"], dest, markdown=fmt == "md")
            else:
                raise ValueError("Unknown format.")
            self._say(f"Extractor: saved {path}")
            return {"ok": True, "path": str(path), "name": path.name, "folder": str(path.parent)}
        except (ValueError, OSError, KeyError) as e:
            return {"ok": False, "error": str(e)}

    def ex_save_pictures(self, jid: str, files: list, as_zip: bool = False) -> dict:
        try:
            job, folder = self._extractor.job_folder(str(jid))
            dest = self._ex_dest(job)
            path = ex_export.save_pictures(folder, [str(f) for f in files], dest.parent, bool(as_zip), dest.name)
            return {"ok": True, "path": str(path), "name": path.name, "folder": str(path.parent if path.is_file() else path)}
        except (ValueError, OSError) as e:
            return {"ok": False, "error": str(e)}

    def ex_show(self, path: str) -> dict:
        p = Path(str(path))
        target = p if p.is_dir() else p.parent
        if sys.platform == "win32" and p.is_file():
            subprocess.Popen(["explorer", "/select,", str(p)])
        else:
            open_path(target)
        return {"ok": True}

    def ex_copy(self, jid: str, text: str | None = None) -> dict:
        try:
            if text is None:
                text = self._extractor.result(str(jid))["text"]
        except (ValueError, OSError) as e:
            return {"ok": False, "error": str(e)}
        try:
            import tkinter
            r = tkinter.Tk()
            r.withdraw()
            r.clipboard_clear()
            r.clipboard_append(text)
            r.update()
            r.destroy()
            return {"ok": True, "text": text}
        except Exception:  # noqa: BLE001
            return {"ok": False, "text": text}

    def ex_again(self, jid: str) -> dict:
        langs, auto = self._ex_langs()
        try:
            self._extractor.again(str(jid), langs, auto)
            return {"ok": True, **self.ex_state()}
        except ValueError as e:
            return {"ok": False, "error": str(e)}

    def ex_cancel(self, jid: str) -> dict:
        self._extractor.cancel(str(jid))
        return self.ex_state()

    def ex_remove(self, jid: str) -> dict:
        self._extractor.remove(str(jid))
        return self.ex_state()

    def ex_clear(self) -> dict:
        self._extractor.clear_finished()
        return self.ex_state()

    def ex_languages(self) -> dict:
        try:
            return {"ok": True, "languages": ex_langs.available()}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def ex_set_languages(self, codes: list, auto: bool = True) -> dict:
        codes = [c for c in dict.fromkeys(str(c) for c in (codes or [])) if c][:12] or ["eng"]
        self._settings.set("extractor_langs", codes)
        self._settings.set("extractor_auto", bool(auto))
        return {"ok": True, **self.ex_state()}

    # scrub pictures for Manual mode (see val/modules/splitter/thumbs.py)
    def split_thumbs_start(self, path: str, duration: float) -> dict:
        try:
            return {"ok": True, **self._thumbs.start(str(path), float(duration or 0))}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def split_thumbs(self, path: str) -> dict:
        return {"ok": True, **self._thumbs.status(str(path))}

    def split_thumbs_stop(self) -> dict:
        self._thumbs.stop()
        return {"ok": True}

    def start_split(self, req: dict) -> dict:
        """req: path, mode ('size'|'manual'), max_mb, cuts (seconds), keep (part numbers), save ('next'|'val')."""
        try:
            info = splitter.probe(req.get("path", ""))
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}
        mode = "manual" if req.get("mode") == "manual" else "size"
        out = Path(info.path).parent if req.get("save", "next") == "next" else download_dir(self._settings, "Splitter")
        job = SplitJob(info=info, out_dir=str(out), mode=mode, name=safe_name(req.get("name") or ""))
        if mode == "size":
            try:
                job.max_mb = float(req.get("max_mb") or 350)
            except (TypeError, ValueError):
                return {"ok": False, "error": "Enter a size in MB."}
            if job.max_mb < 5:
                return {"ok": False, "error": "Pick at least 5 MB per part."}
        else:
            cuts = sorted({round(float(c), 3) for c in (req.get("cuts") or []) if 0 < float(c) < info.duration})
            parts = len(cuts) + 1
            wanted = req.get("keep")
            wanted = range(1, parts + 1) if wanted is None else wanted
            keep = sorted({int(k) for k in wanted if 1 <= int(k) <= parts})
            if not keep:
                return {"ok": False, "error": "Tick at least one part to save."}
            job.cuts, job.keep = cuts, (None if len(keep) == parts else keep)
        with self._lock:
            self._splits[job.id] = job
            self._split_order.append(job.id)
        self._settings.set("splitter_ui", {"mode": mode, "max_mb": job.max_mb, "save": req.get("save", "next")})
        self._split_work.put(job)
        self._say(f"Queued split: {info.name}")
        return {"ok": True, "job_id": job.id}

    def _split_worker(self) -> None:
        while True:
            job = self._split_work.get()
            if job.cancel_event.is_set():
                job.state, job.detail = SplitState.CANCELLED, "Cancelled"
                continue
            splitter.run_split(job, on_change=lambda j: None, on_log=self._say)

    def cancel_split(self, job_id: int) -> None:
        job = self._splits.get(int(job_id))
        if job and job.state not in SPLIT_FINISHED:
            job.cancel()
            if job.state == SplitState.QUEUED:
                job.state, job.detail = SplitState.CANCELLED, "Cancelled"

    def clear_split_finished(self) -> None:
        with self._lock:
            for jid in [j for j in self._split_order if self._splits[j].state in SPLIT_FINISHED]:
                self._split_order.remove(jid)
                del self._splits[jid]

    def show_split(self, job_id: int) -> None:
        job = self._splits.get(int(job_id))
        if job:
            open_path(Path(job.out_dir))

    def splitter_settings(self) -> dict:
        return {"ui": self._settings.get("splitter_ui") or {}, "val_folder": str(download_dir(self._settings, "Splitter"))}

    # ------------------------------------------------------------------ share (LocalSend)
    def share_state(self) -> dict:
        snap = self._share.snapshot()
        items = list(self._share_items)
        snap["items"] = [{"name": i["name"], "size": human(i["size"]), "kind": i["kind"],
                          "count": i["count"]} for i in items]
        snap["items_total"] = human(sum(i["size"] for i in items))
        snap["busy"] = self._share.busy()
        return snap

    def share_set_visible(self, on: bool) -> dict:
        if on:
            res = self._share.start()
        else:
            self._share.stop()
            res = {"ok": True}
        res["share"] = self.share_state()
        return res

    def share_refresh(self) -> None:
        self._share.refresh()

    def share_add_device(self, address: str) -> dict:
        return self._share.add_by_ip(address)

    def _add_share_paths(self, paths) -> int:
        added = 0
        have = {i["path"] for i in self._share_items}
        for raw in paths:
            p = Path(raw)
            if not p.exists() or str(p) in have:
                continue
            if p.is_dir():
                files = [f for f in p.rglob("*") if f.is_file()]
                item = {"path": str(p), "name": p.name, "size": sum(f.stat().st_size for f in files),
                        "kind": "folder", "count": len(files)}
            else:
                item = {"path": str(p), "name": p.name, "size": p.stat().st_size,
                        "kind": (p.suffix[1:5].upper() or "FILE"), "count": 1}
            self._share_items.append(item)
            have.add(str(p))
            added += 1
        return added

    # ------------------------------------------------------------------ projects (kanban)
    def projects_load(self) -> dict:
        return {"ok": True, "data": self._projects.load()}

    def projects_save(self, doc) -> dict:
        try:
            self._projects.save(doc)
            return {"ok": True}
        except (ValueError, OSError) as e:
            return {"ok": False, "error": f"Couldn't save your projects: {e}"}

    def projects_pick_files(self) -> dict:
        return {"ok": True, "files": [str(p) for p in self._pick(False)]}

    def projects_open_file(self, path: str) -> dict:
        p = Path(str(path or ""))
        if not str(path or "").strip() or not p.exists():
            return {"ok": False, "error": "That file isn't there any more. It may have been moved or deleted."}
        open_path(p)
        return {"ok": True}

    def _pick(self, folder: bool):
        if not self._window:
            return []
        import webview
        fd = getattr(webview, "FileDialog", None)
        kind = (getattr(fd, "FOLDER", None) or getattr(webview, "FOLDER_DIALOG")) if folder else \
            (getattr(fd, "OPEN", None) or getattr(webview, "OPEN_DIALOG"))
        picked = self._window.create_file_dialog(kind, allow_multiple=not folder)
        if not picked:
            return []
        return list(picked) if isinstance(picked, (list, tuple)) else [picked]

    def share_choose_files(self) -> dict:
        self._add_share_paths(self._pick(False))
        return self.share_state()

    def share_choose_folder(self) -> dict:
        self._add_share_paths(self._pick(True))
        return self.share_state()

    def share_remove_item(self, index: int) -> dict:
        i = int(index)
        if 0 <= i < len(self._share_items):
            self._share_items.pop(i)
        return self.share_state()

    def share_clear_items(self) -> dict:
        self._share_items.clear()
        return self.share_state()

    def _share_files(self) -> list[tuple[Path, str]]:
        out = []
        for item in self._share_items:
            p = Path(item["path"])
            if p.is_dir():
                for f in sorted(p.rglob("*")):
                    if f.is_file():
                        out.append((f, (Path(p.name) / f.relative_to(p)).as_posix()))
            elif p.exists():
                out.append((p, p.name))
        return out

    def share_send(self, fingerprint: str, text: str | None = None) -> dict:
        if text is not None:
            return self._share.send(fingerprint, None, text)
        files = self._share_files()
        if not files:
            return {"ok": False, "error": "Add something to send first."}
        res = self._share.send(fingerprint, files)
        if res.get("ok"):
            self._share_items.clear()
        return res

    def share_pin(self, tid: int, pin: str) -> dict:
        return self._share.send_pin(tid, pin)

    def share_cancel(self, tid: int) -> None:
        self._share.cancel(tid)

    def share_retry(self, tid: int) -> dict:
        return self._share.retry(tid)

    def share_respond(self, accept: bool, trust: bool = False) -> dict:
        return self._share.respond(bool(accept), bool(trust))

    def share_clear_finished(self) -> None:
        self._share.clear_finished()

    def share_show(self, tid: int | None = None) -> None:
        folder = self._share.folder_of(tid) if tid is not None else None
        open_path(folder or download_dir(self._settings, "LocalSend"))

    def share_copy(self, tid: int) -> dict:
        text = self._share.text_of(tid)
        try:
            import tkinter
            r = tkinter.Tk()
            r.withdraw()
            r.clipboard_clear()
            r.clipboard_append(text)
            r.update()
            r.destroy()
            return {"ok": True, "text": text}
        except Exception:  # noqa: BLE001
            return {"ok": False, "text": text}

    def share_forget_trusted(self) -> dict:
        self._settings.set("share_trusted", {})
        return {"ok": True, "settings": self._settings_dict()}
