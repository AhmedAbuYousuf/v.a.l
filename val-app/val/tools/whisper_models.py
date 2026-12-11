"""Download, list and delete Whisper models in V.A.L's models folder.

Using a model later:
    from faster_whisper import WhisperModel
    model = WhisperModel(str(model_path("small")))
"""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from val.config import models_dir

# name, approximate download size, what it's good for
MODELS = [
    ("tiny", "75 MB", "Fastest, rough quality"),
    ("base", "145 MB", "Fast, OK for clear speech"),
    ("small", "485 MB", "Good balance on a CPU"),
    ("medium", "1.5 GB", "Better accuracy, slower"),
    ("turbo", "1.6 GB", "Near large-v3 quality, much faster"),
    ("large-v3", "3.1 GB", "Best accuracy, needs a strong PC/GPU"),
]


# Rough download sizes in bytes, used to show download progress (the files on disk are counted as they arrive).
APPROX_BYTES = {"tiny": 75e6, "base": 145e6, "small": 484e6, "medium": 1.53e9, "turbo": 1.62e9, "large-v3": 3.09e9}


def bytes_on_disk(name: str) -> int:
    return _dir_size(model_path(name))


@dataclass
class ModelInfo:
    name: str
    approx_size: str
    notes: str
    downloaded: bool
    size_on_disk: int


def model_path(name: str) -> Path:
    return models_dir() / name


def _dir_size(p: Path) -> int:
    total = 0
    if p.exists():
        for f in p.rglob("*"):
            try:
                if f.is_file():
                    total += f.stat().st_size
            except OSError:   # a file being renamed mid-download
                pass
    return total


def is_downloaded(name: str) -> bool:
    return (model_path(name) / "model.bin").exists()


def list_models() -> list[ModelInfo]:
    return [ModelInfo(n, size, notes, is_downloaded(n), _dir_size(model_path(n)))
            for n, size, notes in MODELS]


class ModelDownloadCancelled(Exception):
    pass


# Runs in a separate Python process so a download can be stopped at any moment.
_DOWNLOAD_SCRIPT = (
    "import sys, warnings\n"
    "warnings.filterwarnings('ignore')\n"          # e.g. huggingface_hub's local_dir_use_symlinks notice
    "from faster_whisper import download_model\n"
    "download_model(sys.argv[1], output_dir=sys.argv[2])\n"
)


def download(name: str, cancel: threading.Event | None = None) -> Path:
    if importlib.util.find_spec("faster_whisper") is None:
        raise RuntimeError("Install or update Whisper above first.")
    target = model_path(name)
    target.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen([sys.executable, "-c", _DOWNLOAD_SCRIPT, name, str(target)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    err_lines: list[str] = []
    reader = threading.Thread(target=lambda: err_lines.extend(proc.stderr), daemon=True)
    reader.start()
    while proc.poll() is None:
        if cancel is not None and cancel.wait(0.3):
            proc.terminate()
            proc.wait()
            delete(name)
            raise ModelDownloadCancelled()
        if cancel is None:
            try:
                proc.wait(0.3)
            except subprocess.TimeoutExpired:
                pass
    reader.join(2)
    if proc.returncode != 0 or not is_downloaded(name):
        lines = [l.strip() for l in err_lines if l.strip() and "Warning" not in l]
        raise RuntimeError(lines[-1] if lines else "The model download didn't finish.")
    return target


def delete(name: str) -> None:
    shutil.rmtree(model_path(name), ignore_errors=True)


def human_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit in ("B", "KB") else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"
