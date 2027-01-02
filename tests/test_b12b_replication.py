"""B12b (REL-5): replication sends what changed since the last snapshot both sides have, never
overwrites a target that isn't its replica, drains both programs' error output, keeps to the
bandwidth limit, prunes on both sides, runs on its schedule, and is watched like a backup. It is
offered only where Kiboto manages the pools with their tools.

zfs, btrfs and ssh are stand-ins (tests/ runs anywhere): datasets and snapshots are folders and
files, a stream is a JSON line plus padding, and ssh runs the command here."""

import json
import os
import sys
from types import SimpleNamespace

import pytest

from backend.services import backup_watch
from backend.services import replication_engine as re_

FAKE_ZFS = r"""
import json, os, sys
state = os.environ["FAKE_STATE"]
args = [a for a in sys.argv[1:] if a != "--"]
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps(["zfs", *args]) + "\n")
ds_dir = lambda ds: os.path.join(state, "ds", ds)
snap_dir = lambda ds: os.path.join(state, "snaps", ds)
cmd = args[0]
if cmd == "list":
    ds = args[-1]
    if not os.path.isdir(ds_dir(ds)):
        sys.exit("cannot open '%s': dataset does not exist" % ds)
    if "snapshot" in args:
        d = snap_dir(ds)
        for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            print("%s@%s" % (ds, n))
    else:
        print(ds)
elif cmd == "snapshot":
    ds, name = args[-1].split("@")
    if not os.path.isdir(ds_dir(ds)):
        sys.exit("dataset does not exist")
    os.makedirs(snap_dir(ds), exist_ok=True)
    open(os.path.join(snap_dir(ds), name), "w").close()
elif cmd == "send":
    if os.environ.get("FAKE_SEND_FAIL"):
        sys.exit("send boom")
    base = args[args.index("-i") + 1].lstrip("@") if "-i" in args else ""
    ds, name = args[-1].split("@")
    sys.stderr.write("progress\n" * 50000)  # more than a pipe holds: must be read while it runs
    sys.stderr.flush()
    sys.stdout.write(json.dumps({"name": name, "base": base}) + "\n" + "x" * 5000)
elif cmd == "receive":
    data = sys.stdin.read()
    if os.environ.get("FAKE_RECV_FAIL"):
        sys.exit("cannot receive: out of space")
    head = json.loads(data.splitlines()[0])
    tgt = args[-1]
    exists = os.path.isdir(ds_dir(tgt))
    if head["base"] and not os.path.exists(os.path.join(snap_dir(tgt), head["base"])):
        sys.exit("incremental base missing")
    if not head["base"] and exists:
        sys.exit("destination exists")
    os.makedirs(ds_dir(tgt), exist_ok=True)
    os.makedirs(snap_dir(tgt), exist_ok=True)
    open(os.path.join(snap_dir(tgt), head["name"]), "w").close()
elif cmd == "destroy":
    ds, name = args[-1].split("@")
    os.remove(os.path.join(snap_dir(ds), name))
"""

FAKE_BTRFS = r"""
import json, os, shutil, sys
args = [a for a in sys.argv[1:] if a != "--"]
# a folder held open reaches here as /proc/<pid>/fd/N (Linux): logged as the folder it is, since that fd
# is closed by the time a test reads the log
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps(["btrfs", *[os.path.realpath(a) if a.startswith("/proc/") else a for a in args]]) + "\n")
ids = os.path.join(os.environ["FAKE_STATE"], "subvolume-ids.json")
if args[:2] == ["subvolume", "snapshot"]:
    os.makedirs(args[-1])
elif args[:2] == ["subvolume", "show"]:
    where = os.path.realpath(args[-1])
    if not os.path.isdir(where) or (os.environ.get("FAKE_SHOW_FAIL") and "/replica/" in where):
        sys.exit("cannot inspect subvolume")
    received = os.path.isfile(os.path.join(where, ".received"))
    print("UUID: " + os.path.basename(where))
    foreign = os.path.isfile(os.path.join(where, ".foreign"))
    print("Received UUID: " + ("foreign" if foreign else os.path.basename(where) if received else "-"))
    if not os.environ.get("FAKE_NO_FLAGS"):
        print("Flags: " + ("readonly" if received and not os.environ.get("FAKE_WRITABLE") else "-"))
elif args[:2] == ["inspect-internal", "rootid"]:  # a made-up id per folder, kept for the delete
    known = json.load(open(ids)) if os.path.exists(ids) else {}
    known.setdefault(os.path.realpath(args[-1]), str(300 + len(known)))
    json.dump(known, open(ids, "w"))
    print(known[os.path.realpath(args[-1])])
elif args[:3] == ["subvolume", "delete", "--subvolid"]:
    known = json.load(open(ids))
    shutil.rmtree(next(p for p, i in known.items() if i == args[3]))
elif args[:2] == ["subvolume", "delete"]:
    shutil.rmtree(args[-1])
elif args[0] == "send":
    parent = os.path.basename(os.path.realpath(args[args.index("-p") + 1])) if "-p" in args else ""
    sys.stdout.write(json.dumps({"name": os.path.basename(os.path.realpath(args[-1])), "parent": parent}) + "\n")
elif args[0] == "receive":
    head = json.loads(sys.stdin.readline())
    if head["parent"] and not os.path.isdir(os.path.join(args[-1], head["parent"])):
        sys.exit("parent missing")
    os.makedirs(os.path.join(args[-1], head["name"]))
    if os.environ.get("FAKE_INTERRUPTED"):
        sys.exit("transfer interrupted")
    if not os.environ.get("FAKE_INCOMPLETE"):
        open(os.path.join(args[-1], head["name"], ".received"), "w").close()
    if os.environ.get("FAKE_FOREIGN"):
        open(os.path.join(args[-1], head["name"], ".foreign"), "w").close()
    if os.environ.get("FAKE_LOST_ACK"):
        sys.exit("lost acknowledgement")
"""

