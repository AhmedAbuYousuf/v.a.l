import shutil
import sys
import zipfile
from pathlib import Path

import pytest

from val import config
from val.tools import components as c
from val.tools import net, whisper_models
from val.tools.versions import is_newer, parse_version


@pytest.fixture(autouse=True)
def temp_home(tmp_path, monkeypatch):
    monkeypatch.setenv("VAL_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


# ---------------------------------------------------------------- versions
@pytest.mark.parametrize("text,expected", [
    ("2026.08.19", (2026, 8, 19)),
    ("2026.8.19.232724.dev0", (2026, 8, 19, 232724)),
    ("v2.5.6", (2, 5, 6)),
    ("8.0.1-essentials_build-www.gyan.dev", (8, 0, 1)),
    ("N-121000-gabc", ()),
    ("", ()),
])
def test_parse_version(text, expected):
    assert parse_version(text) == expected


def test_is_newer():
    assert is_newer("2026.8.19", "2026.07.04") is True
    assert is_newer("2026.8.19", "2026.08.19") is False          # zero padding
    assert is_newer("2026.8.19", "2026.8.19.232724.dev0") is False  # nightly ahead of stable
    assert is_newer("2.5.6", "2.5") is True
    assert is_newer("8.0.1", "N-121000-g") is None


# ---------------------------------------------------------------- settings
def test_settings_roundtrip(temp_home):
    s = config.Settings()
    assert s.get("ytdlp_channel") == "stable"
    s.set("ytdlp_channel", "nightly")
    assert config.Settings().get("ytdlp_channel") == "nightly"


def test_settings_survives_corrupt_file(temp_home):
    (config.app_home() / "settings.json").write_text("{not json")
    assert config.Settings().get("ytdlp_channel") == "stable"


# ---------------------------------------------------------------- generic check()
class Fake(c.Component):
    def __init__(self, inst, latest):
        self._inst, self._latest = inst, latest

    def installed(self):
        return c.Installed(self._inst)

    def latest(self):
        if isinstance(self._latest, Exception):
            raise self._latest
        return self._latest


@pytest.mark.parametrize("inst,latest,status", [
    ("1.0", "1.1", c.Status.UPDATE_AVAILABLE),
    ("1.1", "1.1", c.Status.UP_TO_DATE),
    (None, "1.1", c.Status.NOT_INSTALLED),
    ("1.0", OSError("offline"), c.Status.ERROR),
    ("weird", "1.1", c.Status.CUSTOM_BUILD),
])
def test_check_statuses(inst, latest, status):
    assert Fake(inst, latest).check().status == status


# ---------------------------------------------------------------- yt-dlp
PYPI = {"info": {"version": "2026.8.19"},
        "releases": {"2026.8.19": [{}], "2026.8.20.231500.dev0": [{}], "2026.9.1.dev0": []}}


def test_ytdlp_latest_by_channel(monkeypatch):
    monkeypatch.setattr(net, "get_json", lambda url: PYPI)
    s = config.Settings()
    y = c.YtDlp(s)
    assert y.latest() == "2026.8.19"
    s.set("ytdlp_channel", "nightly")
    assert y.latest() == "2026.8.20.231500.dev0"   # release with no files is ignored


def test_ytdlp_update_uses_pre_for_nightly(monkeypatch):
    calls = []
    monkeypatch.setattr(c, "pip_install", lambda args, progress, cancel=None: calls.append(args))
    s = config.Settings()
    c.YtDlp(s).update(lambda *a: None)
    s.set("ytdlp_channel", "nightly")
    c.YtDlp(s).update(lambda *a: None)
    assert calls == [["-U", "yt-dlp[default]"], ["-U", "--pre", "yt-dlp[default]"]]


def test_ytdlp_not_installed_here():
    assert c.YtDlp(config.Settings()).installed().version is None


# ---------------------------------------------------------------- deno
def test_deno_installed_parsing(monkeypatch, tmp_path):
    fake = tmp_path / "deno"
    fake.write_text("")
    monkeypatch.setattr(c, "find_tool", lambda name: fake)
    monkeypatch.setattr(c, "run", lambda cmd: "deno 2.5.6 (stable, release, x86_64-unknown-linux-gnu)\nv8 14.0")
    inst = c.Deno().installed()
    assert inst.version == "2.5.6"
    assert "System copy" in inst.note


def test_deno_latest_from_dl_deno_land(monkeypatch):
    monkeypatch.setattr(net, "get_text", lambda url: "v2.9.8\n")
    monkeypatch.setattr(net, "get_json", lambda url: pytest.fail("GitHub shouldn't be needed"))
    assert c.Deno().latest() == "2.9.8"


def test_deno_latest_falls_back_to_github(monkeypatch):
    def down(url):
        raise OSError("blocked")
    monkeypatch.setattr(net, "get_text", down)
    monkeypatch.setattr(net, "get_json", lambda url: {"tag_name": "v2.6.0"})
    assert c.Deno().latest() == "2.6.0"


def test_deno_latest_reports_both_errors(monkeypatch):
    def down(url):
        raise OSError("HTTP Error 403: rate limit")
    monkeypatch.setattr(net, "get_text", down)
    monkeypatch.setattr(net, "get_json", down)
    res = c.Deno().check()
    assert res.status == c.Status.ERROR and "dl.deno.land" in res.message and "GitHub" in res.message


def test_deno_download_falls_back_to_github(monkeypatch, temp_home):
    monkeypatch.setattr(net, "get_text", lambda url: "v2.9.8")
    tried = []
    def fake_download(url, dest, progress=None, cancel=None):
        tried.append(url)
        if "dl.deno.land" in url:
            raise OSError("timeout")
        with zipfile.ZipFile(dest, "w") as z:
            z.writestr(config.exe_name("deno"), b"BINARY")
        return dest
    monkeypatch.setattr(net, "download", fake_download)
    c.Deno().update(lambda *a: None)
    assert tried[0].startswith("https://dl.deno.land/release/v2.9.8/deno-")
    assert "github.com" in tried[1]
    assert (config.tools_dir() / config.exe_name("deno")).read_bytes() == b"BINARY"


def test_deno_update_installs_managed_copy(monkeypatch, temp_home):
    monkeypatch.setattr(net, "get_text", lambda url: "v2.9.8")
    def fake_download(url, dest, progress=None, cancel=None):
        assert url.startswith("https://dl.deno.land/release/v2.9.8/deno-")
        with zipfile.ZipFile(dest, "w") as z:
            z.writestr(config.exe_name("deno"), b"BINARY")
        progress(1.0)
        return dest
    monkeypatch.setattr(net, "download", fake_download)
    c.Deno().update(lambda *a: None)
    managed = config.tools_dir() / config.exe_name("deno")
    assert managed.read_bytes() == b"BINARY"
    assert c.find_tool("deno") == managed


# ---------------------------------------------------------------- ffmpeg
def test_ffmpeg_latest_parses_ver_file(monkeypatch):
    monkeypatch.setattr(net, "get_text", lambda url: "8.0.1\n")
    assert c.FFmpeg().latest() == "8.0.1"


@pytest.mark.parametrize("ver,status", [
    ("8.0.1-essentials_build-www.gyan.dev", c.Status.UP_TO_DATE),
    ("7.1", c.Status.UPDATE_AVAILABLE),
    ("N-121000-gdeadbeef", c.Status.CUSTOM_BUILD),
    ("2025-11-30-git-abc-essentials", c.Status.CUSTOM_BUILD),
])
def test_ffmpeg_check(monkeypatch, ver, status):
    monkeypatch.setattr(c.FFmpeg, "installed", lambda self: c.Installed(ver, "/x/ffmpeg"))
    monkeypatch.setattr(net, "get_text", lambda url: "8.0.1")
    assert c.FFmpeg().check().status == status


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="no ffmpeg on this machine")
def test_ffmpeg_real_binary_version():
    inst = c.FFmpeg().installed()
    assert parse_version(inst.version), inst


