"""The four external pieces the downloader depends on, and how to check/update each.

Every component answers three questions:
    installed()  -> what's on this machine (version + path)
    latest()     -> newest version available online
    update(...)  -> install or update it

`check()` combines the first two into a status for the settings page.
"""
from __future__ import annotations

import importlib
import importlib.metadata as md
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable

from val.config import Settings, exe_name, tools_dir
from val.tools import net
from val.tools.versions import is_newer, parse_version

# progress(message, fraction 0..1 or None for "busy, unknown amount")
Progress = Callable[[str, "float | None"], None]

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # don't flash consoles on Windows


class Status(Enum):
    NOT_CHECKED = "Not checked"
    UP_TO_DATE = "Up to date"
    UPDATE_AVAILABLE = "Update available"
    NOT_INSTALLED = "Not installed"
    CUSTOM_BUILD = "Custom build"
    ERROR = "Couldn't check"


@dataclass
class Installed:
    version: str | None
    path: str | None = None
    note: str = ""


@dataclass
class CheckResult:
    installed: Installed
    latest: str | None
    status: Status
    message: str = ""


def run(cmd: list[str], timeout: float = 30) -> str:
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                         creationflags=_NO_WINDOW)
    return (out.stdout or out.stderr or "").strip()


class UpdateCancelled(Exception):
    """The user stopped an update before anything was changed."""


INSTALLING = "Installing…"   # progress text that marks the point an update can no longer be cancelled


def pip_install(args: list[str], progress: Progress, cancel: threading.Event | None = None) -> None:
    """Run pip in V.A.L's own Python, streaming its output to the progress log.

    Cancelling stops pip only while it is still downloading. Once pip starts replacing
    the installed files it is left to finish, so a package is never left half-installed."""
    if getattr(sys, "frozen", False):
        raise RuntimeError("This copy of V.A.L is a packaged .exe, so it can't update Python "
                           "packages itself. Update the app instead.")
    cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", *args]
    progress("Running: pip install " + " ".join(args), None)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            creationflags=_NO_WINDOW)
    state = {"installing": False, "stopped": False}

    def watch():
        while proc.poll() is None:
            if cancel is not None and cancel.wait(0.2) and not state["installing"]:
                state["stopped"] = True
                proc.terminate()
                return
    if cancel is not None:
        threading.Thread(target=watch, daemon=True).start()

    tail: list[str] = []
    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.rstrip()
        if not line:
            continue
        tail = (tail + [line])[-15:]
        if line.startswith("Installing collected packages") and not state["stopped"]:
            state["installing"] = True
            progress(INSTALLING, None)
        else:
            progress(line, None)
    code = proc.wait()
    if state["stopped"]:
        raise UpdateCancelled()
    if code != 0:
        raise RuntimeError("pip failed:\n" + "\n".join(tail))
    importlib.invalidate_caches()


def _package_version(dist: str) -> Installed:
    try:
        return Installed(md.version(dist), path=sys.executable)
    except md.PackageNotFoundError:
        return Installed(None)


def _pypi_latest(dist: str, include_prereleases: bool = False) -> str:
    data = net.get_json(f"https://pypi.org/pypi/{dist}/json")
    if not include_prereleases:
        return data["info"]["version"]
    released = [v for v, files in data["releases"].items() if files]
    return max(released, key=parse_version)


def _restart_note(module: str) -> str:
    return " Restart V.A.L to start using it." if module in sys.modules else ""


class Component:
    key = ""
    name = ""
    description = ""

    def installed(self) -> Installed:
        raise NotImplementedError

    def latest(self) -> str:
        raise NotImplementedError

    def update(self, progress: Progress, cancel: threading.Event | None = None) -> str:
        """Install/update. Returns a short message for the user. Setting `cancel` stops it if it still can."""
        raise NotImplementedError

    def update_supported(self) -> tuple[bool, str]:
        return True, ""

    def check(self) -> CheckResult:
        try:
            inst = self.installed()
        except Exception as e:  # a broken binary shouldn't break the whole page
            inst = Installed(None, note=f"Found but couldn't run it: {e}")
        try:
            latest = self.latest()
        except Exception as e:
            return CheckResult(inst, None, Status.ERROR, f"Couldn't reach the update server ({e}).")
        if not inst.version:
            return CheckResult(inst, latest, Status.NOT_INSTALLED, inst.note)
        newer = is_newer(latest, inst.version)
        if newer is None:
            return CheckResult(inst, latest, Status.CUSTOM_BUILD,
                               "This build's version can't be compared with the latest release.")
        return CheckResult(inst, latest, Status.UPDATE_AVAILABLE if newer else Status.UP_TO_DATE)


