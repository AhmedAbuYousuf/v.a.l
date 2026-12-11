import shutil
import time

import pytest

from val.modules.splitter import thumbs


def test_spacing():
    assert thumbs.every_for(600) == 1.0
    assert thumbs.every_for(4 * 3600) == pytest.approx(9.6)
    assert thumbs.every_for(0) == 1.0


def test_cache_key_changes_with_file(tmp_path):
    f = tmp_path / "a.mp4"
    f.write_bytes(b"x")
    k1 = thumbs.cache_key(str(f))
    f.write_bytes(b"xy")
    assert thumbs.cache_key(str(f)) != k1


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_makes_pictures(tmp_path, monkeypatch):
    import subprocess
    vid = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=10", "-t", "12",
                    "-g", "20", "-pix_fmt", "yuv420p", str(vid)], check=True)
    monkeypatch.setattr(thumbs, "_tool", lambda name: shutil.which(name))
    maker = thumbs.ThumbMaker(tmp_path / "cache")
    st = maker.start(str(vid), 12)
    assert st["state"] in ("running", "done") and st["every"] == 1.0
    for _ in range(100):
        if maker.status(str(vid))["state"] != "running":
            break
        time.sleep(0.1)
    st = maker.status(str(vid))
    assert st["state"] == "done" and st["count"] >= 10 and st["base"].startswith("file:")
    assert maker.start(str(vid), 12)["state"] == "done"          # cached
