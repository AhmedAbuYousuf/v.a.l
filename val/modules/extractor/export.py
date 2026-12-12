"""Saving a read image: an editable Word file laid out like the image, the searchable PDF,
plain text or Markdown, and the pictures found.

The Word file is written directly (a .docx is a zip of XML), so no extra package is needed.
Each line of text is a paragraph in a frame placed where the line was on the page; pictures sit
in frames of their own; ruled lines and tick boxes become paragraph borders. Everything stays
editable in Word, LibreOffice and Google Docs.
"""
from __future__ import annotations

import shutil
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

A4_W = 11906                    # twips (1/1440 inch)
MAX_H = 31680                   # Word's tallest page: 22 inches
EMU = 635                       # EMUs per twip
FONT = '<w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Nirmala UI" w:eastAsia="Microsoft YaHei"/>'


def unique(path: Path) -> Path:
    """path, or "name (2).ext" etc. if it exists: never overwrite."""
    if not path.exists():
        return path
    n = 2
    while True:
        p = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not p.exists():
            return p
        n += 1


def save_text(text: str, dest: Path, markdown: bool = False) -> Path:
    dest = unique(dest.with_suffix(".md" if markdown else ".txt"))
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text.rstrip() + "\n", encoding="utf-8")
    return dest


def save_pdf(job_folder: Path, dest: Path) -> Path:
    src = job_folder / "read.pdf"
    if not src.exists():
        raise ValueError("The searchable PDF wasn't made for this image. Read it again.")
    dest = unique(dest.with_suffix(".pdf"))
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    return dest


def save_pictures(job_folder: Path, files: list[str], dest_folder: Path, as_zip: bool, stem: str) -> Path:
    pics = [job_folder / "pictures" / f for f in files if (job_folder / "pictures" / f).exists()]
    if not pics:
        raise ValueError("No pictures to save.")
    dest_folder.mkdir(parents=True, exist_ok=True)
    if as_zip:
        z = unique(dest_folder / f"{stem} - pictures.zip")
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as out:
            for p in pics:
                out.write(p, p.name)
        return z
    if len(pics) == 1:
        d = unique(dest_folder / f"{stem} - {pics[0].stem[3:] or pics[0].stem}.png")
        shutil.copyfile(pics[0], d)
        return d
    folder = unique(dest_folder / f"{stem} - pictures")
    folder.mkdir(parents=True)
    for p in pics:
        shutil.copyfile(p, folder / p.name)
    return folder


# --------------------------------------------------------------------------- Word
def _frame(x: int, y: int, w: int, h: int, exact: bool = False) -> str:
    rule = "exact" if exact else "atLeast"
    return (f'<w:framePr w:w="{max(20, w)}" w:h="{max(20, h)}" w:hRule="{rule}" w:hSpace="0" w:vSpace="0" '
            f'w:wrap="notBeside" w:vAnchor="page" w:hAnchor="page" w:x="{max(0, x)}" w:y="{max(0, y)}"/>')


def _run(text: str, half_pts: int, low: bool) -> str:
    u = '<w:u w:val="dotted" w:color="9C7FE8"/>' if low else ""
    return (f'<w:r><w:rPr>{FONT}<w:sz w:val="{half_pts}"/><w:szCs w:val="{half_pts}"/>{u}</w:rPr>'
            f'<w:t xml:space="preserve">{escape(text)}</w:t></w:r>')


def _picture(rid: str, n: int, name: str, cx: int, cy: int) -> str:
    return (f'<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{cx}" cy="{cy}"/>'
            f'<wp:docPr id="{n}" name="{escape(name)}"/><wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect="1"/></wp:cNvGraphicFramePr>'
            '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic>'
            f'<pic:nvPicPr><pic:cNvPr id="{n}" name="{escape(name)}"/><pic:cNvPicPr/></pic:nvPicPr>'
            f'<pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
            f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
            '</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r>')


_ASC = set("bdfhklt0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ!?/|()[]{}#$%&@'\"")
_DESC = set("gjpqy@()[]{}|,;")


