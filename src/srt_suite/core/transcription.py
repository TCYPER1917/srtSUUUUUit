from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Optional

from .long_media import (
    IncrementalSrtWriter,
    ResumeState,
    audio_duration,
    human_duration,
    iter_audio_windows,
    srt_timestamp,
)

try:
    from faster_whisper import WhisperModel
except Exception:
    WhisperModel = None

# ---------------------------------------------------------------------------
# Faster-Whisper backend
# ---------------------------------------------------------------------------

_WHISPER_CACHE: dict[tuple, Any] = {}


@dataclass
class LongMediaOptions:
    """Tuning for hours-long media on weak machines.

    ``window_seconds`` is the amount of audio decoded and transcribed at once;
    memory stays flat at roughly ``window_seconds * 64 KB`` (5 min = ~19 MB).
    """

    window_seconds: float = 300.0
    vad: bool = True
    resume: bool = True
    beam_size: int = 1
    threads: int = 0          # 0 = auto (2 on 4-core, 4 on 8-core, max 4)
    skip_existing: bool = True


SAFE_WHISPER_MODELS = {"tiny", "tiny.en", "base", "base.en", "small", "small.en"}


def _whisper_options(profile) -> LongMediaOptions:
    opts = getattr(profile, "long_media", None)
    if isinstance(opts, LongMediaOptions):
        options = replace(opts)
    else:
        options = LongMediaOptions(
            window_seconds=float(getattr(profile, "window_seconds", 300.0) or 300.0),
            vad=bool(getattr(profile, "vad", True)),
            resume=bool(getattr(profile, "resume", True)),
            beam_size=int(getattr(profile, "beam_size", 1) or 1),
            threads=int(getattr(profile, "cpu_threads", 0) or 0),
            skip_existing=bool(getattr(profile, "skip_existing", True)),
        )
    options.window_seconds = min(1800.0, max(30.0, float(options.window_seconds or 300.0)))
    return options


def auto_thread_count(configured: int = 0) -> int:
    if configured and configured > 0:
        return min(16, int(configured))
    cores = os.cpu_count() or 2
    # Two threads keep the UI responsive and the CPU cool on low-end laptops.
    return 4 if cores >= 8 else (2 if cores >= 2 else 1)


def _normalize_profile(profile):
    """
    Force safe CPU execution for low RAM / no GPU.
    On 8GB RAM, avoid large-v3 and medium.
    """
    model_name = str(getattr(profile, "model", "base") or "base")

    # Keep only models that fit a CPU-only, low-RAM machine.
    if model_name not in SAFE_WHISPER_MODELS:
        model_name = "base"

    options = _whisper_options(profile)
    threads = auto_thread_count(options.threads)

    return model_name, "cpu", "int8", threads


def _load_whisper_model(profile):
    if WhisperModel is None:
        raise RuntimeError(
            "faster-whisper is not installed. "
            "Run: pip install faster-whisper"
        )

    model_name, device, compute_type, threads = _normalize_profile(profile)
    key = ("faster-whisper", model_name, device, compute_type, threads)

    if key not in _WHISPER_CACHE:
        # One worker only: each extra worker copies the model in RAM.
        _WHISPER_CACHE[key] = WhisperModel(
            model_name,
            device=device,
            compute_type=compute_type,
            cpu_threads=threads,
            num_workers=1,
        )

    return _WHISPER_CACHE[key]


def _srt_time(seconds: float) -> str:
    if seconds < 0:
        seconds = 0.0

    total_ms = int(round(seconds * 1000))
    ms = total_ms % 1000
    total_s = total_ms // 1000
    secs = total_s % 60
    total_m = total_s // 60
    minutes = total_m % 60
    hours = total_m // 60

    return f"{hours:02}:{minutes:02}:{secs:02},{ms:03}"


def _write_srt(segments: list[tuple[float, float, str]], output_path: Path) -> Path:
    lines: list[str] = []
    index = 1

    for position, (start, end, text) in enumerate(segments):
        text = " ".join(str(text).split()).strip()
        if not text:
            continue
        start = max(0.0, float(start))
        end = float(end)
        if end <= start:
            end = start + 0.5
            # Never let the fix-up spill into the next cue.
            follow_start = segments[position + 1][0] if position + 1 < len(segments) else None
            if follow_start is not None and follow_start > start:
                end = min(end, float(follow_start))
        lines.append(str(index))
        lines.append(f"{_srt_time(start)} --> {_srt_time(end)}")
        lines.append(text)
        lines.append("")
        index += 1

    if index == 1:
        lines = [
            "1",
            "00:00:00,000 --> 00:00:02,000",
            "[No speech detected]",
            "",
        ]

    output_path.write_text("\n".join(lines), encoding="utf-8")
    return output_path