def test_ffmpeg_update_extracts_both_tools(monkeypatch, temp_home):
    monkeypatch.setattr(sys, "platform", "win32")
    def fake_download(url, dest, progress=None, cancel=None):
        with zipfile.ZipFile(dest, "w") as z:
            z.writestr("ffmpeg-8.0.1-essentials_build/bin/ffmpeg.exe", b"FF")
            z.writestr("ffmpeg-8.0.1-essentials_build/bin/ffprobe.exe", b"FP")
            z.writestr("ffmpeg-8.0.1-essentials_build/doc/readme.txt", b"")
        return dest
    monkeypatch.setattr(net, "download", fake_download)
    c.FFmpeg().update(lambda *a: None)
    assert (config.tools_dir() / "ffmpeg.exe").read_bytes() == b"FF"
    assert (config.tools_dir() / "ffprobe.exe").read_bytes() == b"FP"


def test_ffmpeg_update_unsupported_off_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    ok, why = c.FFmpeg().update_supported()
    assert not ok and "package manager" in why


# ---------------------------------------------------------------- yt-dlp options
def test_ytdlp_tool_options(monkeypatch, tmp_path):
    monkeypatch.setattr(c, "find_tool", lambda n: tmp_path / n)
    opts = c.ytdlp_tool_options()
    assert opts["js_runtimes"] == {"deno": {"path": str(tmp_path / "deno")}}
    assert opts["ffmpeg_location"] == str(tmp_path / "ffmpeg")


# ---------------------------------------------------------------- whisper models
def test_whisper_models_list_and_delete(temp_home):
    assert not any(m.downloaded for m in whisper_models.list_models())
    p = whisper_models.model_path("small")
    p.mkdir(parents=True)
    (p / "model.bin").write_bytes(b"x" * 2048)
    info = {m.name: m for m in whisper_models.list_models()}
    assert info["small"].downloaded and info["small"].size_on_disk == 2048
    whisper_models.delete("small")
    assert not whisper_models.is_downloaded("small")


def test_whisper_download_without_package_gives_clear_error():
    with pytest.raises(RuntimeError, match="Install or update Whisper"):
        whisper_models.download("tiny")


def test_human_size():
    assert whisper_models.human_size(500) == "500 B"
    assert whisper_models.human_size(3 * 1024**3) == "3.0 GB"
