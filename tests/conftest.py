import pytest

from val.app import api as api_mod


@pytest.fixture(autouse=True)
def _downloads_in_process(monkeypatch):
    """Most tests fake yt-dlp inside this process, so run downloads here instead of in the worker process."""
    monkeypatch.setattr(api_mod.Api, "PROCESS_DOWNLOADS", False)


@pytest.fixture(autouse=True)
def _no_share_autostart(monkeypatch):
    """Never open network ports just because an Api was created."""
    monkeypatch.setattr(api_mod.Api, "AUTO_START_SHARE", False)


@pytest.fixture(autouse=True)
def _no_saved_data_folder(monkeypatch, tmp_path_factory):
    """A data folder saved with --data-folder must never send tests into the real data folder."""
    monkeypatch.setenv("APPDATA", str(tmp_path_factory.mktemp("appdata")))