FAKE_SSH = r"""
import json, os, sys
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps(["ssh", *sys.argv[1:]]) + "\n")
os.execvp("sh", ["sh", "-c", sys.argv[-1]])
"""


class Adapter:
    def __init__(self, pools_dir, platform="generic_linux"):
        self.dir, self.platform = pools_dir, platform

    def get_platform_type(self):
        return SimpleNamespace(value=self.platform)

    def list_pools(self):
        return [
            SimpleNamespace(id="tank", name="tank", fs_type="zfs"),
            SimpleNamespace(id="data", name="data", fs_type="btrfs"),
            SimpleNamespace(id="usb", name="usb", fs_type="btrfs"),
            SimpleNamespace(id="ext", name="ext", fs_type="ext4"),
        ]

    def get_pool_path(self, pool_id):
        return os.path.join(self.dir, pool_id)


@pytest.fixture
def fakes(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in (("zfs", FAKE_ZFS), ("btrfs", FAKE_BTRFS), ("ssh", FAKE_SSH)):
        (bindir / name).write_text(f"#!{sys.executable}\n{body}")
        (bindir / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ.get('PATH', '')}")
    monkeypatch.setenv("FAKE_STATE", str(tmp_path / "state"))
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "log"))
    (tmp_path / "state" / "ds" / "tank" / "family").mkdir(parents=True)
    stamps = iter(f"20261027-{h:02d}00" for h in range(1, 24))
    monkeypatch.setattr(re_, "_stamp", lambda: next(stamps))
    monkeypatch.setattr(re_, "REPLICATION_JOBS_FILE", str(tmp_path / "jobs.json"))
    from backend import held_subvolume

    monkeypatch.setattr(held_subvolume, "_top_inode", lambda fd: 256)  # the stand-in's folders are subvolumes
    monkeypatch.setattr(re_, "REPLICATION_HISTORY_FILE", str(tmp_path / "history.json"))

    def calls(prog=None):
        lines = (tmp_path / "log").read_text().splitlines() if (tmp_path / "log").exists() else []
        return [c for c in map(json.loads, lines) if prog is None or c[0] == prog]

    return SimpleNamespace(calls=calls, state=tmp_path / "state", adapter=Adapter(str(tmp_path / "pools")))


def _job(**kw):
    job = {
        "id": "abcdef12-3456",
        "name": "DR",
        "source_pool": "tank",
        "source_dataset": "family",
        "target_type": "local",
        "target_pool": "backup",
        "target_dataset": "family",
        "retention_count": 2,
        "schedule": "daily",
    }
    return {**job, **kw}


def _snaps(state, ds):
    d = state / "snaps" / ds
    return sorted(os.listdir(d)) if d.is_dir() else []


def test_zfs_sends_all_then_what_changed_then_prunes_both_sides(fakes):
    job = _job()
    first = re_.replicate(job, fakes.adapter)
    assert first["snapshot"] == "kiboto-repl-abcdef12-20261027-0100" and first["bytes"] > 5000
    recv = [c for c in fakes.calls("zfs") if c[1] == "receive"][-1]
    assert recv == ["zfs", "receive", "-u", "-o", "readonly=on", "backup/family"]  # no -F, read-only
    job["last_snapshot"] = first["snapshot"]
    second = re_.replicate(job, fakes.adapter)
    send = [c for c in fakes.calls("zfs") if c[1] == "send"][-1]
    assert send == ["zfs", "send", "-i", f"@{first['snapshot']}", f"tank/family@{second['snapshot']}"]
    job["last_snapshot"] = second["snapshot"]
    third = re_.replicate(job, fakes.adapter)
    assert third["pruned"] == 2  # the first, on both sides
    for ds in ("tank/family", "backup/family"):
        assert _snaps(fakes.state, ds) == [second["snapshot"], third["snapshot"]]


def test_a_target_that_is_not_this_jobs_replica_is_never_overwritten(fakes):
    (fakes.state / "ds" / "backup" / "family").mkdir(parents=True)
    with pytest.raises(re_.ReplicationError, match="not overwritten"):
        re_.replicate(_job(), fakes.adapter)
    assert _snaps(fakes.state, "tank/family") == []  # refused before anything was made
    with pytest.raises(re_.ReplicationError, match="not overwritten"):
        re_.replicate(_job(last_snapshot="kiboto-repl-abcdef12-gone"), fakes.adapter)


