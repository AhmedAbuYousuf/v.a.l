"""Finds the parts of a page that aren't text: pictures (logos, photos, signatures, stamps),
ruled lines and tick boxes. Pure numpy on a small copy of the page, so it takes a fraction of a second.

Coordinates in and out are in pixels of the full-size page: (x, y, w, h).
"""
from __future__ import annotations

from collections import deque

import numpy as np

GRID = 520          # the long side of the small copy that's analysed


def _components(mask: np.ndarray) -> list[tuple[int, int, int, int, int]]:
    """Connected areas (8-neighbour) of True cells: (x0, y0, x1, y1, cell count)."""
    h, w = mask.shape
    seen = np.zeros_like(mask, dtype=bool)
    out = []
    for y, x in np.argwhere(mask):
        if seen[y, x]:
            continue
        seen[y, x] = True
        q = deque([(y, x)])
        x0 = x1 = x
        y0 = y1 = y
        n = 0
        while q:
            cy, cx = q.popleft()
            n += 1
            x0, x1, y0, y1 = min(x0, cx), max(x1, cx), min(y0, cy), max(y1, cy)
            for ny in (cy - 1, cy, cy + 1):
                if ny < 0 or ny >= h:
                    continue
                for nx in (cx - 1, cx, cx + 1):
                    if 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        q.append((ny, nx))
        out.append((int(x0), int(y0), int(x1), int(y1), n))
    return out


def _dilate(mask: np.ndarray, r: int) -> np.ndarray:
    out = mask.copy()
    for _ in range(max(0, r)):
        m = out.copy()
        m[1:, :] |= out[:-1, :]
        m[:-1, :] |= out[1:, :]
        m[:, 1:] |= out[:, :-1]
        m[:, :-1] |= out[:, 1:]
        out = m
    return out


def detect(rgb: np.ndarray, word_boxes: list[tuple[int, int, int, int]]) -> dict:
    """rgb: H x W x 3 uint8. word_boxes: where text was read. Returns
    {"pictures": [...], "hlines": [...], "vlines": [...], "boxes": [...]} as (x, y, w, h)."""
    H, W = rgb.shape[:2]
    f = GRID / max(H, W)
    if f < 1:
        step = int(np.ceil(1 / f))
        small = rgb[::step, ::step]
        f = 1 / step
    else:
        small = rgb
    sh, sw = small.shape[:2]
    gray = small.mean(axis=2)
    sat = small.max(axis=2).astype(int) - small.min(axis=2).astype(int)
    bg = np.percentile(gray, 90)
    ink = (gray < bg - 45) | ((sat > 60) & (gray < bg - 12))

    text = np.zeros_like(ink)
    for x, y, w, h in word_boxes:
        x0, y0 = max(0, int(x * f) - 1), max(0, int(y * f) - 1)
        x1, y1 = min(sw, int((x + w) * f) + 2), min(sh, int((y + h) * f) + 2)
        text[y0:y1, x0:x1] = True
    rest = ink & ~text

    out = {"pictures": [], "hlines": [], "vlines": [], "boxes": []}
    big = lambda a, b, c, d: (int(a / f), int(b / f), max(1, int((c - a + 1) / f)), max(1, int((d - b + 1) / f)))  # noqa: E731
    parts = np.zeros_like(rest)
    for x0, y0, x1, y1, n in _components(rest):
        w, h = x1 - x0 + 1, y1 - y0 + 1
        fill = n / (w * h)
        if w >= 0.06 * sw and h <= max(2, 0.012 * sh):
            out["hlines"].append(big(x0, y0, x1, y1))
        elif h >= 0.06 * sh and w <= max(2, 0.012 * sw):
            out["vlines"].append(big(x0, y0, x1, y1))
        elif 0.012 * sw <= w <= 0.06 * sw and 0.7 <= w / h <= 1.4 and fill < 0.55 and n > 6:
            out["boxes"].append(big(x0, y0, x1, y1))
        elif n >= 3:
            parts[y0:y1 + 1, x0:x1 + 1] |= rest[y0:y1 + 1, x0:x1 + 1]

    # pictures: what's left, joined up, and big enough to matter
    joined = _dilate(parts, max(2, int(0.012 * max(sw, sh))))
    for x0, y0, x1, y1, _n in _components(joined):
        w, h = x1 - x0 + 1, y1 - y0 + 1
        if w * h < 0.003 * sw * sh or w < 0.03 * sw or h < 0.02 * sh:
            continue
        if w > 0.92 * sw and h > 0.92 * sh:          # a page frame or a full-page photo border
            continue
        sub = parts[y0:y1 + 1, x0:x1 + 1]
        if sub.mean() < 0.02:
            continue
        ys, xs = np.nonzero(sub)                     # tight box: drop the joining margin
        tx0, ty0, tx1, ty1 = x0 + xs.min(), y0 + ys.min(), x0 + xs.max(), y0 + ys.max()
        pad = 1
        out["pictures"].append(big(max(0, tx0 - pad), max(0, ty0 - pad), min(sw - 1, tx1 + pad), min(sh - 1, ty1 + pad)))
    out["pictures"].sort(key=lambda b: (b[1] // max(1, H // 20), b[0]))
    out["pictures"] = out["pictures"][:30]
    return out
