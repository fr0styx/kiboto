"""Unused images are removed four at a time: the counts are the same whatever order they finish in,
an image others were built on goes after them, and a stop still ends the job between images."""

import threading
from unittest.mock import patch

from backend.services import docker_cleanup as dc
from tests.test_prune_progress import FakeDocker, _wait


class Counting(FakeDocker):
    """Records how many removals run at the same time; some are refused (in use) or fail."""

    def __init__(self, n=10):
        super().__init__()
        self.images = [{"Id": f"sha256:i{k}", "RepoTags": [f"img:{k}"], "Created": k, "Size": 10} for k in range(n)]
        self.containers = []
        self.now = self.most = self.calls = 0
        self.lock = threading.Lock()
        self.all_in = threading.Barrier(dc.PRUNE_WORKERS, timeout=5)

    def __call__(self, method, path, *a, **k):
        if method != "DELETE":
            return super().__call__(method, path, *a, **k)
        with self.lock:
            self.now += 1
            self.most = max(self.most, self.now)
            self.calls += 1
            first = self.calls <= dc.PRUNE_WORKERS
        try:
            if first:
                self.all_in.wait()  # the first ones meet: they run together
            if path.endswith("%3Ai3"):
                return 409, {"message": "image is being used by a running container"}
            if path.endswith("%3Ai4"):
                return 500, {"message": "driver failed"}
            return super().__call__(method, path, *a, **k)
        finally:
            with self.lock:
                self.now -= 1


def test_images_are_removed_four_at_a_time_and_counted_once_each():
    fake = Counting()
    with patch.object(dc, "_docker_request", fake), patch.object(dc, "add_event"):
        job, _ = dc.start_prune_job(all_images=True, prune_networks=False, prune_build_cache=False)
        job = _wait(job["id"])
    assert fake.most == dc.PRUNE_WORKERS
    assert job["images_total"] == 10 and job["images_done"] == 10
    assert job["counts"]["images"] == 8  # one in use and one refused stay, as before
    assert job["state"] == "done" and job["percent"] == 100
    assert job["steps"][0]["detail"] == "8 removed"


def test_an_image_others_were_built_on_goes_after_them():
    fake = FakeDocker()
    fake.containers = []
    fake.images = [
        {"Id": "sha256:base", "RepoTags": ["base:1"], "Created": 30, "Size": 5},
        {"Id": "sha256:child", "RepoTags": ["child:1"], "Created": 10, "ParentId": "sha256:base", "Size": 5},
    ]
    with patch.object(dc, "_docker_request", fake), patch.object(dc, "add_event"):
        job, _ = dc.start_prune_job(all_images=True, prune_networks=False, prune_build_cache=False)
        _wait(job["id"])
    assert fake.deleted == ["sha256:child", "sha256:base"]


def test_a_stop_before_an_image_leaves_it():
    job = {
        "_cancel": True,
        "counts": {"images": 0},
        "images_done": 0,
        "images_total": 2,
        "steps": [],
        "state": "running",
    }
    job.update(freed_bytes=0)
    calls = []
    with patch.object(dc, "_docker_request", lambda *a, **k: calls.append(a) or (200, [])):
        dc._remove_images(job, [{"Id": "sha256:a"}, {"Id": "sha256:b", "ParentId": ""}])
    assert calls == [] and job["images_done"] == 0


def test_the_message_names_each_image_as_it_starts():
    fake = FakeDocker(slow=0.01)
    seen = []
    real = dc._update

    def update(job, **kw):
        if "message" in kw:
            seen.append(kw["message"])
        real(job, **kw)

    with patch.object(dc, "_docker_request", fake), patch.object(dc, "add_event"), patch.object(dc, "_update", update):
        job, _ = dc.start_prune_job(all_images=True, prune_networks=False, prune_build_cache=False)
        _wait(job["id"])
    numbered = sorted(m for m in seen if m.startswith("Removing image"))
    assert [m.split(":")[0] for m in numbered] == [
        "Removing image 1 of 3",
        "Removing image 2 of 3",
        "Removing image 3 of 3",
    ]