def test_over_ssh_the_target_side_runs_there(fakes):
    job = _job(target_type="remote_ssh", target_host="backup.lan", target_user="zn", target_port=2222)
    re_.replicate(job, fakes.adapter)
    ssh = fakes.calls("ssh")
    assert (
        ssh
        and all(
            c[1:3] == ["-o", "StrictHostKeyChecking=accept-new"]  # a machine met for the first time is remembered
            and c[3:10] == ["-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-p", "2222", "zn@backup.lan"]
            for c in ssh
        )
    )
    assert any(c[-1] == "zfs receive -u -o readonly=on -- backup/family" for c in ssh)


def test_a_failed_receive_or_send_says_which(fakes, monkeypatch):
    monkeypatch.setenv("FAKE_RECV_FAIL", "1")
    with pytest.raises(re_.ReplicationError, match="receive failed: cannot receive: out of space"):
        re_.replicate(_job(), fakes.adapter)
    monkeypatch.delenv("FAKE_RECV_FAIL")
    monkeypatch.setenv("FAKE_SEND_FAIL", "1")
    with pytest.raises(re_.ReplicationError, match="send failed: send boom"):
        re_.replicate(_job(), fakes.adapter)


def test_the_bandwidth_limit_holds(fakes, monkeypatch):
    waits = []
    monkeypatch.setattr(re_.time, "sleep", waits.append)
    re_.replicate(_job(bandwidth_limit_kbps=1), fakes.adapter)  # ~5 KB at 1 KB/s
    assert waits and sum(waits) > 3


def test_btrfs_sends_all_then_with_the_parent(fakes):
    (fakes.state.parent / "pools" / "data" / "photos").mkdir(parents=True)
    job = _job(source_pool="data", source_dataset="photos", target_pool="usb", target_dataset="replica")
    first = re_.replicate(job, fakes.adapter)
    replica = fakes.state.parent / "pools" / "usb" / "replica"
    assert sorted(os.listdir(replica)) == [first["snapshot"]] and first["fs"] == "btrfs"
    job["last_snapshot"] = first["snapshot"]
    second = re_.replicate(job, fakes.adapter)
    send = [c for c in fakes.calls("btrfs") if c[1] == "send"][-1]
    assert send[2] == "-p" and send[3].endswith(first["snapshot"])
    job["last_snapshot"] = second["snapshot"]
    re_.replicate(job, fakes.adapter)
    assert len(os.listdir(replica)) == 2  # pruned to the newest two
    (replica / "kiboto-repl-abcdef12-20261027-0400").mkdir()
    with pytest.raises(re_.ReplicationError, match="not overwritten"):
        re_.replicate(job, fakes.adapter)


def test_only_zfs_and_btrfs_pools_replicate(fakes):
    with pytest.raises(re_.ReplicationError, match="ext4"):
        re_.replicate(_job(source_pool="ext"), fakes.adapter)
    with pytest.raises(re_.ReplicationError, match="no pool"):
        re_.replicate(_job(source_pool="nope"), fakes.adapter)


@pytest.mark.parametrize(
    "bad",
    [
        {"source_dataset": "../etc"},
        {"target_pool": "a;rm"},
        {"target_pool": ""},
        {"target_type": "remote_ssh", "target_host": "evil host"},
        {"target_type": "remote_ssh", "target_host": "nas", "target_user": "-oProxyCommand=x"},
        {"schedule": "yearly"},
    ],
)
def test_bad_settings_are_refused(bad):
    with pytest.raises(ValueError):
        re_.validate(_job(**bad))


def test_where_replication_runs(monkeypatch):
    from backend.hardware.pal import base

    monkeypatch.setattr(base, "storage_tools", lambda: {"zfs": False, "btrfs": True})
    assert re_.availability(Adapter("/x", "generic_linux")) == (True, "")
    assert "TrueNAS" in re_.availability(Adapter("/x", "truenas"))[1]
    assert "Unraid" in re_.availability(Adapter("/x", "unraid"))[1]
    assert re_.availability(Adapter("/x", "proxmox"))[0] is False
    monkeypatch.setattr(base, "storage_tools", lambda: {"zfs": False, "btrfs": False})
    monkeypatch.setattr(base, "storage_tools_problem", lambda: "")
    assert "neither" in re_.availability(Adapter("/x", "zettos"))[1]

    class Broken:
        def get_platform_type(self):
            raise RuntimeError("no adapter")

    assert re_.availability(Broken())[0] is False


def test_a_run_records_its_snapshot_and_a_failure_alerts(fakes, monkeypatch):
    engine = re_.ReplicationEngine()
    job = engine.create_job(_job(id=None, hour=3))
    alerts = []
    monkeypatch.setattr(re_, "_notify", lambda *a: alerts.append(a))
    monkeypatch.setattr(re_, "replicate", lambda j: {"snapshot": "kiboto-repl-x-1", "bytes": 10, "pruned": 0})
    engine._execute(job)
    done = engine.get_job(job["id"])
    assert done["last_status"] == "success" and done["last_snapshot"] == "kiboto-repl-x-1" and done["last_success"]

    def boom(j):
        raise re_.ReplicationError("receive failed: out of space")

    monkeypatch.setattr(re_, "replicate", boom)
    engine._execute(job)
    failed = engine.get_job(job["id"])
    assert failed["last_status"] == "error" and failed["last_snapshot"] == "kiboto-repl-x-1"  # the base stays
    assert alerts and "out of space" in alerts[0][1]
    assert [h["status"] for h in engine.get_history()] == ["success", "error"]


