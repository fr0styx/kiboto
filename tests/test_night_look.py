"""What a restart at night looks at (Kiboto OS): a passphrase nobody would type, work it would cut off, and
the machines around it. The real functions against made-up files and stand-ins for what they ask."""

import types

import pytest

from backend import door, encrypted_places  # noqa: F401
from backend.services import (
    boot_environments,
    drive_burn_in,
    drive_check,
    encrypted_folders,
    encrypted_shares,
    folder_zfs_shares,
    host_basics,
    host_power,
    host_set,
    jobs,
    night_look,
    night_machines,
    package_work,
    secure_boot,
    security_updates,
    system_disk_move,
)

# --- the system disk ----------------------------------------------------------------------------------------


@pytest.fixture
def disk(tmp_path, monkeypatch):
    """/sys as the kernel lays it out: disk("dm-1", "LVM-x", "vg-root", ["dm-0"])."""
    block = tmp_path / "block"
    block.mkdir()
    monkeypatch.setattr(night_look, "SYS_BLOCK", str(block))
    monkeypatch.setattr(night_look, "SYS_BTRFS", str(tmp_path / "btrfs"))
    monkeypatch.setattr(night_look, "CRYPTTAB", str(tmp_path / "crypttab"))
    monkeypatch.setattr(night_look, "KEYS_IN_IMAGE", str(tmp_path / "conf-hook"))

    def make(name, uuid="", dm_name="", slaves=()):
        (block / name / "slaves").mkdir(parents=True)
        for s in slaves:
            (block / name / "slaves" / s).mkdir()
        if uuid:
            (block / name / "dm").mkdir()
            (block / name / "dm" / "uuid").write_text(uuid + "\n")
            (block / name / "dm" / "name").write_text(dm_name + "\n")
        return f"/dev/{name}"

    make.tmp = tmp_path
    return make


def test_a_plain_disk_and_plain_lvm_need_nobody(disk):
    disk("sda2")
    assert night_look.asks_passphrase("/dev/sda2", "btrfs") is False
    # /dev/mapper alone says nothing: LVM without encryption
    assert night_look.asks_passphrase(disk("dm-0", "LVM-abc", "vg-root", ["sda2"]), "ext4") is False


def test_encryption_is_found_under_lvm_and_in_the_other_half_of_a_mirror(disk):
    disk("sda2")
    disk("dm-0", "CRYPT-LUKS2-0123-sda2_crypt", "sda2_crypt", ["sda2"])
    assert night_look.asks_passphrase(disk("dm-1", "LVM-abc", "vg-root", ["dm-0"]), "ext4") is True
    disk("sdb2")
    (disk.tmp / "btrfs" / "uuid" / "devices").mkdir(parents=True)
    for name in ("sdb2", "dm-0"):
        (disk.tmp / "btrfs" / "uuid" / "devices" / name).mkdir()
    assert night_look.asks_passphrase("/dev/sdb2", "btrfs") is True


@pytest.mark.parametrize(
    ("line", "asks"),
    [
        ("sda2_crypt UUID=1 none luks,discard", True),
        ("sda2_crypt UUID=1", True),
        ("sda2_crypt UUID=1 /etc/keys/root.key luks", False),  # the start-up image takes it along
        ("sda2_crypt UUID=1 /root/other.key luks", True),  # not one it takes: Debian then asks
        ("sda2_crypt UUID=1 none luks,tpm2-device=auto", True),  # it may ask for a PIN, said here or not
        ("sda2_crypt UUID=1 - tpm2-device=auto,tpm2-pin=yes", True),
    ],
)
def test_what_crypttab_proves(disk, line, asks):
    disk("sda2")
    root = disk("dm-0", "CRYPT-LUKS2-0123-sda2_crypt", "sda2_crypt", ["sda2"])
    (disk.tmp / "conf-hook").write_text('# KEYFILE_PATTERN="/nothing/*"\nKEYFILE_PATTERN="/etc/keys/*.key"\n')
    (disk.tmp / "crypttab").write_text(f"# a comment here\n{line}\n")
    assert night_look.asks_passphrase(root, "btrfs") is asks


