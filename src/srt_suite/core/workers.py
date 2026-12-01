from __future__ import annotations

from PyQt6.QtCore import QThread, pyqtSignal

from .translation import translate_srt_file
from .transcription import transcribe_videos_to_srt


class TranscriptionWorker(QThread):
    log = pyqtSignal(str)
    progress = pyqtSignal(str, float)
    done = pyqtSignal()

    def __init__(
        self,
        files: list[str],
        profile,
        language: str,
        parent=None
    ):
        super().__init__(parent)

        self.files = files
        self.profile = profile
        self.language = language
        self._active = True

    def should_stop(self) -> bool:
        return not self._active

    def run(self):
        import time

        total = max(1, len(self.files))

        model = getattr(self.profile, "model", "unknown")
        self.log.emit(
            f"Transcription started: {len(self.files)} files | "
            f"engine=faster_whisper | model={model} | language={self.language}"
        )

        started = time.time()
        try:
            results = transcribe_videos_to_srt(
                self.files,
                self.profile,
                self.language,
                log=self.log.emit,
                should_stop=self.should_stop,
                progress=lambda path, percent: self.progress.emit(str(path), float(percent)),
            )
        except Exception as exc:  # noqa: BLE001
            self.log.emit(f"Failed: {exc}")
            self.log.emit("Transcription worker finished")
            self.done.emit()
            return

        for index, (video, output, error) in enumerate(results, start=1):
            if error or output is None:
                self.log.emit(f"Failed: {video} :: {error}")
            else:
                self.log.emit(f"Created: {output}")
            self.progress.emit(str(video), (index / total) * 100.0)

        if not self._active:
            self.log.emit("Transcription stopped by user")
        elif results and any(error is None for _v, _o, error in results):
            self.log.emit(f"Done in {time.time() - started:.0f}s")

        self.log.emit("Transcription worker finished")
        self.done.emit()

    def stop(self):
        self._active = False


class TranslationWorker(QThread):
    log = pyqtSignal(str)
    progress = pyqtSignal(str, float)
    done = pyqtSignal()

    def __init__(
        self,
        files: list[str],
        source_language: str,
        target_language: str,
        provider_config,
        resume: bool = True,
        parent=None
    ):
        super().__init__(parent)

        self.files = files
        self.source_language = source_language
        self.target_language = target_language
        self.provider_config = provider_config
        self.resume = resume
        self._active = True

    def run(self):
        total = max(1, len(self.files))

        self.log.emit(
            f"Translation worker started: {len(self.files)} files | "
            f"{self.source_language} -> {self.target_language} | "
            f"provider={self.provider_config.provider}"
            + (", resume on" if self.resume else ", resume off")
        )

        for index, file_path in enumerate(self.files, start=1):
            if not self._active:
                self.log.emit("Translation stopped by user")
                break

            base = (index - 1) / total * 100.0
            span = 100.0 / total

            def on_progress(fraction, _path=file_path, _base=base, _span=span):
                self.progress.emit(str(_path), _base + max(0.0, min(1.0, fraction)) * _span)

            try:
                output_path = translate_srt_file(
                    file_path,
                    self.source_language,
                    self.target_language,
                    self.provider_config,
                    log=self.log.emit,
                    progress=on_progress,
                    should_stop=lambda: not self._active,
                    resume=self.resume,
                )
                self.log.emit(f"Translated: {file_path} -> {output_path}")

            except Exception as exc:
                self.log.emit(f"Failed: {file_path} :: {exc}")

            self.progress.emit(file_path, index / total * 100.0)

        self.log.emit("Translation worker finished")
        self.done.emit()

    def stop(self):
        self._active = False
