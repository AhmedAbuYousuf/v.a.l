"""Cancelling tool updates and Whisper model downloads."""
import io
import subprocess
import sys
import threading
import time

import pytest

from val.app import api as api_mod
from val.tools import components as c
from val.tools import net, whisper_models


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("VAL_HOME", str(tmp_path / "home"))


class SlowResponse(io.BytesIO):
    headers = {"Content-Length": "1000"}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_net_download_cancel_removes_partial(monkeypatch, tmp_path):
    cancel = threading.Event()
    monkeypatch.setattr(net, "_open", lambda url, timeout=60: SlowResponse(b"x" * 1000))
    seen = []

    def prog(f):
        seen.append(f)
        cancel.set()
    with pytest.raises(net.DownloadCancelled):
        net.download("u", tmp_path / "a.zip", prog, chunk=100, cancel=cancel)
    assert seen == [0.1]
    assert not (tmp_path / "a.zip").exists() and not (tmp_path / "a.zip.part").exists()


def fake_pip(monkeypatch, lines, delay=0.15):
    script = "import sys,time\n" + "".join(f"print({l!r}, flush=True); time.sleep({delay})\n" for l in lines)
    real = subprocess.Popen
    monkeypatch.setattr(c.subprocess, "Popen", lambda cmd, **kw: real([sys.executable, "-c", script], **kw))


def test_pip_cancel_while_downloading(monkeypatch):
    fake_pip(monkeypatch, ["Collecting yt-dlp", "Downloading yt-dlp.whl", "Downloading more", "Installing collected packages: yt-dlp", "Successfully installed"])
    cancel = threading.Event()
    msgs = []

    def prog(m, f=None):
        msgs.append(m)
        if m == "Collecting yt-dlp":
            cancel.set()
    with pytest.raises(c.UpdateCancelled):
        c.pip_install(["-U", "yt-dlp"], prog, cancel=cancel)
    assert c.INSTALLING not in msgs


def test_pip_cancel_ignored_once_installing(monkeypatch):
    fake_pip(monkeypatch, ["Collecting yt-dlp", "Installing collected packages: yt-dlp", "Successfully installed yt-dlp"], delay=0.4)
    cancel = threading.Event()
    msgs = []

    def prog(m, f=None):
        msgs.append(m)
        if m == c.INSTALLING:
            cancel.set()
    c.pip_install(["-U", "yt-dlp"], prog, cancel=cancel)     # finishes despite the cancel
    assert msgs[-1] == "Successfully installed yt-dlp"


def test_model_download_runs_and_cancels(monkeypatch):
    monkeypatch.setattr(whisper_models.importlib.util, "find_spec", lambda n: object())
    ok_script = "import sys, pathlib\np = pathlib.Path(sys.argv[2]); (p / 'model.bin').write_bytes(b'm')\n"
    monkeypatch.setattr(whisper_models, "_DOWNLOAD_SCRIPT", ok_script)
    assert whisper_models.download("tiny").name == "tiny" and whisper_models.is_downloaded("tiny")

    monkeypatch.setattr(whisper_models, "_DOWNLOAD_SCRIPT", "import time\ntime.sleep(30)\n")
    cancel = threading.Event()
    threading.Timer(0.5, cancel.set).start()
    t = time.time()
    with pytest.raises(whisper_models.ModelDownloadCancelled):
        whisper_models.download("base", cancel=cancel)
    assert time.time() - t < 5 and not whisper_models.model_path("base").exists()

    monkeypatch.setattr(whisper_models, "_DOWNLOAD_SCRIPT", "import sys\nsys.stderr.write('UserWarning: noise\\nOSError: Connection reset\\n')\nsys.exit(1)\n")
    with pytest.raises(RuntimeError, match="Connection reset"):
        whisper_models.download("small")


def test_api_update_cancel(monkeypatch):
    a = api_mod.Api()
    comp = a._components["ffmpeg"]

    def update(progress, cancel=None):
        progress("Downloading ffmpeg", 0.2)
        a.cancel_update()
        assert cancel.is_set()
        raise c.UpdateCancelled()
    monkeypatch.setattr(comp, "update", update)
    r = a.update_tool("ffmpeg")
    assert r["cancelled"] and a.poll()["activity"] == {}


def test_api_model_cancel(monkeypatch):
    a = api_mod.Api()

    def dl(name, cancel=None):
        a.cancel_model()
        assert cancel.is_set()
        raise whisper_models.ModelDownloadCancelled()
    monkeypatch.setattr(whisper_models, "download", dl)
    r = a.download_model("tiny")
    assert r["cancelled"] and a.poll()["model_dl"] == {} and a.poll()["activity"] == {}
