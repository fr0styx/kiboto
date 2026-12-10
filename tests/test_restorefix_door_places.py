"""After a whole-box restore on a fresh install the host door's own record of the places was empty: its
first start had found none, and the restore brought the web process's places back only afterwards.
No machine could start (its log was looked for in the data folder, hidden from its unit). The door now
takes the places it misses again, at its start and when the web process says a restore was applied,
with its own checks; and a machine whose folder is not there gets a start error that says so."""

import json
import os
import subprocess
import types

import pytest

from backend import config, door, door_places, main, runtime
from backend.services import host_door, vm_store, vm_unit


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A storage root with the pool `tank` mounted (as the kernel lists it), a data folder the web
    process writes, and the door's own record holding nothing, as a fresh install's first start left it."""
    store, data = tmp_path / "storage", tmp_path / "data"
    (store / "tank").mkdir(parents=True)
    (store / "other").mkdir()  # inside the storage folders, but no pool is mounted there
    (data / "storage").mkdir(parents=True)
    monkeypatch.setattr(config, "POOL_PATH", str(store))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [])
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(door_places, "FOLDER", str(tmp_path / "door"))
    monkeypatch.setattr(door_places, "PATH", str(tmp_path / "door" / "places.json"))
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(runtime, "native", lambda: True)
    monkeypatch.setattr(config, "reload_secret_key", lambda: False)  # test_restorefix_secret_key's
    pool = os.path.realpath(str(store / "tank"))
    info = tmp_path / "mountinfo"
    info.write_text(f"90 1 0:50 / {pool} rw,relatime shared:40 - zfs tank rw,xattr\n")
    kernel = door_places.live_pools
    monkeypatch.setattr(door_places, "live_pools", lambda mountinfo="", **_kw: kernel(str(info)))
    os.makedirs(door_places.FOLDER)
    with open(door_places.PATH, "w") as f:
        f.write("{}")
    return types.SimpleNamespace(store=store, data=data, pool=pool, info=info, tmp=tmp_path)


def _restored(b, homes=None, vms=None, apps=None):
    places = {k: v for k, v in (("homes", homes), ("vms", vms)) if v is not None}
    (b.data / "storage" / "places.json").write_text(json.dumps(places))
    if apps is not None:
        (b.data / "storage" / "apps_place.json").write_text(json.dumps({"root": apps}))


def _places(b):
    return {k: os.path.join(b.pool, f) for k, f in door_places.KINDS.items()}


def test_an_empty_record_takes_the_restored_places_at_the_doors_start(box, caplog):
    want = _places(box)
    _restored(box, homes=want["homes"], vms=want["vms"], apps=want["apps"])
    host_door._places_at_start()
    assert door_places._load() == want
    assert "into the door's own record again" in caplog.text
    assert oct(os.stat(door_places.PATH).st_mode & 0o777) == "0o600"
    assert door_places.adopt_missing() == {}  # nothing is missing any more


def test_a_recorded_place_is_never_replaced(box):
    with open(door_places.PATH, "w") as f:
        json.dump({"homes": os.path.join(box.pool, "people")}, f)
    want = _places(box)
    _restored(box, homes=want["homes"], vms=want["vms"])
    assert door_places.adopt_missing() == {"vms": want["vms"]}
    assert door_places.recorded("homes") == os.path.join(box.pool, "people")


def test_a_place_the_web_process_names_outside_a_mounted_pool_is_refused(box, caplog):
    outside = str(box.tmp / "system" / "units")
    not_mounted = os.path.realpath(str(box.store / "other")) + "/homes"
    _restored(box, homes=not_mounted, vms=outside, apps=box.pool)  # the pool's top itself is no place either
    assert door_places.adopt_missing() == {}
    assert door_places._load() == {}
    assert caplog.text.count("it is in no pool mounted now") == 3


def test_the_data_folders_machines_folder_may_be_taken_again(box):
    _restored(box, vms=str(box.data / "vms"))
    assert door_places.adopt_missing() == {"vms": str(box.data / "vms")}


def test_homes_and_machines_only_on_kiboto_os(box, monkeypatch):
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    want = _places(box)
    _restored(box, homes=want["homes"], vms=want["vms"], apps=want["apps"])
    assert door_places.adopt_missing() == {"apps": want["apps"]}


def test_nothing_without_a_pool_or_without_a_record(box, monkeypatch):
    want = _places(box)
    _restored(box, homes=want["homes"])
    box.info.write_text("")  # no pool mounted
    assert door_places.adopt_missing() == {}
    box.info.write_text(f"90 1 0:50 / {box.pool} rw - zfs tank rw\n")
    os.remove(door_places.PATH)
    assert door_places.adopt_missing() == {}  # the first start's adoption makes the record
    assert not os.path.exists(door_places.PATH)


def test_the_web_process_tells_the_door_and_the_door_reads_the_files_itself(box):
    op = host_door.OPERATIONS["restore.applied"]
    assert op.args == {}  # nothing the web process sends names a place
    want = _places(box)
    _restored(box, homes=want["homes"], vms=str(box.tmp / "elsewhere"))
    assert op.run()["places"] == ["homes"]
    assert door_places._load() == {"homes": want["homes"]}


def test_never_in_a_container(box, monkeypatch):
    monkeypatch.setattr(runtime, "native", lambda: False)
    _restored(box, homes=_places(box)["homes"])
    assert host_door.OPERATIONS["restore.applied"].run()["places"] == []
    assert door_places._load() == {}


def test_kiboto_tells_the_door_after_a_restore_once_the_pools_are_back(monkeypatch, caplog):
    import inspect

    calls = []
    monkeypatch.setattr(door, "available", lambda sock=None: False)
    main._door_after_restore()
    assert calls == []
    monkeypatch.setattr(door, "available", lambda sock=None: True)
    monkeypatch.setattr(door, "call", lambda op, **kw: calls.append(op) or {"places": ["homes", "vms"]})
    main._door_after_restore()
    assert calls == ["restore.applied"] and "took the restored places: homes, vms" in caplog.text

    def refused(op, **kw):
        raise door.DoorError("no such operation: restore.applied")

    monkeypatch.setattr(door, "call", refused)
    main._door_after_restore()
    assert "was not told about the restore" in caplog.text
    src = inspect.getsource(main.startup_system)
    assert src.index("_apply_staged_restore()") < src.index("_bring_pools_back()") < src.index("_door_after_restore()")


def test_the_staged_restore_says_what_it_moved(monkeypatch):
    from backend.services import backup_engine

    monkeypatch.setattr(backup_engine, "apply_staged_restore", lambda d: ["users.db"])
    assert main._apply_staged_restore() == ["users.db"]

    def boom(d):
        raise OSError("disk")

    monkeypatch.setattr(backup_engine, "apply_staged_restore", boom)
    assert main._apply_staged_restore() == []


def test_the_machines_log_follows_the_adopted_place(box, monkeypatch):
    monkeypatch.setenv(door.IN_DOOR, "1")
    got = {}
    monkeypatch.setattr(vm_unit, "start_here", lambda vm_id, argv, log, **_kw: got.update(log=log) or 7)
    run = host_door.OPERATIONS["vm.run_unit"].run
    qemu = ["/usr/bin/qemu-system-x86_64", "-name", "vm1"]
    with pytest.raises(ValueError, match="is not there"):  # the data folder's vms: no such machine there
        run("vm1", qemu, False, "")
    assert got == {}
    want = _places(box)
    os.makedirs(os.path.join(want["vms"], "vm1"))
    _restored(box, vms=want["vms"])
    host_door._places_at_start()
    assert vm_store.vm_file("vm1", "qemu.log") == os.path.join(want["vms"], "vm1", "qemu.log")
    assert run("vm1", qemu, False, "") == 7 and got["log"] == os.path.join(want["vms"], "vm1", "qemu.log")


def test_a_log_the_units_shell_cannot_open_no_longer_ends_the_machine(tmp_path):
    def unit_shell(log):
        return subprocess.run(  # noqa: S603  # the unit's own shell line, with a harmless program
            ["/bin/sh", "-c", vm_unit.LOG_SHELL, "kiboto-vm", "/bin/sh", "-c", "echo up; echo oops >&2"],
            env={"KB_LOG": str(log), "PATH": "/usr/bin:/bin"},
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    hidden = unit_shell(tmp_path / "missing" / "qemu.log")
    assert hidden.returncode == 0 and hidden.stdout == "up\n"
    assert "cannot be written" in hidden.stderr and "oops" in hidden.stderr
    log = tmp_path / "qemu.log"
    done = unit_shell(log)
    assert done.returncode == 0 and done.stdout == "up\n" and done.stderr == ""
    assert log.read_text() == "oops\n"
