"""Scrub thumbnails for the Splitter's Manual mode.

Seeking a <video> to an exact frame means decoding from the previous keyframe, which on a long
1080p+ recording can take most of a second, so the preview froze until the mouse or key stopped.
Instead, ffmpeg decodes only the keyframes (fast: nothing in between is decoded) into small JPEGs,
one per `every` seconds, and the UI shows the nearest one instantly while the real seek catches up.

Files: <cache>/<key>/t00001.jpg … where image k is the picture at (k - 1) * every seconds.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import threading
from pathlib import Path

from val.modules.splitter.engine import _FLAGS, _tool

MAX_IMAGES = 1500          # a 4-hour video gets one picture every ~10 s; under 25 minutes, one a second
WIDTH = 320
KEEP = 6                   # how many videos' pictures stay cached


def every_for(duration: float) -> float:
    return max(1.0, round(duration / MAX_IMAGES, 1)) if duration > 0 else 1.0


def cache_key(path: str) -> str:
    try:
        st = os.stat(path)
        sig = f"{os.path.abspath(path)}|{st.st_size}|{int(st.st_mtime)}"
    except OSError:
        sig = os.path.abspath(path)
    return hashlib.sha1(sig.encode("utf-8", "surrogatepass")).hexdigest()[:16]


class ThumbMaker:
    """Makes one video's pictures at a time, in the background, at below-normal priority."""

    def __init__(self, cache: Path):
        self.cache = Path(cache)
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._jobs: dict[str, dict] = {}

    def start(self, path: str, duration: float) -> dict:
        key = cache_key(path)
        folder = self.cache / key
        every = every_for(duration)
        with self._lock:
            job = self._jobs.get(key)
            if job and job["state"] in ("running", "done"):
                return self._status(key)
            self._stop_locked()
            if (folder / "done").exists():
                self._jobs[key] = {"state": "done", "folder": folder, "every": every}
                return self._status(key)
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir(parents=True, exist_ok=True)
            self._prune(keep=key)
            cmd = [_tool("ffmpeg"), "-nostdin", "-v", "error", "-skip_frame", "nokey", "-i", path,
                   "-an", "-sn", "-dn", "-threads", "2",
                   "-vf", f"fps=1/{every}:start_time=0,scale={WIDTH}:-2",
                   "-q:v", "6", str(folder / "t%05d.jpg")]
            try:
                self._proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                              creationflags=_FLAGS)
            except (OSError, RuntimeError):
                self._jobs[key] = {"state": "failed", "folder": folder, "every": every}
                return self._status(key)
            self._jobs[key] = {"state": "running", "folder": folder, "every": every}
            threading.Thread(target=self._wait, args=(key, self._proc), daemon=True).start()
            return self._status(key)

    def status(self, path: str) -> dict:
        with self._lock:
            return self._status(cache_key(path))

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    # ---------------------------------------------------------------- internals
    def _wait(self, key: str, proc: subprocess.Popen) -> None:
        code = proc.wait()
        with self._lock:
            job = self._jobs.get(key)
            if not job or job["state"] != "running" or self._proc is not proc:
                return
            self._proc = None
            if code == 0:
                (job["folder"] / "done").touch()
                job["state"] = "done"
            else:
                job["state"] = "failed"

    def _stop_locked(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.kill()
        self._proc = None
        for job in self._jobs.values():
            if job["state"] == "running":
                job["state"] = "stopped"

    def _status(self, key: str) -> dict:
        job = self._jobs.get(key)
        if not job:
            return {"state": "none", "count": 0}
        try:
            names = sorted(n for n in os.listdir(job["folder"]) if n.endswith(".jpg"))
        except OSError:
            names = []
        count = len(names)
        if job["state"] == "running" and count:
            count -= 1                     # the newest one may still be being written
        return {"state": job["state"], "count": count, "every": job["every"],
                "base": job["folder"].resolve().as_uri() + "/"}

    def _prune(self, keep: str) -> None:
        try:
            folders = [p for p in self.cache.iterdir() if p.is_dir() and p.name != keep]
        except OSError:
            return
        folders.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for old in folders[KEEP - 1:]:
            shutil.rmtree(old, ignore_errors=True)
