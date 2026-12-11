"""Saves the Projects module's boards to <data>/projects/projects.json.

The web UI keeps the whole document and sends it back after each change; this module checks its
shape (so a bad save can never break the file) and writes it atomically, keeping one backup.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from datetime import datetime
from pathlib import Path

VERSION = 1
MAX_PROJECTS, MAX_COLUMNS, MAX_CARDS = 200, 12, 3000
PRIORITIES = ("Low", "Medium", "High")
COLOURS = ("#B79CF0", "#8FB8F7", "#F3F0FA", "#E9A8D8", "#7C6BD6", "#F2C57C")
STARTER_COLUMNS = ("To do", "In progress", "Review", "Done")
STARTER = (("Reading Goals", "Books to read this year, and notes as I go.", "#B79CF0",
            ("Want to read", "Reading", "Notes", "Finished")),
           ("Software", "V.A.L and other side projects.", "#8FB8F7", STARTER_COLUMNS),
           ("Personal Goals", "Health, habits and things to learn.", "#F3F0FA", ("To do", "Doing", "Done")))


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _text(v, limit: int) -> str:
    return " ".join(str(v or "").split())[:limit] if limit <= 200 else str(v or "")[:limit]


def starter() -> dict:
    """What a first run shows: the three projects, empty."""
    return {"version": VERSION, "projects": [
        {"id": new_id(), "name": n, "desc": d, "color": c, "updated": _now(),
         "cols": [{"id": new_id(), "name": col, "cards": []} for col in cols]}
        for n, d, c, cols in STARTER]}


def clean(doc) -> dict:
    """Return a valid document built from `doc`, dropping anything malformed. Raises ValueError if
    `doc` isn't a document at all."""
    if not isinstance(doc, dict) or not isinstance(doc.get("projects"), list):
        raise ValueError("Not a projects document.")
    cards_left = MAX_CARDS
    projects = []
    for p in doc["projects"][:MAX_PROJECTS]:
        if not isinstance(p, dict):
            continue
        cols = []
        for c in (p.get("cols") if isinstance(p.get("cols"), list) else [])[:MAX_COLUMNS]:
            if not isinstance(c, dict):
                continue
            cards = []
            for k in (c.get("cards") if isinstance(c.get("cards"), list) else []):
                if not isinstance(k, dict) or cards_left <= 0:
                    continue
                title = _text(k.get("title"), 160)
                if not title:
                    continue
                cards_left -= 1
                due = str(k.get("due") or "")[:10]
                try:
                    if due:
                        datetime.strptime(due, "%Y-%m-%d")
                except ValueError:
                    due = ""
                files = [str(f)[:1000] for f in (k.get("files") if isinstance(k.get("files"), list) else [])
                         if isinstance(f, str) and f.strip()][:20]
                tags = [_text(t, 30) for t in (k.get("tags") if isinstance(k.get("tags"), list) else [])
                        if _text(t, 30)][:8]
                cards.append({"id": _text(k.get("id"), 40) or new_id(), "title": title,
                              "desc": _text(k.get("desc"), 4000), "due": due,
                              "prio": k.get("prio") if k.get("prio") in PRIORITIES else "Medium",
                              "tags": tags, "files": files,
                              "created": _text(k.get("created"), 40) or _now()})
            cols.append({"id": _text(c.get("id"), 40) or new_id(), "name": _text(c.get("name"), 40) or "Untitled",
                         "cards": cards})
        if not cols:
            cols = [{"id": new_id(), "name": "To do", "cards": []}]
        color = p.get("color") if p.get("color") in COLOURS else COLOURS[0]
        projects.append({"id": _text(p.get("id"), 40) or new_id(), "name": _text(p.get("name"), 80) or "Untitled project",
                         "desc": _text(p.get("desc"), 600), "color": color,
                         "updated": _text(p.get("updated"), 40) or _now(), "cols": cols})
    return {"version": VERSION, "projects": projects}


class ProjectStore:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.path = self.folder / "projects.json"

    def load(self) -> dict:
        if not self.path.exists():
            return starter()
        for p in (self.path, self.path.with_suffix(".json.bak")):
            try:
                return clean(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return starter()

    def save(self, doc) -> dict:
        doc = clean(doc)
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(f".tmp{os.getpid()}")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        if self.path.exists():
            bak = self.path.with_suffix(".json.bak")
            # one backup, refreshed at most every 10 minutes, so a bad edit can be undone by hand
            if not bak.exists() or time.time() - bak.stat().st_mtime > 600:
                try:
                    os.replace(self.path, bak)
                except OSError:
                    pass
        os.replace(tmp, self.path)
        return doc
