"""Where V.A.L keeps its files, and its saved settings."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

APP_NAME = "VAL"


def project_root() -> Path:
    """The folder V.A.L runs from (next to main.py, or next to the .exe if packaged)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def app_home() -> Path:
    """V.A.L's data folder: <project>/data. Override with the VAL_HOME environment variable."""
    env = os.environ.get("VAL_HOME")
    home = Path(env) if env else project_root() / "data"
    home.mkdir(parents=True, exist_ok=True)
    return home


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
