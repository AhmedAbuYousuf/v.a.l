"""Share (LocalSend): two V.A.L services talk to each other over real HTTPS on this machine."""
import itertools
import os
import time

import pytest

from val.config import Settings
from val.modules.share.service import ShareService, safe_relpath

_ports = itertools.count(54100, 20)


def wait(cond, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def pair(tmp_path):
    def make(name):
        st = Settings(tmp_path / f"{name}.json")
        st.set("share_alias", name)
        svc = ShareService(st, tmp_path / f"{name}-id", lambda: tmp_path / f"{name}-recv", say=lambda l: None,
                           port=next(_ports), multicast=False)
        assert svc.start()["ok"]
        return svc
    a, b = make("Alpha"), make("Beta")
    res = a.add_by_ip(f"127.0.0.1:{b.port}")
    assert res["ok"], res
    yield a, b, res["device"]["fp"], tmp_path
    a.stop()
    b.stop()


def last(svc):
    return svc.snapshot()["transfers"][0]


def test_send_files_and_folder_after_accept(pair):
    a, b, fp, tmp = pair
    big = tmp / "big.bin"
    big.write_bytes(os.urandom(6 * 1024 * 1024))
    (tmp / "dir").mkdir()
    (tmp / "dir" / "note.txt").write_text("hi")
    assert a.send(fp, [(big, "big.bin"), (tmp / "dir" / "note.txt", "dir/note.txt")])["ok"]
    assert wait(lambda: b.snapshot()["ask"])
    ask = b.snapshot()["ask"]
    assert ask["from"] == "Alpha" and ask["count"] == 2
    assert last(a)["state"] == "waiting"
    b.respond(True)
    assert wait(lambda: last(a)["state"] == "done")
    assert wait(lambda: last(b)["state"] == "done")
    recv = tmp / "Beta-recv"
    assert (recv / "big.bin").read_bytes() == big.read_bytes()
    assert (recv / "dir" / "note.txt").read_text() == "hi"
    assert not list(recv.rglob("*.part"))


def test_decline_and_trust(pair):
    a, b, fp, tmp = pair
    f = tmp / "a.txt"
    f.write_text("x")
    a.send(fp, [(f, "a.txt")])
    assert wait(lambda: b.snapshot()["ask"])
    b.respond(False)
    assert wait(lambda: last(a)["state"] == "declined")
    assert last(a)["can_retry"]
    # accept with "always accept": the next one skips the pop-up
    a.send(fp, [(f, "a.txt")])
    assert wait(lambda: b.snapshot()["ask"])
    b.respond(True, trust=True)
    assert wait(lambda: last(a)["state"] == "done")
    a.send(fp, [(f, "a.txt")])
    assert wait(lambda: last(a)["state"] == "done")
    assert sorted(p.name for p in (tmp / "Beta-recv").iterdir()) == ["a (2).txt", "a.txt"]   # never overwrites


def test_text_message(pair):
    a, b, fp, _ = pair
    a.send(fp, None, "https://example.com")
    assert wait(lambda: last(a)["state"] == "done")
    snap = b.snapshot()
    assert snap["events"][0]["kind"] == "message"
    row = snap["transfers"][0]
    assert row["state"] == "message" and row["meta"] == "https://example.com" and row["can_copy"]
    assert b.text_of(row["id"]) == "https://example.com"


def test_pin(pair):
    a, b, fp, _ = pair
    b.settings.set("share_pin_on", True)
    b.settings.set("share_pin", "4321")
    tid = a.send(fp, None, "secret")["id"]
    assert wait(lambda: last(a)["state"] == "pin")
    assert last(a)["need_pin"]
    a.send_pin(tid, "0000")
    assert wait(lambda: last(a)["state"] == "pin" and "didn't work" in last(a)["meta"])
    a.send_pin(tid, "4321")
    assert wait(lambda: last(a)["state"] == "done")


def test_sender_cancel_while_waiting_closes_popup(pair):
    a, b, fp, tmp = pair
    f = tmp / "a.txt"
    f.write_text("x")
    tid = a.send(fp, [(f, "a.txt")])["id"]
    assert wait(lambda: b.snapshot()["ask"])
    a.cancel(tid)
    assert wait(lambda: last(a)["state"] == "cancelled")
    assert wait(lambda: b.snapshot()["ask"] is None)


def test_busy_while_another_is_asking(pair):
    a, b, fp, tmp = pair
    f = tmp / "a.txt"
    f.write_text("x")
    a.send(fp, [(f, "a.txt")])
    assert wait(lambda: b.snapshot()["ask"])
    a.send(fp, [(f, "a.txt")])
    assert wait(lambda: last(a)["state"] == "busy")
    b.respond(False)


def test_hidden_stops_receiving(pair):
    a, b, fp, tmp = pair
    b.stop()
    time.sleep(0.8)
    f = tmp / "a.txt"
    f.write_text("x")
    a.send(fp, [(f, "a.txt")])
    assert wait(lambda: last(a)["state"] == "failed")


@pytest.mark.parametrize("name,expected", [
    ("../../evil.exe", "evil.exe"), ("C:\\Windows\\x.dll", "C_/Windows/x.dll"), ("a/b/c.txt", "a/b/c.txt"),
    ("CON.txt", "_CON.txt"), ('what?.mp4', "what_.mp4"), ("", "file"), ("dots... ", "dots"),
])
def test_safe_names(name, expected):
    assert safe_relpath(name).as_posix() == expected


def test_api_share_basket(tmp_path):
    from val.app.api import Api
    st = Settings(tmp_path / "s.json")
    api = Api(st)
    d = tmp_path / "Clips"
    d.mkdir()
    (d / "one.mp4").write_bytes(b"1" * 10)
    (d / "sub").mkdir()
    (d / "sub" / "two.mp4").write_bytes(b"2" * 20)
    api._add_share_paths([str(d), str(d)])           # duplicates ignored
    state = api.share_state()
    assert state["items"] == [{"name": "Clips", "size": "30 B", "kind": "folder", "count": 2}]
    assert sorted(n for _, n in api._share_files()) == ["Clips/one.mp4", "Clips/sub/two.mp4"]
    assert not state["visible"]                       # tests never auto-start sharing
    assert api.set_setting("share_pin", "12")["ok"] is False
    assert api.set_setting("share_alias", "  My   PC ")["settings"]["share_alias"] == "My PC"
