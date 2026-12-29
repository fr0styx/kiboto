import contextlib
import os
from types import SimpleNamespace

import pytest

from backend.services import admin_verifiers
from backend.services import system_disk_pair as pair
from backend.services import system_disk_pick as pick
from backend.services import system_disk_start as start

SIZE = 32 * (2**30)
ONE = """Label: none  uuid: 0
 Total devices 1 FS bytes used 256
 devid 1 size 34359738368 used 1536 path /dev/vda2
"""
KEYS = ["read_io_errs", "write_io_errs", "flush_io_errs", "generation_errs", "corruption_errs"]
STATS = "".join(f"[/dev/vda2].{k}  0\n" for k in KEYS)


@pytest.fixture
def mocktop(monkeypatch):
    monkeypatch.setattr(pair, "_disk_of", lambda p: p[:-1])
    paths = SimpleNamespace(exists=lambda p: True, realpath=lambda p: p, basename=os.path.basename)
    monkeypatch.setattr(pair, "os", SimpleNamespace(path=paths))

    def verify(response=STATS, code=0, summary=ONE):
        def run(args, timeout):
            if args[1:3] == ["filesystem", "show"]:
                return 0, summary
            assert args[1:3] == ["device", "stats"]
            return code, response

        return pair.members(run)[0].works

    return verify


@pytest.mark.parametrize("key", KEYS)
def test_missing_field_fails_closed(mocktop, key):
    assert mocktop()
    assert not mocktop("".join(line for line in STATS.splitlines(keepends=True) if key not in line))
    assert not mocktop(STATS.replace(key + "  0", key + "  1"))


@pytest.mark.parametrize("code,reply", [(1, STATS), (0, ""), (0, STATS.replace("vda2", "vdc2"))])
def test_unreadable_or_wrong_device_is_unhealthy(mocktop, code, reply):
    assert not mocktop(reply, code)


@pytest.mark.parametrize("summary", ["", ONE.replace("devices 1", "devices 2"), ONE + ONE])
def test_ambiguous_members_block_removal(mocktop, summary):
    with pytest.raises(ValueError):
        mocktop(summary=summary)


@pytest.fixture
def pairjob(monkeypatch):
    survivor = pair.Member(1, "vda2", "vda", SIZE, 64)
    target = pick.Disk(
        "second",
        "vdb",
        "/dev/vdb",
        "8:16",
        SIZE,
        "qa",
        "virtual",
        512,
        parts=[{}, {"partuuid": "esp"}, {"partuuid": "root"}],
        seen="same",
    )
    job = {
        "id": "second",
        "kind": "remove",
        "step": "empty",
        "system": "root",
        "start": "esp",
        "size": SIZE,
        "partitions": ["esp", "root"],
        "peer": "kept",
    }
    erased = []
    monkeypatch.setattr(pair, "members", lambda run: [survivor])
    monkeypatch.setattr(pair, "_offered", lambda who, run: [target])
    monkeypatch.setattr(pair, "_partuuid", lambda part, run: "kept")
    monkeypatch.setattr(start, "forget_entries", lambda *a: None)
    monkeypatch.setattr(start, "forget_grub", lambda *a: None)
    monkeypatch.setattr(pick, "taken", lambda *a: contextlib.nullcontext(target))
    monkeypatch.setattr(pick, "empty", lambda disk, run: erased.append(disk.id))
    return survivor, target, job, erased


def unexpected(*args, **kw):
    pytest.fail("unexpected real operation")


@pytest.mark.parametrize("step", ["over", "apart", "empty", "alone"])
@pytest.mark.parametrize("field,value", [("errors", 1), ("absent", True), ("unsure", True), ("disk", ""), ("part", "")])
def test_resume_must_check_peer(pairjob, monkeypatch, step, field, value):
    survivor, target, job, erased = pairjob
    setattr(survivor, field, value)
    monkeypatch.setattr(pair, "_new_part", lambda job: "vdb2")
    monkeypatch.setattr(start, "take_out", unexpected)
    with pytest.raises(ValueError):
        pair._remove_step(step, job, unexpected)
    assert not erased


def test_healthy_peer_and_same_partition_table_can_finish(pairjob):
    _, _, job, erased = pairjob
    pair._empty(job, unexpected)
    assert erased == ["second"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("size", 1),
        ("peer", "different"),
        ("peer", ""),
        ("partitions", ["other", "root"]),
        ("id", "third"),
        ("system", "changed"),
    ],
)
def test_job_identity_drift_does_not_erase(pairjob, field, value):
    _, target, job, erased = pairjob
    job[field] = value
    with pytest.raises(ValueError):
        pair._empty(job, unexpected)
    assert not erased


def test_recheck_inside_exclusive_access(pairjob, monkeypatch):
    survivor, target, job, erased = pairjob

    @contextlib.contextmanager
    def fail(*args):
        survivor.unsure = True
        yield target

    monkeypatch.setattr(pick, "taken", fail)
    with pytest.raises(ValueError):
        pair._empty(job, unexpected)
    assert not erased


def test_password_before_anything(monkeypatch):
    def refuse(*args):
        raise PermissionError("failed")

    monkeypatch.setattr(admin_verifiers, "check_admin_here", refuse)
    monkeypatch.setattr(start, "alone", unexpected)
    for work in (pair.remove_here, pair.add_here):
        with pytest.raises(PermissionError):
            work(
                *(["id", "user", "bad"] if work == pair.remove_here else ["id", "mark", "user", "bad"]), run=unexpected
            )
