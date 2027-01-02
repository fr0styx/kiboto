"""What compression saves on a Btrfs pool, measured when an administrator asks (later-compression):
compsize through the host door's storage.btrfs_compsize, Cancel by closing the door connection,
the result kept with its date, and the routes."""

import json
import os
import pathlib
import shutil
import socket
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

import pytest

from backend import door
from backend.hardware import share_compression
from backend.hardware.pal import btrfs_compsize as bc
from backend.hardware.pal import btrfs_maintenance
from backend.services import btrfs_savings, host_door

TOTALS = (
    "Processed 3356 files, 1868 regular extents (1868 refs), 1569 inline.\n"
    "Type       Perc     Disk Usage   Uncompressed Referenced\n"
    "TOTAL       75%      30000000000  40000000000  40000000000\n"
    "none       100%      20000000000  20000000000  20000000000\n"
    "zstd        50%      10000000000  20000000000  20000000000\n"
)


def _child(code: str) -> list[str]:
    return [sys.executable, "-c", code]


@pytest.fixture
def compsize_here(monkeypatch):
    """compsize "installed", the pool mounted at /mnt/storage/media, and the command a stand-in."""
    monkeypatch.setattr(bc.shutil, "which", lambda name: "/usr/bin/" + name)
    mounts = [{"device": "/dev/sdb", "mountpoint": "/mnt/storage/media", "fstype": "btrfs", "options": "rw"}]
    monkeypatch.setattr(share_compression, "read_mounts", lambda path=share_compression.MOUNTS: mounts)
    monkeypatch.setattr(share_compression, "_realpath", lambda p: p)
    monkeypatch.setattr(btrfs_maintenance, "mount_of", lambda pool_id: "/mnt/storage/media")
    said = {"cmd": _child(f"print({TOTALS!r})")}
    monkeypatch.setattr(bc, "command", lambda mount: said.setdefault("mount", mount) and said["cmd"])
    return said


# --- compsize, in the door --------------------------------------------------------------------


def test_the_totals_are_read_from_compsizes_total_line():
    assert bc.parse(TOTALS) == {"disk_bytes": 30000000000, "uncompressed_bytes": 40000000000, "ratio": 1.33}
    assert bc.parse("TOTAL 0% 0 0 0\n") == {"disk_bytes": 0, "uncompressed_bytes": 0, "ratio": 1.0}
    for bad in ("", "Type Perc Disk\n", "TOTAL 75% lots many many\n", "TOTAL 1% -5 3 3\n"):
        with pytest.raises(RuntimeError):
            bc.parse(bad)


def test_compsize_runs_on_one_filesystem_with_bytes_at_idle_priority():
    assert bc.command("/mnt/storage/media") == [
        "nice",
        "-n",
        "19",
        "ionice",
        "-c",
        "3",
        "compsize",
        "-b",
        "-x",
        "/mnt/storage/media",
    ]


def test_a_measurement_gives_only_the_totals(compsize_here):
    assert bc.measure_here("media") == {"disk_bytes": 30000000000, "uncompressed_bytes": 40000000000, "ratio": 1.33}
    assert compsize_here["mount"] == "/mnt/storage/media"  # looked up from the pool id, never given
    assert not bc._RUNNING


def test_an_empty_pool_saves_nothing_and_a_failure_says_no_file_names(compsize_here, caplog):
    compsize_here["cmd"] = _child("import sys; sys.stderr.write('No files.\\n'); sys.exit(1)")
    assert bc.measure_here("media") == {"disk_bytes": 0, "uncompressed_bytes": 0, "ratio": 1.0}
    compsize_here["cmd"] = _child(
        "import sys; sys.stderr.write('/mnt/storage/media/sam/tax.pdf: oops\\n'); sys.exit(3)"
    )
    with pytest.raises(RuntimeError) as e:
        bc.measure_here("media")
    assert str(e.value) == "compsize could not measure this pool (exit 3)."
    assert "tax.pdf" not in str(e.value)