def _transcribe_faster_whisper(
    video_path: str,
    profile,
    language: str,
    log=None,
    should_stop=None,
    progress=None,
) -> Path:
    """Transcribe any length on CPU with flat memory.

    The audio track is decoded sequentially in ``window_seconds`` windows, each
    window is transcribed and its cues are appended to the .srt immediately.
    A state file records how many seconds are done, so an interrupted run
    resumes where it stopped instead of restarting the film.
    """
    video = Path(video_path).expanduser().resolve()
    if not video.exists():
        raise FileNotFoundError(f"Video not found: {video}")

    say = log or (lambda _message: None)
    report_progress = progress or (lambda _path, _percent: None)
    options = _whisper_options(profile)
    model_name, _device, _compute, threads = _normalize_profile(profile)
    lang = None if language in ("auto", "", None) else language

    total_seconds = audio_duration(video)
    output_path = video.with_suffix(".srt")
    state = ResumeState.for_output(output_path)

    resume_from = 0.0
    if options.resume:
        saved = state.load()
        if (
            saved
            and saved.get("engine") == "faster_whisper"
            and saved.get("model") == model_name
            and saved.get("language") == (lang or "auto")
            and saved.get("source") == str(video)
            and output_path.is_file()
        ):
            try:
                resume_from = max(0.0, float(saved.get("completed") or 0.0))
            except (TypeError, ValueError):
                resume_from = 0.0
        if resume_from > 0 and total_seconds and resume_from >= total_seconds - 1.0:
            say(
                f"Already complete: {output_path.name} "
                f"({human_duration(total_seconds)}); delete the file to redo it."
            )
            report_progress(str(video), 100.0)
            return output_path

    if resume_from > 0:
        say(
            f"Resuming {video.name} at {human_duration(resume_from)} of "
            f"{human_duration(total_seconds) or 'unknown'} ("
            f"{resume_from / max(total_seconds, 1e-6) * 100:.0f}%)"
        )
    else:
        state.clear()

    writer = IncrementalSrtWriter(output_path, append=resume_from > 0)
    state.save(
        engine="faster_whisper",
        model=model_name,
        language=lang or "auto",
        source=str(video),
        duration=total_seconds,
        completed=resume_from,
    )

    model = _load_whisper_model(profile)
    state.save(completed=resume_from)

    vad = options.vad
    last_text = ""
    repeat_run = 0
    repeat_seconds = 0.0
    processed = resume_from
    windows_done = 0

    def transcribe_window(samples):
        nonlocal vad
        kwargs = dict(
            language=lang,
            beam_size=max(1, int(options.beam_size)),
            vad_filter=vad,
            condition_on_previous_text=False,
            without_timestamps=False,
            temperature=0.0,
        )
        if vad:
            kwargs["vad_parameters"] = dict(min_silence_duration_ms=500)
        try:
            return model.transcribe(samples, **kwargs)
        except Exception as exc:  # noqa: BLE001
            if vad:
                # The Silero VAD model may be unavailable offline: keep going
                # without it instead of failing the whole film.
                say(f"  VAD unavailable ({type(exc).__name__}); continuing without it")
                vad = False
                kwargs.pop("vad_parameters", None)
                kwargs["vad_filter"] = False
                return model.transcribe(samples, **kwargs)
            raise

    try:
        for window in iter_audio_windows(
            video,
            window_seconds=options.window_seconds,
            start_seconds=resume_from,
            should_stop=should_stop,
        ):
            segments_iter, _info = transcribe_window(window.samples)
            window_cues: list[tuple[float, float, str]] = []

            for segment in segments_iter:
                if should_stop is not None and should_stop():
                    break
                text = " ".join(str(segment.text or "").split()).strip()
                if not text:
                    continue
                start = resume_from + window.start + float(segment.start)
                end = resume_from + window.start + float(segment.end)
                # Keep cues inside the window, never overlapping the next one.
                start = max(resume_from + window.start, min(start, resume_from + window.end))
                end = max(start + 0.2, min(end, resume_from + window.end))

                # Whisper can loop on music/silence: cut repeating cues.
                normalized = text.lower()
                if normalized == last_text:
                    repeat_run += 1
                    repeat_seconds += end - start
                    if repeat_run >= 3 and repeat_seconds >= 20.0:
                        continue
                else:
                    last_text = normalized
                    repeat_run = 1
                    repeat_seconds = end - start

                window_cues.append((start, end, text))

            if should_stop is not None and should_stop():
                # Drop the half-finished window so a resume never duplicates it.
                writer.flush()
                state.save(completed=resume_from + window.start)
                say(
                    f"  Stopped at {human_duration(resume_from + window.start)}; "
                    "partial SRT kept, press Start again to resume."
                )
                break

            # One atomic-ish step per window: cues on disk + checkpoint together.
            for start, end, text in window_cues:
                writer.write(start, end, text)
            writer.flush()
            processed = resume_from + window.end
            state.save(completed=processed)
            windows_done += 1

            if total_seconds > 0:
                percent = min(99.0, processed / total_seconds * 100.0)
            else:
                percent = min(99.0, windows_done * options.window_seconds / 60.0)
            report_progress(str(video), percent)
            if windows_done == 1 or windows_done % 2 == 0:
                say(
                    f"  {video.name}: {human_duration(processed)}"
                    + (f" / {human_duration(total_seconds)}" if total_seconds else "")
                    + f" [{percent:.0f}%]"
                )
    finally:
        writer.close()

    if writer.count == 0 and not (should_stop is not None and should_stop()):
        _write_srt([], output_path)
        state.clear()
    else:
        if total_seconds and processed >= total_seconds - 1.0:
            state.clear()
    report_progress(str(video), 100.0)
    return output_path



