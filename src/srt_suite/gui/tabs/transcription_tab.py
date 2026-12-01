from __future__ import annotations

import os
from dataclasses import dataclass, field, replace

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...core.backend import Profile
from ...core.file_crawler import crawl_media

try:
    from ...core.transcription import LongMediaOptions
except Exception:  # pragma: no cover
    @dataclass
    class LongMediaOptions:  # type: ignore[no-redef]
        window_seconds: float = 300.0
        vad: bool = True
        resume: bool = True
        beam_size: int = 1
        threads: int = 0
        skip_existing: bool = True

from ...core.long_media import free_ram_gb, recommended_whisper_profile


@dataclass
class TranscriptionProfile(Profile):
    long_media: LongMediaOptions = field(default_factory=LongMediaOptions)


PROFILES = {
    "Faster-Whisper | CPU | tiny (weak PC / long videos)": TranscriptionProfile(
        tier="light", model="tiny", device="cpu", cpp_thread_count=2,
        buffer_size=16 * 1024 * 1024,
        long_media=LongMediaOptions(window_seconds=180.0, vad=True, resume=True),
    ),
    "Faster-Whisper | CPU | base": TranscriptionProfile(
        tier="light", model="base", device="cpu", cpp_thread_count=2,
        buffer_size=16 * 1024 * 1024,
        long_media=LongMediaOptions(window_seconds=300.0, vad=True, resume=True),
    ),
}


def _long_media_of(profile) -> LongMediaOptions:
    opts = getattr(profile, "long_media", None)
    if isinstance(opts, LongMediaOptions):
        return opts
    return LongMediaOptions()


def available_ram_gb():
    return free_ram_gb()

LANGUAGES = [
    "auto", "en", "ar", "zh", "de", "fr", "es", "it", "tr", "ru", "ja", "ko", "pt",
]

VIDEO_FILTER = (
    "Video/Audio files (*.mp4 *.mkv *.mov *.avi *.webm *.m4v *.ts *.flv *.mpg *.mpeg *.wmv "
    "*.wav *.mp3 *.m4a *.flac *.ogg *.aac *.wma);;"
    "All files (*)"
)


