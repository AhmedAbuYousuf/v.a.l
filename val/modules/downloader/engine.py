"""Talks to yt-dlp: look up a link, and run a download job with live progress.

Nothing here touches the UI. Jobs report through a callback, so the same code
can later be driven by a command line, a scheduler, or another V.A.L module.
"""
from __future__ import annotations

import itertools
import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable

from val.modules.downloader.options import DownloadOptions, build_args
from val.tools.components import ytdlp_tool_options

# Friendly names for yt-dlp's post-processing steps (keys are yt-dlp's pp_key()).
STAGES = {
    "Merger": "Merging video and audio",
    "ExtractAudio": "Converting audio",
    "VideoConvertor": "Converting video",
    "VideoRemuxer": "Remuxing video",
    "SubtitlesConvertor": "Converting subtitles",
    "EmbedSubtitle": "Embedding subtitles",
    "Metadata": "Adding metadata",
    "EmbedThumbnail": "Embedding thumbnail",
    "ThumbnailsConvertor": "Converting thumbnail",
    "SplitChapters": "Splitting chapters",
    "MoveFiles": "Finishing",
}


def _yt_dlp():
    try:
        import yt_dlp
    except ImportError as e:
        raise RuntimeError("yt-dlp isn't installed. Install it in Settings > Tools & updates.") from e
    return yt_dlp


class _Logger:
    """Routes yt-dlp's messages to a callback; drops its debug chatter. Errors are also kept,
    so a failed download can say *why* instead of pointing at the log."""

    def __init__(self, on_line: Callable[[str], None], errors: list[str] | None = None):
        self.on_line = on_line
        self.errors = errors if errors is not None else []

    def debug(self, msg: str) -> None:
        if not msg.startswith("[debug] ") and not msg.startswith("[download] "):
            self.on_line(msg)

    def info(self, msg: str) -> None:
        self.on_line(msg)

    def warning(self, msg: str) -> None:
        self.on_line("Warning: " + msg)

    def error(self, msg: str) -> None:
        self.errors.append(msg)
        self.on_line(msg)


# ------------------------------------------------------------------ looking up a link
@dataclass
class LinkInfo:
    url: str
    title: str
    uploader: str = ""
    duration: float | None = None
    is_playlist: bool = False
    has_single_video: bool = True      # a watch?v=…&list=… link can be either
    count: int = 1
    heights: list[int] = field(default_factory=list)
    sub_langs: list[str] = field(default_factory=list)
    auto_sub_langs: list[str] = field(default_factory=list)
    thumbnail: str = ""
    entries: list[dict] = field(default_factory=list)   # playlists: {"index","title","duration","thumbnail"}

    def to_dict(self) -> dict:
        from dataclasses import asdict
        d = asdict(self)
        d["total_duration"] = sum(e.get("duration") or 0 for e in self.entries) if self.is_playlist else self.duration
        return d


def _thumb(info: dict) -> str:
    if info.get("thumbnail"):
        return info["thumbnail"]
    thumbs = [t for t in (info.get("thumbnails") or []) if t.get("url")]
    if not thumbs:
        return ""
    # prefer a mid-size picture: big enough for the card, small enough to load fast
    thumbs.sort(key=lambda t: abs((t.get("width") or 480) - 480))
    return thumbs[0]["url"]


def _looks_like_single_video(url: str) -> bool:
    return "watch?" in url and "v=" in url or "youtu.be/" in url or "/shorts/" in url


def fetch_info(url: str) -> LinkInfo:
    """Look up a link without downloading. Playlists are listed quickly (no per-video lookups)."""
    yt_dlp = _yt_dlp()
    opts = {"quiet": True, "no_warnings": True, "skip_download": True,
            "extract_flat": "in_playlist", **ytdlp_tool_options()}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)

    if info.get("_type") == "playlist":
        entries = [e for e in (info.get("entries") or []) if e is not None]
        items = [{"index": i, "title": e.get("title") or f"Video {i}", "duration": e.get("duration"),
                  "thumbnail": _thumb(e)} for i, e in enumerate(entries, 1)]
        return LinkInfo(url=url, title=info.get("title") or "Playlist",
                        uploader=info.get("uploader") or info.get("channel") or "",
                        is_playlist=True, has_single_video=_looks_like_single_video(url),
                        count=info.get("playlist_count") or len(entries), entries=items,
                        thumbnail=_thumb(info) or (items[0]["thumbnail"] if items else ""))

    formats = info.get("formats") or []
    heights = sorted({f["height"] for f in formats
                      if f.get("height") and f.get("vcodec") not in (None, "none")}, reverse=True)
    return LinkInfo(url=url, title=_tidy_title(info.get("title") or url),
                    uploader=info.get("uploader") or info.get("channel") or "",
                    duration=info.get("duration"), heights=heights,
                    sub_langs=sorted((info.get("subtitles") or {}).keys()),
                    auto_sub_langs=sorted((info.get("automatic_captions") or {}).keys()),
                    thumbnail=_thumb(info))


