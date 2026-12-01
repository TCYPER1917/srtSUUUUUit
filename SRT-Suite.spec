# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for SRT Suite.

Build with:

    build_exe.bat                 (or)
    venv\\Scripts\\python.exe -m PyInstaller --noconfirm SRT-Suite.spec

Output: dist\\SRT-Suite\\SRT-Suite.exe  (folder build = fast start)

Transcription runs entirely on Faster-Whisper (CPU, int8). The heavy torch /
transformers stack is not bundled and not used.
"""

from PyInstaller.utils.hooks import collect_all, collect_submodules

APP_NAME = "SRT-Suite"

# --- data files that must exist as real files on disk -----------------
datas = [
    ("assets/srt-suite.png", "."),
    ("assets/srt-suite.ico", "."),
]

binaries = []
hiddenimports = []

# Packages whose binaries / data files PyInstaller cannot guess on its own.
for package in (
    "faster_whisper",
    "ctranslate2",
    "av",
    "tokenizers",
    "huggingface_hub",
    "argostranslate",
    "sentencepiece",
    "onnxruntime",
    "deep_translator",
    "keyring",
):
    try:
        pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
    except Exception as exc:  # package not installed - the app degrades gracefully
        print(f"[spec] skipping {package}: {exc}")
        continue
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

# keyring loads its OS backend lazily
try:
    hiddenimports += collect_submodules("keyring.backends")
except Exception:
    pass

# our own package: every module must be present (GUI tabs, core)
hiddenimports += collect_submodules("srt_suite")
hiddenimports += ["srt_suite._backend"]

excludes = [
    # Faster-Whisper only: no torch / transformers stack in the bundle
    "torch",
    "torchaudio",
    "torchvision",
    "transformers",
    "accelerate",
    "librosa",
    "numba",
    "llvmlite",
    "stanza",
    # optional Gemini SDK: providers.py falls back to plain HTTPS
    "google.generativeai",
    "grpc",
    "grpcio",
    # unused GUI / science stacks
    "tkinter",
    "PyQt5",
    "PySide2",
    "PySide6",
    "matplotlib",
    "scipy",
    "pandas",
    "IPython",
    "pytest",
    "notebook",
    "sympy",
    "PyInstaller",
]

a = Analysis(
    ["src/srt_suite/main.py"],
    pathex=["src"],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon="assets/srt-suite.ico",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APP_NAME,
)
