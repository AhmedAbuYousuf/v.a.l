import shutil
import time
import zipfile
from xml.dom import minidom

import numpy as np
import pytest

from val.modules.extractor import export, layout
from val.modules.extractor.engine import Extractor, lines_to_text, parse_tsv

HEAD = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"


def _tsv(rows):
    return HEAD + "".join(f"5\t1\t{b}\t1\t{l}\t{i}\t{x}\t{y}\t{w}\t{h}\t{c}\t{t}\n" for b, l, i, x, y, w, h, c, t in rows)


def test_parse_and_form_text():
    rows = [(1, 1, 1, 40, 100, 80, 20, 96, "Full"), (1, 1, 2, 125, 100, 60, 20, 95, "name"),
            (2, 1, 1, 400, 98, 90, 24, 88, "Nafee"), (2, 1, 2, 500, 98, 110, 24, 40, "Rahman"),
            (1, 2, 1, 40, 150, 70, 20, 95, "Phone"), (2, 2, 1, 400, 148, 160, 24, 91, "+880"),
            (3, 1, 1, 230, 300, 300, 80, 45, "Wun")]           # a tall unsure scribble: a signature
    lines, words = parse_tsv(_tsv(rows))
    assert "Wun" not in [w["text"] for w in words]
    assert [w for w in words if w["text"] == "Rahman"][0]["low"]
    text = lines_to_text(lines)
    assert text.splitlines()[0] == "Full name   Nafee Rahman"
    assert text.splitlines()[1] == "Phone   +880"


def test_upscaled_boxes_are_scaled_back():
    lines, words = parse_tsv(_tsv([(1, 1, 1, 200, 100, 80, 40, 96, "Hello")]), scale=2)
    assert words[0]["box"] == (100, 50, 40, 20)


def test_layout_finds_picture_lines_and_box():
    img = np.full((800, 600, 3), 245, np.uint8)
    img[40:140, 40:140] = (60, 90, 170)            # a coloured logo
    img[300:303, 100:500] = 60                      # a ruled line
    img[400:420, 100:102] = 40; img[400:420, 118:120] = 40   # a tick box
    img[400:402, 100:120] = 40; img[418:420, 100:120] = 40
    img[200:215, 300:400] = 20                      # "text", covered by a word box
    found = layout.detect(img, [(298, 198, 104, 19)])
    assert len(found["pictures"]) == 1
    x, y, w, h = found["pictures"][0]
    assert 30 <= x <= 45 and 30 <= y <= 45 and 90 <= w <= 115 and 90 <= h <= 115
    assert len(found["hlines"]) == 1 and len(found["boxes"]) == 1


def _result(tmp_path):
    (tmp_path / "pictures").mkdir()
    from PIL import Image
    Image.new("RGB", (50, 40), (10, 80, 200)).save(tmp_path / "pictures" / "01 Logo.png")
    words = [{"text": "Full", "box": (40, 100, 80, 20), "low": False}, {"text": "name", "box": (125, 100, 60, 20), "low": False},
             {"text": "Nafee", "box": (400, 98, 90, 24), "low": True}]
    return {"width": 600, "height": 800, "text": "Full name   Nafee", "low": 1,
            "lines": [{"text": "Full name Nafee", "box": (40, 98, 450, 26), "size": 22, "words": words, "order": 0, "para": (1, 1, 1)}],
            "pictures": [{"file": "01 Logo.png", "name": "Logo", "box": (20, 20, 50, 40), "w": 50, "h": 40}],
            "rules": {"hlines": [(100, 300, 400, 3)], "vlines": [], "boxes": [(100, 400, 20, 20)]}}