@pytest.mark.parametrize(
    ("lines", "says"),
    [
        ("a UUID=1 none luks,tpm2-device=auto", {"code": "passphrase", "tpm": True}),
        ("a UUID=1 - tpm2-device=auto\nswap /dev/sda3 /dev/urandom swap\nold UUID=2 none noauto", {"tpm": True}),
        ("a UUID=1 none luks,tpm2-device=auto\nb UUID=2 none luks", {"tpm": None}),  # the other one does ask
        ("a UUID=1 none luks,tpm2-device=auto\nb UUID=2 /root/b.key luks", {"tpm": None}),
        ("a UUID=1 none luks", {"code": "passphrase", "tpm": None}),
        ("", {"tpm": None}),
    ],
)
def test_a_disk_the_tpm_opens_only_may_ask(disk, monkeypatch, lines, says):
    from backend.services import boot_environments

    disk("sda2")
    root = disk("dm-0", "CRYPT-LUKS2-0123-a", "a", ["sda2"])
    monkeypatch.setattr(boot_environments, "detect_root_layout", lambda: {"root_source": root, "root_fs": "btrfs"})
    (disk.tmp / "crypttab").write_text(lines + "\n")
    why = night_look.passphrase()
    assert {key: why.get(key) for key in says} == says


def test_a_crypttab_that_cannot_be_read_is_no_empty_one(disk, monkeypatch):
    disk("sda2")
    assert night_look.asks_passphrase("/dev/sda2", "ext4") is False  # there is none
    (disk.tmp / "crypttab").mkdir()  # there, and it cannot be read
    with pytest.raises(OSError):
        night_look.asks_passphrase("/dev/sda2", "ext4")
    monkeypatch.setattr(night_look, "_the_start_is_spoken_for", lambda: night_look.asks_passphrase("/dev/sda2", "ext4"))
    assert night_look.never() == {"code": "unsure"}


def test_another_disk_the_start_asks_for_counts_too(disk):
    disk("sda2")
    (disk.tmp / "crypttab").write_text("swap /dev/sda3 /dev/urandom swap\nold UUID=2 none noauto\n")
    assert night_look.asks_passphrase("/dev/sda2", "ext4") is False
    (disk.tmp / "crypttab").write_text("data UUID=3 none luks\n")
    assert night_look.asks_passphrase("/dev/sda2", "ext4") is True


def test_a_zfs_system_disk_is_asked_itself(monkeypatch):
    monkeypatch.setattr(host_basics, "run", lambda cmd, timeout=20: (0, "off"))
    assert night_look.asks_passphrase("rpool/ROOT/debian", "zfs") is False
    for answer in ((0, "aes-256-gcm"), (127, "no zfs")):
        monkeypatch.setattr(host_basics, "run", lambda cmd, timeout=20, answer=answer: answer)
        assert night_look.asks_passphrase("rpool/ROOT/debian", "zfs") is True


# --- never ---------------------------------------------------------------------------------------------------


@pytest.fixture
def able(monkeypatch, tmp_path):
    """A machine that starts without anyone."""
    layout = {"root_source": "/dev/sda2", "root_fs": "btrfs"}
    pools: list = []
    monkeypatch.setattr(boot_environments, "detect_root_layout", lambda: layout)
    monkeypatch.setattr(night_look, "passphrase", lambda: None)
    monkeypatch.setattr(host_power, "can", lambda action: {"ok": True})
    monkeypatch.setattr(boot_environments, "running_from_copy", lambda: False)
    monkeypatch.setattr(boot_environments, "noted_once", lambda data_dir: "")
    monkeypatch.setattr(boot_environments, "noted_promote", lambda data_dir: "")
    monkeypatch.setattr(boot_environments, "_booted_at", lambda: 1000.0)
    monkeypatch.setattr(host_set, "last_result", lambda: None)
    monkeypatch.setattr(security_updates, "FLAG", str(tmp_path / "flag"))
    monkeypatch.setattr(secure_boot, "status", lambda: "on")
    platform = types.SimpleNamespace(list_pools=lambda: pools)
    monkeypatch.setattr("backend.hardware.pal_storage.get_storage_platform", lambda: platform)
    monkeypatch.setattr("backend.hardware.pal.pool_encryption.key_status", lambda pool_id: {"auto_unlock": False})
    monkeypatch.setattr(encrypted_folders, "listing", list)
    monkeypatch.setattr(encrypted_shares, "states", dict)
    monkeypatch.setattr(folder_zfs_shares, "states", dict)
    assert night_look.never() is None
    return pools