def test_the_schedule(fakes, monkeypatch):
    import time

    engine = re_.ReplicationEngine()
    sunday_3am = time.mktime((2026, 11, 1, 3, 0, 0, 0, 0, -1))
    monday_3am = sunday_3am + 86400
    assert engine.due({"id": "a", "schedule": "hourly", "last_run": sunday_3am - 4000}, sunday_3am)
    assert not engine.due({"id": "a", "schedule": "hourly", "last_run": sunday_3am - 60}, sunday_3am)
    assert engine.due({"id": "a", "schedule": "daily", "hour": 3}, monday_3am)
    assert not engine.due({"id": "a", "schedule": "daily", "hour": 4}, monday_3am)
    assert engine.due({"id": "a", "schedule": "weekly", "hour": 3}, sunday_3am)
    assert not engine.due({"id": "a", "schedule": "weekly", "hour": 3}, monday_3am)
    assert not engine.due({"id": "a", "schedule": "manual"}, monday_3am)
    job = engine.create_job(_job(id=None, schedule="hourly"))
    started = []
    monkeypatch.setattr(engine, "run_job_async", started.append)
    monkeypatch.setattr(re_, "availability", lambda: (False, "no tools"))
    assert engine.run_due(monday_3am) == []
    monkeypatch.setattr(re_, "availability", lambda: (True, ""))
    assert engine.run_due(monday_3am) == [job["id"]] and started == [job["id"]]


def test_failed_and_late_replication_is_watched_like_a_backup(fakes, monkeypatch):
    import time

    engine = re_.ReplicationEngine()
    monkeypatch.setattr(re_, "_REPLICATION_ENGINE", engine)
    old = time.time() - 10 * 86400
    a = engine.create_job(_job(id=None, name="Failing"))
    engine.update_job_status(a["id"], "error", error="boom")
    b = engine.create_job(_job(id=None, name="Late", schedule="daily"))
    jobs = engine.list_jobs()
    next(j for j in jobs if j["id"] == b["id"])["created_at"] = old
    re_.atomic_write_json(re_.REPLICATION_JOBS_FILE, jobs)
    engine.create_job(_job(id=None, name="By hand", schedule="manual"))
    found = {x["name"]: x["why"] for x in backup_watch.overdue_backups() if x["kind"] == "replication"}
    assert found == {"Failing": "its last run failed", "Late": "it hasn't run lately"}


def test_the_scheduler_runs_replication_and_survives_a_failure(monkeypatch):
    from backend.services import scheduler

    class Engine:
        def run_due(self, now):
            raise RuntimeError("broken")

    monkeypatch.setattr(re_, "get_replication_engine", lambda: Engine())
    scheduler._run_replication(0.0)  # logs, does not raise


def test_the_routes(client, auth_headers, fakes, monkeypatch):
    from backend.api import replication as api

    monkeypatch.setattr(re_, "_REPLICATION_ENGINE", re_.ReplicationEngine())
    monkeypatch.setattr(api, "availability", lambda: (False, "Replication runs only where Kiboto manages the pools."))
    listed = client.get("/api/storage/replication/jobs", headers=auth_headers).json()
    assert listed["available"] is False and "manages the pools" in listed["reason"]
    body = {k: v for k, v in _job().items() if k not in ("id",)}
    assert client.post("/api/storage/replication/jobs", json=body, headers=auth_headers).status_code == 409
    monkeypatch.setattr(api, "availability", lambda: (True, ""))
    created = client.post("/api/storage/replication/jobs", json=body, headers=auth_headers).json()["job"]
    assert created["hour"] == 1 and created["last_snapshot"] is None
    bad = {**body, "target_type": "remote_ssh"}
    assert client.post("/api/storage/replication/jobs", json=bad, headers=auth_headers).status_code == 400
    monkeypatch.setattr(re_.ReplicationEngine, "run_job_async", lambda self, jid: {"status": "started", "job_id": jid})
    assert (
        client.post(f"/api/storage/replication/jobs/{created['id']}/run", headers=auth_headers).json()["status"]
        == "started"
    )

    def missing(self, jid):
        raise ValueError("Job nope not found")

    monkeypatch.setattr(re_.ReplicationEngine, "run_job_async", missing)
    assert client.post("/api/storage/replication/jobs/nope/run", headers=auth_headers).status_code == 404


# --- two-step runs: nothing is dropped on a list that was never read; the newest common base -------
def _target_list_fails(monkeypatch, target):
    """The replica can't be asked for its copies (the other NAS is unreachable, a timeout)."""
    real = re_._Side.run

    def run(self, argv, timeout=600):
        if argv[-1] in (target, target.split("/")[0]) or argv[:2] == ["ls", "-1"]:
            raise re_.ReplicationError("ssh: connect to host: Connection timed out")
        return real(self, argv, timeout)

    monkeypatch.setattr(re_._Side, "run", run)


