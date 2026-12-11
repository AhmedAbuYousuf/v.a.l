"""Split a video into parts without re-encoding (ffmpeg stream copy).

Two ways:
  * by size  – every part at most N MB. The cut points are worked out from the
               file's average bitrate, then checked; if a part comes out too big
               (bitrate isn't even), the video is split again into more parts.
  * manual   – cut points chosen by the user; parts they untick are deleted.

ffmpeg's segment muxer does the cutting, so parts meet exactly with no gaps
or overlaps. Without re-encoding a cut can only happen on a keyframe, so each
cut lands on the nearest keyframe at or after the requested time.
"""
from __future__ import annotations

import itertools
import json
import math
import subprocess
import threading
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable

from val.tools.components import find_tool

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# ffmpeg runs at "below normal" priority on Windows, so a split never makes the rest of the PC
# (or V.A.L's window) feel sluggish; when nothing else needs the CPU it still runs at full speed.
_BELOW_NORMAL = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
_FLAGS = _NO_WINDOW | _BELOW_NORMAL
SAFETY = 0.95          # aim a little under the limit, since cuts land on keyframes
MAX_ATTEMPTS = 6


class SplitCancelled(Exception):
    pass


def _tool(name: str) -> str:
    path = find_tool(name)
    if not path:
        raise RuntimeError(f"{name} isn't installed. Install ffmpeg in Settings > Tools & updates.")
    return str(path)


# ------------------------------------------------------------------ file info
@dataclass
class VideoInfo:
    path: str
    name: str
    size: int                 # bytes
    duration: float           # seconds
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    vcodec: str = ""
    ext: str = ""

    def to_dict(self) -> dict:
        return {"path": self.path, "name": self.name, "size": self.size, "duration": self.duration,
                "width": self.width, "height": self.height, "fps": self.fps, "vcodec": self.vcodec,
                "ext": self.ext, "uri": Path(self.path).resolve().as_uri()}


def probe(path: str) -> VideoInfo:
    p = Path(path)
    if not p.is_file():
        raise RuntimeError(f"Can't find {path}")
    out = subprocess.run([_tool("ffprobe"), "-v", "error", "-print_format", "json", "-show_format",
                          "-show_streams", str(p)], capture_output=True, text=True, creationflags=_FLAGS,
                         timeout=60)
    if out.returncode != 0:
        raise RuntimeError("This file couldn't be read as a video.")
    data = json.loads(out.stdout or "{}")
    fmt = data.get("format") or {}
    duration = float(fmt.get("duration") or 0)
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)
    if not duration or not video:
        raise RuntimeError("This file has no video, or its length can't be read.")
    fps = None
    rate = video.get("avg_frame_rate") or video.get("r_frame_rate") or ""
    if "/" in rate:
        a, b = rate.split("/")
        fps = round(float(a) / float(b), 2) if float(b or 0) else None
    return VideoInfo(path=str(p), name=p.name, size=p.stat().st_size, duration=duration,
                     width=video.get("width"), height=video.get("height"), fps=fps,
                     vcodec=video.get("codec_name") or "", ext=p.suffix)


# ------------------------------------------------------------------ planning
def plan_count(size_bytes: int, max_mb: float) -> int:
    return max(1, math.ceil(size_bytes / (max_mb * 1024 * 1024 * SAFETY)))


def even_cuts(duration: float, n: int) -> list[float]:
    return [round(duration * i / n, 3) for i in range(1, n)]


def parts_from_cuts(duration: float, cuts: list[float]) -> list[tuple[float, float]]:
    bounds = [0.0, *sorted(c for c in cuts if 0 < c < duration), duration]
    return list(zip(bounds[:-1], bounds[1:]))


# ------------------------------------------------------------------ jobs
class SplitState(Enum):
    QUEUED = "Queued"
    RUNNING = "Splitting"
    DONE = "Done"
    FAILED = "Failed"
    CANCELLED = "Cancelled"


_ids = itertools.count(1)