class TranscriptionTab(QWidget):
    start_requested = pyqtSignal(list, object, str)
    stop_requested = pyqtSignal()
    log_requested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)

        layout = QVBoxLayout(self)

        form = QFormLayout()

        path_row = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("Select a video/audio file or root directory")

        file_button = QPushButton("File")
        folder_button = QPushButton("Folder")

        file_button.clicked.connect(self._pick_file)
        folder_button.clicked.connect(self._pick_folder)

        path_row.addWidget(self.path_edit)
        path_row.addWidget(file_button)
        path_row.addWidget(folder_button)

        self.profile_combo = QComboBox()
        self.profile_combo.addItems(PROFILES.keys())
        self.profile_combo.currentTextChanged.connect(self._on_profile_changed)

        self.language_combo = QComboBox()
        self.language_combo.addItems(LANGUAGES)

        form.addRow("Target", path_row)
        form.addRow("Model / profile", self.profile_combo)
        form.addRow("Spoken language", self.language_combo)

        layout.addLayout(form)

        # Long media / weak machine controls (Faster-Whisper)
        self.long_group = QGroupBox("Long media & weak PC (Faster-Whisper)")
        lform = QFormLayout(self.long_group)

        self.window_spin = QSpinBox()
        self.window_spin.setRange(1, 30)
        self.window_spin.setValue(5)
        self.window_spin.setSuffix(" min")
        self.window_spin.setToolTip(
            "How much audio is processed at once. Memory stays flat: "
            "5 min needs about 19 MB. Lower it on very old machines."
        )

        self.vad_cb = QCheckBox("Skip silence (VAD) - much faster on long files")
        self.vad_cb.setChecked(True)
        self.resume_cb = QCheckBox("Resume interrupted files instead of starting over")
        self.resume_cb.setChecked(True)
        self.skip_cb = QCheckBox("Skip files that already have a .srt")
        self.skip_cb.setChecked(True)

        self.cpu_threads_spin = QSpinBox()
        self.cpu_threads_spin.setRange(0, 16)
        self.cpu_threads_spin.setValue(0)
        self.cpu_threads_spin.setSpecialValueText("auto")
        self.cpu_threads_spin.setToolTip(
            "0 = auto (2 threads on 2-4 core CPUs, 4 on 8+ cores)."
        )

        self.beam_combo = QComboBox()
        self.beam_combo.addItems(["1 - fastest (recommended)", "5 - slower, better"])

        self.machine_label = QLabel("")
        self.machine_label.setWordWrap(True)
        self.machine_label.setStyleSheet("color: #555;")

        lform.addRow("Audio window", self.window_spin)
        lform.addRow("", self.vad_cb)
        lform.addRow("", self.resume_cb)
        lform.addRow("", self.skip_cb)
        lform.addRow("CPU threads", self.cpu_threads_spin)
        lform.addRow("Beam size", self.beam_combo)
        lform.addRow("", self.machine_label)

        layout.addWidget(self.long_group)

        buttons = QHBoxLayout()
        self.start_button = QPushButton("Start Transcription")
        self.start_button.setMinimumHeight(42)
        self.start_button.clicked.connect(self._on_start)

        self.stop_button = QPushButton("Stop")
        self.stop_button.setMinimumHeight(42)
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self._on_stop)

        buttons.addWidget(self.start_button, 3)
        buttons.addWidget(self.stop_button, 1)

        layout.addLayout(buttons)
        layout.addStretch(1)

        self._update_machine_label()
        self._select_recommended_profile()
        self._on_profile_changed(self.profile_combo.currentText())

    def _update_machine_label(self):
        free = available_ram_gb()
        cores = os.cpu_count() or 0
        parts = []
        if cores:
            parts.append(f"{cores} CPU core(s)")
        if free is not None:
            parts.append(f"{free:.1f} GB RAM free")
        if cores and cores <= 2:
            parts.append("tip: use the tiny profile and the tiny audio window")
        self.machine_label.setText("This machine: " + " | ".join(parts) if parts else "")

    def _select_recommended_profile(self):
        """Pick the safest profile for this machine on first open."""
        label = recommended_whisper_profile()
        if label in PROFILES:
            self.profile_combo.setCurrentText(label)

    def set_running(self, running: bool):
        """Called by the main window when a batch starts / ends."""
        self.start_button.setEnabled(not running)
        self.start_button.setText("Start Transcription")
        self.stop_button.setEnabled(running)

    def _on_stop(self):
        self.stop_button.setEnabled(False)
        self.start_button.setText("Stopping ...")
        self.stop_requested.emit()

    def _on_profile_changed(self, text: str):
        profile = PROFILES.get(text)
        if profile:
            lm = _long_media_of(profile)
            self.window_spin.setValue(max(1, int(round(lm.window_seconds / 60.0))))
            self.vad_cb.setChecked(bool(lm.vad))
            self.resume_cb.setChecked(bool(lm.resume))
            self.skip_cb.setChecked(bool(getattr(lm, "skip_existing", True)))
            self.cpu_threads_spin.setValue(int(lm.threads or 0))
            self.beam_combo.setCurrentIndex(0 if int(lm.beam_size) <= 1 else 1)

    def _pick_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select media file",
            "",
            VIDEO_FILTER
        )
        if path:
            self.path_edit.setText(path)

    def _pick_folder(self):
        path = QFileDialog.getExistingDirectory(
            self,
            "Select root directory"
        )
        if path:
            self.path_edit.setText(path)

    def _build_profile(self):
        base = PROFILES[self.profile_combo.currentText()]
        long_media = LongMediaOptions(
            window_seconds=float(self.window_spin.value()) * 60.0,
            vad=self.vad_cb.isChecked(),
            resume=self.resume_cb.isChecked(),
            beam_size=1 if self.beam_combo.currentIndex() == 0 else 5,
            threads=int(self.cpu_threads_spin.value()),
            skip_existing=self.skip_cb.isChecked(),
        )
        return replace(base, long_media=long_media)

    def _on_start(self):
        root = self.path_edit.text().strip()

        if not root:
            QMessageBox.warning(
                self,
                "Missing input",
                "Choose a video/audio file or directory first."
            )
            return

        files = crawl_media(root, kind="video")

        if not files:
            QMessageBox.warning(
                self,
                "No media found",
                "No supported media files found in the selected path."
            )
            return

        profile = self._build_profile()
        language = self.language_combo.currentText()

        self.start_button.setText("Start Transcription")
        self.start_requested.emit(files, profile, language)
