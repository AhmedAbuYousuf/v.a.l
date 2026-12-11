"""What the user picked in the downloader, and how that becomes yt-dlp options.

The choices are turned into yt-dlp *command-line* arguments first, then converted
with yt_dlp.parse_options(). That way yt-dlp itself works out the right
post-processors (merging, audio extraction, embedding) in the right order, exactly
as the documented CLI would.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, fields

from val.tools.components import find_tool

VIDEO_QUALITIES = ["best", "2160", "1440", "1080", "720", "480", "360"]
CONTAINERS = ["mp4", "mkv"]
AUDIO_FORMATS = ["mp3", "m4a", "opus", "original"]
AUDIO_QUALITIES = ["best", "320", "192", "128"]   # kbps

_TIME = re.compile(r"^\d+(:\d{1,2}){0,2}(\.\d+)?$")


@dataclass
class DownloadOptions:
    output_dir: str
    mode: str = "video"              # "video" or "audio"
    file_name: str = ""              # the user's own name for the file (a playlist: its folder); "" = the title
    quality: str = "1080"            # see VIDEO_QUALITIES
    container: str = "mp4"
    audio_format: str = "mp3"
    audio_quality: str = "best"      # see AUDIO_QUALITIES
    clip_start: str = ""             # "1:30", "01:02:03", "90" — empty = from the start
    clip_end: str = ""               # empty = to the end
    subtitles: bool = False          # YouTube's own subtitles (uploaded or auto-generated)
    sub_langs: str = "en"
    embed_subs: bool = True
    embed_metadata: bool = True      # title/artist/chapters/thumbnail inside the file
    whole_playlist: bool = False
    playlist_items: str = ""         # e.g. "1-5,8" — empty = all
    transcribe: bool = False         # Whisper, after download
    whisper_model: str = "small"
    whisper_language: str = ""       # empty = auto-detect

    @classmethod
    def from_dict(cls, data: dict) -> "DownloadOptions":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in names})

    def to_dict(self) -> dict:
        return asdict(self)


class OptionsError(ValueError):
    """A choice the user made that can't work; the message is shown to them as-is."""


def validate(o: DownloadOptions) -> None:
    if not o.output_dir.strip():
        raise OptionsError("Choose a folder to save to.")
    for label, value in (("Start", o.clip_start), ("End", o.clip_end)):
        if value.strip() and not _TIME.match(value.strip()):
            raise OptionsError(f"{label} time '{value}' isn't valid. Use seconds or m:ss / h:mm:ss.")
    if o.clip_start.strip() and o.clip_end.strip() and _seconds(o.clip_end) <= _seconds(o.clip_start):
        raise OptionsError("The clip's end time must be after its start time.")
    if o.playlist_items.strip() and not re.fullmatch(r"[\d:,\-\s]+", o.playlist_items):
        raise OptionsError("Playlist items should look like 1-5,8,10.")


def _seconds(t: str) -> float:
    total = 0.0
    for part in t.strip().split(":"):
        total = total * 60 + float(part)
    return total


def output_template(o: DownloadOptions) -> str:
    own = o.file_name.replace("%", "%%")     # a literal % in an output template must be doubled
    if o.whole_playlist:
        folder = own or "%(playlist_title).80B"
        return folder + "/%(playlist_index)03d - %(title).120B [%(id)s].%(ext)s"
    return (own or "%(title).120B [%(id)s]") + ".%(ext)s"


# Facebook puts counters in front of a video's title ("13K views · 1.9K reactions | The real title");
# they'd end up in the file name, so they're taken off.
COUNTER_PREFIX = r"^(?:[\d.,]+\s*[KMB]?\s+(?:views|reactions|comments|shares)\s*·?\s*)+\|\s*"


def build_args(o: DownloadOptions) -> list[str]:
    """yt-dlp command-line arguments for these choices (without the URL)."""
    validate(o)
    a = ["--ignore-config", "-P", o.output_dir, "-o", output_template(o),
         "--concurrent-fragments", "4", "--no-mtime",
         "--replace-in-metadata", "title", COUNTER_PREFIX, ""]

    if o.mode == "audio":
        fmt = "best" if o.audio_format == "original" else o.audio_format
        q = "0" if o.audio_quality in ("", "best") or o.audio_format == "original" else f"{o.audio_quality}K"
        a += ["-f", "ba/b", "-x", "--audio-format", fmt, "--audio-quality", q]
    else:
        # Highest resolution up to the chosen one; among equal resolutions prefer
        # mp4/m4a streams, which play everywhere and merge without re-encoding.
        res = "res" if o.quality == "best" else f"res:{o.quality}"
        sort = f"{res},ext" if o.container == "mp4" else res
        a += ["-f", "bv*+ba/b", "-S", sort, "--merge-output-format", o.container]

    if o.clip_start.strip() or o.clip_end.strip():
        start = o.clip_start.strip() or "0"
        end = o.clip_end.strip() or "inf"
        a += ["--download-sections", f"*{start}-{end}", "--force-keyframes-at-cuts"]

    if o.subtitles:
        a += ["--write-subs", "--write-auto-subs", "--sub-langs", o.sub_langs.strip() or "en",
              "--convert-subs", "srt"]
        if o.embed_subs and o.mode == "video":
            a += ["--embed-subs"]

    if o.embed_metadata:
        a += ["--embed-metadata", "--embed-thumbnail", "--embed-chapters"]

    if o.whole_playlist:
        a += ["--yes-playlist", "--ignore-errors"]   # one broken video shouldn't stop the rest
        if o.playlist_items.strip():
            a += ["-I", o.playlist_items.replace(" ", "")]
    else:
        a += ["--no-playlist"]

    ffmpeg = find_tool("ffmpeg")
    if ffmpeg:
        a += ["--ffmpeg-location", str(ffmpeg)]
    deno = find_tool("deno")
    if deno:
        a += ["--js-runtimes", f"deno:{deno}"]
    return a
