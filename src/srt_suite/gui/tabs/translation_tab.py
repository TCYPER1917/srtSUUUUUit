from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...core.file_crawler import crawl_media

LANGUAGES = [
    "en",
    "fr",
    "ar",
    "de",
    "es",
    "it",
    "tr",
    "ru",
    "zh",
    "ja",
    "ko",
    "pt",
]

SRT_FILTER = "Subtitles (*.srt);;All files (*)"


class TranslationTab(QWidget):
    start_requested = pyqtSignal(list, str, str, object)
    stop_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)

        self.provider_config = None

        layout = QVBoxLayout(self)
        form = QFormLayout()

        path_row = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("Select .srt file or root directory")

        file_button = QPushButton("File")
        folder_button = QPushButton("Folder")

        file_button.clicked.connect(self._pick_file)
        folder_button.clicked.connect(self._pick_folder)

        path_row.addWidget(self.path_edit)
        path_row.addWidget(file_button)
        path_row.addWidget(folder_button)

        self.source_language_combo = QComboBox()
        self.source_language_combo.addItems(LANGUAGES)
        self.source_language_combo.setCurrentText("en")

        self.target_language_combo = QComboBox()
        self.target_language_combo.addItems(LANGUAGES)
        self.target_language_combo.setCurrentText("ar")

        form.addRow("Target", path_row)
        form.addRow("From language", self.source_language_combo)
        form.addRow("To language", self.target_language_combo)

        self.resume_cb = QCheckBox(
            "Resume unfinished files (keep going after a crash or Stop)"
        )
        self.resume_cb.setChecked(True)
        form.addRow("", self.resume_cb)

        hint = QLabel(
            "Long files are translated cue by cue and written as they go, so a "
            "2-hour subtitle never sits in memory and a failure keeps the "
            "source line instead of breaking the file."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #555;")
        form.addRow("", hint)

        layout.addLayout(form)

        buttons = QHBoxLayout()
        self.start_button = QPushButton("Start Translation")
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

    def set_running(self, running: bool):
        self.start_button.setEnabled(not running)
        self.start_button.setText("Start Translation")
        self.stop_button.setEnabled(running)

    def _on_stop(self):
        self.stop_button.setEnabled(False)
        self.start_button.setText("Stopping ...")
        self.stop_requested.emit()

    def apply_provider_config(self, provider_config):
        self.provider_config = provider_config

    def _pick_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select SRT file",
            "",
            SRT_FILTER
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

    def _on_start(self):
        root = self.path_edit.text().strip()

        if not root:
            QMessageBox.warning(
                self,
                "Missing input",
                "Choose an SRT file or directory first."
            )
            return

        files = crawl_media(root, kind="subtitle")

        if not files:
            QMessageBox.warning(
                self,
                "No subtitles found",
                "No .srt files found in the selected path."
            )
            return

        if self.provider_config is None:
            QMessageBox.warning(
                self,
                "Missing provider",
                "Configure API provider in Tab 3 first."
            )
            return

        source_language = self.source_language_combo.currentText()
        target_language = self.target_language_combo.currentText()

        self.start_requested.emit(
            files,
            source_language,
            target_language,
            self.provider_config
        )