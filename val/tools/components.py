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
            if not inst.version:
                why = inst.note or f"It isn't in V.A.L's tools folder ({tools_dir()}) or on PATH."
                return CheckResult(inst, None, Status.NOT_INSTALLED,
                                   f"{why} The update server couldn't be reached to see the latest version ({e}).")
            return CheckResult(inst, None, Status.ERROR,
                               f"Installed and working. Couldn't reach the update server to look for a newer version ({e}).")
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
_GYAN_GITHUB = "https://api.github.com/repos/GyanD/codexffmpeg/releases/latest"


def _github_ffmpeg() -> tuple[str, str]:
    """(version, download URL) of gyan.dev's essentials build, from its GitHub mirror."""
    rel = net.get_json(_GYAN_GITHUB)
    for a in rel.get("assets", []):
        name = a.get("name", "")
        if name.endswith("-essentials_build.zip"):
            return str(rel.get("tag_name") or name.split("-")[1]).lstrip("v"), a["browser_download_url"]
    raise RuntimeError("No essentials build in the latest GitHub release.")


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
        # gyan.dev is sometimes down (HTTP 503); the same builds are on GitHub.
        try:
            return net.get_text(_GYAN + "ffmpeg-release-essentials.zip.ver").split()[0]
        except Exception as first:  # noqa: BLE001
            try:
                return _github_ffmpeg()[0]
            except Exception:  # noqa: BLE001
                raise first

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
            show = lambda f: progress("Downloading ffmpeg (about 100 MB)", f)  # noqa: E731
            try:
                try:
                    net.download(_GYAN + "ffmpeg-release-essentials.zip", zip_path, show, cancel=cancel)
                except net.DownloadCancelled:
                    raise
                except Exception as first:  # noqa: BLE001  gyan.dev down: same build from GitHub
                    try:
                        url = _github_ffmpeg()[1]
                    except Exception:  # noqa: BLE001
                        raise first
                    progress("gyan.dev isn't answering, downloading from GitHub instead", 0.0)
                    net.download(url, zip_path, show, cancel=cancel)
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


# --------------------------------------------------------------------------- Tesseract (Extractor)
_UBM = "https://api.github.com/repos/UB-Mannheim/tesseract/releases/latest"


def tesseract_home() -> Path:
    """Where V.A.L installs its own Tesseract: <data>/tools/tesseract."""
    return tools_dir().parent / "tesseract"


def find_tesseract() -> Path | None:
    """V.A.L's own copy, then PATH, then the usual Windows install folders."""
    own = tesseract_home() / exe_name("tesseract")
    if own.exists():
        return own
    found = shutil.which("tesseract")
    if found:
        return Path(found)
    if sys.platform == "win32":
        import os
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", ""),
                     os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
            p = Path(base) / "Tesseract-OCR" / "tesseract.exe"
            if base and p.exists():
                return p
    return None


_UBM_DIR = "https://digi.bib.uni-mannheim.de/tesseract/"


def _ubm_installer() -> tuple[str, str]:
    """(version, URL) of UB Mannheim's 64-bit Windows installer, the build Tesseract's own docs point to.
    Tried in turn: GitHub's release list, the "latest release" page on GitHub, UB Mannheim's own folder."""
    import re
    import urllib.request
    errors = []
    try:
        rel = net.get_json(_UBM)
        for a in rel.get("assets", []):
            name = a.get("name", "")
            if "w64-setup" in name and name.endswith(".exe"):
                return str(rel.get("tag_name") or "").lstrip("v"), a["browser_download_url"]
        errors.append("GitHub: no Windows installer in the latest release")
    except Exception as e:  # noqa: BLE001  (GitHub's API allows 60 lookups an hour without signing in)
        errors.append(f"GitHub: {e}")
    try:
        # github.com/<repo>/releases/latest redirects to the newest tag; the file name follows from it
        with net._open("https://github.com/UB-Mannheim/tesseract/releases/latest", 20) as r:
            tag = r.geturl().rstrip("/").rsplit("/", 1)[-1]
        version = tag.lstrip("v")
        if re.fullmatch(r"\d+\.\d+\.\d+(\.\d+)?", version):
            return version, (f"https://github.com/UB-Mannheim/tesseract/releases/download/{tag}/"
                             f"tesseract-ocr-w64-setup-{version}.exe")
        errors.append(f"GitHub page: unexpected tag {tag}")
    except Exception as e:  # noqa: BLE001
        errors.append(f"GitHub page: {e}")
    try:
        page = net.get_text(_UBM_DIR)
        found = [v for v in re.findall(r"tesseract-ocr-w64-setup-v?(\d+\.\d+\.\d+(?:\.\d+)?)\.exe", page)]
        if found:
            best = max(found, key=lambda v: [int(x) for x in v.split(".")])
            name = re.search(r"(tesseract-ocr-w64-setup-v?" + re.escape(best) + r"\.exe)", page).group(1)
            return best, _UBM_DIR + name
        errors.append("UB Mannheim: no installer listed")
    except Exception as e:  # noqa: BLE001
        errors.append(f"UB Mannheim: {e}")
    _ = urllib.request
    raise RuntimeError("Couldn't find Tesseract's Windows installer (" + "; ".join(errors) + ").")