@dataclass
class SplitJob:
    info: VideoInfo
    out_dir: str                             # base folder; parts go into a subfolder named after the video
    mode: str = "size"                       # "size" or "manual"
    max_mb: float = 350
    cuts: list[float] = field(default_factory=list)      # manual cut points (seconds)
    keep: list[int] | None = None                        # manual: 1-based part numbers to keep (None = all)
    own_folder: bool = True                              # put the parts in <out_dir>/<name>/
    name: str = ""                                       # what to call the parts (default: the video's name)
    id: int = field(default_factory=lambda: next(_ids))
    state: SplitState = SplitState.QUEUED
    fraction: float | None = 0.0
    detail: str = ""
    part: str = ""                           # "Part 3 of 5"
    files: list[str] = field(default_factory=list)
    error: str = ""
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)

    @property
    def label(self) -> str:
        if self.mode == "size":
            return f"by size, {self.max_mb:g} MB"
        n = len(parts_from_cuts(self.info.duration, self.cuts))
        kept = n if self.keep is None else len(self.keep)
        return f"manual, {kept} of {n} parts"

    def cancel(self) -> None:
        self.cancel_event.set()

    def snapshot(self) -> dict:
        return {"id": self.id, "title": self.info.name, "label": self.label, "state": self.state.name.lower(),
                "state_text": self.state.value, "fraction": self.fraction, "detail": self.detail,
                "part": self.part, "error": self.error, "has_files": bool(self.files),
                "file_count": len(self.files), "out_dir": self.out_dir}


def folder_name(video_name: str) -> str:
    """A folder name from the video's name (Windows doesn't allow trailing dots or spaces)."""
    return Path(video_name).stem.rstrip(" .") or "Split"


def unique_folder(base: Path, name: str) -> Path:
    """<base>/<name>, or <name> (2), (3)… if a folder with files in it is already there,
    so splitting the same video again never overwrites earlier parts."""
    candidate, n = base / name, 1
    while candidate.exists() and any(candidate.iterdir()):
        n += 1
        candidate = base / f"{name} ({n})"
    return candidate


def stem(job: SplitJob) -> str:
    """The name the parts (and their folder) get: the one typed in the pop-up, else the video's."""
    return job.name or Path(job.info.name).stem


def _pattern(job: SplitJob) -> str:
    """ffmpeg's numbered-file pattern. Every literal % in the path (folder too) must be doubled."""
    literal = str(Path(job.out_dir) / f"{stem(job)} - part ").replace("%", "%%")
    return literal + "%02d" + job.info.ext.replace("%", "%%")


def _part_path(job: SplitJob, n: int) -> Path:
    return Path(job.out_dir) / f"{stem(job)} - part {n:02d}{job.info.ext}"


def _segment(job: SplitJob, src: str, duration: float, pattern: str, expected: list[Path], cuts: list[float],
             on_change: Callable[[SplitJob], None], span: tuple[float, float] = (0.0, 1.0),
             label: Callable[[float], str] | None = None) -> list[Path]:
    """One ffmpeg pass (stream copy, no re-encoding) that cuts `src` at `cuts` into `expected` files.

    Each part is written exactly once. (An earlier version asked ffmpeg to move each MP4's index to the
    front afterwards, which rewrote every part a second time: nearly double the disk work, for a feature
    only web streaming needs.)"""
    cmd = [_tool("ffmpeg"), "-hide_banner", "-nostats", "-y", "-i", src,
           "-map", "0:v:0", "-map", "0:a?", "-c", "copy",
           "-f", "segment", "-segment_start_number", "1", "-reset_timestamps", "1"]
    if cuts:
        cmd += ["-segment_times", ",".join(f"{c:.3f}" for c in cuts)]
    cmd += ["-progress", "pipe:1", pattern]

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, creationflags=_FLAGS)
    err: list[str] = []
    threading.Thread(target=lambda: err.extend(proc.stderr), daemon=True).start()   # type: ignore[arg-type]

    def stop_on_cancel():
        while proc.poll() is None:                 # ends with ffmpeg, so no thread is left behind
            if job.cancel_event.wait(0.25):
                proc.terminate()
                return
    threading.Thread(target=stop_on_cancel, daemon=True).start()

    lo, hi = span
    assert proc.stdout is not None
    for line in proc.stdout:
        if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
            try:
                t = int(line.split("=", 1)[1]) / 1_000_000
            except ValueError:
                continue
            job.fraction = lo + (hi - lo) * max(0.0, min(t / duration, 1.0))
            if label:
                job.part = label(t)
            on_change(job)
    code = proc.wait()
    if job.cancel_event.is_set():
        for p in expected:
            p.unlink(missing_ok=True)
        raise SplitCancelled()
    if code != 0:
        for p in expected:
            p.unlink(missing_ok=True)
        tail = [l.strip() for l in err if l.strip()][-3:]
        raise RuntimeError("ffmpeg couldn't split this file." + (f"\n\n{chr(10).join(tail)}" if tail else ""))
    return [p for p in expected if p.exists()]


def _run_segment(job: SplitJob, cuts: list[float], on_change: Callable[[SplitJob], None]) -> list[Path]:
    """Cut the whole video at `cuts` into <name> - part 01, 02, …"""
    n = len(cuts) + 1
    return _segment(job, job.info.path, job.info.duration, _pattern(job),
                    [_part_path(job, i) for i in range(1, n + 1)], cuts, on_change,
                    label=lambda t: f"Part {sum(1 for c in cuts if c <= t) + 1} of {n}")