def test_a_snapshot_the_replica_may_hold_is_not_dropped_when_its_list_fails(fakes, monkeypatch):
    first = re_.replicate(_job(step="snapshot"), fakes.adapter)["snapshot"]
    re_.replicate(_job(step="send", snapshot=first), fakes.adapter)
    arrived = re_.replicate(_job(step="snapshot", last_snapshot=first), fakes.adapter)["snapshot"]
    re_.replicate(_job(step="send", snapshot=arrived, last_snapshot=first), fakes.adapter)  # its record was lost
    with monkeypatch.context() as m:
        _target_list_fails(m, "backup/family")
        third = re_.replicate(_job(step="snapshot", last_snapshot=first), fakes.adapter)["snapshot"]
    assert arrived in _snaps(fakes.state, "tank/family") and third in _snaps(fakes.state, "tank/family")
    re_.replicate(_job(step="send", snapshot=third, last_snapshot=first), fakes.adapter)
    send = [c for c in fakes.calls("zfs") if c[1] == "send"][-1]
    assert send == ["zfs", "send", "-i", f"@{arrived}", f"tank/family@{third}"]  # the newest both sides have
    assert _snaps(fakes.state, "backup/family")[-1] == third


def test_a_first_copy_never_sent_still_goes_once_the_replicas_pool_answers(fakes):
    lost = re_.replicate(_job(step="snapshot"), fakes.adapter)["snapshot"]  # never sent: no replica yet
    kept = re_.replicate(_job(step="snapshot"), fakes.adapter)["snapshot"]
    assert lost in _snaps(fakes.state, "tank/family")  # the replica's pool did not answer: nothing known
    (fakes.state / "ds" / "backup").mkdir()  # the pool answers, the replica is not made yet
    newest = re_.replicate(_job(step="snapshot"), fakes.adapter)["snapshot"]
    assert _snaps(fakes.state, "tank/family") == [newest] and kept != newest


def test_btrfs_drops_nothing_when_the_replicas_folder_cant_be_listed(fakes, monkeypatch):
    (fakes.state.parent / "pools" / "data" / "photos").mkdir(parents=True)
    job = _job(source_pool="data", source_dataset="photos", target_pool="usb", target_dataset="replica")
    lost = re_.replicate({**job, "step": "snapshot"}, fakes.adapter)["snapshot"]
    with monkeypatch.context() as m:
        _target_list_fails(m, "")
        re_.replicate({**job, "step": "snapshot"}, fakes.adapter)
    snapdir = fakes.state.parent / "pools" / "data" / ".kiboto-repl" / "abcdef12"
    assert lost in os.listdir(snapdir)
    newest = re_.replicate({**job, "step": "snapshot"}, fakes.adapter)["snapshot"]
    assert os.listdir(snapdir) == [newest]  # listed this time: the ones never sent go


@pytest.fixture
def btrfs_job(fakes):
    pools = fakes.state.parent / "pools"
    src = pools / "data" / "photos"
    src.mkdir(parents=True)
    job = _job(source_pool="data", source_dataset="photos", target_pool="usb", target_dataset="replica")
    return job, src, pools / "data" / ".kiboto-repl" / "abcdef12", pools / "usb" / "replica"


@pytest.mark.parametrize("failure", ["marker", "list", "inode"])
def test_btrfs_refuses_incomplete_coverage_at_any_depth(fakes, btrfs_job, monkeypatch, failure):
    job, src, local, replica = btrfs_job
    deep = src / "one" / "two" / ".kiboto-repl" / "three"
    (deep / "share").mkdir(parents=True)
    (src / "link").symlink_to(src)
    scan = os.scandir

    def inspect(folder):
        if os.path.samefile(folder, deep):
            if failure == "list":
                raise PermissionError("cannot list")

            def inode():
                if failure == "inode":
                    raise OSError("cannot stat")
                return 256

            return [SimpleNamespace(name="share", path=str(deep / "share"), is_dir=lambda **kw: True, inode=inode)]
        return scan(folder)

    with monkeypatch.context() as m:
        m.setattr(os, "scandir", inspect)
        with pytest.raises(re_.ReplicationError, match="leave out" if failure == "marker" else "inspect"):
            re_.replicate(job, fakes.adapter)
    assert not local.exists() and not replica.exists()


def test_btrfs_interrupted_receive_does_not_displace_a_recovery_point(fakes, btrfs_job, monkeypatch):
    job, _, local, replica = btrfs_job
    first = re_.replicate(job, fakes.adapter)["snapshot"]
    job["last_snapshot"] = first
    with monkeypatch.context() as m:
        m.setenv("FAKE_INTERRUPTED", "1")
        with pytest.raises(re_.ReplicationError, match="interrupted"):
            re_.replicate(job, fakes.adapter)
    assert re_.copies(job, fakes.adapter) == [first]
    # A snapshot still waiting to be sent can also have a same-name writable entry.
    orphan = re_._tag(job) + "20261027-0230"
    engine = re_._Btrfs(dict(job, last_snapshot=orphan), re_._Side(job), fakes.adapter)
    engine.snapshot(orphan)
    (replica / orphan).mkdir()
    engine.check()
    assert not engine.has_base and orphan in engine.unsent()
    next_copy = re_.replicate(job, fakes.adapter)["snapshot"]
    assert re_.copies(job, fakes.adapter) == [next_copy, first]
    assert (local / first).is_dir() and (replica / first).is_dir()
    assert not (local / orphan).exists()


