from __future__ import annotations

from PyQt6.QtCore import pyqtSlot
from PyQt6.QtWidgets import (
    QMainWindow,
    QPlainTextEdit,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.backend import create_engine, engine_import_error
from ..core.workers import TranscriptionWorker, TranslationWorker
from .tabs.settings_tab import SettingsTab
from .tabs.transcription_tab import TranscriptionTab
from .tabs.translation_tab import TranslationTab


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()

        self.setWindowTitle("SRT Suite")
        self.resize(1150, 760)

        self.engine = create_engine()

        self._transcription_worker = None
        self._translation_worker = None

        self.tabs = QTabWidget()

        self.transcription_tab = TranscriptionTab()
        self.translation_tab = TranslationTab()
        self.settings_tab = SettingsTab()

        self.tabs.addTab(self.transcription_tab, "1) Video Transcription")
        self.tabs.addTab(self.translation_tab, "2) Subtitle Translation")
        self.tabs.addTab(self.settings_tab, "3) API Settings")

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(10000)

        central = QWidget()
        layout = QVBoxLayout(central)

        layout.addWidget(self.tabs, 3)
        layout.addWidget(self.log_view, 1)

        self.setCentralWidget(central)

        self.transcription_tab.start_requested.connect(self.on_start_transcription)
        self.transcription_tab.stop_requested.connect(self.on_stop_transcription)
        self.transcription_tab.log_requested.connect(self.append_log)
        self.translation_tab.start_requested.connect(self.on_start_translation)
        self.translation_tab.stop_requested.connect(self.on_stop_translation)
        self.settings_tab.provider_config_changed.connect(
            self.translation_tab.apply_provider_config
        )

        self.translation_tab.apply_provider_config(
            self.settings_tab.build_config()
        )

        status = f"Backend: {self.engine.backend}"
        if engine_import_error:
            status += f" (C++ backend unavailable: {engine_import_error})"
        self.statusBar().showMessage(status)

    def append_log(self, message: str):
        self.log_view.appendPlainText(message)

    @pyqtSlot(list, object, str)
    def on_start_transcription(self, files, profile, language):
        if self._transcription_worker and self._transcription_worker.isRunning():
            self.append_log("Transcription worker already running.")
            return

        self.append_log(
            f"Starting real transcription: {len(files)} files | "
            f"language={language} | profile={getattr(profile, 'tier', 'unknown')}"
        )

        self._transcription_worker = TranscriptionWorker(
            files,
            profile,
            language
        )

        self._transcription_worker.log.connect(self.append_log)

        self._transcription_worker.progress.connect(
            lambda path, value: self.statusBar().showMessage(
                f"Transcribing: {path} [{value:.0f}%]"
            )
        )

        self._transcription_worker.done.connect(
            lambda: self.statusBar().showMessage("Transcription batch finished")
        )

        self._transcription_worker.done.connect(
            lambda: self.transcription_tab.set_running(False)
        )

        self.transcription_tab.set_running(True)
        self._transcription_worker.start()

    @pyqtSlot()
    def on_stop_transcription(self):
        """Ask the running worker to stop."""
        if not (self._transcription_worker and self._transcription_worker.isRunning()):
            self.transcription_tab.set_running(False)
            return
        self.append_log("Stop requested - cancelling ...")
        self._transcription_worker.stop()
        self.statusBar().showMessage("Stopping transcription ...")

    @pyqtSlot(list, str, str, object)
    def on_start_translation(self, files, source_language, target_language, provider_config):
        if self._translation_worker and self._translation_worker.isRunning():
            self.append_log("Translation worker already running.")
            return

        self.append_log(
            f"Translating {len(files)} SRT files | "
            f"{source_language} -> {target_language} | "
            f"provider={provider_config.provider}"
        )

        self._translation_worker = TranslationWorker(
            files,
            source_language,
            target_language,
            provider_config,
            resume=bool(self.translation_tab.resume_cb.isChecked()),
        )

        self._translation_worker.log.connect(self.append_log)

        self._translation_worker.progress.connect(
            lambda path, value: self.statusBar().showMessage(
                f"Translating: {path} [{value:.0f}%]"
            )
        )

        self._translation_worker.done.connect(
            lambda: self.statusBar().showMessage("Translation batch finished")
        )

        self._translation_worker.done.connect(
            lambda: self.translation_tab.set_running(False)
        )

        self.translation_tab.set_running(True)
        self._translation_worker.start()

    @pyqtSlot()
    def on_stop_translation(self):
        if not (self._translation_worker and self._translation_worker.isRunning()):
            self.translation_tab.set_running(False)
            return
        self.append_log("Stop requested - finishing the current cue ...")
        self._translation_worker.stop()
        self.statusBar().showMessage("Stopping translation ...")

    def closeEvent(self, event):
        """Stop workers cleanly: a running QThread at exit aborts the process."""
        workers = [
            ("transcription", self._transcription_worker),
            ("translation", self._translation_worker),
        ]
        for label, worker in workers:
            if worker is None:
                continue
            worker.stop()
            if worker.isRunning():
                if not worker.wait(15000):
                    self.append_log(
                        f"{label} worker did not stop in time - terminating it"
                    )
                    try:
                        worker.terminate()
                    except Exception:  # noqa: BLE001
                        pass
                    worker.wait(3000)
        event.accept()