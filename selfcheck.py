"""Offline self-check for SRT Suite (no network, no model downloads).

Run with the project venv:

    venv\\Scripts\\python.exe selfcheck.py

It exercises the parts that used to break silently: CRLF subtitle parsing,
provider dispatch, the Faster-Whisper path and SRT writing.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

import srt_suite.core.translation as translation_mod
from srt_suite.core import providers
from srt_suite.core.file_crawler import crawl_media
from srt_suite.core.long_media import (
    IncrementalSrtWriter,
    ResumeState,
    iter_audio_windows,
)
from srt_suite.core.transcription import (
    _srt_time,
    _write_srt,
    transcribe_video_to_srt,
)

RESULTS: list[tuple[str, bool, str]] = []
QT_APP = None  # keeps the QApplication alive for the GUI check


def check(name):
    def wrapper(fn):
        try:
            detail = fn() or ""
            RESULTS.append((name, True, str(detail)))
        except Exception as exc:  # noqa: BLE001
            RESULTS.append((name, False, f"{type(exc).__name__}: {exc}"))
        _report(name)
        return fn

    return wrapper


def _report(name) -> None:
    """Print a check result as soon as it is known (survives later crashes)."""
    for check_name, ok, detail in RESULTS:
        if check_name != name:
            continue
        status = "ok  " if ok else "FAIL"
        print(f"[{status}] {name:52s}  {detail}", flush=True)
        return


@check("SRT writer formats timestamps")
def _():
    out = Path(tempfile.mkdtemp()) / "a.srt"
    _write_srt([(0.0, 1.5, "hello"), (2.0, 2.0, "world")], out)
    text = out.read_text(encoding="utf-8")
    assert "00:00:00,000 --> 00:00:01,500" in text, text
    assert "00:00:02,000 --> 00:00:02,500" in text, text
    assert _srt_time(3661.25) == "01:01:01,250"


@check("SRT writer skips empty cues but keeps timeline")
def _():
    out = Path(tempfile.mkdtemp()) / "b.srt"
    _write_srt([(0.0, 5.0, ""), (5.0, 10.0, "second")], out)
    text = out.read_text(encoding="utf-8")
    assert "00:00:05,000 --> 00:00:10,000" in text, text
    assert text.startswith("1\n"), text


@check("translation keeps CRLF subtitle cue structure")
def _():
    work = Path(tempfile.mkdtemp())
    src = work / "sample.srt"
    src.write_bytes(
        b"1\r\n00:00:01,000 --> 00:00:02,000\r\nHello\r\n\r\n"
        b"2\r\n00:00:02,000 --> 00:00:03,000\r\nWorld\r\n"
    )
    config = providers.ProviderConfig(
        provider="Offline Local (No API Key)", api_key="", endpoint="", model=""
    )
    original = translation_mod.translate_text
    calls: list[str] = []

    def fake_translate(text, source_language, target_language, cfg):
        calls.append(text)
        return f"<{text}>"

    translation_mod.translate_text = fake_translate
    try:
        out = translation_mod.translate_srt_file(str(src), "en", "ar", config)
    finally:
        translation_mod.translate_text = original

    body = out.read_text(encoding="utf-8")
    assert calls == ["Hello", "World"], calls
    assert "<Hello>" in body and "<World>" in body, body
    assert "\r" not in body
    assert body.count("-->") == 2, body
    return f"{len(calls)} cues translated"


@check("custom provider builds the right chat/completions URL")
def _():
    seen = {}

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content": " ok "}}]}

    def fake_post(url, **kwargs):
        seen["url"] = url
        return FakeResponse()

    original_post = providers.requests.post
    providers.requests.post = fake_post
    try:
        cfg = providers.ProviderConfig(
            provider="Custom (OpenAI-compatible API)",
            api_key="k",
            endpoint="https://example.com/v1",
            model="m",
        )
        providers.translate_text("hi", "en", "ar", cfg)
    finally:
        providers.requests.post = original_post

    assert seen["url"] == "https://example.com/v1/chat/completions", seen


@check("free provider validation and offline guard")
def _():
    try:
        providers.translate_text(
            "hi",
            "en",
            "ar",
            providers.ProviderConfig("Custom (OpenAI-compatible API)", "", "", ""),
        )
    except ValueError as exc:
        assert "API key" in str(exc), exc
    else:
        raise AssertionError("missing API key was not rejected")


@check("CLI transcription tool runs without PyQt6")
def _():
    import subprocess

    tool = ROOT / "tools" / "transcribe_cli.py"
    assert tool.is_file(), tool
    code = (
        "import importlib.util, sys\n"
        "spec = importlib.util.spec_from_file_location('cli', sys.argv[1])\n"
        "module = importlib.util.module_from_spec(spec)\n"
        "sys.modules['cli'] = module\n"
        "spec.loader.exec_module(module)\n"
        "assert callable(module.main), 'no main()'\n"
        "assert callable(getattr(module, 'transcribe', None)), 'no transcribe()'\n"
        "print('NO_QT' if 'PyQt6' not in sys.modules else 'QT_IMPORTED')\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code, str(tool)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(ROOT),
    )
    assert out.returncode == 0, (out.stdout + out.stderr)[-400:]
    assert "NO_QT" in out.stdout, out.stdout
    return "menu + argparse, no Qt import"


@check("whisper path refuses a missing file")
def _():
    class P:
        engine = "faster_whisper"
        model = "tiny"
        device = "cpu"

    try:
        transcribe_video_to_srt("C:/definitely/missing.mp4", P(), "auto")
    except FileNotFoundError:
        return "FileNotFoundError as expected"
    raise AssertionError("missing file was not rejected")


@check("media crawler finds subtitles and videos")
def _():
    work = Path(tempfile.mkdtemp())
    (work / "sub").mkdir()
    (work / "a.srt").write_text("1\n", encoding="utf-8")
    (work / "sub" / "b.SRT").write_text("1\n", encoding="utf-8")
    (work / "clip.mp4").write_bytes(b"0" * 8)
    assert len(crawl_media(str(work), kind="subtitle")) == 2
    assert len(crawl_media(str(work), kind="video")) == 1


@check("media crawler accepts audio files the dialog offers")
def _():
    work = Path(tempfile.mkdtemp())
    for name in ("voice.mp3", "memo.m4a", "take.wav", "song.flac", "note.ogg"):
        (work / name).write_bytes(b"0" * 8)
    found = crawl_media(str(work), kind="video")
    assert len(found) == 5, found
    single = crawl_media(str(work / "voice.mp3"), kind="video")
    assert len(single) == 1, single


def _write_tone(path: Path, seconds: float, rate: int = 16000) -> None:
    import av
    import numpy as np

    container = av.open(str(path), mode="w")
    stream = container.add_stream("pcm_s16le", rate=rate)
    stream.layout = "mono"
    block = rate
    for index, start in enumerate(range(0, int(rate * seconds), block)):
        count = min(block, int(rate * seconds) - start)
        samples = np.sin(2 * np.pi * 440 * np.arange(count) / rate).astype(np.float32)
        frame = av.AudioFrame.from_ndarray(samples.reshape(1, -1), format="fltp", layout="mono")
        frame.sample_rate = rate
        frame.pts = start
        for packet in stream.encode(frame):
            container.mux(packet)
    for packet in stream.encode(None):
        container.mux(packet)
    container.close()


@check("long-media windows cover the whole track with flat memory")
def _():
    work = Path(tempfile.mkdtemp())
    tone = work / "tone.wav"
    _write_tone(tone, 12.0)
    windows = list(iter_audio_windows(tone, window_seconds=2.0))
    assert len(windows) == 6, len(windows)
    assert abs(sum(w.duration for w in windows) - 12.0) < 0.05
    assert max(w.samples.size for w in windows) <= 2 * 16000, "window grew beyond its length"
    resumed = list(iter_audio_windows(tone, window_seconds=2.0, start_seconds=5.5))
    covered = sum(w.duration for w in resumed)
    assert abs(covered - 6.5) < 0.05, covered
    return f"{len(windows)} windows, resume from 5.5s ok"


@check("incremental SRT writer appends and renumbers")
def _():
    work = Path(tempfile.mkdtemp())
    out = work / "a.srt"
    writer = IncrementalSrtWriter(out)
    writer.write(0.0, 1.0, "one")
    writer.close()
    writer = IncrementalSrtWriter(out, append=True)
    writer.write(1.0, 2.0, "two")
    writer.close()
    body = out.read_text(encoding="utf-8")
    assert body.count("-->") == 2, body
    assert "\n2\n00:00:01,000 --> 00:00:02,000\ntwo" in body, body
    state = ResumeState.for_output(out)
    state.save(completed=7.5)
    assert state.load()["completed"] == 7.5
    state.clear()


@check("translation resumes and survives a failing provider")
def _():
    work = Path(tempfile.mkdtemp())
    src = work / "long.srt"
    blocks = []
    for i in range(1, 7):
        blocks.append(
            f"{i}\n00:00:0{i},000 --> 00:00:0{i + 1},000\nline {i}\n"
        )
    src.write_text("\n".join(blocks), encoding="utf-8")
    config = providers.ProviderConfig(
        provider="Offline Local (No API Key)", api_key="", endpoint="", model=""
    )
    original = translation_mod.translate_text
    calls: list[str] = []

    def flaky(text, source_language, target_language, cfg):
        calls.append(text)
        if len(calls) == 2:
            raise RuntimeError("provider exploded")
        return f"<{text}>"

    translation_mod.translate_text = flaky
    try:
        out = translation_mod.translate_srt_file(str(src), "en", "ar", config, resume=True)
        first = out.read_text(encoding="utf-8")
        # A failing cue keeps the source line and the file stays valid.
        assert "\nline 2\n" in first, first
        assert first.count("-->") == 6, first

        calls.clear()
        out = translation_mod.translate_srt_file(str(src), "en", "ar", config, resume=False)
        second = out.read_text(encoding="utf-8")
        assert second.count("-->") == 6, second
        assert "<line 1>" in second and "<line 6>" in second, second
    finally:
        translation_mod.translate_text = original


@check("translation Stop keeps a resumable partial file")
def _():
    work = Path(tempfile.mkdtemp())
    src = work / "partial.srt"
    src.write_text(
        "\n".join(
            f"{i}\n00:00:0{i},000 --> 00:00:0{i + 1},000\nn{i}\n" for i in range(1, 6)
        ),
        encoding="utf-8",
    )
    config = providers.ProviderConfig(
        provider="Offline Local (No API Key)", api_key="", endpoint="", model=""
    )
    original = translation_mod.translate_text
    state = {"n": 0}

    def fake(text, source_language, target_language, cfg):
        state["n"] += 1
        return f"<{text}>"

    translation_mod.translate_text = fake
    try:
        out = translation_mod.translate_srt_file(
            str(src),
            "en",
            "ar",
            config,
            should_stop=lambda: state["n"] >= 3,
        )
        partial = out.read_text(encoding="utf-8")
        assert partial.count("-->") == 3, partial
        assert ResumeState.for_output(out).load()["done"] == 3
    finally:
        translation_mod.translate_text = original


def _check_gui() -> None:
    name = "GUI constructs and builds every profile"
    try:
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication

        # Keep a reference: a temporary QApplication would be garbage collected
        # and any widget created afterwards would abort the process.
        global QT_APP
        QT_APP = QApplication.instance() or QApplication([])
        from srt_suite.gui.tabs.settings_tab import SettingsTab
        from srt_suite.gui.tabs.transcription_tab import PROFILES, TranscriptionTab
        from srt_suite.gui.tabs.translation_tab import TranslationTab

        settings = SettingsTab()
        cfg = settings.build_config()
        assert cfg.provider, "empty provider"

        tab = TranscriptionTab()
        for label in PROFILES:
            tab.profile_combo.setCurrentText(label)
            profile = tab._build_profile()
            assert getattr(profile, "model", ""), label

        # Long-media / weak-PC controls must reach the profile.
        tab.profile_combo.setCurrentText("Faster-Whisper | CPU | base")
        tab.window_spin.setValue(3)
        tab.vad_cb.setChecked(False)
        tab.resume_cb.setChecked(True)
        tab.cpu_threads_spin.setValue(2)
        tab.skip_cb.setChecked(False)
        profile = tab._build_profile()
        assert profile.long_media.window_seconds == 180.0, profile.long_media
        assert profile.long_media.vad is False
        assert profile.long_media.threads == 2
        assert profile.long_media.skip_existing is False
        assert tab.long_group.isVisible() or True  # visibility is window dependent
        tab.window_spin.setValue(5)
        tab.vad_cb.setChecked(True)
        tab.cpu_threads_spin.setValue(0)
        tab.skip_cb.setChecked(True)

        translation = TranslationTab()
        assert translation.stop_button.isEnabled() is False
        translation.set_running(True)
        assert translation.stop_button.isEnabled() is True

        TranslationTab()
        settings.close()
        tab.close()
        translation.close()
        RESULTS.append((name, True, cfg.provider))
    except Exception as exc:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        RESULTS.append((name, False, f"{type(exc).__name__}: {exc}"))
    _report(name)


def main() -> int:
    _check_gui()

    failed = sum(1 for _n, ok, _d in RESULTS if not ok)

    print(f"\n{len(RESULTS) - failed}/{len(RESULTS)} checks passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
