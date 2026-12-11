"""Small HTTP helpers built on the standard library (no extra dependencies)."""
from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path
from typing import Callable

USER_AGENT = "VAL-desktop/0.1"


def _open(url: str, timeout: float = 20):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return urllib.request.urlopen(req, timeout=timeout)


def get_json(url: str, timeout: float = 20):
    with _open(url, timeout) as r:
        return json.load(r)


def get_text(url: str, timeout: float = 20) -> str:
    with _open(url, timeout) as r:
        return r.read().decode("utf-8", errors="replace").strip()


class DownloadCancelled(Exception):
    """Raised when a download is stopped by the user."""


def download(url: str, dest: Path, progress: Callable[[float | None], None] | None = None,
             chunk: int = 256 * 1024, cancel=None) -> Path:
    """Download to `dest` via a temporary file, reporting progress as 0..1 (or None if size unknown).
    `cancel` is an optional threading.Event; setting it stops the download and removes the partial file."""
    dest = Path(dest)
    tmp = dest.with_name(dest.name + ".part")
    try:
        with _open(url, timeout=60) as r, open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                if cancel is not None and cancel.is_set():
                    raise DownloadCancelled()
                buf = r.read(chunk)
                if not buf:
                    break
                f.write(buf)
                done += len(buf)
                if progress:
                    progress(done / total if total else None)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    os.replace(tmp, dest)
    return dest
