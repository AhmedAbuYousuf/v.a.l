"""Open V.A.L's window: the web UI in val/webui, backed by the Python Api."""
from __future__ import annotations

import sys
from pathlib import Path

from val.app.api import Api

WEBUI = Path(__file__).resolve().parent.parent / "webui" / "index.html"


def run(debug: bool = False) -> None:
    try:
        import webview
    except ImportError:
        sys.exit("pywebview isn't installed. Run:  python -m pip install -r requirements.txt")
    api = Api()
    window = webview.create_window("V.A.L", url=WEBUI.as_uri(), js_api=api, width=1280, height=860,
                                   min_size=(980, 680), background_color="#0B0912")
    api._attach(window)
    window.events.loaded += api._setup_drop
    try:
        webview.start(debug=debug)
    finally:
        api._downloads.stop()
        api._share.stop()
