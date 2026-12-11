import json

import pytest

from val.app.api import Api
from val.config import Settings
from val.modules.projects import store
from val.modules.projects.store import ProjectStore, clean


def test_first_run_has_the_three_projects(tmp_path):
    doc = ProjectStore(tmp_path).load()
    assert [p["name"] for p in doc["projects"]] == ["Reading Goals", "Software", "Personal Goals"]
    assert [c["name"] for c in doc["projects"][0]["cols"]] == ["Want to read", "Reading", "Notes", "Finished"]
    assert all(not c["cards"] for p in doc["projects"] for c in p["cols"])


def test_save_and_load_round_trip(tmp_path):
    st = ProjectStore(tmp_path)
    doc = st.load()
    doc["projects"][1]["cols"][0]["cards"].append({"title": "Write tests", "prio": "High", "due": "2026-12-20",
                                                    "tags": ["V.A.L"], "files": ["C:\\notes.txt"]})
    st.save(doc)
    again = ProjectStore(tmp_path).load()
    card = again["projects"][1]["cols"][0]["cards"][0]
    assert card["title"] == "Write tests" and card["prio"] == "High" and card["due"] == "2026-12-20"
    assert card["tags"] == ["V.A.L"] and card["files"] == ["C:\\notes.txt"] and card["id"]


def test_clean_drops_bad_parts():
    doc = clean({"projects": [
        {"name": "  A  ", "color": "red", "cols": [{"name": "", "cards": [
            {"title": ""}, "junk", {"title": "ok", "prio": "Urgent", "due": "tomorrow", "tags": "x"}]}]},
        "junk", {"name": "No columns"}]})
    a, b = doc["projects"]
    assert a["name"] == "A" and a["color"] == store.COLOURS[0]
    col = a["cols"][0]
    assert col["name"] == "Untitled" and len(col["cards"]) == 1
    card = col["cards"][0]
    assert card["prio"] == "Medium" and card["due"] == "" and card["tags"] == []
    assert [c["name"] for c in b["cols"]] == ["To do"]


def test_column_limit():
    doc = clean({"projects": [{"name": "Wide", "cols": [{"name": str(i)} for i in range(30)]}]})
    assert len(doc["projects"][0]["cols"]) == store.MAX_COLUMNS


def test_not_a_document():
    with pytest.raises(ValueError):
        clean([1, 2])


def test_broken_file_falls_back_to_backup(tmp_path):
    st = ProjectStore(tmp_path)
    good = st.load(); good["projects"] = good["projects"][:1]
    st.save(good)
    st.path.with_suffix(".json.bak").write_text(st.path.read_text(encoding="utf-8"), encoding="utf-8")
    st.path.write_text("{ broken", encoding="utf-8")
    assert [p["name"] for p in ProjectStore(tmp_path).load()["projects"]] == ["Reading Goals"]


def test_api_save_load_and_files(tmp_path, monkeypatch):
    monkeypatch.setenv("VAL_HOME", str(tmp_path))
    api = Api(Settings(tmp_path / "settings.json"))
    doc = api.projects_load()["data"]
    doc["projects"][0]["name"] = "Books"
    assert api.projects_save(doc)["ok"]
    assert api.projects_load()["data"]["projects"][0]["name"] == "Books"
    assert not api.projects_save({"nope": 1})["ok"]
    assert not api.projects_open_file(str(tmp_path / "missing.txt"))["ok"]
    api._page = "projects"
    api._on_drop({"dataTransfer": {"files": [{"pywebviewFullPath": "C:\\a.pdf"}]}})
    assert api.poll(0)["project_files"] == ["C:\\a.pdf"]
    assert api.poll(0)["project_files"] == []