# ------------------------------------------------------------------ download jobs
class JobState(Enum):
    QUEUED = "Queued"
    RUNNING = "Downloading"
    PROCESSING = "Processing"
    TRANSCRIBING = "Transcribing"
    DONE = "Done"
    FAILED = "Failed"
    CANCELLED = "Cancelled"


class Cancelled(Exception):
    pass


_ids = itertools.count(1)


@dataclass
class Job:
    url: str
    title: str
    options: DownloadOptions
    id: int = field(default_factory=lambda: next(_ids))
    state: JobState = JobState.QUEUED
    fraction: float | None = 0.0       # 0..1 for the current file, None = busy/unknown
    detail: str = ""                   # "3.2 MB/s · 0:41 left", "Merging video and audio", …
    item: str = ""                     # "Video 3 of 10" for playlists
    files: list[str] = field(default_factory=list)
    error: str = ""
    thumbnail: str = ""
    label: str = ""                    # "1080p MP4", "MP3 320 kbps", …
    entries: list[dict] = field(default_factory=list)          # playlist videos chosen: index/title
    item_states: dict[int, str] = field(default_factory=dict)  # playlist index -> waiting/downloading/done/failed
    errors: list[str] = field(default_factory=list, repr=False)  # yt-dlp's own error messages for this job
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)

    def snapshot(self) -> dict:
        """Plain data for the UI."""
        items = [{"index": e["index"], "title": e["title"],
                  "state": self.item_states.get(e["index"], "waiting")} for e in self.entries]
        return {"id": self.id, "title": self.title, "thumbnail": self.thumbnail, "label": self.label,
                "state": self.state.name.lower(), "state_text": self.state.value,
                "fraction": self.fraction, "detail": self.detail, "item": self.item,
                "is_playlist": bool(self.entries), "items": items,
                "done_count": sum(1 for i in items if i["state"] == "done"),
                "failed_count": sum(1 for i in items if i["state"] == "failed"),
                "error": self.error, "has_files": bool(self.files)}

    def cancel(self) -> None:
        self.cancel_event.set()

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()


def _fmt_eta(seconds) -> str:
    if seconds is None:
        return ""
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _fmt_speed(bps) -> str:
    if not bps:
        return ""
    for unit in ("B/s", "KB/s", "MB/s", "GB/s"):
        if bps < 1024 or unit == "GB/s":
            return f"{bps:.1f} {unit}" if unit != "B/s" else f"{bps:.0f} {unit}"
        bps /= 1024
    return ""


def _tidy_title(title: str) -> str:
    import re
    from val.modules.downloader.options import COUNTER_PREFIX
    return re.sub(COUNTER_PREFIX, "", title, flags=re.I) or title


def build_ydl_opts(job: Job, on_change: Callable[[Job], None], on_log: Callable[[str], None]) -> dict:
    yt_dlp = _yt_dlp()
    opts = yt_dlp.parse_options(build_args(job.options)).ydl_opts
    # yt-dlp re-raises DownloadCancelled instead of skipping to the next playlist item.
    stop = getattr(getattr(yt_dlp, "utils", None), "DownloadCancelled", Cancelled)

    def progress_hook(d: dict) -> None:
        if job.cancelled:
            raise stop("Cancelled")
        info = d.get("info_dict") or {}
        idx, total = info.get("playlist_index"), info.get("n_entries") or info.get("playlist_count")
        if job.options.whole_playlist and idx:
            if job.entries:
                pos = next((n for n, e in enumerate(job.entries, 1) if e["index"] == idx), None)
                job.item = f"Video {pos or idx} of {len(job.entries)}"
            else:
                job.item = f"Video {idx} of {total}" if total else f"Video {idx}"
            if job.item_states.get(idx) != "done":
                job.item_states[idx] = "downloading"
        else:
            job.item = ""
        if d.get("status") == "downloading":
            job.state = JobState.RUNNING
            size = d.get("total_bytes") or d.get("total_bytes_estimate")
            got = d.get("downloaded_bytes") or 0
            job.fraction = min(got / size, 1.0) if size else None
            parts = [_fmt_speed(d.get("speed"))]
            eta = _fmt_eta(d.get("eta"))
            if eta:
                parts.append(f"{eta} left")
            job.detail = " · ".join(p for p in parts if p)
        elif d.get("status") == "finished":
            job.fraction = 1.0
            job.detail = "Downloaded"
        on_change(job)

    def pp_hook(d: dict) -> None:
        if job.cancelled:
            raise stop("Cancelled")
        name = d.get("postprocessor", "")
        if d.get("status") == "started":
            job.state = JobState.PROCESSING
            job.fraction = None
            job.detail = STAGES.get(name, name)
            on_change(job)
        elif d.get("status") == "finished" and name == "MoveFiles":
            pinfo = d.get("info_dict") or {}
            path = pinfo.get("filepath")
            if pinfo.get("playlist_index"):
                job.item_states[pinfo["playlist_index"]] = "done"
            if path and path not in job.files:
                job.files.append(path)
                on_log(f"Saved: {path}")

    opts.update({
        "quiet": True,
        "noprogress": True,
        "logger": _Logger(on_log, job.errors),
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [pp_hook],
    })
    return opts


