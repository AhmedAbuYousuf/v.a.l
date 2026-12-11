"""Runs downloads in a separate Python process.

yt-dlp does a lot of work in Python itself (downloading fragments, running its
hooks), so when it ran inside V.A.L's main process it competed with the window's
requests for the same Python interpreter, and the UI would hitch while a download
was busy. Now a single long-lived "download worker" process runs the jobs one at
a time; the main process only mirrors the progress it reports.

  main process                        worker process
  ------------                        --------------
  DownloadWorker.run(job) --job-->    _child_main: engine.run_job(...)
  _reader thread  <--progress/log--   (updates throttled, latest always sent)
  cancel(job_id)  --cancel flag-->    sets the job's cancel event

If the worker process dies mid-job, that job is marked failed and a fresh worker
is started for the next one.
"""
from __future__ import annotations

import importlib
import multiprocessing as mp
import queue
import threading
import time
from typing import Callable

RUNNER = "val.modules.downloader.engine:run_job"
TRANSCRIBER = "val.modules.downloader.transcribe:transcribe_job"
SEND_EVERY = 0.15          # seconds between progress messages from the worker


def _resolve(path: str | None):
    if not path:
        return None
    mod, name = path.split(":")
    return getattr(importlib.import_module(mod), name)


def _job_state(job) -> dict:
    return {"state": job.state.name, "fraction": job.fraction, "detail": job.detail, "item": job.item,
            "files": list(job.files), "error": job.error, "item_states": dict(job.item_states)}


# ------------------------------------------------------------------ worker process side
def _lower_priority() -> None:
    """Windows: run downloads (and the ffmpeg they start, which inherits this) at "below normal"
    priority, so a busy download never makes the window or the rest of the PC sluggish."""
    import sys
    if sys.platform != "win32":
        return
    try:
        import ctypes
        BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
        kernel32 = ctypes.windll.kernel32
        kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS)
    except Exception:  # noqa: BLE001
        pass


def _child_main(jobs_in, events_out, cancel_flag, runner_path: str, transcriber_path: str | None) -> None:
    _lower_priority()
    try:                                    # warm up: the first download shouldn't pay yt-dlp's import time
        import yt_dlp  # noqa: F401
    except Exception:  # noqa: BLE001
        pass
    from val.modules.downloader.engine import Job, JobState
    from val.modules.downloader.options import DownloadOptions
    run = _resolve(runner_path)
    transcriber = _resolve(transcriber_path)

    while True:
        msg = jobs_in.get()
        if msg is None:
            return
        cancel_flag.clear()
        job = Job(url=msg["url"], title=msg["title"], options=DownloadOptions.from_dict(msg["options"]),
                  thumbnail=msg.get("thumbnail", ""), label=msg.get("label", ""), entries=msg.get("entries", []))
        job.id = msg["id"]
        finished = threading.Event()
        pending: dict = {}
        lock = threading.Lock()

        def watch_cancel():
            while not finished.is_set():
                if cancel_flag.wait(0.2):
                    job.cancel()
                    return

        def flusher():
            # sends the newest state at most every SEND_EVERY seconds, so a burst of
            # progress hooks costs one message, and the last one is never lost
            while not finished.wait(SEND_EVERY):
                with lock:
                    snap = pending.pop("s", None)
                if snap:
                    events_out.put(("job", job.id, snap))

        threading.Thread(target=watch_cancel, daemon=True).start()
        threading.Thread(target=flusher, daemon=True).start()

        def on_change(j):
            with lock:
                pending["s"] = _job_state(j)

        def on_log(line: str):
            events_out.put(("log", line))

        try:
            run(job, on_change, on_log, transcriber=transcriber)
        except BaseException as e:  # noqa: BLE001 — never let the worker loop die on one job
            job.state = JobState.FAILED
            job.error = str(e) or type(e).__name__
            job.detail = job.error.splitlines()[0][:120]
        finished.set()
        events_out.put(("job", job.id, _job_state(job)))
        events_out.put(("done", job.id))


# ------------------------------------------------------------------ main process side
class DownloadWorker:
    def __init__(self, on_log: Callable[[str], None], runner: str = RUNNER, transcriber: str | None = TRANSCRIBER,
                 use_process: bool = True):
        self.on_log = on_log
        self.runner, self.transcriber = runner, transcriber
        self.use_process = use_process
        self._ctx = mp.get_context("spawn")     # same behaviour on Windows, macOS and Linux
        self._proc = None
        self._jobs: dict[int, object] = {}
        self._done: dict[int, threading.Event] = {}
        self._current: int | None = None
        self._lock = threading.Lock()

    # -- process management
    def start(self) -> None:
        """Start the worker process now (V.A.L does this in the background at startup)."""
        if not self.use_process:
            return
        with self._lock:
            if self._proc is not None and self._proc.is_alive():
                return
            self._jobs_in = self._ctx.Queue()
            self._events = self._ctx.Queue()
            self._cancel = self._ctx.Event()
            self._proc = self._ctx.Process(target=_child_main, name="VAL-downloads", daemon=True,
                                           args=(self._jobs_in, self._events, self._cancel,
                                                 self.runner, self.transcriber))
            self._proc.start()
            threading.Thread(target=self._reader, args=(self._proc, self._events), daemon=True).start()

    def stop(self) -> None:
        if self._proc is not None and self._proc.is_alive():
            try:
                self._jobs_in.put(None)
                self._proc.join(3)
            finally:
                if self._proc.is_alive():
                    self._proc.terminate()

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.is_alive()

    # -- jobs
    def run(self, job) -> None:
        """Run one job to completion (blocks the calling thread, not the window)."""
        if not self.use_process:
            run = _resolve(self.runner)
            run(job, on_change=lambda j: None, on_log=self.on_log, transcriber=_resolve(self.transcriber))
            return
        self.start()
        done = threading.Event()
        with self._lock:
            self._jobs[job.id] = job
            self._done[job.id] = done
            self._current = job.id
        self._jobs_in.put({"id": job.id, "url": job.url, "title": job.title, "options": job.options.to_dict(),
                           "thumbnail": job.thumbnail, "label": job.label, "entries": job.entries})
        if job.cancelled:
            self._cancel.set()
        while not done.wait(0.5):
            if not self.alive:                      # crashed: fail this job, next job gets a new worker
                self._apply(job, {"state": "FAILED", "detail": "The download worker stopped unexpectedly",
                                  "error": "The download worker stopped unexpectedly. Try again."})
                break
        with self._lock:
            self._jobs.pop(job.id, None)
            self._done.pop(job.id, None)
            self._current = None

    def cancel(self, job_id: int) -> None:
        if self.use_process and self._current == job_id and self.alive:
            self._cancel.set()

    # -- progress from the worker
    @staticmethod
    def _apply(job, st: dict) -> None:
        from val.modules.downloader.engine import JobState
        if "state" in st:
            job.state = JobState[st["state"]]
        for key in ("fraction", "detail", "item", "files", "error"):
            if key in st:
                setattr(job, key, st[key])
        if "item_states" in st:
            job.item_states = {int(k): v for k, v in st["item_states"].items()}

    def _reader(self, proc, events) -> None:
        while True:
            try:
                msg = events.get(timeout=0.5)
            except queue.Empty:
                if not proc.is_alive():
                    return
                continue
            except (EOFError, OSError):
                return
            kind = msg[0]
            if kind == "log":
                self.on_log(msg[1])
                continue
            with self._lock:
                job = self._jobs.get(msg[1])
                done = self._done.get(msg[1])
            if kind == "job" and job is not None:
                self._apply(job, msg[2])
            elif kind == "done" and done is not None:
                done.set()