@pytest.mark.parametrize("problem", ["FAKE_INCOMPLETE", "FAKE_SHOW_FAIL", "FAKE_NO_FLAGS", "FAKE_WRITABLE"])
def test_btrfs_unconfirmed_receive_cannot_trigger_pruning(fakes, btrfs_job, monkeypatch, problem):
    job, _, local, replica = btrfs_job
    job["retention_count"] = 1
    first = re_.replicate(job, fakes.adapter)["snapshot"]
    monkeypatch.setenv(problem, "1")
    with pytest.raises(re_.ReplicationError):
        re_.replicate(job, fakes.adapter)
    assert (local / first).is_dir() and (replica / first).is_dir()
    if problem == "FAKE_INCOMPLETE":
        # This fresh local receive had a private stage. It was safe to clean up.
        assert os.listdir(replica) == [first] and os.listdir(local) == [first]
        assert re_.copies(job, fakes.adapter) == [first]
    if problem == "FAKE_WRITABLE":
        # A received UUID without the final read-only flag is ambiguous. Keep both sides.
        assert len(os.listdir(replica)) == len(os.listdir(local)) == 2
        assert re_.copies(job, fakes.adapter) == []
    if problem == "FAKE_NO_FLAGS":
        with pytest.raises(re_.ReplicationError, match="inspect"):
            re_.copies(job, fakes.adapter)


def test_btrfs_lost_ack_and_duplicate_send_leave_both_recovery_points(fakes, btrfs_job, monkeypatch):
    job, _, local, replica = btrfs_job
    snap = re_.replicate(dict(job, step="snapshot"), fakes.adapter)["snapshot"]
    send = dict(job, step="send", snapshot=snap)
    with monkeypatch.context() as m:
        m.setenv("FAKE_LOST_ACK", "1")
        with pytest.raises(re_.ReplicationError, match="lost acknowledgement"):
            re_.replicate(send, fakes.adapter)
    assert re_.copies(job, fakes.adapter) == [snap]
    with pytest.raises(re_.ReplicationError, match="not overwritten"):
        re_.replicate(send, fakes.adapter)
    assert (local / snap).is_dir() and (replica / snap).is_dir()


def test_mismatched_btrfs_receive_stays_excluded_from_recovery_and_pruning(fakes, btrfs_job, monkeypatch):
    job, _, local, replica = btrfs_job
    first = re_.replicate(job, fakes.adapter)["snapshot"]
    job["last_snapshot"] = first
    with monkeypatch.context() as m:
        m.setenv("FAKE_FOREIGN", "1")
        with pytest.raises(re_.ReplicationError, match="could not be confirmed"):
            re_.replicate(job, fakes.adapter)
    foreign = re_._tag(job) + "20261027-0200"
    assert re_.copies(job, fakes.adapter) == [first]
    engine = re_._Btrfs(dict(job, last_snapshot=foreign), re_._Side(job), fakes.adapter)
    engine.check()
    assert not engine.has_base and foreign not in engine.unsent()
    made = re_.replicate(dict(job, step="snapshot"), fakes.adapter)["snapshot"]
    re_.replicate(dict(job, step="send", snapshot=made), fakes.adapter)
    assert re_.copies(job, fakes.adapter) == [made, first]
    assert (local / first).exists() and (replica / first).exists()
    newest = re_.replicate(job, fakes.adapter)["snapshot"]
    assert re_.copies(job, fakes.adapter) == [newest, made]
    assert (local / foreign).exists() and (replica / foreign).exists()


@pytest.mark.parametrize("step", [None, "snapshot", "send"])
def test_btrfs_checks_immutable_snapshot_for_omitted_subvolumes(fakes, btrfs_job, monkeypatch, step):
    job, _, local, replica = btrfs_job
    if step == "send":
        job["snapshot"] = re_.replicate(dict(job, step="snapshot"), fakes.adapter)["snapshot"]
    job["step"] = step
    scan = os.scandir

    def inspect(folder):
        # A subvolume created after the live scan left an inode 2 placeholder only in the snapshot.
        if local.exists() and any(os.path.samefile(folder, local / name) for name in os.listdir(local)):
            return [SimpleNamespace(name="omitted", is_dir=lambda **kw: True, inode=lambda: 2)]
        return scan(folder)

    with monkeypatch.context() as m:
        m.setattr(os, "scandir", inspect)
        with pytest.raises(re_.ReplicationError, match="leave out"):
            re_.replicate(job, fakes.adapter)
    assert not os.listdir(replica)
    assert not any(c[1] == "send" for c in fakes.calls("btrfs"))


def test_btrfs_renamed_receives_cannot_displace_restorable_copies(fakes, btrfs_job):
    job, _, local, replica = btrfs_job
    first = re_.replicate(job, fakes.adapter)["snapshot"]
    job["last_snapshot"] = first
    saved = re_.replicate(job, fakes.adapter)["snapshot"]
    (replica / saved).rename(replica / (saved + " (saved)"))
    (local / saved).rmdir()
    newest = re_.replicate(job, fakes.adapter)["snapshot"]
    assert re_.copies(job, fakes.adapter) == [newest, first]
    assert (replica / first).is_dir() and (replica / (saved + " (saved)")).is_dir()
    re_.replicate(job, fakes.adapter)
    assert (replica / (saved + " (saved)")).is_dir()


