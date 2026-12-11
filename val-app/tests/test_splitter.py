"""Splitter tests. These run real ffmpeg on a generated video (skipped if ffmpeg isn't installed)."""
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from val.app import api as api_mod
from val.modules.splitter import engine as e

pytestmark = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg")


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("VAL_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(e, "find_tool", lambda name: shutil.which(name))


@pytest.fixture(scope="module")
def video(tmp_path_factory):
    d = tmp_path_factory.mktemp("vid")
    out = d / "My stream 100%.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25",
                    "-f", "lavfi", "-i", "sine=frequency=440", "-t", "40", "-c:v", "libx264", "-g", "25",
                    "-b:v", "1M", "-maxrate", "1M", "-bufsize", "2M", "-c:a", "aac", "-shortest", str(out)], check=True)
    return out


def test_probe(video):
    i = e.probe(str(video))
    assert i.width == 320 and i.height == 180 and abs(i.duration - 40) < 0.5 and i.fps == 25
    assert i.ext == ".mp4" and i.to_dict()["uri"].startswith("file://")


def test_probe_rejects_non_video(tmp_path):
    bad = tmp_path / "notes.txt"
    bad.write_text("hello")
    with pytest.raises(RuntimeError):
        e.probe(str(bad))
    with pytest.raises(RuntimeError, match="Can't find"):
        e.probe(str(tmp_path / "missing.mp4"))


def test_split_by_size_keeps_every_part_under_limit(video, tmp_path):
    info = e.probe(str(video))
    limit_mb = round(info.size / 1048576 / 3.2, 2)          # forces 4+ parts
    job = e.SplitJob(info=info, out_dir=str(tmp_path / "out"), mode="size", max_mb=limit_mb)
    logs = []
    e.run_split(job, lambda j: None, logs.append)
    assert job.state == e.SplitState.DONE, job.error
    assert len(job.files) >= 4
    assert all(Path(f).stat().st_size <= limit_mb * 1048576 for f in job.files)
    total = sum(e.probe(f).duration for f in job.files)
    assert abs(total - info.duration) < 0.6                  # no gaps, no overlaps
    assert Path(job.files[0]).name == "My stream 100% - part 01.mp4"


def test_manual_split_keeps_only_ticked_parts(video, tmp_path):
    info = e.probe(str(video))
    job = e.SplitJob(info=info, out_dir=str(tmp_path / "m"), mode="manual", cuts=[10, 22], keep=[1, 3])
    e.run_split(job, lambda j: None, lambda l: None)
    assert job.state == e.SplitState.DONE
    assert [Path(f).name[-11:] for f in job.files] == ["part 01.mp4", "part 03.mp4"]
    assert not (tmp_path / "m" / "My stream 100%" / "My stream 100% - part 02.mp4").exists()
    assert Path(job.files[0]).parent == tmp_path / "m" / "My stream 100%"
    d1, d3 = (e.probe(f).duration for f in job.files)
    assert 9.5 < d1 < 11 and 17 < d3 < 19
    assert "1 of 2" not in job.label and job.label == "manual, 2 of 3 parts"


def test_cancel_removes_parts(video, tmp_path, monkeypatch):
    info = e.probe(str(video))
    job = e.SplitJob(info=info, out_dir=str(tmp_path / "c"), mode="manual", cuts=[20])
    real = subprocess.Popen

    def slow(cmd, **kw):          # make ffmpeg slow enough to cancel: -re reads at real-time speed
        cmd = list(cmd)
        cmd.insert(cmd.index("-i"), "-re")
        return real(cmd, **kw)
    monkeypatch.setattr(e.subprocess, "Popen", slow)
    threading.Timer(0.8, job.cancel).start()
    t = time.time()
    e.run_split(job, lambda j: None, lambda l: None)
    assert job.state == e.SplitState.CANCELLED and time.time() - t < 8
    assert not list((tmp_path / "c").rglob("*part*"))
    assert not (tmp_path / "c" / "My stream 100%").exists()      # empty folder removed


