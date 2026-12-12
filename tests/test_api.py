"""The JS bridge, driven with a fake yt-dlp (offline)."""
import sys
import time
import types
from collections import namedtuple

import pytest

from val import config
from val.app import api as api_mod
from val.tools import components


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("VAL_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(components, "find_tool", lambda name: None)
    import val.modules.downloader.options as opts_mod
    monkeypatch.setattr(opts_mod, "find_tool", lambda name: None)


def fake_ytdlp(monkeypatch, playlist=False):
    mod = types.ModuleType("yt_dlp")
    mod.utils = types.SimpleNamespace(DownloadCancelled=type("DC", (Exception,), {}))
    seen = {}
    mod.parse_options = lambda argv: namedtuple("P", "parser options urls ydl_opts")(None, None, [], {"argv": argv})

    class YDL:
        def __init__(self, o):
            self.o = o

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=False):
            if playlist:
                return {"_type": "playlist", "title": "Mix", "uploader": "Me",
                        "entries": [{"title": f"Song {i}", "duration": 60 * i, "thumbnails": [{"url": f"t{i}", "width": 480}]}
                                    for i in range(1, 5)]}
            return {"title": "Clip", "uploader": "Chan", "duration": 300, "thumbnail": "thumb.jpg",
                    "formats": [{"height": 1080, "vcodec": "avc1"}]}

        def download(self, urls):
            seen["argv"] = self.o["argv"]
            for idx in ([1, 3] if playlist else [None]):
                info = {"playlist_index": idx}
                for h in self.o["progress_hooks"]:
                    h({"status": "downloading", "downloaded_bytes": 5, "total_bytes": 10, "info_dict": info})
                for h in self.o["postprocessor_hooks"]:
                    h({"status": "finished", "postprocessor": "MoveFiles",
                       "info_dict": {**info, "filepath": f"/out/{idx or 'clip'}.mp4"}})
            return 1 if playlist else 0
    mod.YoutubeDL = YDL
    monkeypatch.setitem(sys.modules, "yt_dlp", mod)
    return seen


def wait_done(api, timeout=3):
    end = time.time() + timeout
    while time.time() < end:
        jobs = api.poll()["jobs"]
        if jobs and all(j["state"] in ("done", "failed", "cancelled") for j in jobs):
            return jobs
        time.sleep(0.02)
    raise AssertionError("jobs didn't finish")


def test_lookup_and_single_download(monkeypatch):
    seen = fake_ytdlp(monkeypatch)
    a = api_mod.Api()
    r = a.look_up("https://youtu.be/abc")
    assert r["ok"] and r["info"]["thumbnail"] == "thumb.jpg" and r["info"]["total_duration"] == 300
    r = a.start_download({"url": "https://youtu.be/abc", "mode": "Audio only", "quality": "192 kbps", "format": "MP3",
                          "clip_start": "0:30", "clip_end": "1:00", "subs": False, "meta": True, "transcribe": False})
    assert r["ok"], r
    jobs = wait_done(a)
    j = jobs[0]
    assert j["state"] == "done" and j["has_files"] and j["label"] == "192 kbps MP3 · clip 0:30–1:00"
    argv = seen["argv"]
    assert argv[argv.index("--audio-quality") + 1] == "192K"
    assert argv[argv.index("-P") + 1].endswith("Downloader")           # subfolder per module, on by default
    assert argv[argv.index("--download-sections") + 1] == "*0:30-1:00"
    assert config.Settings().get("downloader_ui")["mode"] == "Audio only"


def test_playlist_selection_and_item_states(monkeypatch):
    seen = fake_ytdlp(monkeypatch, playlist=True)
    a = api_mod.Api()
    info = a.look_up("https://www.youtube.com/playlist?list=PL1")["info"]
    assert info["is_playlist"] and info["count"] == 4 and info["total_duration"] == 600
    assert info["entries"][0]["thumbnail"] == "t1"
    assert a.start_download({"url": "https://www.youtube.com/playlist?list=PL1", "mode": "Video", "selected": []})["ok"] is False
    r = a.start_download({"url": "https://www.youtube.com/playlist?list=PL1", "mode": "Video", "quality": "720p",
                          "format": "MKV", "selected": [3, 1]})
    assert r["ok"]
    j = wait_done(a)[0]
    argv = seen["argv"]
    assert argv[argv.index("-I") + 1] == "1,3"
    assert argv[argv.index("-S") + 1] == "res:720"
    assert {i["index"]: i["state"] for i in j["items"]} == {1: "done", 3: "done"}
    assert j["is_playlist"] and j["done_count"] == 2


def test_whole_playlist_sends_no_item_filter(monkeypatch):
    seen = fake_ytdlp(monkeypatch, playlist=True)
    a = api_mod.Api()
    a.look_up("PL")
    a.start_download({"url": "PL", "mode": "Video", "selected": [1, 2, 3, 4]})
    j = wait_done(a)[0]
    assert "-I" not in seen["argv"]
    assert {i["index"]: i["state"] for i in j["items"]} == {1: "done", 2: "failed", 3: "done", 4: "failed"}