def test_btrfs_next_run_cleans_unsent_snapshots_after_failed_listings(fakes, btrfs_job, monkeypatch):
    job, _, local, replica = btrfs_job
    first = re_.replicate(job, fakes.adapter)["snapshot"]
    job["last_snapshot"] = first
    with monkeypatch.context() as m:
        _target_list_fails(m, "")
        for _ in range(2):
            with pytest.raises(re_.ReplicationError, match="timed out"):
                re_.replicate(job, fakes.adapter)
    assert len(os.listdir(local)) == 3 and os.listdir(replica) == [first]
    with monkeypatch.context() as m:
        m.setenv("FAKE_FOREIGN", "1")
        with pytest.raises(re_.ReplicationError, match="could not be confirmed"):
            re_.replicate(job, fakes.adapter)
    (foreign,) = set(os.listdir(replica)) - {first}
    newest = re_.replicate(job, fakes.adapter)["snapshot"]
    assert set(os.listdir(local)) == set(os.listdir(replica)) == {first, foreign, newest}
    assert re_.copies(job, fakes.adapter) == [newest, first]


@pytest.mark.parametrize("split", [False, True])
def test_btrfs_local_history_follows_retention_after_target_replacement(fakes, btrfs_job, split):
    job, _, local, replica = btrfs_job
    job["retention_count"] = 4
    history = []
    for _ in range(3):
        job["last_snapshot"] = re_.replicate(job, fakes.adapter)["snapshot"]
        history.append(job["last_snapshot"])

    replica.rename(replica.with_name("previous"))
    replica.mkdir()
    if split:
        # Losing the job's bookkeeping cannot turn a completed send into an orphan.
        job.pop("last_snapshot")
        made = re_.replicate(dict(job, step="snapshot"), fakes.adapter)["snapshot"]
        assert sorted(os.listdir(local)) == [*history, made]
        fourth = re_.replicate(dict(job, step="send", snapshot=made), fakes.adapter)
    else:
        fourth = re_.replicate(job, fakes.adapter)
    assert sorted(os.listdir(local)) == [*history, fourth["snapshot"]]
    assert fourth["pruned"] == 0
    job["last_snapshot"] = fourth["snapshot"]
    fifth = re_.replicate(job, fakes.adapter)
    assert sorted(os.listdir(local)) == [*history[1:], fourth["snapshot"], fifth["snapshot"]]
    assert re_.copies(job, fakes.adapter) == [fifth["snapshot"], fourth["snapshot"]]
    assert fifth["pruned"] == 1


@pytest.mark.parametrize(("replace", "frozen"), [(True, False), (False, False), (False, True)])
def test_btrfs_target_lost_after_confirmation_does_not_advance_success(fakes, btrfs_job, monkeypatch, replace, frozen):
    job, _, local, replica = btrfs_job
    engine = re_.ReplicationEngine()
    job = engine.create_job(dict(job, retention_count=1))
    first = re_.replicate(job, fakes.adapter)["snapshot"]
    engine.update_job_status(job["id"], "success", last_success=123, last_snapshot=first)
    send = re_._Btrfs.send
    previous = replica.with_name("previous")

    def replace_after_send(self, snap):
        sent = send(self, snap)
        replica.rename(previous)
        if replace:
            replica.mkdir()
        return sent

    monkeypatch.setattr(re_._Btrfs, "send", replace_after_send)
    monkeypatch.setattr("backend.services.ransomware_guard.frozen_on_disk", lambda: frozen)
    monkeypatch.setattr("backend.runtime.without_root", lambda: False)
    monkeypatch.setattr("backend.hardware.pal_storage.get_storage_platform", lambda: fakes.adapter)
    monkeypatch.setattr(re_, "_notify", lambda *args: None)
    engine._execute(engine.get_job(job["id"]))

    failed = engine.get_job(job["id"])
    assert failed["last_status"] == "error"
    assert ("newest copy is missing" if replace else "could not be confirmed") in failed["last_error"]
    assert failed["last_success"] == 123 and failed["last_snapshot"] == first
    assert [h["status"] for h in engine.get_history()] == ["success", "error"]
    if replace:
        assert re_.copies(job, fakes.adapter) == []
    else:
        assert not replica.exists()
    assert first in os.listdir(local) and len(os.listdir(local)) == 2
    assert sorted(os.listdir(local)) == sorted(os.listdir(previous))


def test_btrfs_failed_cleanup_does_not_invalidate_a_confirmed_copy(fakes, btrfs_job, monkeypatch):
    job, _, local, _ = btrfs_job
    job["retention_count"] = 1
    first = re_.replicate(job, fakes.adapter)["snapshot"]

    def busy(self, name):
        assert name == first
        raise re_.ReplicationError("snapshot busy")

    monkeypatch.setattr(re_._Btrfs, "_delete_local", busy)
    result = re_.replicate(dict(job, last_snapshot=first), fakes.adapter)
    assert result["pruned"] == 0 and (local / first).is_dir()
    assert re_.copies(job, fakes.adapter) == [result["snapshot"], first]


def test_btrfs_lost_ack_is_not_proof_of_an_unsent_snapshot_after_target_loss(fakes, btrfs_job, monkeypatch):
    job, _, local, replica = btrfs_job
    with monkeypatch.context() as m:
        m.setenv("FAKE_LOST_ACK", "1")
        with pytest.raises(re_.ReplicationError, match="lost acknowledgement"):
            re_.replicate(job, fakes.adapter)
    (arrived,) = os.listdir(replica)
    replica.rename(replica.with_name("previous"))
    newest = re_.replicate(job, fakes.adapter)["snapshot"]
    assert sorted(os.listdir(local)) == [arrived, newest]


