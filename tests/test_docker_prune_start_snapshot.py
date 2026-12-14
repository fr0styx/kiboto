"""start_prune_job's answer is copied before the cleanup thread can change the job (14 Dec race)."""

import threading

from backend.services import docker_cleanup


def test_start_answer_is_taken_before_the_thread_runs(monkeypatch):
    def fake_run(job, opts):
        with docker_cleanup._PRUNE_LOCK:
            job["message"] = "changed by the thread"
            job["added_by_thread"] = 1

    class RunAtOnce:
        def __init__(self, target, args, **kw):
            self.target, self.args = target, args

        def start(self):
            self.target(*self.args)

    monkeypatch.setattr(docker_cleanup, "_run_prune_job", fake_run)
    monkeypatch.setattr(threading, "Thread", RunAtOnce)
    monkeypatch.setattr(docker_cleanup, "_PRUNE_JOBS", {})
    job, started = docker_cleanup.start_prune_job()
    assert started
    assert job["message"] == "Starting…"
    assert "added_by_thread" not in job