def test_word_file_is_valid_and_laid_out(tmp_path):
    r = _result(tmp_path)
    out = export.build_docx(r, tmp_path, tmp_path / "out" / "form")
    assert out.name == "form.docx"
    with zipfile.ZipFile(out) as z:
        doc = z.read("word/document.xml").decode()
        minidom.parseString(doc)
        minidom.parseString(z.read("word/_rels/document.xml.rels"))
        assert "word/media/image1.png" in z.namelist()
    assert doc.count("<w:framePr") == 5               # line, box, logo, and two text pieces (label, answer)
    assert 'w:val="dotted"' in doc and ">Nafee<" in doc.replace(" Nafee", "Nafee")
    again = export.build_docx(r, tmp_path, tmp_path / "out" / "form")
    assert again.name == "form (2).docx"               # never overwrites


def test_word_file_with_edits(tmp_path):
    r = _result(tmp_path)
    same = export.build_docx(r, tmp_path, tmp_path / "a", text_override="Full name Nafee Rahman")
    with zipfile.ZipFile(same) as z:
        doc = z.read("word/document.xml").decode()
    assert "Nafee Rahman" in doc and "<w:framePr" in doc
    flowing = export.build_docx(r, tmp_path, tmp_path / "b", text_override="One\nTwo\nThree")
    with zipfile.ZipFile(flowing) as z:
        doc = z.read("word/document.xml").decode()
    assert "<w:framePr" not in doc and ">Three<" in doc and "<w:drawing>" in doc


def test_pictures_and_text_saving(tmp_path):
    r = _result(tmp_path)
    z = export.save_pictures(tmp_path, ["01 Logo.png"], tmp_path / "out", True, "form")
    assert zipfile.ZipFile(z).namelist() == ["01 Logo.png"]
    one = export.save_pictures(tmp_path, ["01 Logo.png"], tmp_path / "out", False, "form")
    assert one.name == "form - Logo.png"
    t = export.save_text(r["text"], tmp_path / "out" / "form", markdown=True)
    assert t.suffix == ".md" and t.read_text(encoding="utf-8").startswith("Full name")


@pytest.mark.skipif(not shutil.which("tesseract"), reason="needs Tesseract")
def test_reads_a_real_image(tmp_path, monkeypatch):
    from PIL import Image, ImageDraw
    monkeypatch.setenv("VAL_HOME", str(tmp_path / "home"))
    im = Image.new("RGB", (900, 500), "white")
    d = ImageDraw.Draw(im)
    d.rectangle((30, 30, 130, 130), fill=(40, 80, 170))
    try:
        from PIL import ImageFont
        font = ImageFont.load_default(size=36)
    except TypeError:
        font = None
    d.text((200, 60), "Riverside Club", fill="black", font=font)
    d.text((200, 260), "Membership form 2026", fill="black", font=font)
    src = tmp_path / "card.png"
    im.save(src)
    ex = Extractor(tmp_path / "ex", lambda: shutil.which("tesseract"))
    job = ex.add_file(str(src), ["eng"], auto=False)
    for _ in range(300):
        if not ex.busy():
            break
        time.sleep(0.1)
    j = ex.jobs()[0]
    assert j["state"] == "done", j
    r = ex.result(job["id"])
    assert "Riverside" in r["text"] and "2026" in r["text"]
    assert len(r["pictures"]) == 1 and r["pictures"][0]["name"] == "Logo"
    with pytest.raises(ValueError):
        ex.add_file(str(tmp_path / "notes.txt"), ["eng"])
    ex2 = Extractor(tmp_path / "ex", lambda: shutil.which("tesseract"))   # results survive a restart
    assert ex2.jobs()[0]["state"] == "done"


def test_api_languages_and_state(tmp_path, monkeypatch):
    from val.app.api import Api
    from val.config import Settings
    monkeypatch.setenv("VAL_HOME", str(tmp_path))
    api = Api(Settings(tmp_path / "settings.json"))
    st = api.ex_state()
    assert st["langs"] == ["eng"] and st["jobs"] == []
    st = api.ex_set_languages(["eng", "ben", "eng"], False)
    assert st["langs"] == ["eng", "ben"] and st["auto"] is False and st["lang_names"][1].startswith("Bangla")
    assert "extractor" in api.poll(0)
    assert not api.ex_result("nope")["ok"]
