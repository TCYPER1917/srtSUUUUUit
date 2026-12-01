from setuptools import find_packages, setup
from pybind11.setup_helpers import Pybind11Extension, build_ext

ext_modules = [
    Pybind11Extension(
        "srt_suite._backend",
        sources=[
            "backend/cpp/engine.cpp",
            "backend/cpp/bindings.cpp",
        ],
        include_dirs=[
            "backend/cpp",
        ],
        cxx_std=17,
    ),
]

setup(
    name="srt-suite",
    version="1.1.0",
    package_dir={"": "src"},
    packages=find_packages("src"),
    ext_modules=ext_modules,
    cmdclass={"build_ext": build_ext},
    entry_points={
        "console_scripts": ["srt-suite=srt_suite.main:main"],
    },
    install_requires=[
        "PyQt6>=6.6",
        "requests>=2.31",
        "deep-translator>=1.11.4",
        "google-generativeai>=0.8.0",
        "faster-whisper>=1.0.0",
        "keyring>=25.0.0",
    ],
    python_requires=">=3.10",
)