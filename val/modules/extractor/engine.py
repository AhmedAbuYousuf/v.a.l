"""Extractor jobs: read an image with Tesseract, find its pictures, keep the results on disk.

Each image gets a folder <data>/extractor/<id>/ with:
  page.png      the image, upright, as read          result.json   lines, words, pictures, text
  read.pdf      searchable PDF made by Tesseract     pictures/     each picture found, as PNG
"""
from __future__ import annotations

import csv
import io
import json
import re
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from val.modules.extractor import langs as L

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp", ".gif", ".jfif"}
KEEP = 40                       # how many recent results stay
LOW_CONF = 55                   # words read with less confidence than this are marked
NOISE_CONF = 30                 # below this a "word" is usually a scribble, stamp or picture read as letters
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_BELOW = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)


class Cancelled(Exception):
    pass


@dataclass
class Job:
    id: str
    name: str
    folder: Path
    langs: list[str]
    auto: bool = True
    state: str = "queued"           # queued, preparing, reading, done, failed, cancelled
    progress: float = 0.0
    message: str = "Waiting"
    error: str = ""
    added: float = field(default_factory=time.time)
    seconds: float = 0.0
    words: int = 0
    pictures: int = 0
    lang_names: str = ""
    hint: str = ""

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "state": self.state, "progress": round(self.progress, 3),
                "message": self.message, "error": self.error, "added": self.added, "seconds": round(self.seconds, 1),
                "words": self.words, "pictures": self.pictures, "langs": self.lang_names, "hint": self.hint,
                "thumb": (self.folder / "thumb.jpg").resolve().as_uri() if (self.folder / "thumb.jpg").exists() else ""}


def _image():
    try:
        from PIL import Image, ImageOps
    except ImportError as e:  # pragma: no cover - Pillow comes with requirements.txt
        raise RuntimeError("The Extractor needs Pillow. Install Tesseract from Settings > Tools & updates "
                           "(it adds Pillow too), or run: python -m pip install Pillow") from e
    return Image, ImageOps