def test_api_split_flow(video, tmp_path):
    a = api_mod.Api()
    a.set_setting("download_dir", str(tmp_path / "dl"))
    assert a.probe_video(str(video))["info"]["name"] == video.name
    assert not a.start_split({"path": str(video), "mode": "manual", "cuts": [10], "keep": []})["ok"]
    assert not a.start_split({"path": str(video), "mode": "size", "max_mb": 1})["ok"]
    r = a.start_split({"path": str(video), "mode": "manual", "cuts": [15, 0, 99, "15"], "save": "val"})
    assert r["ok"]
    end = time.time() + 15
    while time.time() < end:
        jobs = a.poll()["splits"]
        if jobs[0]["state"] in ("done", "failed"):
            break
        time.sleep(0.05)
    j = jobs[0]
    assert j["state"] == "done", j
    assert j["file_count"] == 2 and j["out_dir"] == str(tmp_path / "dl" / "Splitter" / "My stream 100%")
    assert j["label"] == "manual, 2 of 2 parts"
    a.clear_split_finished()
    assert a.poll()["splits"] == []
    assert a.splitter_settings()["ui"]["save"] == "val"


def test_drop_event_paths(video):
    a = api_mod.Api()
    a._on_drop({"dataTransfer": {"files": [{"name": video.name, "pywebviewFullPath": str(video)}]}})
    assert a.poll()["dropped"]["info"]["path"] == str(video)
    assert a.poll()["dropped"] is None                      # handed over once
    a._on_drop({"domTransfer": {"files": [{"name": "x"}]}})
    assert "Choose a video" in a.poll()["dropped"]["error"]


def test_each_split_gets_its_own_folder(video, tmp_path):
    info = e.probe(str(video))
    first = e.SplitJob(info=info, out_dir=str(tmp_path / "s"), mode="manual", cuts=[20])
    e.run_split(first, lambda j: None, lambda l: None)
    again = e.SplitJob(info=info, out_dir=str(tmp_path / "s"), mode="manual", cuts=[10])
    e.run_split(again, lambda j: None, lambda l: None)
    assert first.out_dir == str(tmp_path / "s" / "My stream 100%")
    assert again.out_dir == str(tmp_path / "s" / "My stream 100% (2)")       # earlier parts kept
    assert len(list(Path(first.out_dir).iterdir())) == 2 and len(list(Path(again.out_dir).iterdir())) == 2


def test_folder_name_is_windows_safe():
    assert e.folder_name("Stream. .mp4") == "Stream"
    assert e.folder_name("....mp4") == "Split"


def test_parts_are_written_once_no_faststart_rewrite(video, tmp_path, monkeypatch):
    calls = []
    real = subprocess.Popen

    def spy(cmd, **kw):
        calls.append(cmd)
        return real(cmd, **kw)
    monkeypatch.setattr(e.subprocess, "Popen", spy)
    info = e.probe(str(video))
    job = e.SplitJob(info=info, out_dir=str(tmp_path / "f"), mode="manual", cuts=[20])
    e.run_split(job, lambda j: None, lambda l: None)
    assert job.state == e.SplitState.DONE
    assert not any("faststart" in " ".join(c) for c in calls)


def test_only_oversized_parts_are_recut(video, tmp_path, monkeypatch):
    monkeypatch.setattr(e, "SAFETY", 1.15)          # aim too high so parts land over the limit
    info = e.probe(str(video))
    limit_mb = round(info.size / 1048576 / 3, 3)
    logs = []
    job = e.SplitJob(info=info, out_dir=str(tmp_path / "o"), mode="size", max_mb=limit_mb)
    e.run_split(job, lambda j: None, logs.append)
    assert job.state == e.SplitState.DONE, job.error
    assert any("cutting it into" in l for l in logs)
    assert all(Path(f).stat().st_size <= limit_mb * 1048576 for f in job.files)
    names = [Path(f).name for f in job.files]
    assert names == [f"My stream 100% - part {i:02d}.mp4" for i in range(1, len(names) + 1)]
    assert abs(sum(e.probe(f).duration for f in job.files) - info.duration) < 0.8
    assert sorted(p.name for p in Path(job.out_dir).iterdir()) == sorted(names)   # no temp files left


def test_own_name_for_parts(video, tmp_path):
    info = e.probe(str(video))
    job = e.SplitJob(info=info, out_dir=str(tmp_path), mode="manual", cuts=[20], name="Episode 4")
    e.run_split(job, lambda j: None, lambda l: None)
    assert job.state == e.SplitState.DONE, job.error
    assert [Path(f).relative_to(tmp_path).as_posix() for f in job.files] == \
        ["Episode 4/Episode 4 - part 01.mp4", "Episode 4/Episode 4 - part 02.mp4"]