def test_one_measurement_at_a_time_per_pool_and_compsize_must_be_there(compsize_here, monkeypatch):
    bc._RUNNING.add("media")
    try:
        with pytest.raises(ValueError, match="already"):
            bc.measure_here("media")
    finally:
        bc._RUNNING.discard("media")
    monkeypatch.setattr(bc.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="not installed"):
        bc.measure_here("media")


def _sleeper(pid_file: str) -> list[str]:
    return _child(f"import os, time; open({pid_file!r}, 'w').write(str(os.getpid())); time.sleep(60)")


def _ended(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def test_cancel_ends_compsize_by_its_process_id(compsize_here, tmp_path):
    pid_file = str(tmp_path / "pid")
    compsize_here["cmd"] = _sleeper(pid_file)
    asked = []

    def gone():
        asked.append(1)
        return os.path.exists(pid_file) and len(asked) > 1

    with pytest.raises(bc.Stopped, match="cancelled"):
        bc.measure_here("media", gone, every=0.1)
    assert _ended(int(pathlib.Path(pid_file).read_text()))
    assert not bc._RUNNING


def test_a_measurement_that_takes_too_long_is_ended(compsize_here, tmp_path):
    pid_file = str(tmp_path / "pid")
    compsize_here["cmd"] = _sleeper(pid_file)
    with pytest.raises(bc.Stopped, match="longer than allowed"):
        bc.measure_here("media", limit=0.3, every=0.1)
    assert _ended(int(pathlib.Path(pid_file).read_text()))


def test_only_a_mounted_btrfs_pool_is_measured(monkeypatch):
    monkeypatch.setattr(share_compression, "_realpath", lambda p: p)
    monkeypatch.setattr(btrfs_maintenance, "mount_of", lambda pool_id: "/mnt/storage/media")
    mounts = [{"device": "/dev/sdb", "mountpoint": "/mnt/storage/media", "fstype": "xfs", "options": "rw"}]
    monkeypatch.setattr(share_compression, "read_mounts", lambda path=share_compression.MOUNTS: mounts)
    with pytest.raises(ValueError, match="not a mounted Btrfs pool"):
        bc._mount_of("media")
    mounts[0]["fstype"] = "btrfs"
    assert bc._mount_of("media") == "/mnt/storage/media"
    monkeypatch.setattr(btrfs_maintenance, "mount_of", lambda pool_id: "/mnt/storage/media/sub")
    with pytest.raises(ValueError):
        bc._mount_of("media")  # a folder inside the pool is not the pool's own mount
    mounts.append({"device": "/dev/nvme0n1p2", "mountpoint": "/", "fstype": "btrfs", "options": "rw"})
    monkeypatch.setattr(btrfs_maintenance, "mount_of", lambda pool_id: "/")
    with pytest.raises(ValueError, match="system disk"):
        bc._mount_of("media")


def test_the_pool_id_is_looked_up_as_a_btrfs_pool(monkeypatch):
    monkeypatch.setattr(btrfs_maintenance, "_resolve_btrfs_pool", lambda pool_id: (f"/mnt/storage/{pool_id}", False))
    assert btrfs_maintenance.mount_of("media") == "/mnt/storage/media"


# --- the door operation -----------------------------------------------------------------------


def test_the_door_operation_takes_only_a_pool_id(monkeypatch):
    seen = []
    monkeypatch.setattr(bc, "measure_here", lambda pool_id, gone: seen.append((pool_id, gone())) or {"ratio": 1.5})
    monkeypatch.setattr(host_door, "_audit", lambda *a: None)
    op = host_door.OPERATIONS["storage.btrfs_compsize"]
    assert op.args == {"pool_id": host_door.TEXT} and op.watches and op.at_once == 2
    ok = host_door.handle({"op": "storage.btrfs_compsize", "args": {"pool_id": "media"}}, 0)
    assert ok == {"ok": True, "result": {"ratio": 1.5}} and seen == [("media", False)]
    refused = [
        {"pool_id": "media", "mount": "/"},  # a path from the caller: never
        {"mount": "/mnt/storage/media"},
        {},
        {"pool_id": 5},
        {"pool_id": "media", "gone": True},  # the door gives `gone` itself
        {"pool_id": "x" * 129},
    ]
    for args in refused:
        reply = host_door.handle({"op": "storage.btrfs_compsize", "args": args}, 0)
        assert reply["ok"] is False, args
    for pool_id in ("/etc", "../root", "a/../../b", "-x"):
        reply = host_door.handle({"op": "storage.btrfs_compsize", "args": {"pool_id": pool_id}}, 0)
        assert reply["ok"] is False and reply["kind"] == "value", pool_id
    assert len(seen) == 1


def test_the_door_sees_its_caller_hang_up():
    a, b = socket.socketpair()
    with a, b:
        gone = host_door._gone(a)
        assert gone() is False
        b.close()
        assert gone() is True
    assert host_door._gone(None)() is False


def _short_socket_path() -> str:
    return os.path.join(tempfile.mkdtemp(prefix="kbd", dir="/tmp"), "d.sock")  # AF_UNIX paths are short


@pytest.fixture
def a_door(monkeypatch):
    """A door serving one test's connection on a socket of its own, for this process's own user."""
    path = _short_socket_path()
    monkeypatch.setattr(host_door, "allowed_uids", lambda: {os.getuid()})
    monkeypatch.setattr(host_door, "peer_uid", lambda conn: os.getuid())
    monkeypatch.setattr(host_door, "_audit", lambda *a: None)
    monkeypatch.setattr(host_door.grp, "getgrnam", lambda name: (_ for _ in ()).throw(KeyError(name)))
    server = threading.Thread(target=host_door.serve, args=(path,), kwargs={"rounds": 2}, daemon=True)
    server.start()
    end = time.monotonic() + 30
    while True:  # the file is there before the door listens: only a connection shows that it does
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                probe.connect(path)
            break
        except OSError:
            if time.monotonic() > end:
                raise
            time.sleep(0.02)
    yield path
    shutil.rmtree(os.path.dirname(path), ignore_errors=True)


def test_cancel_closes_the_door_connection_and_the_door_stops_compsize(a_door, monkeypatch):
    seen, stopped = {}, threading.Event()

    def measure_here(pool_id, gone):
        end = time.monotonic() + 30
        while not gone() and time.monotonic() < end:
            time.sleep(0.05)
        seen["gone"] = gone()
        stopped.set()
        raise bc.Stopped("The measurement was stopped: it was cancelled.")

    monkeypatch.setattr(bc, "measure_here", measure_here)
    asked = []
    with pytest.raises(door.DoorStopped):
        door.call_watched("storage.btrfs_compsize", lambda: len(asked) > 2 or asked.append(1), every=0.1, sock=a_door, pool_id="media")  # fmt: skip
    assert stopped.wait(35) and seen == {"gone": True}


def test_a_watched_call_brings_the_totals_back(a_door, monkeypatch):
    monkeypatch.setattr(
        bc, "measure_here", lambda pool_id, gone: {"disk_bytes": 3, "uncompressed_bytes": 6, "ratio": 2.0}
    )
    got = door.call_watched("storage.btrfs_compsize", lambda: False, every=0.1, sock=a_door, pool_id="media")
    assert got == {"disk_bytes": 3, "uncompressed_bytes": 6, "ratio": 2.0}


def test_a_watched_call_that_outlasts_its_time_is_lost(a_door, monkeypatch):
    monkeypatch.setattr(bc, "measure_here", lambda pool_id, gone: time.sleep(0.6) or {"ratio": 1.0})
    monkeypatch.setitem(door.LONG, "storage.btrfs_compsize", 0.2)
    with pytest.raises(door.DoorLost):
        door.call_watched("storage.btrfs_compsize", lambda: False, every=0.05, sock=a_door, pool_id="media")


def test_a_watched_calls_refusal_comes_back_as_a_door_error(a_door):
    with pytest.raises(door.DoorError) as e:
        door.call_watched("storage.btrfs_compsize", lambda: False, every=0.1, sock=a_door, pool_id="/etc")
    assert e.value.kind == "value"


class _Sock:
    """A door connection that answers with what it is given."""

    def __init__(self, *chunks):
        self.chunks = list(chunks)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def settimeout(self, t):
        pass

    def connect(self, path):
        pass

    def sendall(self, data):
        pass

    def recv(self, n):
        item = self.chunks.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def test_a_watched_call_that_loses_the_door_says_so(monkeypatch):
    def answering(*chunks):
        return SimpleNamespace(socket=lambda *a: _Sock(*chunks), AF_UNIX=socket.AF_UNIX, SOCK_STREAM=socket.SOCK_STREAM)

    monkeypatch.setattr(door, "socket", answering(ConnectionResetError()))
    with pytest.raises(door.DoorLost):
        door.call_watched("storage.btrfs_compsize", lambda: False, pool_id="media")
    monkeypatch.setattr(door, "socket", answering(b"x" * (door.MAX_REPLY + 1)))
    with pytest.raises(door.DoorError, match="too long"):
        door.call_watched("storage.btrfs_compsize", lambda: False, pool_id="media")
    monkeypatch.setattr(door, "socket", answering(TimeoutError(), b""))  # a quiet second, then the door left
    with pytest.raises(door.DoorError, match="refused"):
        door.call_watched("storage.btrfs_compsize", lambda: False, pool_id="media")


# --- the web process: kept results, jobs, Cancel ------------------------------------------------


@pytest.fixture
def kept(tmp_path, monkeypatch):
    path = tmp_path / "btrfs-savings.json"
    monkeypatch.setattr(btrfs_savings, "RESULTS", str(path))
    monkeypatch.setattr(btrfs_savings, "can_measure", lambda mountpoint: True)
    return path


def _wait_done(pool_id: str) -> None:
    for _ in range(200):
        if pool_id not in btrfs_savings._RUNNING:
            return
        time.sleep(0.02)
    raise AssertionError("the measurement did not end")


def _job(job_id: str) -> dict:
    from backend.services.jobs import job_manager

    found = job_manager.finished(job_id)
    assert found is not None
    return found


def test_a_measurement_is_kept_with_its_date_and_shown_with_the_pool(kept, monkeypatch):
    monkeypatch.setattr(btrfs_savings, "time", SimpleNamespace(time=lambda: 1_765_000_000.0, monotonic=time.monotonic))
    totals = {"disk_bytes": 30, "uncompressed_bytes": 40, "ratio": 1.33, "extra": "never kept"}
    job = btrfs_savings.start("media", "Media", owner="sam", measure=lambda pool_id, stop: totals)
    _wait_done("media")
    assert json.loads(kept.read_text()) == {
        "media": {"at": 1_765_000_000.0, "disk_bytes": 30, "uncompressed_bytes": 40, "ratio": 1.33}
    }
    assert btrfs_savings.state_of("media", "/mnt/storage/media") == {
        "can_measure": True,
        "measured": {"at": 1_765_000_000.0, "disk_bytes": 30, "uncompressed_bytes": 40, "ratio": 1.33},
    }
    done = _job(job)
    assert done["kind"] == "compress_measure" and done["status"] == "done" and done["owner"] == "sam"
    assert done["title_id"] == "jobs.compress_measure" and done["title_params"] == {"pool": "Media"}
    btrfs_savings._KEPT.clear()  # read again from the file after a restart
    assert btrfs_savings.state_of("media", "/mnt/storage/media")["measured"]["ratio"] == 1.33


def test_while_it_runs_it_shows_and_cancel_keeps_the_one_before(kept, monkeypatch):
    kept.write_text(json.dumps({"media": {"at": 5.0, "disk_bytes": 1, "uncompressed_bytes": 2, "ratio": 2.0}}))
    started = threading.Event()

    def measure(pool_id, stop):
        started.set()
        assert stop.wait(5)
        raise door.DoorStopped()

    job = btrfs_savings.start("media", "Media", measure=measure)
    assert started.wait(5)
    shown = btrfs_savings.state_of("media", "/mnt/storage/media")
    assert shown["measuring"]["job"] == job and shown["measured"]["ratio"] == 2.0
    with pytest.raises(ValueError, match="already_running"):
        btrfs_savings.start("media", "Media", measure=measure)
    assert btrfs_savings.cancel("media") is True
    _wait_done("media")
    assert _job(job)["status"] == "cancelled"
    after = btrfs_savings.state_of("media", "/mnt/storage/media")
    assert "measuring" not in after and "failed" not in after and after["measured"]["ratio"] == 2.0
    assert btrfs_savings.cancel("media") is False


def test_cancel_in_the_jobs_centre_stops_it_too(kept):
    from backend.services.jobs import job_manager

    started = threading.Event()

    def measure(pool_id, stop):
        started.set()
        assert stop.wait(5)
        raise door.DoorStopped()

    job = btrfs_savings.start("media", "Media", measure=measure)
    assert started.wait(5)
    assert job_manager.cancel(job, everyone=True)
    _wait_done("media")
    assert _job(job)["status"] == "cancelled"


def test_a_failed_measurement_says_why_until_the_next(kept):
    job = btrfs_savings.start(
        "media", "Media", measure=lambda pool_id, stop: (_ for _ in ()).throw(RuntimeError("compsize could not measure this pool (exit 1)."))
    )  # fmt: skip
    _wait_done("media")
    assert _job(job)["status"] == "error"
    failed = btrfs_savings.state_of("media", "/mnt/storage/media")["failed"]
    assert failed["error"] == "compsize could not measure this pool (exit 1)." and "measured" not in failed
    btrfs_savings.start(
        "media", "Media", measure=lambda pool_id, stop: {"disk_bytes": 1, "uncompressed_bytes": 1, "ratio": 1.0}
    )
    _wait_done("media")
    assert "failed" not in btrfs_savings.state_of("media", "/mnt/storage/media")


def test_measuring_goes_through_the_door_where_there_is_one(monkeypatch):
    stop = threading.Event()
    calls = []
    monkeypatch.setattr(door, "available", lambda sock=None: True)
    monkeypatch.setattr(door, "call_watched", lambda op, halt, **kw: calls.append((op, halt, kw)) or {"ratio": 1.0})
    assert btrfs_savings._measure("media", stop) == {"ratio": 1.0}
    assert calls == [("storage.btrfs_compsize", stop.is_set, {"pool_id": "media"})]

    def refused(op, halt, **kw):
        raise door.DoorError("pool_id must be a pool's name", "value")

    monkeypatch.setattr(door, "call_watched", refused)
    with pytest.raises(ValueError):
        btrfs_savings._measure("media", stop)
    monkeypatch.setattr(door, "call_watched", lambda op, halt, **kw: (_ for _ in ()).throw(door.DoorStopped()))
    with pytest.raises(door.DoorStopped):
        btrfs_savings._measure("media", stop)


def test_without_a_door_it_measures_here_and_cancel_is_a_stop(monkeypatch):
    stop = threading.Event()
    monkeypatch.setattr(door, "available", lambda sock=None: False)
    monkeypatch.setattr(bc, "measure_here", lambda pool_id, gone: {"ratio": 1.2, "asked": gone()})
    assert btrfs_savings._measure("media", stop) == {"ratio": 1.2, "asked": False}
    # Timeout (stop not set) raises RuntimeError, never DoorStopped
    monkeypatch.setattr(
        bc, "measure_here", lambda pool_id, gone: (_ for _ in ()).throw(bc.Stopped("it took longer than allowed"))
    )
    with pytest.raises(RuntimeError, match="longer than allowed"):
        btrfs_savings._measure("media", stop)
    monkeypatch.setattr(bc, "measure_here", lambda pool_id, gone: (_ for _ in ()).throw(bc.Stopped("")))
    with pytest.raises(RuntimeError, match="Measurement timed out"):
        btrfs_savings._measure("media", stop)
    # Cancel (stop set) raises DoorStopped
    stop.set()
    monkeypatch.setattr(bc, "measure_here", lambda pool_id, gone: (_ for _ in ()).throw(bc.Stopped("cancelled")))
    with pytest.raises(door.DoorStopped):
        btrfs_savings._measure("media", stop)


def test_companion_timeout_records_job_failed_not_cancelled(kept, monkeypatch):
    monkeypatch.setattr(door, "available", lambda sock=None: False)
    monkeypatch.setattr(
        bc,
        "measure_here",
        lambda pool_id, gone: (_ for _ in ()).throw(
            bc.Stopped("The measurement was stopped: it took longer than allowed.")
        ),
    )
    job = btrfs_savings.start("media", "Media")
    _wait_done("media")
    assert _job(job)["status"] == "error"
    failed = btrfs_savings.state_of("media", "/mnt/storage/media")["failed"]
    assert "longer than allowed" in failed["error"]


def test_concurrent_pool_measurements_never_overwrite_each_others_results(kept, monkeypatch):
    barrier = threading.Barrier(2, timeout=5)
    real_write = btrfs_savings.atomic_write_json
    writes_under_lock = []

    def slow_write(path, data):
        writes_under_lock.append(btrfs_savings._LOCK.locked())
        time.sleep(0.03)
        real_write(path, data)

    monkeypatch.setattr(btrfs_savings, "atomic_write_json", slow_write)

    def measure(pool_id, stop):
        barrier.wait()
        return {
            "disk_bytes": 10 if pool_id == "a" else 20,
            "uncompressed_bytes": 40,
            "ratio": 4.0 if pool_id == "a" else 2.0,
        }

    btrfs_savings.start("a", "Pool A", measure=measure)
    btrfs_savings.start("b", "Pool B", measure=measure)
    _wait_done("a")
    _wait_done("b")
    saved = json.loads(kept.read_text())
    assert set(saved) == {"a", "b"}
    assert saved["a"]["ratio"] == 4.0 and saved["b"]["ratio"] == 2.0
    assert set(btrfs_savings._results()) == {"a", "b"}
    assert writes_under_lock == [True, True]


def test_companion_measures_only_a_pool_its_container_sees(monkeypatch):
    monkeypatch.setattr(door, "available", lambda sock=None: False)
    monkeypatch.setattr(btrfs_savings.shutil, "which", lambda name: "/usr/bin/compsize")
    monkeypatch.setattr(btrfs_savings.os, "geteuid", lambda: 0)
    monkeypatch.setattr(share_compression, "_realpath", lambda p: p)
    mounts = [{"device": "/dev/sdb", "mountpoint": "/mnt/user", "fstype": "btrfs", "options": "rw"}]
    monkeypatch.setattr(share_compression, "read_mounts", lambda path=share_compression.MOUNTS: mounts)
    assert btrfs_savings.can_measure("/mnt/user") is True
    assert btrfs_savings.can_measure("/mnt/cache") is False  # the system beside's pool, not in the container
    assert btrfs_savings.can_measure("") is False
    mounts[0]["fstype"] = "fuse.shfs"
    assert btrfs_savings.can_measure("/mnt/user") is True  # kept for a while: read once
    btrfs_savings._KEPT.clear()
    assert btrfs_savings.can_measure("/mnt/user") is False
    monkeypatch.setattr(door, "available", lambda sock=None: True)
    assert btrfs_savings.can_measure("/mnt/cache") is True  # Kiboto OS: the root service measures


# --- the routes -----------------------------------------------------------------------------


@pytest.fixture
def pools(monkeypatch):
    from backend.api import storage
    from backend.hardware.pal.base import PlatformCapabilities, PlatformType, StoragePool

    rows = [
        StoragePool(id="media", name="Media", pool_type="btrfs_raid", fs_type="btrfs", mountpoint="/mnt/storage/media"),
        StoragePool(id="tank", name="tank", pool_type="zfs_mirror", fs_type="zfs"),
    ]
    caps = PlatformCapabilities(
        platform=PlatformType.GENERIC_LINUX, is_observer_mode=False, can_export_pools=False, can_manage_shares=False
    )
    adapter = SimpleNamespace(
        list_pools=lambda: rows,
        get_capabilities=lambda: caps,
        get_platform_type=lambda: caps.platform,
        is_storage_busy=lambda: False,
    )
    monkeypatch.setattr(storage, "get_storage_platform", lambda: adapter)
    monkeypatch.setattr(share_compression, "pool_savings", lambda fs, ds: {"shown": False} if fs == "btrfs" else {})
    return rows


def test_the_routes_measure_and_cancel_a_btrfs_pool(client, auth_headers, pools, kept, monkeypatch):
    started = []
    monkeypatch.setattr(btrfs_savings, "start", lambda pool_id, name, owner=None: started.append((pool_id, name)))
    base = "/api/storage/pools"
    assert client.get(f"{base}/gone/compress-savings", headers=auth_headers).status_code == 404
    assert client.get(f"{base}/tank/compress-savings", headers=auth_headers).status_code == 400
    assert client.get(f"{base}/media/compress-savings", headers=auth_headers).json() == {"can_measure": True}
    r = client.post(f"{base}/media/compress-savings/measure", headers=auth_headers)
    assert r.status_code == 200 and started == [("media", "Media")]
    rows = {p["id"]: p for p in client.get(base, headers=auth_headers).json()["pools"]}
    assert rows["media"]["compress_savings"] == {"shown": False, "can_measure": True}
    assert client.post(f"{base}/media/compress-savings/cancel", headers=auth_headers).status_code == 409
    btrfs_savings._RUNNING["media"] = {"since": 1.0, "stop": threading.Event(), "job": "job:x"}
    r = client.post(f"{base}/media/compress-savings/cancel", headers=auth_headers)
    assert r.status_code == 200 and btrfs_savings._RUNNING["media"]["stop"].is_set()
    monkeypatch.setattr(btrfs_savings, "start", lambda *a, **kw: (_ for _ in ()).throw(ValueError("already_running")))
    assert client.post(f"{base}/media/compress-savings/measure", headers=auth_headers).status_code == 409
    monkeypatch.setattr(btrfs_savings, "can_measure", lambda mountpoint: False)
    r = client.post(f"{base}/media/compress-savings/measure", headers=auth_headers)
    assert r.status_code == 409 and "Kiboto OS" in r.json()["detail"]


def test_only_an_admin_may_measure_or_cancel(client):
    from backend.api import storage

    scopes = {}
    for route in storage.router.routes:
        if "/compress-savings" in getattr(route, "path", ""):
            for dep in route.dependant.dependencies:
                req = getattr(dep.call, "required_scopes", None)
                if req:
                    scopes[(next(iter(route.methods)), route.path.rsplit("/", 1)[-1])] = set(req)
    assert scopes == {
        ("GET", "compress-savings"): {"storage:read", "system:view"},
        ("POST", "measure"): {"storage:admin"},
        ("POST", "cancel"): {"storage:admin"},
    }
    assert client.post("/api/storage/pools/media/compress-savings/measure").status_code in (401, 403)
