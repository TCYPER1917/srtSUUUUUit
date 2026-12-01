#pragma once

#include <atomic>
#include <condition_variable>
#include <functional>
#include <mutex>
#include <queue>
#include <string>
#include <thread>
#include <vector>

namespace srt_suite {

struct HardwareProfile {
    std::string tier = "light";
    std::string model = "tiny";
    std::string device = "cpu";
    int cpp_thread_count = 2;
    std::size_t buffer_size = 16 * 1024 * 1024;
};

struct JobEvent {
    std::string job_id;
    std::string file_path;
    std::string state;
    double progress = 0.0;
    std::string message;
};

class Engine {
public:
    Engine();
    ~Engine();

    void set_profile(const HardwareProfile& profile);
    std::string enqueue_transcription(
        const std::vector<std::string>& files,
        const std::string& language
    );

    std::vector<JobEvent> poll_events();
    int active_jobs() const;
    void cancel_all();

private:
    void worker_loop();
    void run_transcription_job(
        const std::string& job_id,
        const std::string& file_path,
        const std::string& language
    );

    void push_event(
        const std::string& job_id,
        const std::string& file_path,
        const std::string& state,
        double progress,
        const std::string& message
    );

    std::vector<std::thread> workers_;
    std::queue<std::function<void()>> tasks_;
    std::queue<JobEvent> events_;

    mutable std::mutex mutex_;
    std::condition_variable cv_;

    std::atomic<int> active_jobs_{0};
    std::atomic<bool> cancel_requested_{false};
    std::atomic<bool> shutdown_{false};
    std::atomic<long> job_counter_{0};

    HardwareProfile profile_;
};

} // namespace srt_suite