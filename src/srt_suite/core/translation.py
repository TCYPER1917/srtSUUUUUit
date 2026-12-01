from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .long_media import ResumeState

from .providers import ProviderConfig, translate_text

# Providers that charge per request are throttled; a cache hit is free.
PROVIDER_DELAYS = {
    "Google Gemini": 1.5,
    "Zhipu": 1.0,
    "Custom": 1.0,
    "Google Translate": 0.5,
}

FLUSH_EVERY = 25


@dataclass
class Cue:
    header: list[str]
    text: str


@dataclass
class TranslationStats:
    cues: int = 0
    translated: int = 0
    cached: int = 0
    failed: int = 0
    skipped: int = 0
    failures: list[str] = field(default_factory=list)


def _split_cue(block: str):
    """Split one subtitle block into (header_lines, text).

    The header keeps the original index line (if any) plus the timestamp line,
    so numbering and timings are written back untouched.  Returns ``None`` when
    the block is not a subtitle cue (e.g. a stray note).
    """
    lines = block.splitlines()
    ts_index = None
    for i, line in enumerate(lines[:3]):
        if "-->" in line:
            ts_index = i
            break

    if ts_index is None:
        return None

    header = [line.strip() for line in lines[: ts_index + 1]]
    subtitle_text = "\n".join(lines[ts_index + 1:]).strip()
    return header, subtitle_text


def parse_srt_blocks(raw: str) -> list[tuple[str, Optional[Cue]]]:
    """Normalise line endings and return ``(block, cue_or_None)`` in order."""
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    out: list[tuple[str, Optional[Cue]]] = []
    for block in raw.split("\n\n"):
        if not block.strip():
            continue
        parsed = _split_cue(block.strip())
        if parsed is None:
            out.append((block.strip(), None))
        else:
            header, text = parsed
            out.append((block.strip(), Cue(header=header, text=text)))
    return out


def _provider_delay(provider: str) -> float:
    for prefix, delay in PROVIDER_DELAYS.items():
        if provider.startswith(prefix):
            return delay
    return 0.0


def _output_path(source_path: Path, target_language: str) -> Path:
    safe_language = target_language.lower().replace(" ", "_")
    return source_path.with_name(f"{source_path.stem}.{safe_language}.srt")


def _existing_cue_count(path: Path) -> int:
    try:
        text = path.read_text(encoding="utf-8-sig", errors="ignore")
    except OSError:
        return 0
    return sum(1 for line in text.splitlines() if "-->" in line)


def _can_resume(state: ResumeState, output_path: Path, source_path: Path, config, src, tgt) -> int:
    if not output_path.is_file():
        return 0
    saved = state.load()
    if not saved:
        return 0
    try:
        size = source_path.stat().st_size
        mtime = round(source_path.stat().st_mtime, 0)
    except OSError:
        return 0
    if (
        saved.get("source") != str(source_path)
        or int(saved.get("source_size") or -1) != size
        or int(saved.get("source_mtime") or -1) != int(mtime)
        or saved.get("provider") != config.provider
        or saved.get("source_language") != src
        or saved.get("target_language") != tgt
    ):
        return 0
    done = int(saved.get("done") or 0)
    on_disk = _existing_cue_count(output_path)
    # Trust the smaller value so a crash between write and checkpoint cannot
    # leave a gap in the numbering.
    return max(0, min(done, on_disk))


