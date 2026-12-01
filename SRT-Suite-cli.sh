#!/usr/bin/env bash
# ===================================================================
#  SRT Suite — نسخة الطرفية (بدون واجهة رسومية)  |  Linux / macOS
#  تسألك عن المسار والنموذج واللغة ثم تستخرج ملفات SRT.
# ===================================================================
set -u

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE" || exit 1

PY="$HERE/venv/bin/python"
[ -x "$PY" ] || PY="$HERE/.venv/bin/python"
[ -x "$PY" ] || PY="$HERE/venv/Scripts/python.exe"   # Git Bash على ويندوز
[ -x "$PY" ] || PY="$HERE/.venv/Scripts/python.exe"
[ -x "$PY" ] || PY="$(command -v python3 || command -v python || true)"

if [ -z "${PY:-}" ] || [ ! -x "$PY" ]; then
    echo "[!] No Python interpreter found. Create the environment once:"
    echo "        python3 -m venv venv"
    echo '        venv/bin/python -m pip install -e ".[offline]"'
    exit 1
fi

export PYTHONIOENCODING=utf-8
exec "$PY" "$HERE/tools/transcribe_cli.py" "$@"
