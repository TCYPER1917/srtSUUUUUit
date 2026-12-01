#!/usr/bin/env bash
# ===================================================================
#  SRT Suite launcher for Linux / macOS  (console visible)
#  Use this when the app does not open, or to read the full traceback.
# ===================================================================
set -u

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE" || exit 1

PY="$HERE/venv/bin/python"
[ -x "$PY" ] || PY="$HERE/.venv/bin/python"
# Git Bash on Windows uses Scripts/ instead of bin/.
[ -x "$PY" ] || PY="$HERE/venv/Scripts/python.exe"
[ -x "$PY" ] || PY="$HERE/.venv/Scripts/python.exe"
[ -x "$PY" ] || PY="$(command -v python3 || command -v python || true)"

if [ -z "${PY:-}" ] || [ ! -x "$PY" ]; then
    echo "[!] No Python interpreter found. Create the environment once:"
    echo "        python3 -m venv venv"
    echo '        venv/bin/python -m pip install -e ".[offline]"'
    exit 1
fi

if [ -d "$HERE/src/srt_suite" ]; then
    export PYTHONPATH="$HERE/src${PYTHONPATH:+:$PYTHONPATH}"
fi
export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-xcb}"

echo "Using interpreter: $PY"
echo "---------------------------------------------"
"$PY" -m srt_suite.main "$@"
RC=$?
echo "---------------------------------------------"
echo "Exit code: $RC"
exit "$RC"
