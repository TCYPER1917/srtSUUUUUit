from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from types import SimpleNamespace


@dataclass
class Profile:
    tier: str
    model: str
    device: str
    cpp_thread_count: int
    buffer_size: int


class EngineBase:
    backend = "base"

    def set_profile(self, profile: Profile):
        raise NotImplementedError

    def enqueue_transcription(self, files: list[str], language: str):
        raise NotImplementedError

    def poll_events(self):
        raise NotImplementedError

    def active_jobs(self) -> int:
        raise NotImplementedError

    def cancel_all(self):
        raise NotImplementedError


engine_import_error: str = ""


try:
    from srt_suite._backend import Engine as _CppEngine
    from srt_suite._backend import HardwareProfile as _CppHardwareProfile

    class CppEngineAdapter(EngineBase):
        backend = "cpp/pybind11"

        def __init__(self):
            self._engine = _CppEngine()

        def set_profile(self, profile: Profile):
            cpp_profile = _CppHardwareProfile()
            cpp_profile.tier = profile.tier
            cpp_profile.model = profile.model
            cpp_profile.device = profile.device
            cpp_profile.cpp_thread_count = int(profile.cpp_thread_count)
            cpp_profile.buffer_size = int(profile.buffer_size)

            self._engine.set_profile(cpp_profile)

        def enqueue_transcription(self, files: list[str], language: str):
            return self._engine.enqueue_transcription(files, language)

        def poll_events(self):
            return self._engine.poll_events()

        def active_jobs(self) -> int:
            return int(self._engine.active_jobs())

        def cancel_all(self):
            self._engine.cancel_all()

    def create_engine() -> EngineBase:
        return CppEngineAdapter()

except Exception as _exc:  # noqa: BLE001 - fallback engine is intentional
    import traceback

    engine_import_error = f"{type(_exc).__name__}: {_exc}"
    if __debug__:
        traceback.print_exc()

    class MockEngine(EngineBase):
        """
        Fallback engine for development before compiling C++ backend.
        """
        backend = "python-mock"

        def __init__(self):
            self._lock = threading.Lock()
            self._events = []
            self._active = 0
            self._cancel = False
            self._profile = None
            self._counter = 0

        def set_profile(self, profile: Profile):
            self._profile = profile

        def enqueue_transcription(self, files: list[str], language: str):
            for file_path in files:
                with self._lock:
                    self._counter += 1
                    job_id = f"job-{self._counter}"
                    self._active += 1

                threading.Thread(
                    target=self._run,
                    args=(job_id, file_path, language),
                    daemon=True
                ).start()

            return f"batch-{len(files)}"

        def poll_events(self):
            with self._lock:
                out = self._events[:]
                self._events.clear()
            return out

        def active_jobs(self) -> int:
            with self._lock:
                return self._active

        def cancel_all(self):
            self._cancel = True

        def _push(self, job_id, file_path, state, progress, message):
            with self._lock:
                self._events.append(
                    SimpleNamespace(
                        job_id=job_id,
                        file_path=file_path,
                        state=state,
                        progress=float(progress),
                        message=message
                    )
                )

        def _run(self, job_id, file_path, language):
            try:
                if self._cancel:
                    self._push(job_id, file_path, "Cancelled", 0.0, "Cancelled before start")
                    return

                self._push(job_id, file_path, "Running", 0.0, f"Started language={language}")

                for progress in range(0, 101, 20):
                    if self._cancel:
                        self._push(job_id, file_path, "Cancelled", float(progress), "Cancelled")
                        return

                    time.sleep(0.08)
                    self._push(job_id, file_path, "Running", float(progress), "Mock inference")

                self._push(job_id, file_path, "Done", 100.0, "Mock transcription complete")

            finally:
                with self._lock:
                    self._active -= 1

    def create_engine() -> EngineBase:
        return MockEngine()