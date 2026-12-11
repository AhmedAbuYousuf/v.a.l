"""A stand-in for engine.run_job, used to test the download worker process without yt-dlp."""
import time


def run_job(job, on_change, on_log, transcriber=None):
    from val.modules.downloader.engine import JobState
    job.state = JobState.RUNNING
    for i in range(1, 21):
        if job.cancelled:
            job.state, job.detail = JobState.CANCELLED, "Cancelled"
            on_change(job)
            return
        job.fraction = i / 20
        job.detail = f"step {i}"
        on_change(job)
        time.sleep(0.05 if "slow" not in job.url else 0.3)
    if "crash" in job.url:
        import os
        os._exit(3)                       # simulate the worker dying
    job.files = [f"/out/{job.title}.mp4"]
    job.state, job.detail = JobState.DONE, "Saved"
    on_log(f"done {job.title}")