def test_what_the_next_start_is_spoken_for(able, monkeypatch, tmp_path):
    cases = [
        (host_power, "can", lambda action: {"ok": False}, "no_command"),
        (boot_environments, "running_from_copy", lambda: True, "copy_now"),
        (boot_environments, "noted_once", lambda data_dir: "a-copy", "copy_next"),
        (boot_environments, "noted_promote", lambda data_dir: "a-copy", "copy_next"),
        (host_set, "last_result", lambda: {"result": "zfs_missing", "at": 2000.0}, "zfs"),
        (secure_boot, "status", lambda: "waiting", "secure_boot"),
        (night_look, "passphrase", lambda: {"code": "passphrase"}, "passphrase"),
    ]
    for module, name, stand_in, code in cases:
        with monkeypatch.context() as m:
            m.setattr(module, name, stand_in)
            assert night_look.never() == {"code": code}
    # it was built since: the machine has restarted after that try
    monkeypatch.setattr(host_set, "last_result", lambda: {"result": "zfs_missing", "at": 500.0})
    assert night_look.never() is None
    (tmp_path / "flag").write_text("6.12.73")
    assert night_look.never() == {"code": "zfs"}


def _pool(**state):
    return types.SimpleNamespace(**{"id": "tank", "name": "tank", "encrypted": True, "locked": False, **state})


def test_storage_that_would_stay_locked(able, monkeypatch):
    able.append(_pool(auto_unlock=False))
    assert night_look.never() == {"code": "pool", "name": "tank"}
    for fine in (_pool(auto_unlock=True), _pool(auto_unlock=False, locked=True), _pool(encrypted=False)):
        able[:] = [fine]
        assert night_look.never() is None
    monkeypatch.setattr("backend.hardware.pal.pool_encryption.key_status", lambda pool_id: {"auto_unlock": True})
    able[:] = [_pool(auto_unlock=False)]
    assert night_look.never() is None


def test_an_open_folder_that_waits_for_its_password(able, monkeypatch):
    row = {"name": "Letters", "unlocked": True, "unlock_at_start": False}
    monkeypatch.setattr(encrypted_folders, "listing", lambda: [row])
    assert night_look.never() == {"code": "folder", "name": "Letters"}
    monkeypatch.setattr(encrypted_folders, "listing", lambda: [{**row, "unlocked": False}])
    assert night_look.never() is None
    for module in (encrypted_shares, folder_zfs_shares):
        with monkeypatch.context() as m:
            m.setattr(module, "states", lambda: {"Taxes": {"unlocked": True, "open_at_start": False}})
            assert night_look.never() == {"code": "folder", "name": "Taxes"}
            m.setattr(module, "states", lambda: {"Taxes": {"unlocked": True, "open_at_start": True}})
            assert night_look.never() is None


def test_storage_that_cannot_be_read_counts_as_locked(able, monkeypatch):
    def lost():
        raise door.DoorError("no answer")

    monkeypatch.setattr(encrypted_folders, "listing", lost)
    assert night_look.never() == {"code": "unsure"}


# --- work -------------------------------------------------------------------------------------------------------


@pytest.fixture
def quiet(monkeypatch):
    """Nothing at work; a job manager and its sources of this test's own."""
    from backend.services import jobs_more, jobs_waits, thumb_prefetch  # noqa: F401  (they add their sources)

    manager, rows = jobs.JobManager(), {}
    monkeypatch.setattr(jobs, "job_manager", manager)
    monkeypatch.setattr(jobs, "SOURCES", {"made-up": (lambda: list(rows.values()), None)})
    monkeypatch.setattr(package_work, "update_at_work", lambda: False)
    monkeypatch.setattr(package_work, "_held", lambda path: False)
    monkeypatch.setattr(host_basics, "run", lambda cmd, timeout=20: (3, "inactive\n" * 4))
    monkeypatch.setattr(drive_check, "active", dict)
    monkeypatch.setattr(drive_burn_in, "running_count", lambda: 0)
    monkeypatch.setattr(system_disk_move, "under_way", lambda: False)
    monkeypatch.setattr(night_look, "LOOKS", (night_look._packages, night_look._drives, night_look._job))
    monkeypatch.setitem(jobs_more._POOL_CHECKS, "unread", False)
    assert night_look.work() is None

    def job(job_id, status="running", **more):
        rows.clear()
        rows[job_id] = jobs.Job(id=job_id, kind="x", title="Copy photos", status=status, **more)

    return types.SimpleNamespace(manager=manager, job=job, rows=rows)