def test_download_needs_lookup_and_model(monkeypatch):
    fake_ytdlp(monkeypatch)
    a = api_mod.Api()
    assert not a.start_download({"url": "x"})["ok"]
    a.look_up("x")
    r = a.start_download({"url": "x", "mode": "Video", "transcribe": True})
    assert not r["ok"] and "Whisper" in r["error"]


def test_settings_and_folder(monkeypatch, tmp_path):
    a = api_mod.Api()
    assert a.set_setting("nope", 1)["ok"] is False
    r = a.set_setting("download_dir", str(tmp_path / "dl"))
    assert r["settings"]["download_dir"] == str(tmp_path / "dl")
    a.set_setting("subfolder_per_module", False)
    assert config.download_dir(config.Settings(), "YouTube") == tmp_path / "dl"


def test_cancel_queued_and_clear(monkeypatch):
    fake_ytdlp(monkeypatch)
    a = api_mod.Api()
    a.look_up("x")
    jid = a.start_download({"url": "x", "mode": "Video"})["job_id"]
    a.cancel(jid)
    wait_done(a)
    a.clear_finished()
    assert a.poll()["jobs"] == []


def test_tool_checks(monkeypatch):
    a = api_mod.Api()
    for comp in a._components.values():
        monkeypatch.setattr(comp, "check", lambda c=comp: components.CheckResult(
            components.Installed("1.0", "/x"), "1.1", components.Status.UPDATE_AVAILABLE))
    r = a.check_tools()
    assert r["ok"] and r["tools"]["deno"]["status"] == "update_available"
    assert r["settings"]["last_checked"]
    logs = [l["text"] for l in a.poll()["log"]]
    assert f"{len(a._components)} updates available." in logs


def test_poll_log_since():
    a = api_mod.Api()
    a._say("one")
    a._say("two")
    first = a.poll()["log"]
    assert [l["text"] for l in first] == ["one", "two"]
    assert a.poll(first[-1]["seq"])["log"] == []


def test_tool_activity_shown_while_checking(monkeypatch):
    a = api_mod.Api()
    seen = []
    for key, comp in a._components.items():
        def check(k=key):
            seen.append(dict(a.poll()["activity"]))
            return components.CheckResult(components.Installed("1"), "1", components.Status.UP_TO_DATE)
        monkeypatch.setattr(comp, "check", check)
    a.check_tools()
    assert seen[0]["ytdlp"]["text"] == "Checking for updates…"
    assert seen[0]["whisper"]["text"] == "Waiting to check"
    assert "ytdlp" not in seen[1] and seen[1]["deno"]["text"] == "Checking for updates…"
    assert a.poll()["activity"] == {}


def test_tool_activity_during_update(monkeypatch):
    a = api_mod.Api()
    comp = a._components["deno"]
    seen = []
    def update(progress, cancel=None):
        progress("Downloading deno.zip", 0.5)
        seen.append(dict(a.poll()["activity"]))
        return "Deno installed."
    monkeypatch.setattr(comp, "update", update)
    monkeypatch.setattr(comp, "check", lambda: components.CheckResult(components.Installed("2"), "2", components.Status.UP_TO_DATE))
    assert a.update_tool("deno")["ok"]
    assert seen[0]["deno"] == {"text": "Downloading deno.zip 50%", "frac": 0.5, "cancel": "update"}
    assert a.poll()["activity"] == {}


def test_model_download_progress_and_failure(monkeypatch):
    from val.tools import whisper_models
    a = api_mod.Api()
    seen = []

    def fake_download(name, cancel=None):
        p = whisper_models.model_path(name)
        p.mkdir(parents=True, exist_ok=True)
        (p / "model.bin").write_bytes(b"x" * int(whisper_models.APPROX_BYTES[name]))
        time.sleep(0.7)
        seen.append(a.poll()["model_dl"])
        return p
    monkeypatch.setattr(whisper_models, "APPROX_BYTES", {"tiny": 75e3})
    monkeypatch.setattr(whisper_models, "download", fake_download)
    r = a.download_model("tiny")
    assert r["ok"] and seen[0]["active"] and seen[0]["frac"] > 0.9
    assert a.poll()["model_dl"] == {"name": "tiny", "frac": 1.0, "active": False, "error": ""}
    assert a._settings.get("whisper_model") == "tiny"

    def broken(name, cancel=None):
        whisper_models.model_path(name).mkdir(parents=True, exist_ok=True)
        raise OSError("Connection reset by peer")
    monkeypatch.setattr(whisper_models, "download", broken)
    r = a.download_model("base")
    assert not r["ok"] and r["error"] == "Connection reset by peer"
    assert a.poll()["model_dl"]["error"] == "Connection reset by peer"
    assert not whisper_models.model_path("base").exists()      # partial download cleaned up
