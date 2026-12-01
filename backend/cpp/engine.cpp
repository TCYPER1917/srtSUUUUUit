#include "engine.hpp"

#include <algorithm>
#include <chrono>
#include <sstream>

namespace srt_suite {

Engine::Engine() {
    profile_ = HardwareProfile{};

    unsigned int hw = std::thread::hardware_concurrency();
    if (hw == 0) hw = 2;

    unsigned int pool_size = std::min(hw, 4u);

    workers_.reserve(pool_size);
    for (unsigned int i = 0; i < pool_size; ++i) {
        workers_.emplace_back(&Engine::worker_loop, this);
    }
}

Engine::~Engine() {
    cancel_requested_ = true;

    {
        std::lock_guard<std::mutex> lock(mutex_);
        shutdown_ = true;
    }

    cv_.notify_all();

    for (auto& worker : workers_) {
        if (worker.joinable()) {
            worker.join();
        }
    }
}

void Engine::set_profile(const HardwareProfile& profile) {
    std::lock_guard<std::mutex> lock(mutex_);
    profile_ = profile;
}

std::string Engine::enqueue_transcription(
    const std::vector<std::string>& files,
    const std::string& language
) {
    std::string batch_id = "batch-" + std::to_string(++job_counter_);

    for (const auto& file_path : files) {
        std::string job_id = "job-" + std::to_string(++job_counter_);

        ++active_jobs_;

        {
            std::lock_guard<std::mutex> lock(mutex_);
            tasks_.push([this, job_id, file_path, language]() {
                this->run_transcription_job(job_id, file_path, language);
            });
        }

        cv_.notify_one();
    }

    return batch_id;
}

std::vector<JobEvent> Engine::poll_events() {
    std::lock_guard<std::mutex> lock(mutex_);

    std::vector<JobEvent> out;
    while (!events_.empty()) {
        out.push_back(events_.front());
        events_.pop();
    }

    return out;
}

int Engine::active_jobs() const {
    return active_jobs_.load();
}

void Engine::cancel_all() {
    cancel_requested_ = true;
}

void Engine::worker_loop() {
    while (true) {
        std::function<void()> task;

        {
            std::unique_lock<std::mutex> lock(mutex_);

            cv_.wait(lock, [this]() {
                return shutdown_.load() || !tasks_.empty();
            });

            if (shutdown_.load() && tasks_.empty()) {
                return;
            }

            task = std::move(tasks_.front());
            tasks_.pop();
        }

        task();
    }
}

void Engine::run_transcription_job(
    const std::string& job_id,
    const std::string& file_path,
    const std::string& language
) {
    if (cancel_requested_.load()) {
        push_event(job_id, file_path, "Cancelled", 0.0, "Cancelled before start");
        --active_jobs_;
        return;
    }

    push_event(job_id, file_path, "Running", 0.0, "Started language=" + language);

    // Simulation - replace with real transcription if needed
    for (int progress = 0; progress <= 100; progress += 10) {
        if (cancel_requested_.load()) {
            push_event(job_id, file_path, "Cancelled", double(progress), "Cancelled by user");
            --active_jobs_;
            return;
        }

        std::this_thread::sleep_for(std::chrono::milliseconds(80));
        push_event(
            job_id,
            file_path,
            "Running",
            double(progress),
            "C++ worker processing"
        );
    }

    push_event(job_id, file_path, "Done", 100.0, "Transcription completed");
    --active_jobs_;
}

void Engine::push_event(
    const std::string& job_id,
    const std::string& file_path,
    const std::string& state,
    double progress,
    const std::string& message
) {
    JobEvent event{job_id, file_path, state, progress, message};

    std::lock_guard<std::mutex> lock(mutex_);
    events_.push(event);
}

} // namespace srt_suite