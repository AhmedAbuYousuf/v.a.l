"""The download worker process (real separate process, fake download)."""
import threading
import time

from val.app.workers import DownloadWorker
from val.modules.downloader.engine import Job, JobState
from val.modules.downloader.options import DownloadOptions


def make_job(url="https://x", title="A"):
    return Job(url=url, title=title, options=DownloadOptions(output_dir="/tmp/out"), entries=[{"index": 1, "title": "t"}])


def test_job_runs_in_worker_and_progress_is_mirrored():
    logs = []
    w = DownloadWorker(logs.append, runner="tests.fake_runner:run_job", transcriber=None)
    try:
        job = make_job()
        seen = []
        t = threading.Thread(target=w.run, args=(job,))
        t.start()
        while t.is_alive():
            seen.append(job.fraction)
            time.sleep(0.05)
        assert job.state == JobState.DONE and job.files == ["/out/A.mp4"]
        assert any(0 < (f or 0) < 1 for f in seen)           # progress arrived while running
        assert "done A" in logs
        assert w.alive                                        # worker stays up for the next job
        job2 = make_job(title="B")
        w.run(job2)
        assert job2.state == JobState.DONE
    finally:
        w.stop()


def test_cancel_reaches_the_worker():
    w = DownloadWorker(lambda l: None, runner="tests.fake_runner:run_job", transcriber=None)
    try:
        job = make_job(url="https://slow")
        threading.Timer(1.5, lambda: w.cancel(job.id)).start()
        t0 = time.time()
        w.run(job)
        assert job.state == JobState.CANCELLED and time.time() - t0 < 6
    finally:
        w.stop()


def test_crashed_worker_fails_job_and_restarts():
    w = DownloadWorker(lambda l: None, runner="tests.fake_runner:run_job", transcriber=None)
    try:
        job = make_job(url="https://crash")
        w.run(job)
        assert job.state == JobState.FAILED and "stopped unexpectedly" in job.error
        job2 = make_job(title="after")
        w.run(job2)
        assert job2.state == JobState.DONE
    finally:
        w.stop()
