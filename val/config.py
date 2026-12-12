"""Where V.A.L keeps its files, and its saved settings."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

APP_NAME = "VAL"


def project_root() -> Path:
    """The folder V.A.L runs from: the one holding the main.py that was started (main.py sets
    VAL_ROOT), else the folder above this package, or next to the .exe if packaged."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    env = os.environ.get("VAL_ROOT")
    if env and (Path(env) / "main.py").exists():
        return Path(env).resolve()
    return Path(__file__).resolve().parent.parent


def _home_override() -> tuple[Path | None, str]:
    """VAL_HOME, unless it's left over from another place V.A.L used to live: a folder named
    "data" next to a different V.A.L's main.py. Returns (folder or None, why it was ignored)."""
    env = os.environ.get("VAL_HOME")
    if not env:
        return None, ""
    home = Path(env).expanduser()
    try:
        other = home.resolve().parent
        here = project_root()
        if home.name.lower() == "data" and (other / "main.py").exists() and other != here:
            return None, (f"Ignoring VAL_HOME={env}: that's the data folder of V.A.L in {other}, "
                          f"not this one in {here}. Remove the VAL_HOME setting to stop this message.")
    except OSError:
        pass
    return home, ""


def pointer_file() -> Path:
    """A note kept outside every V.A.L folder that says which data folder to use. It wins over
    everything else, so it works whichever copy of V.A.L is started. Set it with
    python main.py --data-folder "E:\\V.A.L\\data"   (and --data-folder reset to remove it)."""
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    return Path(base) / APP_NAME / "data-folder.txt"


def _pointed_home() -> Path | None:
    try:
        text = pointer_file().read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return Path(text).expanduser() if text else None


def set_data_folder(path: str | None) -> Path | None:
    """Remember `path` as V.A.L's data folder (None or "reset" forgets it). Returns the folder."""
    f = pointer_file()
    if not path or path.strip().lower() == "reset":
        try:
            f.unlink()
        except OSError:
            pass
        return None
    folder = Path(path.strip().strip('"')).expanduser()
    if folder.name.lower() in ("tools", "bin") and folder.parent.name.lower() in ("tools", "data"):
        folder = folder.parent.parent if folder.name.lower() == "bin" else folder.parent   # pointed at tools\bin
    folder.mkdir(parents=True, exist_ok=True)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(str(folder.resolve()), encoding="utf-8")
    return folder.resolve()


def app_home() -> Path:
    """V.A.L's data folder: the one set with --data-folder, else VAL_HOME, else <project>/data."""
    home = _pointed_home()
    if home is None:
        override, _ = _home_override()
        home = override or project_root() / "data"
    home.mkdir(parents=True, exist_ok=True)
    return home


def keep_caches_in_data() -> Path:
    """Send the caches of the tools V.A.L runs (pip, Deno, Hugging Face) to <data>/cache instead of
    the C: drive. Set for this process, so everything it starts inherits it. A cache folder you've set
    yourself (PIP_CACHE_DIR, DENO_DIR, HF_HOME) is left alone."""
    cache = app_home() / "cache"
    for var, sub in (("PIP_CACHE_DIR", "pip"), ("DENO_DIR", "deno"), ("HF_HOME", "huggingface")):
        if not os.environ.get(var):
            os.environ[var] = str(cache / sub)
    return cache


def report_location() -> None:
    """Print where V.A.L is running from and which data folder it uses (shown in the console)."""
    _, ignored = _home_override()
    if ignored and not _pointed_home():
        print("V.A.L:", ignored)
    src = (f"set with --data-folder, saved in {pointer_file()}" if _pointed_home() else
           "VAL_HOME" if os.environ.get("VAL_HOME") and not ignored else "this folder")
    print(f"V.A.L: running from {project_root()}")
    print(f"V.A.L: code from {Path(__file__).resolve().parent.parent}")
    print(f"V.A.L: data folder {app_home()} ({src})")
    print(f"V.A.L: caches in {os.environ.get('PIP_CACHE_DIR', '?')}, {os.environ.get('DENO_DIR', '?')}")


def tools_dir() -> Path:
    """Folder for V.A.L's own copies of deno and ffmpeg."""
    p = app_home() / "tools" / "bin"
    p.mkdir(parents=True, exist_ok=True)
    return p


def models_dir() -> Path:
    """Folder for downloaded Whisper models (one subfolder per model)."""
    p = app_home() / "models" / "whisper"
    p.mkdir(parents=True, exist_ok=True)
    return p


def exe_name(name: str) -> str:
    return name + (".exe" if sys.platform == "win32" else "")


DEFAULT_SETTINGS: dict = {
    "ytdlp_channel": "stable",   # "stable" or "nightly"
    "last_checked": None,        # ISO timestamp of the last "Check all"
    "download_dir": "",          # empty = <project>/downloads
    "subfolder_per_module": True,
    "sub_langs": "en",
    "whisper_model": "small",
}


def download_dir(settings: "Settings", module: str | None = None) -> Path:
    """The shared download folder (Settings > Downloads), plus the module's subfolder if that's on."""
    base = Path(settings.get("download_dir") or (project_root() / "downloads"))
    return base / module if module and settings.get("subfolder_per_module", True) else base


class Settings:
    """Tiny JSON-backed settings store."""

    def __init__(self, path: Path | None = None):
        self.path = path or (app_home() / "settings.json")
        self.data = dict(DEFAULT_SETTINGS)
        if self.path.exists():
            try:
                self.data.update(json.loads(self.path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass  # a corrupt file falls back to defaults

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value) -> None:
        self.data[key] = value
        self.save()

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)


_BAD_NAME = __import__("re").compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_name(name: str, limit: int = 150) -> str:
    """A name the user typed, made safe for a Windows file or folder name ("" if nothing usable is left)."""
    name = _BAD_NAME.sub(" ", str(name or ""))
    name = " ".join(name.split())[:limit].rstrip(" .")
    if name.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                                      *(f"LPT{i}" for i in range(1, 10))}:
        name = "_" + name
    return name