def run_job(job: Job, on_change: Callable[[Job], None], on_log: Callable[[str], None],
            transcriber: Callable[[Job, Callable[[Job], None], Callable[[str], None]], None] | None = None) -> None:
    """Run one job to completion. Never raises; the outcome is in job.state / job.error."""
    yt_dlp = _yt_dlp()
    try:
        job.state = JobState.RUNNING
        job.detail = "Starting"
        on_change(job)
        with yt_dlp.YoutubeDL(build_ydl_opts(job, on_change, on_log)) as ydl:
            retcode = ydl.download([job.url])
        if job.cancelled:
            raise Cancelled()
        for e in job.entries:
            if job.item_states.get(e["index"]) != "done":
                job.item_states[e["index"]] = "failed"
        if not job.files and retcode:
            raise RuntimeError(_why(job) or "yt-dlp stopped without saying why. Updating it in Settings > Tools & updates often helps.")
        if job.options.transcribe and transcriber:
            job.state = JobState.TRANSCRIBING
            transcriber(job, on_change, on_log)
        job.state = JobState.DONE
        job.fraction = 1.0
        n = len(job.files)
        job.detail = f"{n} files saved" if n > 1 else "Saved" if n else "Nothing new (already downloaded?)"
        if retcode:
            failed = sum(1 for v in job.item_states.values() if v == "failed")
            job.detail += f" · {failed or 'some'} failed"
            job.error = _why(job)
    except Exception as e:  # noqa: BLE001 — every failure must end up on the job, not crash the worker
        if job.cancelled or isinstance(e, Cancelled) or type(e).__name__ == "DownloadCancelled":
            job.state = JobState.CANCELLED
            job.detail = "Cancelled"
        else:
            job.state = JobState.FAILED
            job.error = _clean_error(str(e))
            job.detail = job.error.splitlines()[0][:120] if job.error else "Failed"
            on_log("Error: " + job.error)
    on_change(job)


def _why(job: Job) -> str:
    """yt-dlp's own words for what went wrong (the last few distinct errors), made readable."""
    seen: list[str] = []
    for m in job.errors:
        m = m.replace("ERROR: ", "").strip()
        if m and m not in seen:
            seen.append(m)
    return _clean_error("\n".join(seen[-3:])) if seen else ""


def _clean_error(msg: str) -> str:
    msg = msg.replace("ERROR: ", "").strip()
    hints = {
        "File name too long": "The video's title is too long for a Windows file name.",
        "[facebook]": "",   # handled below, after the generic ones
        "Unsupported URL": "V.A.L (yt-dlp) can't download from this link. Check it's a video page, not a profile or search page.",
        "HTTP Error 403": "The site refused the download (403). Updating yt-dlp in Settings > Tools & updates usually fixes this.",
        "HTTP Error 429": "The site is limiting requests (429). Wait a few minutes and try again.",
        "Requested format is not available": "This video doesn't have the quality or format you picked. Try Best available.",
        "Sign in to confirm": "YouTube wants a signed-in session for this video (age-restricted or bot check).",
        "Private video": "This video is private.",
        "Video unavailable": "This video is unavailable.",
        "ffmpeg": "ffmpeg is missing or failed. Check Settings > Tools & updates.",
        "JavaScript runtime": "Deno is missing. Install it in Settings > Tools & updates.",
    }
    low = msg.lower()
    if "[facebook]" in low:
        if "login" in low or "log in" in low or "cookies" in low or "logged" in low:
            return ("Facebook only shows this video to signed-in people (a private, friends-only or group post). "
                    f"Signed-in downloads aren't supported yet.\n\n{msg}")
        if "cannot parse" in low or "unable to extract" in low:
            return ("yt-dlp couldn't read this Facebook page; Facebook changes its pages often. "
                    f"Update yt-dlp in Settings > Tools & updates (try the Nightly channel) and retry.\n\n{msg}")
    for needle, hint in hints.items():
        if hint and needle.lower() in low:
            return f"{hint}\n\n{msg}"
    return msg