def translate_srt_file(
    path: str,
    source_language: str,
    target_language: str,
    config: ProviderConfig,
    log: Optional[Callable[[str], None]] = None,
    progress: Optional[Callable[[float], None]] = None,
    should_stop: Optional[Callable[[], bool]] = None,
    resume: bool = True,
) -> Path:
    """Translate one .srt in constant memory, writing as it goes.

    * cues are written to ``<name>.<lang>.srt`` immediately (flush every 25),
    * repeated cue text is translated once (a cache),
    * an interrupted run continues where it stopped (``resume``),
    * one failing cue keeps its source text instead of aborting the file.
    """
    source_path = Path(path)
    say = log or (lambda _message: None)
    report_progress = progress or (lambda _fraction: None)
    stop = should_stop or (lambda: False)

    raw = source_path.read_text(encoding="utf-8-sig", errors="ignore")
    blocks = parse_srt_blocks(raw)
    total_cues = sum(1 for _b, cue in blocks if cue is not None)

    output_path = _output_path(source_path, target_language)
    state = ResumeState.for_output(output_path)

    # A finished file (state cleared) is not translated twice in a batch run.
    if (
        resume
        and total_cues > 0
        and output_path.is_file()
        and not state.path.exists()
        and _existing_cue_count(output_path) == total_cues
    ):
        say(f"  skip: {output_path.name} is already translated")
        report_progress(1.0)
        return output_path

    start_index = 0
    if resume:
        start_index = _can_resume(
            state, output_path, source_path, config, source_language, target_language
        )
    if start_index:
        say(f"  resuming {source_path.name}: {start_index}/{total_cues} cues already done")
    else:
        state.clear()

    stats = TranslationStats(cues=total_cues)
    cache: dict[str, str] = {}
    delay = _provider_delay(config.provider)

    mode = "a" if start_index else "w"
    if mode == "a":
        existing = output_path.read_text(encoding="utf-8", errors="ignore")
        if existing and not existing.endswith("\n\n"):
            with output_path.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write("\n" if existing.endswith("\n") else "\n\n")

    cue_index = 0
    written = 0
    last_flush = time.monotonic()

    def checkpoint() -> None:
        state.save(
            source=str(source_path),
            source_size=source_path.stat().st_size if source_path.exists() else -1,
            source_mtime=int(source_path.stat().st_mtime) if source_path.exists() else -1,
            provider=config.provider,
            source_language=source_language,
            target_language=target_language,
            done=cue_index,
        )

    with output_path.open(mode, encoding="utf-8", newline="\n") as fh:
        for block, cue in blocks:
            if stop():
                stats.skipped += 1
                break

            if cue is None:
                if not start_index or cue_index >= start_index:
                    fh.write(block + "\n\n")
                continue

            cue_index += 1
            if cue_index <= start_index:
                continue

            text = cue.text
            translated = ""

            if not text.strip():
                translated = text
            else:
                key = text.strip()
                if key in cache:
                    translated = cache[key]
                    stats.cached += 1
                else:
                    if delay:
                        time.sleep(delay)
                    try:
                        translated = translate_text(
                            text, source_language, target_language, config
                        )
                    except Exception as exc:  # noqa: BLE001
                        stats.failed += 1
                        if len(stats.failures) < 5:
                            stats.failures.append(f"cue {cue_index}: {exc}")
                        translated = ""
                    if translated and str(translated).strip():
                        translated = str(translated).strip()
                        stats.translated += 1
                        cache[key] = translated
                    else:
                        # Never drop the line: keep the source text instead.
                        translated = text
                        stats.failed += 1
                        if len(stats.failures) < 5:
                            stats.failures.append(
                                f"cue {cue_index}: empty answer from provider"
                            )

            fh.write("\n".join(cue.header + [translated]) + "\n\n")
            written += 1

            now = time.monotonic()
            if written % FLUSH_EVERY == 0 or now - last_flush > 5.0:
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
                checkpoint()
                last_flush = now
            if cue_index % 5 == 0 and total_cues:
                report_progress(min(1.0, cue_index / total_cues))

        fh.flush()
        checkpoint()

    if stop():
        say(f"  stopped: {written} cue(s) written, continue later to resume")
    else:
        state.clear()

    if stats.failed:
        say(
            f"  {stats.failed} cue(s) kept in the source language "
            "(provider errors); rerun to retry them"
        )
        for detail in stats.failures:
            say(f"    {detail}")
    if stats.cached:
        say(f"  {stats.cached} repeated cue(s) reused from cache")
    report_progress(1.0 if not stop() else cue_index / max(total_cues, 1))
    return output_path