def test_every_job_counts_unless_it_goes_on_by_itself(quiet):
    title = {"title_id": "jobs.t.backup", "title_params": {"name": "Photos"}}
    for job_id, status in (
        ("backup:1", "running"),
        ("faces:1", "running"),
        ("reindex:ai", "paused"),
        ("x:1", "queued"),
    ):
        quiet.job(job_id, status, **title)
        assert night_look.work() == {"code": "job", "name": "Copy photos", **title}
    for job_id, status in (
        ("thumbs:folder", "running"),
        ("aiindex:sync", "running"),
        ("wait:backup:1", "queued"),
        ("storage:check:tank", "paused"),
        ("backup:1", "done"),
    ):
        quiet.job(job_id, status)
        assert night_look.work() is None, job_id
    quiet.job("storage:check:tank")
    assert night_look.work()["code"] == "job"
    quiet.rows.clear()
    registered = quiet.manager.register("scan", "Look for doubles")
    assert night_look.work()["name"] == "Look for doubles"
    quiet.manager.finish(registered.id)
    assert night_look.work() is None


def test_the_kept_kinds_are_the_real_ones():
    from backend.services import jobs_more, jobs_waits, thumb_prefetch  # noqa: F401

    assert set(night_look.GOES_ON) <= set(jobs.SOURCES) and {"faces", "storage", "reindex"} <= set(jobs.SOURCES)


def test_drives_the_move_and_updates_count(quiet, monkeypatch):
    cases = [
        (drive_check, "active", lambda: {"sda": {}}, "drive_check"),
        (drive_burn_in, "running_count", lambda: 1, "drive_check"),
        (system_disk_move, "under_way", lambda: True, "move"),
        (package_work, "update_at_work", lambda: True, "kiboto"),
        (package_work, "_held", lambda path: True, "debian"),
        (host_basics, "run", lambda cmd, timeout=20: (0, "inactive\ninactive\nactivating\ninactive"), "debian"),
    ]
    for module, name, stand_in, code in cases:
        with monkeypatch.context() as m:
            m.setattr(module, name, stand_in)
            assert night_look.work() == {"code": code}


def test_what_cannot_be_read_counts_as_work(quiet, monkeypatch):
    def broken():
        raise OSError("gone")

    with monkeypatch.context() as m:
        m.setitem(jobs.SOURCES, "made-up", (broken, None))
        assert night_look.work() == {"code": "unread"}
        assert quiet.manager.list(everyone=True)["active"] == []  # the list for the page leaves it out
    monkeypatch.setattr(host_basics, "run", lambda cmd, timeout=20: (127, "no systemctl"))
    assert night_look.work() == {"code": "unread"}


# --- the machines ------------------------------------------------------------------------------------------------


@pytest.fixture
def machines(monkeypatch):
    """Two virtual and two light machines behind the real module."""
    up = {"v1", "notes", "print"}
    calls: list = []
    vm, lxc = night_machines.vm_qemu, night_machines.lxc_machines
    rows = [{"id": "v1", "name": "media", "state": "running"}, {"id": "v2", "name": "office", "state": "stopped"}]
    monkeypatch.setattr(vm, "_load_vms", lambda: rows)
    monkeypatch.setattr(vm, "_is_qemu_process_alive", lambda vm_id: vm_id in up)

    def shut_down_all(**how):
        calls.append(how)
        up.discard("v1")

    monkeypatch.setattr(vm, "shut_down_all", shut_down_all)
    monkeypatch.setattr(lxc, "usable", lambda: None)

    def containers():
        return [
            {"name": n, "state": "running" if n in up else "stopped", "autostart": n == "notes", "stop_timeout": 30}
            for n in ("notes", "print")
        ]

    def stop(name, force):
        calls.append((name, force))
        up.discard(name)

    monkeypatch.setattr(lxc, "containers", containers)
    monkeypatch.setattr(lxc, "stop", stop)
    monkeypatch.setattr(lxc, "start", lambda name: up.add(name))
    monkeypatch.setattr(night_machines, "_pause", lambda: up.discard("print"))
    return types.SimpleNamespace(up=up, calls=calls, vm=vm, lxc=lxc)


def test_machines_are_asked_and_never_turned_off_by_force(machines):
    now = night_machines.running()
    assert night_machines.count(now) == 3 and night_machines.saved(now) is False
    left = night_machines.shut_down(now)
    assert left == {"vms": [], "light": []}
    assert machines.calls[0] == {"turn_off": False}
    assert sorted(machines.calls[1:]) == [("notes", False), ("print", False)]


