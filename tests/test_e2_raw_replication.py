"""E2: an encrypted ZFS pool replicates raw (zfs send -w), so the replica stays encrypted with the
pool's key; a replica made plain before stays plain (a raw increment can't land on it), and the job
says which. Bringing a raw copy back opens it with the pool's own key when that unlocks by itself
here; otherwise the copy is received and stays locked, and the message says how to open it."""

from types import SimpleNamespace

import pytest

from backend.hardware.pal import pool_encryption, pool_registry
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
    def __init__(self, fs="zfs"):
        self.fs = fs

    def list_pools(self):
        return [SimpleNamespace(id=p, name=p, fs_type=self.fs) for p in ("tank", "vault")]

    def get_pool_path(self, pool):
        return f"/mnt/{pool}"


def _setup(monkeypatch, *, src_enc="aes-256-gcm", tgt_enc="aes-256-gcm", tgt_snaps=(), saved_key=None):
    seen = {"run": [], "pipe": [], "remote": [], "feed": []}
    monkeypatch.setattr(re_, "_tag", lambda job: TAG)
    monkeypatch.setattr(re_, "_stamp", lambda: "20261201-020000")
    monkeypatch.setattr(re_, "restored_name", lambda job, now=None: "photos.restored-x")
    monkeypatch.setattr(pool_registry, "on_luks", lambda pool: False)

    def run(argv, timeout=600, feed=None):
        seen["run"].append(argv)
        if feed is not None:
            seen["feed"].append((argv, feed))
        if argv[:2] == ["zfs", "get"] and "encryption" in argv:
            return src_enc + "\n"
        if argv[:2] == ["zfs", "get"]:
            return "/mnt/tank/photos.restored-x\n"
        if argv[:2] == ["zfs", "list"] and "snapshot" in argv:
            return "".join(f"tank/photos@{s}\n" for s in tgt_snaps)
        if argv[:2] == ["zfs", "list"]:
            return "tank/photos\n"  # no datasets of its own
        return ""

    monkeypatch.setattr(re_, "_run", run)
    monkeypatch.setattr(re_, "_ok", lambda argv: False)  # the brought-back name is free

    def pipe(send, recv, limit=None):
        seen["pipe"].append((send, recv))
        return 10

    monkeypatch.setattr(re_, "_pipe", pipe)

    def side_run(self, argv, timeout=600):
        seen["remote"].append(argv)
        if argv[:2] == ["zfs", "get"] and "encryption" in argv:
            return tgt_enc + "\n"
        if argv[:2] == ["zfs", "list"] and "snapshot" in argv:
            return "".join(f"vault/photos@{s}\n" for s in tgt_snaps)
        if argv[:2] == ["zfs", "list"]:
            return "vault/photos\n" if tgt_snaps else ""
        return ""

    monkeypatch.setattr(re_._Side, "run", side_run)
    monkeypatch.setattr(re_._Side, "ok", lambda self, argv: bool(tgt_snaps), raising=False)
    monkeypatch.setattr(pool_encryption, "has_saved_key", lambda pool: saved_key is not None)

    def unseal(pool, do=None):
        if saved_key == "broken":
            raise RuntimeError("systemd-creds failed")
        return saved_key

    monkeypatch.setattr(pool_encryption, "unseal_key", unseal)
    return seen


INC = {**JOB, "last_snapshot": f"{TAG}20261130-010000"}


def _send(seen):
    return seen["pipe"][0][0]


def test_an_encrypted_pool_starts_an_encrypted_replica(monkeypatch):
    seen = _setup(monkeypatch, tgt_enc="-")
    res = re_.replicate(JOB, Adapter())
    assert _send(seen)[:3] == ["zfs", "send", "-w"]
    assert res["encrypted_copy"] is True and res["plain_copy_of_encrypted"] is False
    assert re_.copy_encryption(res) == "encrypted"


def test_a_plain_pool_sends_as_before(monkeypatch):
    seen = _setup(monkeypatch, src_enc="off")
    res = re_.replicate(JOB, Adapter())
    assert "-w" not in _send(seen)
    assert re_.copy_encryption(res) == "plain"


def test_a_replica_made_plain_before_stays_plain_and_says_so(monkeypatch):
    seen = _setup(monkeypatch, tgt_enc="off", tgt_snaps=(f"{TAG}20261130-010000",))
    res = re_.replicate(INC, Adapter())
    send = _send(seen)
    assert "-w" not in send and "-i" in send  # still the incremental, plain as before
    assert re_.copy_encryption(res) == "plain_of_encrypted"


def test_an_encrypted_replica_goes_on_raw(monkeypatch):
    seen = _setup(monkeypatch, tgt_snaps=(f"{TAG}20261130-010000",))
    res = re_.replicate(INC, Adapter())
    send = _send(seen)
    assert send[:3] == ["zfs", "send", "-w"] and "-i" in send
    assert res["encrypted_copy"] is True


def test_an_older_doors_answer_reads_as_plain():
    assert re_.copy_encryption({"snapshot": "s", "bytes": 1}) == "plain"


def test_btrfs_on_luks_says_its_copy_is_not_encrypted(monkeypatch):
    monkeypatch.setattr(pool_registry, "on_luks", lambda pool: pool == "tank")

    class Fake:
        raw = False
        source_encrypted = False

        def __init__(self, *a):
            pass

        def adopt_old_names(self):
            return 0

        def replicate(self, snap):
            return 5

        def prune(self, keep, newest):
            return 0

    monkeypatch.setattr(re_, "_Btrfs", Fake)
    res = re_.replicate(JOB, Adapter("btrfs"))
    assert re_.copy_encryption(res) == "plain_of_encrypted"


SNAP = f"{TAG}20261130-010000"


def test_a_raw_copy_comes_back_raw_and_opens_with_the_pools_key(monkeypatch):
    seen = _setup(monkeypatch, tgt_snaps=(SNAP,), saved_key="correct horse battery")
    out = re_.bring_back(JOB, SNAP, Adapter())
    assert out["path"] == "/mnt/tank/photos.restored-x"
    send, recv = seen["pipe"][0]
    assert send[-1] == f"zfs send -w -- vault/photos@{SNAP}"
    assert recv == ["zfs", "receive", "-u", *re_.SAFE_RECEIVE, "--", "tank/photos.restored-x"]
    load = next(a for a, f in seen["feed"] if a[:2] == ["zfs", "load-key"])
    assert load[-1] == "tank/photos.restored-x" and "prompt" in load
    assert seen["feed"][0][1] == "correct horse battery\n"  # on stdin, never on the command line
    assert not any("correct horse" in " ".join(a) for a in seen["run"])
    assert ["zfs", "mount", "--", "tank/photos.restored-x"] in seen["run"]


@pytest.mark.parametrize("saved", [None, "broken"])
def test_without_the_pools_key_the_copy_comes_back_locked(monkeypatch, saved):
    seen = _setup(monkeypatch, tgt_snaps=(SNAP,), saved_key=saved)
    with pytest.raises(re_.ReplicationError, match="still encrypted.*recovery key"):
        re_.bring_back(JOB, SNAP, Adapter())
    assert seen["pipe"]  # received: nothing is lost, only locked
    assert ["zfs", "mount", "--", "tank/photos.restored-x"] not in seen["run"]


def test_a_plain_replica_comes_back_as_before(monkeypatch):
    seen = _setup(monkeypatch, tgt_enc="off", tgt_snaps=(SNAP,))
    re_.bring_back(JOB, SNAP, Adapter())
    assert seen["pipe"][0][0][-1] == f"zfs send -- vault/photos@{SNAP}"
    assert not seen["feed"]