def _fix_oversized(job: SplitJob, files: list[Path], limit: float, on_change, on_log) -> list[Path]:
    """Split just the parts that came out too big, instead of redoing the whole video.
    Bitrate isn't even, so the occasional part lands over the limit; re-cutting only that
    part costs a few hundred MB of disk work instead of the full recording again."""
    for _ in range(MAX_ATTEMPTS):
        big = [f for f in files if f.stat().st_size > limit]
        if not big:
            return files
        result: list[Path] = []
        for f in files:
            size = f.stat().st_size
            if size <= limit:
                result.append(f)
                continue
            pieces = max(2, math.ceil(size / (limit * SAFETY)))
            on_log(f"{f.name} came out at {size / 1048576:.1f} MB; cutting it into {pieces}.")
            job.detail = "Making an oversized part smaller"
            dur = probe(str(f)).duration
            tmp_dir = Path(job.out_dir) / ".val-resplit"
            tmp_dir.mkdir(exist_ok=True)
            expected = [tmp_dir / f"{f.stem} {i:02d}{f.suffix}" for i in range(1, pieces + 1)]
            pattern = str(tmp_dir / f"{f.stem} ").replace("%", "%%") + "%02d" + f.suffix.replace("%", "%%")
            subs = _segment(job, str(f), dur, pattern, expected, even_cuts(dur, pieces), on_change,
                            span=(job.fraction or 0.99, 0.99))
            f.unlink()
            result.extend(subs)
        files = result
    if any(f.stat().st_size > limit for f in files):
        raise RuntimeError("Couldn't get every part under the size limit. Try a larger size.")
    return files


def _renumber(job: SplitJob, files: list[Path]) -> list[Path]:
    """Give the parts their final names, part 01, 02, … in order (two steps, so no name is overwritten)."""
    staged = []
    for i, f in enumerate(files):
        tmp = f.with_name(f".val-tmp-{i:04d}{f.suffix}")
        f.replace(tmp)
        staged.append(tmp)
    final = []
    for i, tmp in enumerate(staged, 1):
        dest = _part_path(job, i)
        tmp.replace(dest)
        final.append(dest)
    tmp_dir = Path(job.out_dir) / ".val-resplit"
    if tmp_dir.exists():
        for leftover in tmp_dir.iterdir():
            leftover.unlink()
        tmp_dir.rmdir()
    return final


def run_split(job: SplitJob, on_change: Callable[[SplitJob], None], on_log: Callable[[str], None]) -> None:
    """Run one split to completion. Never raises; the outcome is in job.state / job.error."""
    try:
        if job.own_folder:
            job.out_dir = str(unique_folder(Path(job.out_dir), folder_name(stem(job) + job.info.ext)))
            job.own_folder = False              # resolved once; the job now points at its own folder
        Path(job.out_dir).mkdir(parents=True, exist_ok=True)
        job.state = SplitState.RUNNING
        job.detail = "Starting"
        on_change(job)
        if job.mode == "size":
            limit = job.max_mb * 1024 * 1024
            n = plan_count(job.info.size, job.max_mb)
            files = _run_segment(job, even_cuts(job.info.duration, n), on_change)
            if any(f.stat().st_size > limit for f in files):
                files = _renumber(job, _fix_oversized(job, files, limit, on_change, on_log))
        else:
            files = _run_segment(job, sorted(job.cuts), on_change)
            if job.keep is not None:
                keep = set(job.keep)
                for i, f in enumerate(files, 1):
                    if i not in keep:
                        f.unlink(missing_ok=True)
                files = [f for i, f in enumerate(files, 1) if i in keep]
        job.files = [str(f) for f in files]
        job.state = SplitState.DONE
        job.fraction = 1.0
        job.part = ""
        total = sum(Path(f).stat().st_size for f in job.files)
        job.detail = f"{len(job.files)} {'part' if len(job.files) == 1 else 'parts'} saved · {total / 1048576:.0f} MB in all"
        on_log(f"Split done: {job.info.name} → {len(job.files)} parts in {job.out_dir}")
    except SplitCancelled:
        job.state, job.detail, job.part = SplitState.CANCELLED, "Cancelled", ""
        _remove_if_empty(job.out_dir)
    except Exception as e:  # noqa: BLE001
        job.state, job.part = SplitState.FAILED, ""
        job.error = str(e)
        job.detail = job.error.splitlines()[0]
        on_log("Split failed: " + job.error)
        _remove_if_empty(job.out_dir)
    on_change(job)


def _remove_if_empty(folder: str) -> None:
    try:
        Path(folder).rmdir()          # only succeeds when the folder is empty
    except OSError:
        pass
