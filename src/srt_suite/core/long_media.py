"""Long-media helpers: constant-memory audio decoding and crash-safe outputs.

Everything here is designed for multi-hour video on 4-8 GB machines:

* :func:`iter_audio_windows` decodes the audio track **sequentially** and yields
  fixed-length 16 kHz mono windows.  Peak memory is one window (a 5 minute
  window is ~19 MB), never the whole film.
* :class:`IncrementalSrtWriter` appends cues to the .srt as they are produced,
  so a crash or a Stop button never loses hours of work.
* :class:`ResumeState` stores how far a job got, so starting it again continues
  from that second instead of redoing the whole file.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional

SAMPLE_RATE = 16000


def free_ram_gb():
    """Free physical RAM in GB (None when unknown).  No extra dependency."""
    try:
        import ctypes

        if os.name == "nt":

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MEMORYSTATUSEX()
            status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return status.ullAvailPhys / (1024 ** 3)
        else:
            return (
                os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
            ) / (1024 ** 3)
    except Exception:  # noqa: BLE001
        return None
    return None


# ---------------------------------------------------------------------------
# Media probing
# ---------------------------------------------------------------------------

@dataclass
class MediaInfo:
    duration: float = 0.0
    has_audio: bool = False
    sample_rate: int = 0
    channels: int = 0


def probe_media(path: str | Path) -> MediaInfo:
    """Duration + audio track info without decoding anything."""
    info = MediaInfo()
    try:
        import av

        with av.open(str(path)) as container:
            stream = next((s for s in container.streams if s.type == "audio"), None)
            if stream is None:
                return info
            info.has_audio = True
            info.sample_rate = int(stream.rate or 0)
            info.channels = int(stream.channels or 0)
            if container.duration:
                info.duration = float(container.duration) / 1_000_000.0
            elif stream.duration and stream.time_base:
                info.duration = float(stream.duration * stream.time_base)
    except Exception:  # noqa: BLE001 - probing must never crash a run
        pass
    return info


def audio_duration(path: str | Path) -> float:
    return probe_media(path).duration


# ---------------------------------------------------------------------------
# Sequential windowed decoding
# ---------------------------------------------------------------------------

@dataclass
class AudioWindow:
    samples: "object"  # numpy float32 mono @ 16 kHz
    start: float        # absolute seconds in the source
    end: float

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


def _resampler():
    import av

    return av.AudioResampler(format="fltp", layout="mono", rate=SAMPLE_RATE)


def _frames_as_numpy(result) -> list:
    """PyAV returns a list of frames on new versions, a frame or None on old."""
    import numpy as np

    if result is None:
        return []
    if not isinstance(result, (list, tuple)):
        result = [result]
    out = []
    for frame in result:
        arr = np.asarray(frame.to_ndarray(), dtype="float32").reshape(-1)
        if arr.size:
            out.append(arr)
    return out


def iter_audio_windows(
    path: str | Path,
    window_seconds: float = 300.0,
    start_seconds: float = 0.0,
    should_stop=None,
) -> Iterator[AudioWindow]:
    """Yield consecutive mono 16 kHz windows of ``window_seconds`` length.

    The decoder walks the file once, in order, and only holds one window in
    memory.  ``start_seconds`` skips ahead (used by the resume feature) by
    discarding decoded samples, which keeps the timeline exact for any
    container (seeking is approximate and container dependent).
    """
    import av
    import numpy as np

    window_seconds = max(1.0, float(window_seconds))
    start_seconds = max(0.0, float(start_seconds))
    target = int(round(window_seconds * SAMPLE_RATE))
    skip_until = int(round(start_seconds * SAMPLE_RATE))
    total_samples = 0      # samples decoded (after the resume point)
    emitted = 0            # samples already handed out as windows
    pending: list = []
    pending_count = 0
    resampler = _resampler()

    def take_window(force: bool = False) -> Optional[AudioWindow]:
        """Return the next full window, keeping any overflow for later."""
        nonlocal pending, pending_count, emitted
        if pending_count < target and not force:
            return None
        if pending_count <= 0:
            return None
        wav = pending[0] if len(pending) == 1 else np.concatenate(pending)
        if wav.size > target:
            head, tail = wav[:target], wav[target:]
            pending = [tail]
            pending_count = int(tail.size)
            wav = head
        else:
            pending = []
            pending_count = 0
        if wav.size == 0:
            return None
        window = AudioWindow(
            samples=wav.astype("float32", copy=False),
            start=emitted / SAMPLE_RATE,
            end=(emitted + wav.size) / SAMPLE_RATE,
        )
        emitted += int(wav.size)
        return window

    container = av.open(str(path))
    try:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise RuntimeError(f"No audio track in {Path(path).name}")

        def feed(piece) -> Iterator[AudioWindow]:
            nonlocal total_samples, pending, pending_count
            if piece is None or piece.size == 0:
                return
            # Discard audio before the resume point.
            if total_samples < skip_until:
                drop = min(int(piece.size), skip_until - total_samples)
                total_samples += drop
                piece = piece[drop:]
                if piece.size == 0:
                    return
            total_samples += int(piece.size)
            pending.append(piece)
            pending_count += int(piece.size)
            while True:
                window = take_window()
                if window is None:
                    break
                yield window

        for frame in container.decode(stream):
            if should_stop is not None and should_stop():
                return
            for piece in _frames_as_numpy(resampler.resample(frame)):
                for window in feed(piece):
                    yield window
        for piece in _frames_as_numpy(resampler.resample(None)):
            for window in feed(piece):
                yield window

        leftovers = take_window(force=True)
        while leftovers is not None:
            if leftovers.duration >= 0.05:
                yield leftovers
            leftovers = take_window(force=True)
    finally:
        try:
            container.close()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# Crash-safe SRT writing
# ---------------------------------------------------------------------------

def srt_timestamp(seconds: float) -> str:
    if seconds < 0:
        seconds = 0.0
    total_ms = int(round(seconds * 1000))
    ms = total_ms % 1000
    total_s = total_ms // 1000
    return f"{total_s // 3600:02d}:{(total_s // 60) % 60:02d}:{total_s % 60:02d},{ms:03d}"


class IncrementalSrtWriter:
    """Append cues to a .srt file as they arrive and flush to disk often."""

    def __init__(self, path: str | Path, append: bool = False, flush_every: int = 50):
        self.path = Path(path)
        self.flush_every = max(1, int(flush_every))
        self.count = 0
        self._since_flush = 0
        self._next_index = 1

        if append and self.path.is_file():
            self._existing = self.path.read_text(encoding="utf-8-sig", errors="ignore")
            # Continue numbering right after the last cue already on disk.
            self._next_index = 1 + sum(
                1 for line in self._existing.splitlines() if "-->" in line
            )
            self._fh = self.path.open("a", encoding="utf-8", newline="\n")
            if self._existing and not self._existing.endswith("\n\n"):
                self._fh.write("\n" if self._existing.endswith("\n") else "\n\n")
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = self.path.open("w", encoding="utf-8", newline="\n")

    def write(self, start: float, end: float, text: str) -> bool:
        text = " ".join(str(text).split()).strip()
        if not text:
            return False
        start = max(0.0, float(start))
        end = float(end)
        if end <= start:
            end = start + 0.5
        self._fh.write(
            f"{self._next_index}\n{srt_timestamp(start)} --> {srt_timestamp(end)}\n{text}\n\n"
        )
        self._next_index += 1
        self.count += 1
        self._since_flush += 1
        if self._since_flush >= self.flush_every:
            self._fh.flush()
            try:
                os.fsync(self._fh.fileno())
            except OSError:
                pass
            self._since_flush = 0
        return True

    def write_block(self, block: str) -> None:
        """Append a non-cue block (note/header) verbatim."""
        block = block.strip()
        if not block:
            return
        self._fh.write(block + "\n\n")
        self._since_flush += 1

    def flush(self) -> None:
        if self._fh.closed:
            return
        self._fh.flush()
        try:
            os.fsync(self._fh.fileno())
        except OSError:
            pass
        self._since_flush = 0

    def close(self) -> None:
        if self._fh.closed:
            return
        self.flush()
        self._fh.close()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()


# ---------------------------------------------------------------------------
# Resume state
# ---------------------------------------------------------------------------

class ResumeState:
    """Small JSON file next to the output: how many seconds are already done."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    @classmethod
    def for_output(cls, output_path: str | Path) -> "ResumeState":
        output_path = Path(output_path)
        return cls(output_path.with_name(output_path.name + ".state.json"))

    def load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    def save(self, **fields) -> None:
        payload = self.load()
        payload.update(fields)
        payload["updated"] = time.time()
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        try:
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception:  # noqa: BLE001 - resume is a convenience, never fatal
            pass

    def clear(self) -> None:
        for candidate in (self.path, self.path.with_suffix(self.path.suffix + ".tmp")):
            try:
                candidate.unlink()
            except OSError:
                pass


def human_duration(seconds: float) -> str:
    seconds = max(0, int(round(seconds or 0)))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h{minutes:02d}m"
    if minutes:
        return f"{minutes}m{secs:02d}s"
    return f"{secs}s"


def recommended_whisper_profile(cores: Optional[int] = None) -> str:
    """Profile label that is safe for this machine."""
    free = free_ram_gb()
    cores = cores or os.cpu_count() or 4
    weak = (free is not None and free < 6.0) or cores <= 4
    if weak:
        return "Faster-Whisper | CPU | tiny (weak PC / long videos)"
    return "Faster-Whisper | CPU | base"