class Extractor:
    def __init__(self, folder: Path, find_tesseract: Callable[[], Path | None]):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.find_tesseract = find_tesseract
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}
        self._queue: list[str] = []
        self._proc: subprocess.Popen | None = None
        self._cancel: set[str] = set()
        self._worker: threading.Thread | None = None
        self._load()

    # ------------------------------------------------------------------ jobs
    def _load(self) -> None:
        for d in sorted(self.folder.iterdir(), key=lambda p: p.stat().st_mtime):
            meta = d / "job.json"
            if not d.is_dir() or not meta.exists():
                continue
            try:
                j = json.loads(meta.read_text(encoding="utf-8"))
                job = Job(id=d.name, name=j["name"], folder=d, langs=j.get("langs", ["eng"]))
                for k in ("state", "error", "added", "seconds", "words", "pictures", "lang_names", "hint"):
                    if k in j:
                        setattr(job, k, j[k])
                if job.state not in ("done", "failed", "cancelled"):
                    job.state, job.error = "failed", "V.A.L was closed while this was being read. Read it again."
                job.progress = 1.0 if job.state == "done" else 0.0
                self._jobs[job.id] = job
            except (OSError, ValueError, KeyError):
                shutil.rmtree(d, ignore_errors=True)

    def _save_meta(self, job: Job) -> None:
        data = {"name": job.name, "langs": job.langs, "state": job.state, "error": job.error, "added": job.added,
                "seconds": job.seconds, "words": job.words, "pictures": job.pictures, "lang_names": job.lang_names,
                "hint": job.hint}
        (job.folder / "job.json").write_text(json.dumps(data), encoding="utf-8")

    def jobs(self) -> list[dict]:
        with self._lock:
            return [j.to_dict() for j in sorted(self._jobs.values(), key=lambda j: j.added, reverse=True)]

    def busy(self) -> bool:
        with self._lock:
            return any(j.state in ("queued", "preparing", "reading") for j in self._jobs.values())

    def add_file(self, path: str, langs: list[str], auto: bool = True) -> dict:
        p = Path(path)
        if p.suffix.lower() not in IMAGE_EXT:
            raise ValueError(f"{p.name} isn't an image V.A.L can read (JPG, PNG, WEBP, TIFF, BMP or GIF).")
        if not p.exists():
            raise ValueError(f"{p.name} isn't there any more.")
        return self._add(p.name, lambda dest: shutil.copyfile(p, dest / ("source" + p.suffix.lower())), langs, auto)

    def add_bytes(self, name: str, data: bytes, langs: list[str], auto: bool = True) -> dict:
        ext = Path(name).suffix.lower() if Path(name).suffix.lower() in IMAGE_EXT else ".png"
        return self._add(name or "Pasted image.png", lambda dest: (dest / ("source" + ext)).write_bytes(data), langs, auto)

    def _add(self, name: str, put: Callable[[Path], object], langs: list[str], auto: bool) -> dict:
        jid = uuid.uuid4().hex[:10]
        folder = self.folder / jid
        folder.mkdir(parents=True)
        put(folder)
        job = Job(id=jid, name=name, folder=folder, langs=list(dict.fromkeys(langs or ["eng"])), auto=auto)
        job.lang_names = ", ".join(L.name(c).split(" (")[0] for c in job.langs)
        with self._lock:
            self._jobs[jid] = job
            self._queue.append(jid)
            self._save_meta(job)
            self._prune_locked()
            if not self._worker or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._run, daemon=True)
                self._worker.start()
        return job.to_dict()

    def again(self, jid: str, langs: list[str], auto: bool = True) -> dict:
        with self._lock:
            job = self._jobs.get(jid)
            if not job:
                raise ValueError("That image isn't in the list any more.")
            if job.state in ("queued", "preparing", "reading"):
                return job.to_dict()
            job.langs = list(dict.fromkeys(langs or job.langs))
            job.lang_names = ", ".join(L.name(c).split(" (")[0] for c in job.langs)
            job.auto, job.state, job.progress, job.message, job.error, job.hint = auto, "queued", 0.0, "Waiting", "", ""
            job.added = time.time()
            self._queue.append(jid)
            self._save_meta(job)
            if not self._worker or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._run, daemon=True)
                self._worker.start()
            return job.to_dict()

    def cancel(self, jid: str) -> None:
        with self._lock:
            job = self._jobs.get(jid)
            if not job:
                return
            if jid in self._queue:
                self._queue.remove(jid)
                job.state, job.message = "cancelled", "Cancelled"
                self._save_meta(job)
                return
            self._cancel.add(jid)
            if self._proc and self._proc.poll() is None:
                self._proc.kill()

    def remove(self, jid: str) -> None:
        self.cancel(jid)
        with self._lock:
            job = self._jobs.pop(jid, None)
        if job:
            shutil.rmtree(job.folder, ignore_errors=True)

    def clear_finished(self) -> None:
        with self._lock:
            gone = [j for j in self._jobs.values() if j.state in ("done", "failed", "cancelled")]
            for j in gone:
                self._jobs.pop(j.id, None)
        for j in gone:
            shutil.rmtree(j.folder, ignore_errors=True)

    def _prune_locked(self) -> None:
        done = sorted((j for j in self._jobs.values() if j.state in ("done", "failed", "cancelled")), key=lambda j: j.added)
        for j in done[:max(0, len(self._jobs) - KEEP)]:
            self._jobs.pop(j.id, None)
            shutil.rmtree(j.folder, ignore_errors=True)

    def result(self, jid: str) -> dict:
        with self._lock:
            job = self._jobs.get(jid)
        if not job or job.state != "done":
            raise ValueError("That image hasn't been read yet.")
        r = json.loads((job.folder / "result.json").read_text(encoding="utf-8"))
        edited = job.folder / "edited.txt"
        if edited.exists():
            r["text"] = edited.read_text(encoding="utf-8")
            r["edited"] = True
        r["page_uri"] = (job.folder / "page.png").resolve().as_uri()
        for p in r["pictures"]:
            p["uri"] = (job.folder / "pictures" / p["file"]).resolve().as_uri()
        return {**job.to_dict(), **r, "langs": job.lang_names, "lang_codes": r.get("langs", [])}

    def job_folder(self, jid: str) -> tuple[Job, Path]:
        with self._lock:
            job = self._jobs.get(jid)
        if not job or job.state != "done":
            raise ValueError("That image hasn't been read yet.")
        return job, job.folder

    # ------------------------------------------------------------------ the reading
    def _run(self) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    self._worker = None
                    return
                jid = self._queue.pop(0)
                job = self._jobs.get(jid)
            if not job:
                continue
            t0 = time.time()
            try:
                self._read(job)
                job.state, job.progress, job.message = "done", 1.0, "Done"
            except Cancelled:
                job.state, job.message = "cancelled", "Cancelled"
            except Exception as e:  # noqa: BLE001
                job.state, job.error, job.message = "failed", str(e) or type(e).__name__, "Failed"
            finally:
                job.seconds = time.time() - t0
                with self._lock:
                    self._cancel.discard(job.id)
                    self._proc = None
                try:
                    self._save_meta(job)
                except OSError:
                    pass

    def _step(self, job: Job, state: str, message: str, progress: float) -> None:
        if job.id in self._cancel:
            raise Cancelled()
        job.state, job.message, job.progress = state, message, progress

    def _tess(self, job: Job, args: list[str], timeout: float, on_wait: Callable[[float], None] | None = None) -> subprocess.CompletedProcess:
        exe = self.find_tesseract()
        proc = subprocess.Popen([str(exe), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                creationflags=_NO_WINDOW | _BELOW)
        with self._lock:
            self._proc = proc
        t0 = time.time()
        while proc.poll() is None:
            if job.id in self._cancel:
                proc.kill()
                raise Cancelled()
            if time.time() - t0 > timeout:
                proc.kill()
                raise RuntimeError("Tesseract took too long on this image.")
            if on_wait:
                on_wait(time.time() - t0)
            time.sleep(0.1)
        out, err = proc.communicate()
        if job.id in self._cancel:
            raise Cancelled()
        return subprocess.CompletedProcess(proc.args, proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"))

    def _read(self, job: Job) -> None:
        Image, ImageOps = _image()
        exe = self.find_tesseract()
        if not exe:
            raise RuntimeError("Tesseract isn't installed. Install it from Settings > Tools & updates.")
        self._step(job, "preparing", "Getting the languages ready", 0.03)
        ready = L.ensure(job.langs, exe, lambda msg, f: setattr(job, "message", msg))
        use = [c for c in job.langs if c in ready] or ["eng"]
        tessdata = str(L.tessdata_dir())

        # the page: upright, flat RGB, saved as PNG (also makes WEBP/TIFF/GIF readable by Tesseract)
        self._step(job, "preparing", "Opening the image", 0.08)
        src = next(job.folder.glob("source.*"))
        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                flat = Image.new("RGB", im.size, (255, 255, 255))
                flat.paste(im, mask=im.split()[-1])
                im = flat
            page = im.convert("RGB")
        if page.width * page.height > 60_000_000:
            raise RuntimeError("This image is too big to read (over 60 megapixels).")
        page_png = job.folder / "page.png"
        page.save(page_png)

        # turn sideways/upside-down pages upright, and notice the writing system
        script = ""
        if job.auto and "osd" in ready and min(page.size) >= 200:
            self._step(job, "reading", "Checking which way up it is", 0.12)
            r = self._tess(job, [str(page_png), "-", "--psm", "0", "-l", "osd", "--tessdata-dir", tessdata], 60)
            rot = re.search(r"Rotate:\s*(\d+)", r.stdout)
            sc = re.search(r"Script:\s*(\w+)", r.stdout)
            conf = re.search(r"Script confidence:\s*([\d.]+)", r.stdout)
            script = sc.group(1) if sc and conf and float(conf.group(1)) >= 1.5 else ""
            if rot and int(rot.group(1)) % 360:
                page = page.rotate(-int(rot.group(1)), expand=True)
                page.save(page_png)

        # small images read better a little bigger
        scale = 2 if max(page.size) < 1400 else 1
        ocr_png = page_png
        if scale > 1:
            ocr_png = job.folder / "ocr.png"
            page.resize((page.width * scale, page.height * scale), Image.LANCZOS).save(ocr_png)
        dpi = max(70, min(600, round(page.width * scale / 8.27)))        # as if the page were A4 wide

        pdf_ok = (L.tessdata_dir() / "pdf.ttf").exists()       # the invisible font for the PDF's text layer
        expect = 4 + page.width * page.height * scale * scale / 1_500_000 * len(use)
        def waiting(sec: float) -> None:
            job.progress = 0.15 + 0.7 * min(0.97, sec / expect)
        self._step(job, "reading", "Reading the text", 0.15)
        base = job.folder / "read"
        r = self._tess(job, [str(ocr_png), str(base), "--tessdata-dir", tessdata, "-l", "+".join(use), "--psm", "3",
                             "--dpi", str(dpi), "-c", "preserve_interword_spaces=1", "-c", "tessedit_create_tsv=1",
                             "-c", f"tessedit_create_pdf={1 if pdf_ok else 0}"],
                       600, waiting)
        if r.returncode != 0 or not base.with_suffix(".tsv").exists():
            raise RuntimeError("Tesseract couldn't read this image: " + (r.stderr.strip().splitlines() or ["no details"])[-1])

        self._step(job, "reading", "Finding pictures and the layout", 0.88)
        lines, words = parse_tsv(base.with_suffix(".tsv").read_text(encoding="utf-8", errors="replace"), scale)
        text = lines_to_text(lines)
        import numpy as np
        from val.modules.extractor.layout import detect
        found = detect(np.asarray(page), [w["box"] for w in words])
        pics_dir = job.folder / "pictures"
        shutil.rmtree(pics_dir, ignore_errors=True)
        pics_dir.mkdir()
        pictures = []
        kinds = _name_pictures(found["pictures"], page.size)
        for i, (box, kind) in enumerate(zip(found["pictures"], kinds), 1):
            x, y, w, h = box
            fname = f"{i:02d} {kind}.png"
            page.crop((x, y, x + w, y + h)).save(pics_dir / fname)
            pictures.append({"file": fname, "name": kind, "box": box, "w": w, "h": h})
        thumb = page.copy()
        thumb.thumbnail((160, 200))
        thumb.save(job.folder / "thumb.jpg", quality=80)
        if ocr_png != page_png:
            ocr_png.unlink(missing_ok=True)

        hint = ""
        if script and script not in ("Latin", "Common"):
            uses = L.SCRIPT_LANGS.get(script, [])
            if uses and not set(uses) & set(use):
                hint = (f"This looks like {script} writing, which {', '.join(L.name(c).split(' (')[0] for c in use)} "
                        f"doesn't cover. Add {L.name(uses[0]).split(' (')[0]} in Languages and read it again.")
        if not words:
            hint = hint or "No text was found. If there is some, check the languages, or try a sharper photo."
        result = {"width": page.width, "height": page.height, "text": text, "lines": lines,
                  "pictures": pictures, "rules": {k: found[k] for k in ("hlines", "vlines", "boxes")},
                  "low": sum(1 for w in words if w["low"]), "langs": use, "script": script}
        (job.folder / "result.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        (job.folder / "edited.txt").unlink(missing_ok=True)
        job.words, job.pictures, job.hint = len(words), len(pictures), hint
        job.lang_names = ", ".join(L.name(c).split(" (")[0] for c in use)


def parse_tsv(tsv: str, scale: int = 1) -> tuple[list[dict], list[dict]]:
    """Tesseract's TSV -> lines [{text, box, words:[{text, box, low}], size}] and all words, in page pixels."""
    lines: dict[tuple, dict] = {}
    keys: dict[int, tuple] = {}
    words: list[dict] = []
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row.get("level") != "5":
            continue
        t = (row.get("text") or "").strip()
        if not t:
            continue
        try:
            box = tuple(int(int(row[k]) / scale) for k in ("left", "top", "width", "height"))
            conf = float(row.get("conf") or -1)
        except (TypeError, ValueError):
            continue
        if 0 <= conf < NOISE_CONF and not re.fullmatch(r"[\w'’.,:;-]{2,}", t):
            continue
        w = {"text": t, "box": box, "low": 0 <= conf < LOW_CONF, "conf": conf,
             "key": (row["page_num"], row["block_num"], row["par_num"], row["line_num"])}
        words.append(w)
    # an unsure "word" much taller than the page's writing is a signature or drawing, not text
    if words:
        hs = sorted(w["box"][3] for w in words)
        med = hs[len(hs) // 2]
        words = [w for w in words if not (w["conf"] < 60 and w["box"][3] > 1.8 * med)]
    for w in words:
        lines.setdefault(w.pop("key"), {"words": []})["words"].append(w)
    out = []
    for order, (key, ln) in enumerate(lines.items()):
        ws = ln["words"]
        x0 = min(w["box"][0] for w in ws)
        y0 = min(w["box"][1] for w in ws)
        x1 = max(w["box"][0] + w["box"][2] for w in ws)
        y1 = max(w["box"][1] + w["box"][3] for w in ws)
        heights = sorted(w["box"][3] for w in ws)
        size = heights[len(heights) // 2]
        parts = [ws[0]["text"]]
        for a, b in zip(ws, ws[1:]):                    # a wide gap (a form's label and its answer) keeps two spaces
            gap = b["box"][0] - (a["box"][0] + a["box"][2])
            parts.append(("  " if gap > 1.6 * size else " ") + b["text"])
        out.append({"text": "".join(parts), "box": (x0, y0, x1 - x0, y1 - y0), "size": size, "words": ws,
                    "order": order, "para": key[:3]})
    out.sort(key=lambda l: (l["box"][1], l["box"][0]))
    return out, words


def lines_to_text(lines: list[dict]) -> str:
    """The text in reading order. Forms, receipts and tables (mostly short lines) are read row by
    row, so a label and its answer stay together; longer text keeps Tesseract's column order."""
    if not lines:
        return ""
    words_per_line = sum(len(l["words"]) for l in lines) / len(lines)
    if words_per_line <= 6:
        rows: list[list[dict]] = []
        for ln in sorted(lines, key=lambda l: l["box"][1] + l["box"][3] / 2):
            mid = ln["box"][1] + ln["box"][3] / 2
            if rows:
                r = rows[-1]
                top = min(x["box"][1] for x in r)
                bot = max(x["box"][1] + x["box"][3] for x in r)
                if top <= mid <= bot:
                    r.append(ln)
                    continue
            rows.append([ln])
        tops = [min(x["box"][1] for x in r) for r in rows]
        bottoms = [max(x["box"][1] + x["box"][3] for x in r) for r in rows]
        gaps = sorted(t - b for t, b in zip(tops[1:], bottoms))
        usual = gaps[len(gaps) // 2] if gaps else 0
        size = sorted(l["size"] for l in lines)[len(lines) // 2]
        out = []
        for i, r in enumerate(rows):
            r.sort(key=lambda l: l["box"][0])
            if i and tops[i] - bottoms[i - 1] > max(1.8 * usual, 1.2 * size):   # a bigger gap than usual: new section
                out.append("")
            out.append("   ".join(l["text"] for l in r))
        return "\n".join(out).strip()
    out, last = [], None
    for ln in sorted(lines, key=lambda l: l["order"]):
        if last is not None and ln["para"] != last:
            out.append("")
        out.append(ln["text"])
        last = ln["para"]
    return "\n".join(out).strip()


def _name_pictures(boxes: list, size: tuple[int, int]) -> list[str]:
    """A rough name for each picture, so the files are easier to tell apart."""
    W, H = size
    names = []
    for x, y, w, h in boxes:
        ratio = w / max(1, h)
        if ratio > 2.6 and y > H * 0.55:
            names.append("Signature")
        elif 0.6 <= ratio <= 0.9 and h > H * 0.08:
            names.append("Photo")
        elif y < H * 0.2 and 0.7 <= ratio <= 1.6:
            names.append("Logo")
        else:
            names.append("Picture")
    return names
