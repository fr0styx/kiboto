"""B11: a copy on the replica comes back to this machine as a new folder beside the source, never
over it or anything else; the source and the replica stay as they are."""

import os
from types import SimpleNamespace

import pytest

from backend.services import replication_engine as re_

TAG = "kiboto-repl-abcd1234-"
JOB = {
    "id": "abcd1234-0000",
    "name": "Photos",
    "source_pool": "tank",
    "source_dataset": "photos",
    "target_type": "remote_ssh",
    "target_host": "backup.lan",
    "target_user": "kiboto",
    "target_pool": "vault",
    "target_dataset": "photos",
}


class Adapter:
    def __init__(self, fs, root="/mnt/tank"):
        self.fs, self.root = fs, root

    def list_pools(self):
        return [
            SimpleNamespace(id="tank", name="tank", fs_type=self.fs),
            SimpleNamespace(id="vault", name="vault", fs_type=self.fs),
        ]

    def get_pool_path(self, pool):
        return self.root if pool == "tank" else "/mnt/vault"


@pytest.fixture
def calls(monkeypatch):
    seen = {"run": [], "pipe": [], "remote": []}
    from backend.services import dir_fds

    monkeypatch.setattr(dir_fds, "child_path", lambda fd, fallback: fallback)  # the same paths on every machine
    monkeypatch.setattr(re_, "_tag", lambda job: TAG)

    def run(argv, timeout=600):
        seen["run"].append(argv)
        if argv[:2] == ["zfs", "get"]:
            return "/mnt/tank/photos.restored-x\n"
        return ""

    monkeypatch.setattr(re_, "_run", run)
    monkeypatch.setattr(re_, "_ok", lambda argv: False)

    def pipe(send, recv, limit=None):
        seen["pipe"].append((send, recv))
        if recv[:2] == ["btrfs", "receive"]:  # the received copy appears in the stage folder
            os.makedirs(os.path.join(recv[-1], send[-1].rsplit("/", 1)[-1]))
        return 10

    monkeypatch.setattr(re_, "_pipe", pipe)

    def side_run(self, argv, timeout=600):
        seen["remote"].append(argv)
        if argv[:2] == ["zfs", "list"]:
            return f"vault/photos@{TAG}20261130-010000\nvault/photos@{TAG}20261201-010000\nvault/photos@other\n"
        if argv[:3] == ["btrfs", "subvolume", "show"]:
            return "Received UUID: abc\nFlags: readonly\n"
        if argv[0] == "ls":
            return f"{TAG}20261130-010000\n{TAG}20261201-010000\n"
        return ""

    monkeypatch.setattr(re_._Side, "run", side_run)
    monkeypatch.setattr(re_, "restored_name", lambda job, now=None: "photos.restored-x")
    return seen


def test_the_replicas_copies_newest_first_only_this_jobs(calls):
    assert re_.copies(JOB, Adapter("zfs")) == [f"{TAG}20261201-010000", f"{TAG}20261130-010000"]
    assert re_.copies(JOB, Adapter("btrfs")) == [f"{TAG}20261201-010000", f"{TAG}20261130-010000"]


def test_zfs_comes_back_as_a_new_dataset_beside_the_source(calls):
    snap = f"{TAG}20261130-010000"
    out = re_.bring_back(JOB, snap, Adapter("zfs"))
    assert out == {"snapshot": snap, "path": "/mnt/tank/photos.restored-x"}
    send, recv = calls["pipe"][0]
    assert send[0] == "ssh" and send[-1] == f"zfs send -- vault/photos@{snap}"
    assert recv == ["zfs", "receive", "-u", *re_.SAFE_RECEIVE, "--", "tank/photos.restored-x"]  # never -F
    assert ["zfs", "mount", "--", "tank/photos.restored-x"] in calls["run"]
    assert not any("destroy" in a for a in calls["run"] + calls["remote"])


def test_btrfs_comes_back_as_a_writable_subvolume_beside_the_source(calls, tmp_path, monkeypatch):
    from backend import held_subvolume

    deleted = []
    monkeypatch.setattr(held_subvolume, "delete_at", lambda fd, name, where: deleted.append(os.path.join(where, name)))
    snap = f"{TAG}20261201-010000"
    out = re_.bring_back(JOB, snap, Adapter("btrfs", str(tmp_path)))
    dest = os.path.join(str(tmp_path), "photos.restored-x")
    assert out["path"] == dest
    send, recv = calls["pipe"][0]
    assert send[-1] == f"btrfs send -- vault/photos/{snap}"  # the other machine's path, as the job names it
    assert recv[:4] == ["btrfs", "receive", "-C", "--"] and "/.kiboto-repl/restore-" in recv[4]
    stage_got = os.path.join(recv[4], snap)
    assert ["btrfs", "subvolume", "snapshot", "--", stage_got, dest] in calls["run"]
    assert deleted == [stage_got]  # by its id, from the stage folder held open (held_subvolume)