# --------------------------------------------------------------------------- yt-dlp
class YtDlp(Component):
    key = "ytdlp"
    name = "yt-dlp"
    description = "Downloads the videos. YouTube changes often break it, so update it regularly."

    def __init__(self, settings: Settings):
        self.settings = settings

    @property
    def nightly(self) -> bool:
        return self.settings.get("ytdlp_channel") == "nightly"

    def installed(self) -> Installed:
        inst = _package_version("yt-dlp")
        if inst.version:
            inst.note = "Nightly build" if ".dev" in inst.version else ""
        return inst

    def latest(self) -> str:
        return _pypi_latest("yt-dlp", include_prereleases=self.nightly)

    def update(self, progress: Progress, cancel: threading.Event | None = None) -> str:
        # "[default]" also installs/updates yt-dlp-ejs, the YouTube challenge solver.
        args = ["-U", *(["--pre"] if self.nightly else []), "yt-dlp[default]"]
        pip_install(args, progress, cancel=cancel)
        return "yt-dlp updated." + _restart_note("yt_dlp")


# --------------------------------------------------------------------------- Deno
_DENO_ASSETS = {
    ("win32", "x86_64"): "deno-x86_64-pc-windows-msvc.zip",
    ("darwin", "x86_64"): "deno-x86_64-apple-darwin.zip",
    ("darwin", "arm64"): "deno-aarch64-apple-darwin.zip",
    ("linux", "x86_64"): "deno-x86_64-unknown-linux-gnu.zip",
    ("linux", "arm64"): "deno-aarch64-unknown-linux-gnu.zip",
}


def _arch() -> str:
    m = platform.machine().lower()
    return "arm64" if m in ("arm64", "aarch64") else "x86_64"


def _os() -> str:
    return "linux" if sys.platform.startswith("linux") else sys.platform


def find_tool(name: str) -> Path | None:
    """V.A.L's own copy first, then whatever is on PATH."""
    managed = tools_dir() / exe_name(name)
    if managed.exists():
        return managed
    found = shutil.which(name)
    return Path(found) if found else None


def _extract_member(zip_path: Path, member_suffix: str, dest: Path) -> None:
    with zipfile.ZipFile(zip_path) as z:
        names = [n for n in z.namelist() if n.replace("\\", "/").endswith(member_suffix)]
        if not names:
            raise RuntimeError(f"{member_suffix} wasn't in the downloaded archive.")
        tmp = dest.with_name(dest.name + ".new")
        with z.open(names[0]) as src, open(tmp, "wb") as out:
            shutil.copyfileobj(src, out)
    tmp.chmod(0o755)
    tmp.replace(dest)


class Deno(Component):
    key = "deno"
    name = "Deno"
    description = "JavaScript runtime yt-dlp needs to solve YouTube's challenges."

    def installed(self) -> Installed:
        path = find_tool("deno")
        if not path:
            return Installed(None)
        first = run([str(path), "--version"]).splitlines()[0]   # "deno 2.5.6 (stable, ...)"
        parts = first.split()
        version = parts[1] if len(parts) > 1 else None
        note = "" if path.parent == tools_dir() else "System copy. Updating installs V.A.L's own copy."
        return Installed(version, str(path), note)

    def latest(self) -> str:
        # dl.deno.land is what Deno's own installer uses; GitHub's API is a fallback
        # (it allows only 60 requests/hour per IP, which shared connections often exhaust).
        try:
            return net.get_text("https://dl.deno.land/release-latest.txt").split()[0].lstrip("v")
        except Exception as first:
            try:
                return net.get_json("https://api.github.com/repos/denoland/deno/releases/latest")["tag_name"].lstrip("v")
            except Exception as second:
                raise RuntimeError(f"dl.deno.land: {first}; GitHub: {second}") from second

    def update_supported(self) -> tuple[bool, str]:
        if (_os(), _arch()) in _DENO_ASSETS:
            return True, ""
        return False, "No Deno build for this system. Install it from deno.com."

    def update(self, progress: Progress, cancel: threading.Event | None = None) -> str:
        asset = _DENO_ASSETS[(_os(), _arch())]
        urls = [f"https://github.com/denoland/deno/releases/latest/download/{asset}"]
        try:
            urls.insert(0, f"https://dl.deno.land/release/v{self.latest()}/{asset}")
        except Exception:
            pass
        with tempfile.TemporaryDirectory() as td:
            zip_path = Path(td) / asset
            for i, url in enumerate(urls):
                try:
                    progress(f"Downloading {asset}", 0.0)
                    net.download(url, zip_path, lambda f: progress(f"Downloading {asset}", f), cancel=cancel)
                    break
                except net.DownloadCancelled:
                    raise UpdateCancelled()
                except Exception as e:
                    if i == len(urls) - 1:
                        raise
                    progress(f"{url} failed ({e}); trying GitHub", None)
            progress(INSTALLING, None)
            _extract_member(zip_path, exe_name("deno"), tools_dir() / exe_name("deno"))
        return "Deno installed in V.A.L's tools folder."


