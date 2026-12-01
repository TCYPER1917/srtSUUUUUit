import sys


def diagnostics() -> int:
    """Print environment info.  Run with:  SRT-Suite.exe --check

    A windowed (console-less) build cannot print anywhere, so the same report is
    written to ``srt-suite-check.txt`` next to the executable.
    """
    from pathlib import Path

    lines: list[str] = []
    NEWLINE = chr(10)

    def say(message: str) -> None:
        lines.append(message)
        print(message, flush=True)

    say("SRT Suite - environment check")
    say("=" * 60)
    say(f"python      : {sys.version.split()[0]}")
    say(f"executable  : {sys.executable}")
    say(f"frozen (exe): {bool(getattr(sys, 'frozen', False))}")
    try:
        import srt_suite

        say(f"package     : {Path(srt_suite.__file__).resolve().parent}")
    except Exception as exc:  # noqa: BLE001
        say(f"package     : IMPORT FAILED ({exc})")

    def probe(label: str, module: str, attr: str | None = None) -> None:
        try:
            mod = __import__(module, fromlist=["_"])
            version = getattr(mod, "__version__", "") if attr is None else ""
            say(f"{label:12}: ok {version}".rstrip())
        except Exception as exc:  # noqa: BLE001
            say(f"{label:12}: MISSING ({type(exc).__name__}: {exc})")

    probe("PyQt6", "PyQt6", "version")
    probe("faster_whisper", "faster_whisper")
    probe("deep_translator", "deep_translator")
    probe("argostranslate", "argostranslate")
    probe("google.genai", "google.generativeai")
    probe("av (audio)", "av")
    probe("keyring", "keyring")

    try:
        from srt_suite.core.backend import create_engine, engine_import_error

        engine = create_engine()
        say(f"backend     : {engine.backend}")
        if engine_import_error:
            say(f"              C++ import error: {engine_import_error}")
    except Exception as exc:  # noqa: BLE001
        say(f"backend     : FAILED ({exc})")

    try:
        import os

        from srt_suite.core.long_media import free_ram_gb, recommended_whisper_profile

        free = free_ram_gb()
        say(f"cpu         : {os.cpu_count() or '?'} core(s)")
        say(f"ram free    : {free:.1f} GB" if free is not None else "ram free    : unknown")
        say(f"suggested   : {recommended_whisper_profile()}")
        say("long media  : streaming windows + resume + incremental SRT")
    except Exception as exc:  # noqa: BLE001
        say(f"machine     : probe failed ({exc})")

    say("=" * 60)

    try:
        target = (
            Path(sys.executable).resolve().parent
            if getattr(sys, "frozen", False)
            else Path.cwd()
        )
        out = target / "srt-suite-check.txt"
        out.write_text(NEWLINE.join(lines) + NEWLINE, encoding="utf-8")
        print(f"report written to: {out}", flush=True)
    except OSError:
        pass
    return 0


def _window_icon():
    """Load the bundled icon, if any (works in dev and in a frozen build)."""
    from pathlib import Path

    from PyQt6.QtGui import QIcon

    bases = [Path(__file__).resolve().parent.parent.parent / "assets"]
    if getattr(sys, "frozen", False):
        bases.insert(0, Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)))
        bases.insert(1, Path(sys.executable).resolve().parent)
    for base in bases:
        for name in ("srt-suite.ico", "srt-suite.png"):
            candidate = base / name
            if candidate.is_file():
                return QIcon(str(candidate))
    return QIcon()


def main() -> None:
    if "--check" in sys.argv or "--selfcheck" in sys.argv:
        raise SystemExit(diagnostics())

    from PyQt6.QtWidgets import QApplication

    from srt_suite.gui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("SRT Suite")
    icon = _window_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)

    window = MainWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
