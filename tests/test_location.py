from val import config


def _fake_val(folder):
    folder.mkdir(parents=True)
    (folder / "main.py").write_text("")
    return folder


def test_root_follows_main_py(tmp_path, monkeypatch):
    new = _fake_val(tmp_path / "new")
    monkeypatch.setenv("VAL_ROOT", str(new))
    assert config.project_root() == new.resolve()


def test_old_val_home_is_ignored_after_a_move(tmp_path, monkeypatch):
    old, new = _fake_val(tmp_path / "old"), _fake_val(tmp_path / "new")
    monkeypatch.setenv("VAL_ROOT", str(new))
    monkeypatch.setenv("VAL_HOME", str(old / "data"))
    assert config.app_home() == new.resolve() / "data"
    assert config.tools_dir() == new.resolve() / "data" / "tools" / "bin"


def test_other_val_home_still_works(tmp_path, monkeypatch):
    new = _fake_val(tmp_path / "new")
    monkeypatch.setenv("VAL_ROOT", str(new))
    monkeypatch.setenv("VAL_HOME", str(tmp_path / "elsewhere"))
    assert config.app_home() == tmp_path / "elsewhere"


def test_data_folder_pointer_wins(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    old, new = _fake_val(tmp_path / "old"), _fake_val(tmp_path / "new")
    monkeypatch.setenv("VAL_ROOT", str(old))                 # the old copy is the one started
    monkeypatch.setenv("VAL_HOME", str(old / "data"))
    assert config.set_data_folder(str(new / "data" / "tools" / "bin")) == (new / "data").resolve()
    assert config.app_home() == (new / "data").resolve()
    assert config.tools_dir() == (new / "data" / "tools" / "bin").resolve()
    config.set_data_folder("reset")
    assert config.app_home() != (new / "data").resolve()


def test_caches_go_to_the_data_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("VAL_HOME", str(tmp_path / "data"))
    for v in ("PIP_CACHE_DIR", "DENO_DIR", "HF_HOME"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("DENO_DIR", "E:\\\\mine")
    config.keep_caches_in_data()
    import os
    assert os.environ["PIP_CACHE_DIR"] == str(tmp_path / "data" / "cache" / "pip")
    assert os.environ["HF_HOME"] == str(tmp_path / "data" / "cache" / "huggingface")
    assert os.environ["DENO_DIR"] == "E:\\\\mine"            # one the person set stays
