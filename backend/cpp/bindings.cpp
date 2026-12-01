#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include "engine.hpp"

namespace py = pybind11;
using namespace srt_suite;

PYBIND11_MODULE(_backend, m) {
    m.doc() = "SRT Suite C++ backend";

    py::class_<HardwareProfile>(m, "HardwareProfile")
        .def(py::init<>())
        .def_readwrite("tier", &HardwareProfile::tier)
        .def_readwrite("model", &HardwareProfile::model)
        .def_readwrite("device", &HardwareProfile::device)
        .def_readwrite("cpp_thread_count", &HardwareProfile::cpp_thread_count)
        .def_readwrite("buffer_size", &HardwareProfile::buffer_size);

    py::class_<JobEvent>(m, "JobEvent")
        .def_readonly("job_id", &JobEvent::job_id)
        .def_readonly("file_path", &JobEvent::file_path)
        .def_readonly("state", &JobEvent::state)
        .def_readonly("progress", &JobEvent::progress)
        .def_readonly("message", &JobEvent::message);

    py::class_<Engine>(m, "Engine")
        .def(py::init<>())
        .def("set_profile", &Engine::set_profile)
        .def("enqueue_transcription", &Engine::enqueue_transcription)
        .def("poll_events", &Engine::poll_events)
        .def("active_jobs", &Engine::active_jobs)
        .def("cancel_all", &Engine::cancel_all);
}