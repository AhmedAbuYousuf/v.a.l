"""Version-string parsing that copes with the formats these tools use.

    yt-dlp      2026.08.19 / 2026.8.19 / 2026.8.19.232724.dev0 (nightly)
    deno        2.5.6 / v2.5.6
    ffmpeg      8.0.1-essentials_build-www.gyan.dev
    whisper     1.2.1
"""
from __future__ import annotations

import re

_LEADING = re.compile(r"[vV]?(\d+(?:\.\d+)*)")


def parse_version(text: str | None) -> tuple[int, ...]:
    """Return the leading dotted-number part as a tuple, or () if there is none."""
    if not text:
        return ()
    m = _LEADING.match(text.strip())
    if not m:
        return ()
    return tuple(int(p) for p in m.group(1).split("."))


def is_newer(candidate: str | None, current: str | None) -> bool | None:
    """True if `candidate` is newer than `current`; None if they can't be compared."""
    a, b = parse_version(candidate), parse_version(current)
    if not a or not b:
        return None
    n = max(len(a), len(b))
    a += (0,) * (n - len(a))
    b += (0,) * (n - len(b))
    return a > b
