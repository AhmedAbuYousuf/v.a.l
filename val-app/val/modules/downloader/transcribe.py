"""Turn downloaded files into .txt transcripts and .srt subtitles with faster-whisper."""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

from val.tools import whisper_models

_models: dict[str, object] = {}
_lock = threading.Lock()

MEDIA_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".mp3", ".m4a", ".opus", ".ogg", ".wav", ".flac", ".aac"}


def _load(name: str):
    if not whisper_models.is_downloaded(name):
        raise RuntimeError(f"The Whisper '{name}' model isn't downloaded. Get it in Settings > Tools & updates.")
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise RuntimeError("Whisper isn't installed. Install it in Settings > Tools & updates.") from e
    with _lock:
        if name not in _models:
            # "auto" uses an NVIDIA GPU when one is set up, otherwise the CPU.
            _models[name] = WhisperModel(str(whisper_models.model_path(name)), device="auto",
                                         compute_type="default")
        return _models[name]


def _srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_outputs(media: Path, segments: list[tuple[float, float, str]]) -> tuple[Path, Path]:
    """Write <name>.txt and <name>.whisper.srt next to the media file."""
    txt = media.with_suffix(".txt")
    srt = media.with_name(media.stem + ".whisper.srt")
    txt.write_text("\n".join(text for _, _, text in segments) + "\n", encoding="utf-8")
    blocks = [f"{i}\n{_srt_time(a)} --> {_srt_time(b)}\n{text}\n" for i, (a, b, text) in enumerate(segments, 1)]
    srt.write_text("\n".join(blocks), encoding="utf-8")
    return txt, srt


def transcribe_file(path: str, model_name: str, language: str = "",
                    progress: Callable[[float | None], None] | None = None,
                    should_stop: Callable[[], bool] = lambda: False) -> tuple[Path, Path]:
    model = _load(model_name)
    segments_iter, info = model.transcribe(path, language=language or None, vad_filter=True)
    duration = getattr(info, "duration", None) or 0
    segments: list[tuple[float, float, str]] = []
    for seg in segments_iter:            # transcription happens as this is consumed
        if should_stop():
            raise InterruptedError("Cancelled")
        segments.append((seg.start, seg.end, seg.text.strip()))
        if progress:
            progress(min(seg.end / duration, 1.0) if duration else None)
    return write_outputs(Path(path), segments)


def transcribe_job(job, on_change, on_log) -> None:
    """Transcriber hook for engine.run_job: transcribes each media file the job saved."""
    from val.modules.downloader.engine import Cancelled  # avoid import cycle

    media = [f for f in job.files if Path(f).suffix.lower() in MEDIA_EXTS]
    for i, f in enumerate(media, 1):
        job.detail = f"Transcribing {i} of {len(media)}" if len(media) > 1 else "Transcribing"
        job.fraction = 0.0
        on_change(job)

        def prog(frac, _i=i):
            job.fraction = frac
            on_change(job)
        try:
            txt, srt = transcribe_file(f, job.options.whisper_model, job.options.whisper_language,
                                       prog, lambda: job.cancelled)
        except InterruptedError:
            raise Cancelled()
        job.files += [str(txt), str(srt)]
        on_log(f"Transcript: {txt}")
