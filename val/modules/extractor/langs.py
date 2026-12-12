"""Tesseract's language files ("traineddata"): which exist, which are on this PC, and downloading them.

V.A.L keeps its own copies in <data>/tools/tessdata, downloaded from the official tesseract-ocr/tessdata
repository the first time a language is used. `osd` is the extra file that spots page rotation and script.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from val.config import tools_dir
from val.tools import net

RAW = "https://raw.githubusercontent.com/tesseract-ocr/tessdata/main/{code}.traineddata"
PDF_FONT = "https://raw.githubusercontent.com/tesseract-ocr/tesseract/main/tessdata/pdf.ttf"
LISTING = "https://api.github.com/repos/tesseract-ocr/tessdata/contents/"

NAMES = {
    "afr": "Afrikaans", "amh": "Amharic", "ara": "Arabic", "asm": "Assamese", "aze": "Azerbaijani",
    "aze_cyrl": "Azerbaijani (Cyrillic)", "bel": "Belarusian", "ben": "Bangla (Bengali)", "bod": "Tibetan",
    "bos": "Bosnian", "bre": "Breton", "bul": "Bulgarian", "cat": "Catalan", "ceb": "Cebuano", "ces": "Czech",
    "chi_sim": "Chinese (Simplified)", "chi_sim_vert": "Chinese (Simplified, vertical)", "chi_tra": "Chinese (Traditional)",
    "chi_tra_vert": "Chinese (Traditional, vertical)", "chr": "Cherokee", "cos": "Corsican", "cym": "Welsh", "dan": "Danish",
    "deu": "German", "div": "Dhivehi", "dzo": "Dzongkha", "ell": "Greek", "eng": "English", "enm": "English (Middle)",
    "epo": "Esperanto", "est": "Estonian", "eus": "Basque", "fao": "Faroese", "fas": "Persian (Farsi)", "fil": "Filipino",
    "fin": "Finnish", "fra": "French", "frk": "German (Fraktur)", "frm": "French (Middle)", "fry": "Frisian",
    "gla": "Scottish Gaelic", "gle": "Irish", "glg": "Galician", "grc": "Greek (Ancient)", "guj": "Gujarati",
    "hat": "Haitian Creole", "heb": "Hebrew", "hin": "Hindi", "hrv": "Croatian", "hun": "Hungarian", "hye": "Armenian",
    "iku": "Inuktitut", "ind": "Indonesian", "isl": "Icelandic", "ita": "Italian", "ita_old": "Italian (Old)",
    "jav": "Javanese", "jpn": "Japanese", "jpn_vert": "Japanese (vertical)", "kan": "Kannada", "kat": "Georgian",
    "kat_old": "Georgian (Old)", "kaz": "Kazakh", "khm": "Khmer", "kir": "Kyrgyz", "kmr": "Kurdish (Kurmanji)",
    "kor": "Korean", "kor_vert": "Korean (vertical)", "lao": "Lao", "lat": "Latin", "lav": "Latvian", "lit": "Lithuanian",
    "ltz": "Luxembourgish", "mal": "Malayalam", "mar": "Marathi", "mkd": "Macedonian", "mlt": "Maltese",
    "mon": "Mongolian", "mri": "Maori", "msa": "Malay", "mya": "Burmese", "nep": "Nepali", "nld": "Dutch",
    "nor": "Norwegian", "oci": "Occitan", "ori": "Odia", "pan": "Punjabi", "pol": "Polish", "por": "Portuguese",
    "pus": "Pashto", "que": "Quechua", "ron": "Romanian", "rus": "Russian", "san": "Sanskrit", "sin": "Sinhala",
    "slk": "Slovak", "slv": "Slovenian", "snd": "Sindhi", "spa": "Spanish", "spa_old": "Spanish (Old)",
    "sqi": "Albanian", "srp": "Serbian", "srp_latn": "Serbian (Latin)", "sun": "Sundanese", "swa": "Swahili",
    "swe": "Swedish", "syr": "Syriac", "tam": "Tamil", "tat": "Tatar", "tel": "Telugu", "tgk": "Tajik",
    "tha": "Thai", "tir": "Tigrinya", "ton": "Tongan", "tur": "Turkish", "uig": "Uyghur", "ukr": "Ukrainian",
    "urd": "Urdu", "uzb": "Uzbek", "uzb_cyrl": "Uzbek (Cyrillic)", "vie": "Vietnamese", "yid": "Yiddish", "yor": "Yoruba",
}
# what Tesseract's script detection reports -> languages that use that script
SCRIPT_LANGS = {"Bengali": ["ben", "asm"], "Arabic": ["ara", "fas", "urd", "pus", "snd", "uig"], "Devanagari": ["hin", "mar", "nep", "san"],
                "Cyrillic": ["rus", "ukr", "bul", "srp", "bel", "mkd", "kaz", "kir", "mon", "tgk", "tat"],
                "Han": ["chi_sim", "chi_tra"], "HanS": ["chi_sim"], "HanT": ["chi_tra"], "Japanese": ["jpn"], "Korean": ["kor"],
                "Hangul": ["kor"], "Greek": ["ell"], "Hebrew": ["heb", "yid"], "Thai": ["tha"], "Tamil": ["tam"],
                "Telugu": ["tel"], "Kannada": ["kan"], "Malayalam": ["mal"], "Gujarati": ["guj"], "Gurmukhi": ["pan"],
                "Oriya": ["ori"], "Sinhala": ["sin"], "Khmer": ["khm"], "Lao": ["lao"], "Myanmar": ["mya"],
                "Georgian": ["kat"], "Armenian": ["hye"], "Ethiopic": ["amh", "tir"], "Tibetan": ["bod"], "Thaana": ["div"]}
_CODE = re.compile(r"^[a-z]{3}(_[a-z]+)*$")
_lock = threading.Lock()


def tessdata_dir() -> Path:
    p = tools_dir().parent / "tessdata"
    p.mkdir(parents=True, exist_ok=True)
    return p


def name(code: str) -> str:
    return NAMES.get(code, code)


def installed() -> set[str]:
    return {p.stem for p in tessdata_dir().glob("*.traineddata") if p.stat().st_size > 1000}


def _system_tessdata(tesseract: Path | None) -> Path | None:
    """The tessdata folder that came with the Tesseract that's installed (to copy English and osd from)."""
    if not tesseract:
        return None
    try:
        out = subprocess.run([str(tesseract), "--list-langs"], capture_output=True, text=True, timeout=20,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        m = re.search(r'"(.+?)"', out)
        if m and Path(m.group(1)).is_dir():
            return Path(m.group(1))
    except (OSError, subprocess.SubprocessError):
        pass
    near = tesseract.parent / "tessdata"
    return near if near.is_dir() else None


def available() -> list[dict]:
    """Every language Tesseract has, with its download size where known. Cached for a week."""
    cache = tessdata_dir().parent / "tessdata-list.json"
    sizes: dict[str, int] = {}
    try:
        if cache.exists() and time.time() - cache.stat().st_mtime < 7 * 86400:
            sizes = json.loads(cache.read_text(encoding="utf-8"))
        else:
            listing = net.get_json(LISTING, timeout=10)
            sizes = {e["name"][:-12]: int(e.get("size") or 0) for e in listing
                     if isinstance(e, dict) and str(e.get("name", "")).endswith(".traineddata")}
            if sizes:
                cache.write_text(json.dumps(sizes), encoding="utf-8")
    except Exception:  # noqa: BLE001  offline: the built-in list is enough
        try:
            sizes = json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            sizes = {}
    have = installed()
    codes = (set(sizes) | set(NAMES)) - {"osd", "equ"}
    out = [{"code": c, "name": name(c), "size": sizes.get(c, 0), "installed": c in have} for c in codes if _CODE.match(c)]
    out.sort(key=lambda d: (d["code"] != "eng", d["code"] != "ben", d["name"].lower()))
    return out


def ensure(codes: list[str], tesseract: Path | None = None,
           progress: Callable[[str, float | None], None] | None = None,
           cancel: threading.Event | None = None) -> list[str]:
    """Make sure each language file (and osd) is on this PC: copy it from the installed Tesseract
    when it has it, else download it. Returns the codes that are ready."""
    want = [c for c in dict.fromkeys(codes + ["osd"]) if _CODE.match(c) or c == "osd"]
    ready = []
    with _lock:
        have = installed()
        system = None
        for i, code in enumerate(want):
            dest = tessdata_dir() / f"{code}.traineddata"
            if code in have:
                ready.append(code)
                continue
            system = system or _system_tessdata(tesseract)
            if system and (system / dest.name).exists():
                shutil.copyfile(system / dest.name, dest)
                ready.append(code)
                continue
            label = f"Downloading {name(code) if code != 'osd' else 'page-direction data'}"
            if progress:
                progress(label, 0.0)
            try:
                net.download(RAW.format(code=code), dest, (lambda f, l=label: progress(l, f)) if progress else None,
                             cancel=cancel)
                ready.append(code)
            except net.DownloadCancelled:
                raise
            except Exception as e:  # noqa: BLE001
                if code == "osd":
                    continue          # without it, pages just aren't turned upright
                raise RuntimeError(f"Couldn't download {name(code)} ({e}).") from e
        font = tessdata_dir() / "pdf.ttf"           # needed for searchable PDFs
        if not font.exists():
            system = system or _system_tessdata(tesseract)
            try:
                if system and (system / "pdf.ttf").exists():
                    shutil.copyfile(system / "pdf.ttf", font)
                else:
                    net.download(PDF_FONT, font, cancel=cancel)
            except net.DownloadCancelled:
                raise
            except Exception:  # noqa: BLE001  the PDF just won't be offered
                pass
    return ready