def _run_elevated(exe: Path, params: str) -> int:
    """Run an installer that needs administrator rights: Windows shows its "allow this app" prompt.
    Returns the exit code (1223 if the prompt was declined)."""
    import ctypes
    from ctypes import wintypes

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]

    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x00000040                      # SEE_MASK_NOCLOSEPROCESS: keep a handle to wait on
    info.lpVerb = "runas"                        # ask for administrator rights
    info.lpFile = str(exe)
    info.lpParameters = params
    info.nShow = 0
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)):
        err = ctypes.GetLastError()
        if err == 1223:
            return 1223
        raise OSError(err, f"Couldn't start the installer (Windows error {err}).")
    try:
        ctypes.windll.kernel32.WaitForSingleObject(info.hProcess, 0xFFFFFFFF)
        code = wintypes.DWORD()
        ctypes.windll.kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
        return int(code.value)
    finally:
        ctypes.windll.kernel32.CloseHandle(info.hProcess)


def _other_installs() -> list[Path]:
    """Tesseract folders installed outside V.A.L (Program Files, or where the installer's registry entry points)."""
    import os
    found = []
    if sys.platform == "win32":
        try:
            import winreg
            for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                for view in (0, getattr(winreg, "KEY_WOW64_64KEY", 0), getattr(winreg, "KEY_WOW64_32KEY", 0)):
                    try:
                        with winreg.OpenKey(root, r"SOFTWARE\Tesseract-OCR", 0, winreg.KEY_READ | view) as k:
                            found.append(Path(winreg.QueryValueEx(k, "InstallDir")[0]))
                    except OSError:
                        pass
        except ImportError:
            pass
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", ""),
                     os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
            if base:
                found.append(Path(base) / "Tesseract-OCR")
    out = []
    for f in found:
        if (f / exe_name("tesseract")).exists() and f.resolve() != tesseract_home().resolve() and f not in out:
            out.append(f)
    return out


def _copy_install(src: Path, dest: Path, progress: Progress) -> bool:
    """Copy a working Tesseract folder into V.A.L's tools folder (it runs from any folder)."""
    progress(f"Copying Tesseract from {src} to {dest}", None)
    tmp = dest.with_name(dest.name + ".new")
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(src, tmp, ignore=shutil.ignore_patterns("*.html", "doc"))
    shutil.rmtree(dest, ignore_errors=True)
    tmp.rename(dest)
    return (dest / exe_name("tesseract")).exists()


def _winget_install(dest: Path) -> bool:
    """Install with winget, Windows' own package manager, when the download sites can't be reached."""
    winget = shutil.which("winget")
    if not winget:
        return False
    r = subprocess.run([winget, "install", "--id", "UB-Mannheim.TesseractOCR", "--exact", "--silent",
                        "--accept-package-agreements", "--accept-source-agreements", "--location", str(dest)],
                       capture_output=True, text=True, creationflags=_NO_WINDOW)
    return r.returncode == 0 or find_tesseract() is not None