def _em(word: dict) -> float:
    """Font size (em, in pixels) for a word, from its box height and which letters it has:
    capitals/ascenders and descenders make the box taller for the same font size."""
    t, h = word["text"], word["box"][3]
    up, down = any(c in _ASC for c in t), any(c in _DESC for c in t)
    if not t.isascii():
        return h / 0.95                          # other scripts: the box is close to the full line
    return h / (0.93 if up and down else 0.72 if up else 0.73 if down else 0.52)


def _segments(line: dict) -> list[dict]:
    """A line split where the words are far apart (a form's label and its answer, two columns)."""
    ws = line["words"]
    ems = sorted(_em(w) for w in ws if "box" in w)
    em = ems[len(ems) // 2] if ems else max(6, line.get("size", line["box"][3]) / 0.78)
    if not all("box" in w for w in ws):           # an edited line: one piece
        return [{"words": ws, "text": line["text"], "box": line["box"], "em": em}]
    segs, cur = [], [ws[0]]
    for a, b in zip(ws, ws[1:]):
        if b["box"][0] - (a["box"][0] + a["box"][2]) > 2.2 * em:
            segs.append(cur)
            cur = []
        cur.append(b)
    segs.append(cur)
    out = []
    for g in segs:
        x0 = min(w["box"][0] for w in g)
        y0 = min(w["box"][1] for w in g)
        x1 = max(w["box"][0] + w["box"][2] for w in g)
        y1 = max(w["box"][1] + w["box"][3] for w in g)
        e = sorted(_em(w) for w in g)
        out.append({"words": g, "text": " ".join(w["text"] for w in g), "box": (x0, y0, x1 - x0, y1 - y0), "em": e[len(e) // 2]})
    return out


def build_docx(result: dict, job_folder: Path, dest: Path, text_override: str | None = None) -> Path:
    """result: as stored by the engine (width, height, lines, pictures, rules)."""
    W, H = result["width"], result["height"]
    s = A4_W / W                                   # twips per image pixel
    if H * s > MAX_H:
        s = MAX_H / H
    page_w, page_h = round(W * s), round(H * s)
    body: list[str] = []
    rels: list[str] = []
    media: list[tuple[str, Path]] = []
    T = lambda v: round(v * s)  # noqa: E731

    # ruled lines and tick boxes first (they sit behind the text)
    for x, y, w, h in result["rules"].get("hlines", []):
        body.append(f'<w:p><w:pPr>{_frame(T(x), T(y + h / 2) - 20, T(w), 20, True)}'
                    '<w:pBdr><w:top w:val="single" w:sz="6" w:space="0" w:color="6B7280"/></w:pBdr>'
                    '<w:spacing w:before="0" w:after="0" w:line="20" w:lineRule="exact"/></w:pPr></w:p>')
    for x, y, w, h in result["rules"].get("vlines", []):
        body.append(f'<w:p><w:pPr>{_frame(T(x + w / 2), T(y), 20, T(h), True)}'
                    '<w:pBdr><w:left w:val="single" w:sz="6" w:space="0" w:color="6B7280"/></w:pBdr>'
                    '<w:spacing w:before="0" w:after="0" w:line="20" w:lineRule="exact"/></w:pPr></w:p>')
    for x, y, w, h in result["rules"].get("boxes", []):
        side = '<w:{0} w:val="single" w:sz="6" w:space="0" w:color="374151"/>'
        bdr = "".join(side.format(k) for k in ("top", "left", "bottom", "right"))
        body.append(f'<w:p><w:pPr>{_frame(T(x), T(y), T(w), T(h), True)}<w:pBdr>{bdr}</w:pBdr>'
                    '<w:spacing w:before="0" w:after="0" w:line="20" w:lineRule="exact"/></w:pPr></w:p>')

    # pictures
    for n, p in enumerate(result.get("pictures", []), 1):
        src = job_folder / "pictures" / p["file"]
        if not src.exists():
            continue
        rid = f"rIdImg{n}"
        target = f"media/image{n}.png"
        rels.append(f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="{target}"/>')
        media.append((target, src))
        x, y, w, h = p["box"]
        body.append(f'<w:p><w:pPr>{_frame(T(x), T(y), T(w), T(h), True)}<w:spacing w:before="0" w:after="0"/></w:pPr>'
                    f'{_picture(rid, n, p["name"], T(w) * EMU, T(h) * EMU)}</w:p>')

    # the person's edits: when they kept the same lines, each edited line goes where the original was;
    # otherwise the text flows from the top of the page and the pictures follow it
    lines = [dict(l) for l in result.get("lines", [])]
    flowing = False
    if text_override is not None:
        edited = [t.strip() for t in text_override.splitlines() if t.strip()]
        ordered = sorted(lines, key=lambda l: l.get("order", 0))
        if len(edited) == len(ordered):
            for ln, t in zip(ordered, edited):
                if t != ln["text"]:
                    ln["text"], ln["words"] = t, [{"text": t, "low": False}]
        else:
            flowing = True

    if not flowing:
        for ln in lines:
            for seg in _segments(ln):
                x, y, w, h = seg["box"]
                em_px = seg["em"]
                chars = max(1, len(seg["text"]))
                fit_px = w / (chars * 0.5)                     # Arial averages about half an em a character
                em_px = min(em_px, fit_px * 1.15) if fit_px > 0 else em_px
                half_pts = max(9, min(144, round(em_px * s / 10)))   # twips/20 = pt, x2 = half-points
                runs = [_run(("" if i == 0 else " ") + wd["text"], half_pts, wd["low"]) for i, wd in enumerate(seg["words"])]
                top = T(y) - round(half_pts * 10 * 0.22)          # the line box starts a little above the letters
                width = max(T(w) + 200, page_w - T(x) - 60)        # room to the page edge, so nothing wraps
                body.append(f'<w:p><w:pPr>{_frame(T(x), top, width, round(half_pts * 10 * 1.15))}'
                            '<w:spacing w:before="0" w:after="0" w:line="240" w:lineRule="auto"/></w:pPr>'
                            f'{"".join(runs)}</w:p>')
    else:
        body = []          # no floating lines or pictures: the pictures follow the text
        for t in text_override.splitlines():
            body.append(f'<w:p><w:pPr><w:spacing w:before="0" w:after="120"/></w:pPr>{_run(t, 22, False) if t.strip() else ""}</w:p>')
        for n, p in enumerate(result.get("pictures", []), 1):
            if (job_folder / "pictures" / p["file"]).exists():
                x, y, w, h = p["box"]
                k = min(1.0, (A4_W - 1440) / max(1, T(w)))
                body.append(f'<w:p>{_picture(f"rIdImg{n}", n, p["name"], round(T(w) * k) * EMU, round(T(h) * k) * EMU)}</w:p>')

    sect = (f'<w:sectPr><w:pgSz w:w="{page_w}" w:h="{page_h}"/>'
            '<w:pgMar w:top="0" w:right="0" w:bottom="0" w:left="0" w:header="0" w:footer="0" w:gutter="0"/></w:sectPr>')
    if flowing:
        page_w, page_h, m = A4_W, 16838, 1080
        sect = (f'<w:sectPr><w:pgSz w:w="{page_w}" w:h="{page_h}"/>'
                '<w:pgMar w:top="0" w:right="0" w:bottom="0" w:left="0" w:header="0" w:footer="0" w:gutter="0"/></w:sectPr>')
        sect = sect.replace('w:top="0" w:right="0" w:bottom="0" w:left="0"', f'w:top="{m}" w:right="{m}" w:bottom="{m}" w:left="{m}"')
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
           'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
           'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
           'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
           'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
           f'<w:body>{"".join(body)}<w:p/>{sect}</w:body></w:document>')
    styles = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:docDefaults>'
              f'<w:rPrDefault><w:rPr>{FONT}<w:sz w:val="22"/><w:szCs w:val="22"/><w:lang w:val="en-US"/></w:rPr></w:rPrDefault>'
              '<w:pPrDefault><w:pPr><w:spacing w:after="0" w:line="240" w:lineRule="auto"/></w:pPr></w:pPrDefault>'
              '</w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style></w:styles>')
    types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/>'
             '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
             '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
             '</Types>')
    root_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                 '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                 '</Relationships>')
    doc_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
                + "".join(rels) + '</Relationships>')
    dest = unique(dest.with_suffix(".docx"))
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types)
        z.writestr("_rels/.rels", root_rels)
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
        z.writestr("word/_rels/document.xml.rels", doc_rels)
        for target, src in media:
            z.write(src, "word/" + target)
    return dest