def test_a_btrfs_copy_of_a_whole_pool_comes_back_inside_it(calls, tmp_path):
    job = dict(JOB, source_dataset="")
    out = re_.bring_back(job, f"{TAG}20261201-010000", Adapter("btrfs", str(tmp_path)))
    assert out["path"] == os.path.join(str(tmp_path), "photos.restored-x")


def test_a_copy_not_on_the_replica_or_a_taken_name_is_refused(calls, monkeypatch, tmp_path):
    with pytest.raises(ValueError):
        re_.bring_back(JOB, "other", Adapter("zfs"))
    with pytest.raises(ValueError):
        re_.bring_back(JOB, "../../etc", Adapter("zfs"))
    monkeypatch.setattr(re_, "_ok", lambda argv: True)  # the new dataset's name is taken
    with pytest.raises(re_.ReplicationError):
        re_.bring_back(JOB, f"{TAG}20261130-010000", Adapter("zfs"))
    os.makedirs(tmp_path / "photos.restored-x")
    with pytest.raises(re_.ReplicationError):
        re_.bring_back(JOB, f"{TAG}20261130-010000", Adapter("btrfs", str(tmp_path)))
    assert calls["pipe"] == []


def test_the_new_folders_name():
    assert re_.restored_name({"source_dataset": "media/photos"}, now=0).startswith("photos.restored-1970")


def test_the_door_knows_both_operations_and_checks_the_pools(monkeypatch):
    from backend.hardware import pal_storage
    from backend.services import host_door

    assert set(host_door.OPERATIONS["replication.copies"].args) == {"job"}
    assert set(host_door.OPERATIONS["replication.bring_back"].args) == {"job", "snapshot", "remote_id"}
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda *a, **k: Adapter("zfs"))
    with pytest.raises(ValueError):
        re_.copies_here(dict(JOB, source_pool="elsewhere"))
    with pytest.raises(ValueError):
        re_.bring_back_here("not a job", "x")


def test_the_engine_runs_it_in_the_background_and_tells(monkeypatch):
    eng = re_.ReplicationEngine()
    monkeypatch.setattr(eng, "get_job", lambda job_id: dict(JOB) if job_id == JOB["id"] else None)
    told = []
    monkeypatch.setattr(re_, "_finished", lambda alert, title, msg, name, **p: told.append((alert, p)))
    monkeypatch.setattr(re_, "bring_back", lambda job, snap: {"snapshot": snap, "path": "/mnt/tank/photos.restored-x"})
    from backend import runtime

    monkeypatch.setattr(runtime, "without_root", lambda: False)
    with pytest.raises(KeyError):
        eng.bring_back_async("nope", "x")
    assert eng.bring_back_async(JOB["id"], "s1")["status"] == "started"
    eng._running_jobs[f"back-{JOB['id']}"].join(5)
    assert told == [("replication_back", {"path": "/mnt/tank/photos.restored-x"})]


def test_the_routes(monkeypatch, client, auth_headers):
    from backend.api import replication as api

    monkeypatch.setattr(api, "_available", lambda: None)
    eng = re_.get_replication_engine()
    monkeypatch.setattr(
        eng, "list_copies", lambda job_id: ["s2", "s1"] if job_id == "j1" else (_ for _ in ()).throw(KeyError(job_id))
    )
    monkeypatch.setattr(eng, "bring_back_async", lambda job_id, snap: {"status": "started", "job_id": job_id})
    monkeypatch.setattr(
        eng, "get_job", lambda job_id: dict(JOB, id=job_id, target_type="local") if job_id == "j1" else None
    )
    h = auth_headers
    base = "/api/storage/replication/jobs"
    assert client.get(f"{base}/j1/copies", headers=h).json() == {"copies": ["s2", "s1"]}
    assert client.get(f"{base}/zz/copies", headers=h).status_code == 404
    assert client.post(f"{base}/j1/bring-back", json={"snapshot": "s1"}, headers=h).json()["status"] == "started"
    assert client.post(f"{base}/j1/bring-back", json={"snapshot": "a b;rm"}, headers=h).status_code == 422