@pytest.mark.parametrize("collision", [False, True])
def test_btrfs_target_replaced_before_lost_ack_cleanup_keeps_local_snapshot(fakes, btrfs_job, monkeypatch, collision):
    job, _, local, replica = btrfs_job
    previous = replica.with_name("previous")
    pipe = re_._pipe

    def replace_on_error(*args, **kwargs):
        try:
            return pipe(*args, **kwargs)
        except re_.ReplicationError:
            replica.rename(previous)
            replica.mkdir()
            if collision:
                (arrived,) = os.listdir(local)
                (replica / arrived).mkdir()
                (replica / arrived / "unrelated").write_text("keep")
            raise

    with monkeypatch.context() as m:
        m.setattr(re_, "_pipe", replace_on_error)
        m.setenv("FAKE_LOST_ACK", "1")
        with pytest.raises(re_.ReplicationError, match="lost acknowledgement"):
            re_.replicate(job, fakes.adapter)
    (arrived,) = os.listdir(previous)
    assert (local / arrived).is_dir()
    newest = re_.replicate(job, fakes.adapter)["snapshot"]
    assert sorted(os.listdir(local)) == [arrived, newest]
    assert re_.copies(job, fakes.adapter) == [newest]
    if collision:
        assert (replica / arrived / "unrelated").read_text() == "keep"


@pytest.mark.parametrize("lose_proc", [False, True])
def test_btrfs_partial_cleanup_uses_the_original_held_source(fakes, btrfs_job, monkeypatch, lose_proc):
    from backend import fsutil

    job, _, local, replica = btrfs_job
    pipe = re_._pipe
    previous = local.with_name("previous")

    def swap_source(*args, **kwargs):
        try:
            return pipe(*args, **kwargs)
        finally:
            local.rename(previous)
            if lose_proc:
                monkeypatch.setattr(fsutil, "held_path", lambda fd, fallback: fallback)
            (name,) = os.listdir(previous)
            (local / name).mkdir(parents=True)
            (local / name / "unrelated").write_text("keep")

    monkeypatch.setenv("FAKE_INTERRUPTED", "1")
    monkeypatch.setattr(re_, "_pipe", swap_source)
    with pytest.raises(re_.ReplicationError, match="interrupted"):
        re_.replicate(job, fakes.adapter)
    (name,) = os.listdir(local)
    assert (local / name / "unrelated").read_text() == "keep"
    if lose_proc:
        assert (previous / name).is_dir()
    else:
        assert not os.listdir(replica) and not os.listdir(previous)


def test_btrfs_full_receive_never_overwrites_a_late_collision(fakes, btrfs_job, monkeypatch):
    job, _, local, replica = btrfs_job
    pipe = re_._pipe

    def collide(*args, **kwargs):
        sent = pipe(*args, **kwargs)
        (name,) = os.listdir(local)
        (replica / name).mkdir()
        return sent

    monkeypatch.setattr(re_, "_pipe", collide)
    with pytest.raises(re_.ReplicationError, match="Could not receive"):
        re_.replicate(job, fakes.adapter)
    (name,) = os.listdir(local)
    assert not os.listdir(replica / name)
    assert re_.copies(job, fakes.adapter) == []


def test_btrfs_failed_resend_after_target_loss_preserves_the_original(fakes, btrfs_job, monkeypatch):
    job, _, local, replica = btrfs_job
    original = re_.replicate(job, fakes.adapter)["snapshot"]
    replica.rename(replica.with_name("previous"))
    monkeypatch.setenv("FAKE_INTERRUPTED", "1")
    with pytest.raises(re_.ReplicationError, match="interrupted"):
        re_.replicate(dict(job, step="send", snapshot=original), fakes.adapter)
    assert (local / original).is_dir() and (replica / original).is_dir()
    assert re_.copies(job, fakes.adapter) == []


def test_btrfs_pending_marker_cannot_delete_a_different_local_snapshot(fakes, btrfs_job, monkeypatch):
    job, _, local, _ = btrfs_job
    made = re_.replicate(dict(job, step="snapshot"), fakes.adapter)["snapshot"]
    monkeypatch.setattr(re_._Btrfs, "_source_uuid", staticmethod(lambda held: "replacement"))
    next_snap = re_.replicate(dict(job, step="snapshot"), fakes.adapter)["snapshot"]
    assert sorted(os.listdir(local)) == [made, next_snap]


def test_btrfs_unidentified_target_entry_is_not_proof_of_a_failed_send(fakes, btrfs_job):
    job, _, local, replica = btrfs_job
    first = re_.replicate(job, fakes.adapter)["snapshot"]
    job["last_snapshot"] = re_.replicate(job, fakes.adapter)["snapshot"]
    job["retention_count"] = 4
    replica.rename(replica.with_name("previous"))
    (replica / first).mkdir(parents=True)
    newest = re_.replicate(job, fakes.adapter)["snapshot"]
    assert sorted(os.listdir(local)) == [first, job["last_snapshot"], newest]
    assert re_.copies(job, fakes.adapter) == [newest]