def _existing_cue_count(path: Path) -> int:
    try:
        text = path.read_text(encoding="utf-8-sig", errors="ignore")
    except OSError:
        return 0
    return sum(1 for line in text.splitlines() if "-->" in line)


def _already_done(video: Path) -> bool:
    """True when a complete-looking .srt newer than the media already exists."""
    output = video.with_suffix(".srt")
    if not output.is_file():
        return False
    if _existing_cue_count(output) <= 0:
        return False
    try:
        return output.stat().st_mtime >= video.stat().st_mtime
    except OSError:
        return False


def transcribe_videos_to_srt(
    video_paths: list[str],
    profile,
    language: str,
    log=None,
    should_stop=None,
    progress=None,
) -> list[tuple[Path, Optional[Path], Optional[str]]]:
    """Transcribe a whole batch. Returns ``(video, srt_or_None, error_or_None)``."""
    say = log or (lambda _message: None)
    report_progress = progress or (lambda _path, _percent: None)
    videos = []
    for item in video_paths:
        path = Path(item).expanduser().resolve()
        if not path.exists():
            raise FileNotFoundError(f"Video not found: {path}")
        videos.append(path)
    if not videos:
        return []

    options = _whisper_options(profile)
    skip_existing = bool(getattr(options, "skip_existing", True))

    skipped: dict[Path, Path] = {}
    pending: list[Path] = []
    for video in videos:
        if skip_existing and _already_done(video):
            say(f"Skip (already has subtitles): {video.name}")
            skipped[video] = video.with_suffix(".srt")
            report_progress(str(video), 100.0)
        else:
            pending.append(video)

    if not pending:
        return [(video, skipped.get(video), None) for video in videos]

    produced: dict[Path, tuple[Path, Optional[Path], Optional[str]]] = {}
    for video in pending:
        if should_stop is not None and should_stop():
            say("Stopped by user")
            break
        try:
            produced[video] = (
                video,
                _transcribe_faster_whisper(
                    str(video),
                    profile,
                    language,
                    log=log,
                    should_stop=should_stop,
                    progress=progress,
                ),
                None,
            )
        except Exception as exc:  # noqa: BLE001
            produced[video] = (video, None, f"{type(exc).__name__}: {exc}")
        if should_stop is not None and should_stop():
            say("Stopped by user")
            break
    return [
        produced.get(video) or (video, skipped.get(video), None)
        for video in videos
        if video in produced or video in skipped
    ]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def transcribe_video_to_srt(video_path: str, profile, language: str) -> Path:
    """Transcribe one file with Faster-Whisper and return the .srt path."""
    return _transcribe_faster_whisper(video_path, profile, language)
