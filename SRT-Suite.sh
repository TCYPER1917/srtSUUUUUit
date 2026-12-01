#!/usr/bin/env bash
# ===================================================================
#  SRT Suite launcher for Linux / macOS
#  Runs the app from the project virtual environment, without keeping
#  the terminal attached. Errors go to srt-suite.log.
#
#  Usage:
#      ./SRT-Suite.sh                 open the app
#      ./SRT-Suite.sh --check         print the environment report
#      ./SRT-Suite.sh path/to/file    open the app and pass arguments
# ===================================================================
set -u

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE" || exit 1

find_python() {
    local candidate
    # bin/ on Linux/macOS, Scripts/ when run from Git Bash on Windows.
    for candidate in "$HERE/venv/bin/python" "$HERE/.venv/bin/python"                      "$HERE/venv/Scripts/python.exe" "$HERE/.venv/Scripts/python.exe"; do
        if [ -x "$candidate" ]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    for candidate in python3 python; do
        if command -v "$candidate" >/dev/null 2>&1; then
            command -v "$candidate"
            return 0
        fi
    done
    return 1
}

PY="$(find_python)" || {
    echo
    echo "[!] No Python interpreter found (no venv/bin/python and no python3)."
    echo "    Install Python 3.10+ and create the environment once:"
    echo "        python3 -m venv venv"
    echo '        venv/bin/python -m pip install -e ".[offline]"'
    echo
    exit 1
}

# Make the app importable even when the package was never pip-installed.
if [ -d "$HERE/src/srt_suite" ]; then
    export PYTHONPATH="$HERE/src${PYTHONPATH:+:$PYTHONPATH}"
fi

# Qt needs the xcb platform plugin on a normal desktop session.
export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-xcb}"

# Arguments such as --check are meant to be read in the terminal.
if [ "$#" -gt 0 ]; then
    exec "$PY" -m srt_suite.main "$@"
fi

LOG="$HERE/srt-suite.log"
if [ -f "$LOG" ] && [ "$(wc -c <"$LOG" 2>/dev/null || echo 0)" -gt 2000000 ]; then
    : >"$LOG"  # keep the log from growing forever
fi

nohup "$PY" -m srt_suite.main >>"$LOG" 2>&1 &
PID=$!

sleep 1.5
if ! kill -0 "$PID" 2>/dev/null; then
    echo
    echo "[!] SRT Suite exited right after starting. Last lines of $LOG:"
    echo "-------------------------------------------------------------"
    tail -n 25 "$LOG" 2>/dev/null
    echo "-------------------------------------------------------------"
    echo "Run ./SRT-Suite-debug.sh to see the full traceback."
    echo
    exit 1
fi

echo "SRT Suite started (pid $PID). Log: $LOG"
exit 0