# --------------------------------------------------------------------------- ffmpeg
_GYAN = "https://www.gyan.dev/ffmpeg/builds/"


class FFmpeg(Component):
    key = "ffmpeg"
    name = "ffmpeg"
    description = "Merges video and audio, converts formats, cuts clips."

    def installed(self) -> Installed:
        path = find_tool("ffmpeg")
        if not path:
            return Installed(None)
        first = run([str(path), "-version"]).splitlines()[0]   # "ffmpeg version 8.0.1-essentials... Copyright"
        parts = first.split()
        version = parts[2] if len(parts) > 2 and parts[1] == "version" else None
        note = "" if path.parent == tools_dir() else "System copy."
        return Installed(version, str(path), note)

    def latest(self) -> str:
        # Latest stable FFmpeg release, as published by gyan.dev (the builds ffmpeg.org links for Windows).
        return net.get_text(_GYAN + "ffmpeg-release-essentials.zip.ver").split()[0]

    def check(self) -> CheckResult:
        result = super().check()
        v = result.installed.version or ""
        # Git/nightly builds look like "N-121000-g..." or "2025-01-01-git-...": not comparable.
        if v and (v.startswith("N-") or "git" in v or v[:4].isdigit() and "-" in v[:5]):
            result.status = Status.CUSTOM_BUILD
            result.message = "Development build of ffmpeg; its version can't be compared with releases."
        return result

    def update_supported(self) -> tuple[bool, str]:
        if sys.platform == "win32":
            return True, ""
        hint = "brew upgrade ffmpeg" if sys.platform == "darwin" else "your package manager (e.g. sudo apt upgrade ffmpeg)"
        return False, f"On this system, update ffmpeg with {hint}."

    def update(self, progress: Progress, cancel: threading.Event | None = None) -> str:
        with tempfile.TemporaryDirectory() as td:
            zip_path = Path(td) / "ffmpeg.zip"
            progress("Downloading ffmpeg (about 100 MB)", 0.0)
            try:
                net.download(_GYAN + "ffmpeg-release-essentials.zip", zip_path,
                             lambda f: progress("Downloading ffmpeg (about 100 MB)", f), cancel=cancel)
            except net.DownloadCancelled:
                raise UpdateCancelled()
            progress(INSTALLING, None)
            for tool in ("ffmpeg", "ffprobe"):
                _extract_member(zip_path, "/bin/" + exe_name(tool), tools_dir() / exe_name(tool))
        return "ffmpeg installed in V.A.L's tools folder."


# --------------------------------------------------------------------------- Whisper
class Whisper(Component):
    key = "whisper"
    name = "Whisper (faster-whisper)"
    description = "Transcribes speech offline. Models are managed separately below."

    def installed(self) -> Installed:
        return _package_version("faster-whisper")

    def latest(self) -> str:
        return _pypi_latest("faster-whisper")

    def update(self, progress: Progress, cancel: threading.Event | None = None) -> str:
        # only-if-needed: don't drag along upgrades of big dependencies that already work.
        pip_install(["-U", "--upgrade-strategy", "only-if-needed", "faster-whisper"], progress, cancel=cancel)
        return "faster-whisper updated." + _restart_note("faster_whisper")


def default_components(settings: Settings) -> list[Component]:
    return [YtDlp(settings), Deno(), FFmpeg(), Whisper()]


def ytdlp_tool_options() -> dict:
    """Options to pass to yt_dlp.YoutubeDL so it uses V.A.L's own deno/ffmpeg when present."""
    opts: dict = {}
    deno = find_tool("deno")
    if deno:
        opts["js_runtimes"] = {"deno": {"path": str(deno)}}
    ffmpeg = find_tool("ffmpeg")
    if ffmpeg:
        opts["ffmpeg_location"] = str(ffmpeg)
    return opts