class Tesseract(Component):
    key = "tesseract"
    name = "Tesseract"
    description = "Reads the text in images for the Extractor. Over 100 languages."

    def installed(self) -> Installed:
        path = find_tesseract()
        if not path:
            return Installed(None)
        first = (run([str(path), "--version"]).splitlines() or [""])[0]   # "tesseract v5.5.0.20241111" / "tesseract 5.3.4"
        parts = first.split()
        version = parts[1].lstrip("v") if len(parts) > 1 else None
        note = "" if path.parent == tesseract_home() else "System copy."
        return Installed(version, str(path), note)

    def latest(self) -> str:
        return _ubm_installer()[0]

    def check(self) -> CheckResult:
        res = super().check()
        if res.status == Status.NOT_INSTALLED:          # what to do is more useful than why the lookup failed
            res = CheckResult(res.installed, res.latest, res.status,
                              "Press Install: V.A.L downloads it, or uses winget if the download sites don't answer.")
        return res

    def update_supported(self) -> tuple[bool, str]:
        if sys.platform != "win32":
            return False, "Install Tesseract with your package manager (for example: sudo apt install tesseract-ocr)."
        return True, ""

    def update(self, progress: Progress, cancel: threading.Event | None = None) -> str:
        ok, why = self.update_supported()
        if not ok:
            raise RuntimeError(why)
        dest = tesseract_home()
        existing = _other_installs()
        if existing and _copy_install(existing[0], dest, progress):
            _ensure_pillow(progress, cancel)
            return (f"Tesseract copied into V.A.L's folder ({dest}). The copy in {existing[0]} isn't needed any more; "
                    "you can remove it in Windows Settings > Apps.")
        try:
            version, url = _ubm_installer()
        except Exception as e:  # noqa: BLE001
            progress("The download sites didn't answer. Trying winget (Windows' own installer)…", None)
            if _winget_install(dest):
                _ensure_pillow(progress, cancel)
                return "Tesseract installed with winget."
            raise RuntimeError(f"{e} winget wasn't able to install it either. You can install Tesseract yourself from "
                               "github.com/UB-Mannheim/tesseract/wiki; V.A.L finds it in Program Files.") from e
        with tempfile.TemporaryDirectory() as tmp:
            setup = Path(tmp) / url.rsplit("/", 1)[-1]
            msg = f"Downloading Tesseract {version} (about 50 MB)"
            progress(msg, 0.0)
            try:
                net.download(url, setup, lambda f: progress(msg, f), cancel=cancel)
            except net.DownloadCancelled:
                raise UpdateCancelled()
            except Exception as e:  # noqa: BLE001
                progress("The download didn't work. Trying winget (Windows' own installer)…", None)
                if _winget_install(dest):
                    _ensure_pillow(progress, cancel)
                    return "Tesseract installed with winget."
                raise RuntimeError(f"Couldn't download Tesseract ({e}), and winget couldn't install it either. You can "
                                   "install it yourself from github.com/UB-Mannheim/tesseract/wiki; V.A.L finds it in "
                                   "Program Files.") from e
            progress(INSTALLING, None)
            dest.mkdir(parents=True, exist_ok=True)
            # NSIS installer: /S = silent, /D = folder (must come last, unquoted). Windows may ask to allow it.
            try:
                code = subprocess.run([str(setup), "/S", f"/D={dest}"], creationflags=_NO_WINDOW).returncode
            except OSError as e:
                if getattr(e, "winerror", None) != 740:          # 740: the installer needs administrator rights
                    raise
                progress("Windows is asking for permission to install Tesseract. Choose Yes.", None)
                code = _run_elevated(setup, f'/S /D={dest}')
            if code == 1223:
                raise RuntimeError("Tesseract wasn't installed because Windows' permission prompt was declined. "
                                   "Press Install again and choose Yes.")
            # the installer can hand over to helpers (removing an older copy first) and return early: wait for it
            import time
            for _ in range(240):
                if (dest / "tesseract.exe").exists() or _other_installs():
                    break
                time.sleep(0.5)
            if not (dest / "tesseract.exe").exists():
                others = _other_installs()             # it ignored the folder it was given and used its old one
                if not (others and _copy_install(others[0], dest, progress)):
                    raise RuntimeError(f"The Tesseract installer finished (code {code}) but Tesseract isn't in {dest} "
                                       "or Program Files. Press Install to try again.")
                _ensure_pillow(progress, cancel)
                return (f"Tesseract {version} installed. The installer put it in {others[0]}, so V.A.L copied it into "
                        f"{dest}; you can remove the copy in {others[0]} in Windows Settings > Apps.")
        _ensure_pillow(progress, cancel)
        return f"Tesseract {version} installed."


def _ensure_pillow(progress: Progress, cancel: threading.Event | None = None) -> None:
    """The Extractor needs Pillow to read images; install it if this Python doesn't have it."""
    try:
        importlib.import_module("PIL")
    except ImportError:
        pip_install(["Pillow"], progress, cancel=cancel)


def default_components(settings: Settings) -> list[Component]:
    return [YtDlp(settings), Deno(), FFmpeg(), Whisper(), Tesseract()]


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
