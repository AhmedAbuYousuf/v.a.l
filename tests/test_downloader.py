"""Downloader tests. yt-dlp is replaced by a fake module so these run offline."""
import sys
import threading
import types
from collections import namedtuple
from pathlib import Path

import pytest

from val.modules.downloader import engine, transcribe
from val.modules.downloader.options import DownloadOptions, OptionsError, build_args, validate
from val.tools import components


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("VAL_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(components, "find_tool", lambda name: None)
    import val.modules.downloader.options as opts_mod
    monkeypatch.setattr(opts_mod, "find_tool", lambda name: None)


def opts(tmp_path, **kw):
    return DownloadOptions(output_dir=str(tmp_path / "out"), **kw)


def val_after(args, flag):
    return args[args.index(flag) + 1]


# ------------------------------------------------------------------ options -> args
def test_video_1080_mp4(tmp_path):
    a = build_args(opts(tmp_path))
    assert val_after(a, "-f") == "bv*+ba/b"
    assert val_after(a, "-S") == "res:1080,ext"
    assert val_after(a, "--merge-output-format") == "mp4"
    assert "--no-playlist" in a and "-x" not in a
    assert val_after(a, "-o") == "%(title).120B [%(id)s].%(ext)s"


def test_video_best_mkv(tmp_path):
    a = build_args(opts(tmp_path, quality="best", container="mkv"))
    assert val_after(a, "-S") == "res"
    assert val_after(a, "--merge-output-format") == "mkv"


@pytest.mark.parametrize("fmt,expected", [("mp3", "mp3"), ("original", "best"), ("opus", "opus")])
def test_audio(tmp_path, fmt, expected):
    a = build_args(opts(tmp_path, mode="audio", audio_format=fmt, embed_subs=True, subtitles=True))
    assert "-x" in a and val_after(a, "--audio-format") == expected
    assert "--merge-output-format" not in a
    assert "--embed-subs" not in a          # can't embed subtitles in audio


def test_clip(tmp_path):
    a = build_args(opts(tmp_path, clip_start="1:30", clip_end=""))
    assert val_after(a, "--download-sections") == "*1:30-inf"
    assert "--force-keyframes-at-cuts" in a


@pytest.mark.parametrize("start,end", [("abc", ""), ("2:00", "1:00"), ("1:00", "1:00")])
def test_bad_clip(tmp_path, start, end):
    with pytest.raises(OptionsError):
        validate(opts(tmp_path, clip_start=start, clip_end=end))


def test_subtitles_and_metadata(tmp_path):
    a = build_args(opts(tmp_path, subtitles=True, sub_langs="en,bn"))
    assert val_after(a, "--sub-langs") == "en,bn"
    assert {"--write-subs", "--write-auto-subs", "--embed-subs", "--embed-metadata", "--embed-thumbnail"} <= set(a)
    a = build_args(opts(tmp_path, embed_metadata=False))
    assert "--embed-metadata" not in a and "--write-subs" not in a


def test_playlist(tmp_path):
    a = build_args(opts(tmp_path, whole_playlist=True, playlist_items="1-5, 8"))
    assert "--yes-playlist" in a and "--ignore-errors" in a
    assert val_after(a, "-I") == "1-5,8"
    assert val_after(a, "-o").startswith("%(playlist_title).80B/")


def test_tools_passed_when_present(tmp_path, monkeypatch):
    import val.modules.downloader.options as opts_mod
    monkeypatch.setattr(opts_mod, "find_tool", lambda n: Path(f"E:/VAL/data/tools/bin/{n}.exe"))
    a = build_args(opts(tmp_path))
    assert val_after(a, "--ffmpeg-location").endswith("ffmpeg.exe")
    assert val_after(a, "--js-runtimes").startswith("deno:")


def test_options_roundtrip_ignores_unknown_keys(tmp_path):
    o = DownloadOptions.from_dict({"output_dir": "x", "mode": "audio", "old_key": 1})
    assert o.mode == "audio"


# ------------------------------------------------------------------ fake yt-dlp
class FakeCancelled(Exception):
    pass


def install_fake_ytdlp(monkeypatch, behaviour):
    """behaviour(opts, url) simulates a download by calling the hooks in opts."""
    mod = types.ModuleType("yt_dlp")
    mod.utils = types.SimpleNamespace(DownloadCancelled=FakeCancelled)
    Parsed = namedtuple("Parsed", "parser options urls ydl_opts")
    mod.parse_options = lambda argv: Parsed(None, None, [], {"_argv": argv})
    seen = {}

    class YoutubeDL:
        def __init__(self, o):
            self.o = o
            seen["opts"] = o

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def download(self, urls):
            return behaviour(self.o, urls[0])

        def extract_info(self, url, download=False):
            return behaviour(self.o, url)
    mod.YoutubeDL = YoutubeDL
    monkeypatch.setitem(sys.modules, "yt_dlp", mod)
    return seen


def simulate_ok(o, url, path="/out/Video [abc].mp4"):
    info = {"playlist_index": None}
    for got in (0, 500, 1000):
        for h in o["progress_hooks"]:
            h({"status": "downloading", "downloaded_bytes": got, "total_bytes": 1000, "speed": 2_500_000,
               "eta": 65, "info_dict": info})
    for h in o["progress_hooks"]:
        h({"status": "finished", "info_dict": info})
    for name in ("Merger", "MoveFiles"):
        for h in o["postprocessor_hooks"]:
            h({"status": "started", "postprocessor": name, "info_dict": info})
            h({"status": "finished", "postprocessor": name, "info_dict": {**info, "filepath": path}})
    return 0


def test_run_job_success(monkeypatch, tmp_path):
    seen = install_fake_ytdlp(monkeypatch, simulate_ok)
    job = engine.Job(url="https://youtu.be/abc", title="Video", options=opts(tmp_path))
    updates, logs = [], []
    engine.run_job(job, lambda j: updates.append((j.state, j.fraction, j.detail)), logs.append)
    assert job.state == engine.JobState.DONE
    assert job.files == ["/out/Video [abc].mp4"]
    assert (engine.JobState.RUNNING, 0.5, "2.4 MB/s · 1:05 left") in updates
    assert (engine.JobState.PROCESSING, None, "Merging video and audio") in updates
    assert seen["opts"]["_argv"][0] == "--ignore-config"
    assert seen["opts"]["quiet"] is True
    assert any("Saved:" in l for l in logs)


def test_run_job_failure_message(monkeypatch, tmp_path):
    def boom(o, url):
        raise RuntimeError("ERROR: [youtube] abc: Sign in to confirm you're not a bot")
    install_fake_ytdlp(monkeypatch, boom)
    job = engine.Job(url="u", title="t", options=opts(tmp_path))
    engine.run_job(job, lambda j: None, lambda l: None)
    assert job.state == engine.JobState.FAILED
    assert job.error.startswith("YouTube wants a signed-in session")


def test_swallowed_error_is_shown_on_the_job(monkeypatch, tmp_path):
    """yt-dlp's CLI defaults swallow download errors (retcode 1): the job must still say why."""
    def fail(o, url):
        o["logger"].error("ERROR: [facebook] 123: Cannot parse data; please report this issue on GitHub")
        return 1
    install_fake_ytdlp(monkeypatch, fail)
    job = engine.Job(url="https://www.facebook.com/watch?v=123", title="t", options=opts(tmp_path))
    engine.run_job(job, lambda j: None, lambda l: None)
    assert job.state == engine.JobState.FAILED
    assert "couldn't read this Facebook page" in job.error and "Cannot parse data" in job.error
    assert "See the log" not in job.error and job.detail.startswith("yt-dlp couldn't read")


def test_failed_without_message(monkeypatch, tmp_path):
    install_fake_ytdlp(monkeypatch, lambda o, url: 1)
    job = engine.Job(url="u", title="t", options=opts(tmp_path))
    engine.run_job(job, lambda j: None, lambda l: None)
    assert job.state == engine.JobState.FAILED and "without saying why" in job.error


def test_cancel_during_download(monkeypatch, tmp_path):
    job = engine.Job(url="u", title="t", options=opts(tmp_path))
    def slow(o, url):
        job.cancel()
        for h in o["progress_hooks"]:
            h({"status": "downloading", "downloaded_bytes": 1, "total_bytes": 10, "info_dict": {}})
        return 0
    install_fake_ytdlp(monkeypatch, slow)
    raised = []
    engine.run_job(job, lambda j: None, raised.append)
    assert job.state == engine.JobState.CANCELLED


def test_playlist_item_label(monkeypatch, tmp_path):
    def pl(o, url):
        for h in o["progress_hooks"]:
            h({"status": "downloading", "downloaded_bytes": 1, "total_bytes": 2,
               "info_dict": {"playlist_index": 3, "n_entries": 10}})
        simulate_ok(o, url)
        return 0
    install_fake_ytdlp(monkeypatch, pl)
    job = engine.Job(url="u", title="t", options=opts(tmp_path, whole_playlist=True))
    items = []
    engine.run_job(job, lambda j: items.append(j.item), lambda l: None)
    assert "Video 3 of 10" in items


def test_already_downloaded_is_not_failure(monkeypatch, tmp_path):
    install_fake_ytdlp(monkeypatch, lambda o, url: 0)
    job = engine.Job(url="u", title="t", options=opts(tmp_path))
    engine.run_job(job, lambda j: None, lambda l: None)
    assert job.state == engine.JobState.DONE and "already" in job.detail


def test_fetch_info_video_and_playlist(monkeypatch):
    def video(o, url):
        assert o["extract_flat"] == "in_playlist"
        return {"title": "Song", "uploader": "Band", "duration": 245,
                "formats": [{"height": 1080, "vcodec": "avc1"}, {"height": 2160, "vcodec": "vp9"},
                            {"height": None, "vcodec": "none"}],
                "subtitles": {"en": []}, "automatic_captions": {"bn": [], "en": []}}
    install_fake_ytdlp(monkeypatch, video)
    i = engine.fetch_info("https://www.youtube.com/watch?v=abc")
    assert (i.title, i.heights, i.sub_langs, i.is_playlist) == ("Song", [2160, 1080], ["en"], False)

    install_fake_ytdlp(monkeypatch, lambda o, url: {"_type": "playlist", "title": "Mix",
                                                    "entries": [{"id": 1}, {"id": 2}, None]})
    p = engine.fetch_info("https://www.youtube.com/playlist?list=PL1")
    assert p.is_playlist and p.count == 2 and not p.has_single_video
    p = engine.fetch_info("https://www.youtube.com/watch?v=abc&list=PL1")
    assert p.has_single_video


def test_missing_ytdlp_message(monkeypatch):
    monkeypatch.setitem(sys.modules, "yt_dlp", None)
    with pytest.raises(RuntimeError, match="Tools & updates"):
        engine.fetch_info("x")


# ------------------------------------------------------------------ transcription
def test_srt_and_txt_written(tmp_path):
    media = tmp_path / "Talk [x].mp4"
    media.write_bytes(b"")
    txt, srt = transcribe.write_outputs(media, [(0.0, 2.5, "Hello"), (3661.2, 3662.0, "World")])
    assert txt.read_text() == "Hello\nWorld\n"
    assert srt.name == "Talk [x].whisper.srt"
    assert "1\n00:00:00,000 --> 00:00:02,500\nHello\n" in srt.read_text()
    assert "01:01:01,200 --> 01:01:02,000" in srt.read_text()


def test_transcribe_job_with_fake_model(monkeypatch, tmp_path):
    media = tmp_path / "a.mp3"
    media.write_bytes(b"")
    Seg = namedtuple("Seg", "start end text")

    class FakeModel:
        def transcribe(self, path, language=None, vad_filter=True):
            return iter([Seg(0, 5, " hi "), Seg(5, 10, "there")]), types.SimpleNamespace(duration=10)
    monkeypatch.setattr(transcribe, "_load", lambda name: FakeModel())
    job = engine.Job(url="u", title="t", options=opts(tmp_path, transcribe=True))
    job.files = [str(media)]
    fracs = []
    transcribe.transcribe_job(job, lambda j: fracs.append(j.fraction), lambda l: None)
    assert (tmp_path / "a.txt").read_text() == "hi\nthere\n"
    assert 1.0 in fracs and len(job.files) == 3


def test_transcribe_without_model_is_clear(tmp_path):
    with pytest.raises(RuntimeError, match="isn't downloaded"):
        transcribe._load("small")


def test_own_file_name():
    from val.modules.downloader.options import DownloadOptions, output_template
    assert output_template(DownloadOptions(output_dir="x", file_name="My clip 100%")) == "My clip 100%%.%(ext)s"
    pl = DownloadOptions(output_dir="x", file_name="Course", whole_playlist=True)
    assert output_template(pl).startswith("Course/%(playlist_index)03d")


def test_safe_name():
    from val.config import safe_name
    assert safe_name('  a/b:c?  ') == "a b c"
    assert safe_name("CON") == "_CON"
    assert safe_name("name. ") == "name"