def test_a_virtual_machine_that_stays_up_spares_the_light_ones(machines, monkeypatch):
    monkeypatch.setattr(machines.vm, "shut_down_all", lambda **how: None)
    left = night_machines.shut_down(night_machines.running())
    assert [v["name"] for v in left["vms"]] == ["media"] and left["light"] == [] and machines.calls == []
    assert night_machines.wait_of(left) == night_machines.vm_household.shutdown_wait()


def test_a_light_machine_that_stays_up_is_named(machines, monkeypatch):
    def refuses(name, force):
        raise RuntimeError("lxc-stop failed")

    monkeypatch.setattr(machines.lxc, "stop", refuses)
    left = night_machines.shut_down(night_machines.running())
    assert [c["name"] for c in left["light"]] == ["notes", "print"] and night_machines.wait_of(left) == 30


def test_a_light_machine_with_a_long_time_is_waited_for(machines, monkeypatch):
    def slow(name, force):
        if name == "print":
            raise door.DoorLost("the door did not finish answering (timeout)")
        machines.up.discard(name)

    monkeypatch.setattr(machines.lxc, "stop", slow)
    assert night_machines.shut_down(night_machines.running()) == {"vms": [], "light": []}


def test_only_what_stopped_is_started_again(machines):
    before = night_machines.running()
    machines.up -= {"v1", "print"}
    started = []
    assert night_machines.start_again(before, lambda vm_id: started.append(vm_id) or "") == {"vms": [], "light": []}
    assert started == ["v1"] and "print" in machines.up
    up = night_machines.still_running(before)
    assert [v["id"] for v in up["vms"]] == ["v1"] or up["vms"] == []
    assert night_machines.without(before, before) == {"vms": [], "light": []}


@pytest.mark.parametrize("why, found", [("not_here", []), ("off", ["notes", "print"])])
def test_light_machines_that_run_count_although_the_feature_is_off(machines, monkeypatch, why, found):
    def off():
        raise machines.lxc.Unavailable(why)

    monkeypatch.setattr(machines.lxc, "usable", off)
    assert [c["name"] for c in night_machines.running()["light"]] == found


@pytest.mark.parametrize(
    ("code", "said", "reads"),
    [
        (0, "no pools available", True),
        (127, "Command not found: zpool", True),
        (1, "The ZFS modules are not loaded.\nTry running 'modprobe zfs' as root to load them.", True),
        (124, "Command timed out", False),
        (1, "cannot open '/dev/zfs'", False),
    ],
)
def test_a_pool_that_does_not_answer_counts_as_work_at_night_only(quiet, monkeypatch, code, said, reads):
    from backend.hardware import pal_storage
    from backend.hardware.pal import pool_registry
    from backend.services import jobs_more

    class Adapter:
        def get_platform_type(self):
            return "x"

        def _run_cmd(self, cmd):
            return code, "", said

        def is_storage_busy(self):
            return False

    monkeypatch.setattr(pal_storage, "get_storage_platform", Adapter)
    monkeypatch.setattr(pool_registry, "load", lambda: [])
    monkeypatch.setattr(jobs_more, "_POOL_CHECKS", {"at": 0.0, "jobs": []})
    monkeypatch.setitem(jobs.SOURCES, "storage", (jobs_more._storage_checks, None))
    assert night_look.work() == (None if reads else {"code": "unread"})
    assert jobs_more._storage_checks() == []  # the job list says what it always said


def test_a_btrfs_pool_that_does_not_answer_counts_as_work_too(quiet, monkeypatch):
    from backend.hardware import pal_storage
    from backend.hardware.pal import pool_registry
    from backend.services import jobs_more

    class Adapter:
        answers = True

        def get_platform_type(self):
            return "x"

        def is_storage_busy(self):
            return False

        def scrub_result_of(self, name):
            if not self.answers:
                raise RuntimeError(f"{name} does not answer")
            return {"state": "none"}

    monkeypatch.setattr(pal_storage, "get_storage_platform", Adapter)
    monkeypatch.setattr(pool_registry, "load", lambda: [{"name": "media", "fs_type": "btrfs"}])
    monkeypatch.setattr(jobs_more, "_balance_job", lambda _row: None)
    monkeypatch.setattr(jobs_more, "_POOL_CHECKS", {"at": 0.0, "jobs": []})
    monkeypatch.setitem(jobs.SOURCES, "storage", (jobs_more._storage_checks, None))
    assert night_look.work() is None
    jobs_more._POOL_CHECKS["at"], Adapter.answers = 0.0, False
    assert night_look.work() == {"code": "unread"}
