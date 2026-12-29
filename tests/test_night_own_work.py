"""Work the job list does not show and a restart at night would cut off: each kind set to work once."""

import pathlib
import re
import threading
import time
import types

import pytest

from backend import incoming
from backend.fsutil import atomic_write_json
from backend.services import (
    docker_stacks,
    fed_backup_guest,
    git_stacks,
    iscsi_target,
    lxc_machines,
    netboot,
    nfs_engine,
    night_look,
    night_own_work,
    offsite_backup,
    sftp_engine,
    smb_sessions,
    term_sessions,
    tiering,
    two_way_sync,
    vm_store,
)

THREADS = night_own_work.THREADS


@pytest.fixture
def idle(tmp_path, monkeypatch):
    """A machine where nothing works: every part asked is the real one."""
    monkeypatch.setattr(night_own_work, "PROC", str(tmp_path / "proc"))
    monkeypatch.setattr(night_own_work, "THREADS", frozenset())  # what other tests may have left running
    monkeypatch.setattr(incoming, "at_work", lambda: "")
    monkeypatch.setattr(tiering, "_busy", set())
    monkeypatch.setattr(tiering, "STATE_FILE", str(tmp_path / "tiering.json"))
    monkeypatch.setattr(two_way_sync, "_RUNNING", set())
    monkeypatch.setattr(two_way_sync, "PAIRS_FILE", str(tmp_path / "pairs.json"))
    monkeypatch.setattr(vm_store, "MOVING", set())
    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", str(tmp_path / "vms.json"))
    monkeypatch.setattr(lxc_machines, "PATH", str(tmp_path / "light.json"))
    monkeypatch.setattr(offsite_backup, "_BUSY", set())
    monkeypatch.setattr(offsite_backup, "_RUNNING", {})
    monkeypatch.setattr(offsite_backup, "list_repos", lambda: [{"id": "r1", "name": "Attic"}])
    monkeypatch.setattr(fed_backup_guest, "_busy", set())
    monkeypatch.setattr(docker_stacks, "_APPLYING", set())
    monkeypatch.setattr(git_stacks, "_IN_FLIGHT", set())
    monkeypatch.setattr(netboot, "state", lambda: {"jobs": []})
    monkeypatch.setattr(term_sessions, "_BROKER", None)
    assert night_own_work.look() is None
    return tmp_path


def _title():
    why = night_own_work.look()
    assert why["code"] == "job" and why["title_id"].startswith("jobs.t.")
    return why["name"]


def test_files_being_moved_to_the_slower_storage(idle, monkeypatch):
    tiering._busy.add("f1")
    assert _title() == "Moving files between fast and slow storage"
    tiering._busy.clear()
    # its mover goes on when Kiboto alone starts again
    atomic_write_json(tiering.STATE_FILE, {"folders": [{"id": "f1", "name": "media"}]})
    monkeypatch.setattr(tiering, "_docker", lambda *a, **k: (200, {"State": {"Running": True}}))
    assert _title() == "Moving files between fast and slow storage"
    monkeypatch.setattr(tiering, "_docker", lambda *a, **k: (404, None))
    assert night_own_work.look() is None


def test_a_two_way_sync(idle):
    pair = {"id": "p1", "name": "Papers", "local": "/mnt/tank/papers", "remote": "office:papers"}
    atomic_write_json(two_way_sync.PAIRS_FILE, {"pairs": {"p1": pair}})
    two_way_sync._RUNNING.add("p1")
    assert _title() == "Keep papers in step with office"


def test_a_machine_that_is_restored_from_a_backup(idle):
    from backend.services import vm_backup

    atomic_write_json(vm_store.VMS_CONFIG_FILE, [{"id": "vm-1", "name": "media"}])
    with vm_backup.held("vm-1"):
        assert _title() == "Put back media"
    assert night_own_work.look() is None


def test_a_light_machine_being_made(idle, monkeypatch):
    made = []
    monkeypatch.setattr(lxc_machines, "_spawn", made.append)
    monkeypatch.setattr(lxc_machines, "containers", list)
    monkeypatch.setattr(lxc_machines, "_root", lambda *a, **k: None)
    lxc_machines.create({"name": "notes"}, "tank", "s", "sam")
    assert _title() == "Installing notes"
    made[0]()
    assert night_own_work.look() is None
    # one that was cut off keeps its note, and must not hold back every night
    lxc_machines._note("old", state="creating", created_at=time.time() - night_own_work.MAKING_SECS)
    assert night_own_work.look() is None


def test_the_store_of_a_backup_being_checked_or_tidied(idle):
    offsite_backup._BUSY.add("r1")
    assert _title() == "Offsite backup: Attic"
    offsite_backup._BUSY.clear()
    offsite_backup._RUNNING["r1"] = object()
    assert _title() == "Offsite backup: Attic"
    offsite_backup._RUNNING.clear()
    fed_backup_guest._busy.add("abcdefghij")
    assert _title() == f"Offsite backup: {fed_backup_guest.repo_id('abcdefghij')}"


@pytest.mark.parametrize("held", [(docker_stacks, "_APPLYING"), (git_stacks, "_IN_FLIGHT")])
def test_an_app_that_is_changed_and_looked_after(idle, held):
    getattr(*held).add("wiki")
    assert _title() == "Apply wiki"


def test_another_computer_installed_from_here_and_a_long_change(idle, monkeypatch):
    monkeypatch.setattr(
        netboot, "state", lambda: {"jobs": [{"state": "ended"}, {"state": "started", "started_at": time.time()}]}
    )
    assert _title() == "Work in the background"
    # it never said it had finished, and Kiboto has started again since: nothing clears that note
    old = {"state": "started", "started_at": time.time() - netboot.TOKEN_SECS}
    monkeypatch.setattr(netboot, "state", lambda: {"jobs": [old]})
    assert night_own_work.look() is None
    monkeypatch.setattr(netboot, "state", lambda: {"jobs": [{"state": "armed"}]})
    assert night_own_work.look() is None
    monkeypatch.setattr(incoming, "at_work", lambda: "change")
    assert _title() == "Work in the background"


def test_threads_that_are_seen_nowhere_else_count_by_their_names(idle, monkeypatch):
    monkeypatch.setattr(night_own_work, "THREADS", THREADS)
    done = threading.Event()
    t = threading.Thread(target=done.wait, name="malware-scan", daemon=True)
    t.start()
    try:
        assert _title() == "Work in the background"
    finally:
        done.set()
        t.join()


def test_each_name_is_one_a_thread_is_started_with():
    """Renamed there, it would silently not count any more."""
    backend = pathlib.Path(night_own_work.__file__).parents[1]
    code = "\n".join(p.read_text(encoding="utf-8") for p in backend.rglob("*.py") if p.name != "night_own_work.py")
    assert not [name for name in THREADS if not re.search(rf'(name=|_spawn\(\w+, )"{name}"', code)]


# --- what the kernel says ----------------------------------------------------------------------------------


@pytest.fixture
def proc(idle):
    def write(path, text):
        f = idle / "proc" / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)

    write("41/comm", "zfs\n")
    write("41/cmdline", "zfs\0list\0")  # Kiboto looks at its pools all the time
    write("42/comm", "rsync\n")
    write("42/cmdline", "/usr/bin/rsync\0--daemon\0--no-detach\0")  # waits for somebody
    write("43/comm", "rclone\n")
    write("self/comm", "cp\n")
    assert night_own_work.look() is None
    return write


@pytest.mark.parametrize(
    ("name", "line"),
    [
        ("zfs", "zfs\0receive\0-u\0tank/copy\0"),  # another machine's replication into this one
        ("btrfs", "btrfs\0receive\0--\0/mnt/tank\0"),
        ("borg", "borg\0serve\0"),
        ("restic", "restic\0-r\0/mnt/tank/r\0backup\0/srv/mount\0"),
        ("borg", "python3\0/usr/bin/borg\0create\0/mnt/tank/r::a\0mount\0"),
        ("rsync", "rsync\0--server\0-logDtpre\0.\0/mnt/tank\0"),
        ("cp", "cp\0-a\0a\0b\0"),
    ],
)
def test_a_copy_another_program_makes(proc, name, line):
    proc("99/comm", f"{name}\n")
    proc("99/cmdline", line)
    assert _title() == "Copy from another device"


@pytest.mark.parametrize(
    ("name", "line"),
    [
        ("rsync", ""),  # ended, and never asked how by what started it
        ("borg", "python3\0/usr/bin/borg\0mount\0/mnt/tank/r\0/mnt/look\0"),
        ("restic", "restic\0-r\0/mnt/tank/r\0mount\0/mnt/look\0"),
    ],
)
def test_what_has_ended_or_is_only_open_to_look_into_is_no_copy(proc, name, line):
    proc("99/comm", f"{name}\n")
    proc("99/cmdline", line)
    assert night_own_work.look() is None


def test_a_raid_the_kernel_builds_again_or_checks(proc):
    proc("mdstat", "Personalities : [raid1]\nmd0 : active raid1 sda1[0] sdb1[1]\n      976 blocks [2/2] [UU]\n")
    assert night_own_work.look() is None
    row = "md1 : active raid1 sdc1[0]\n      976 blocks [2/1] [U_]\n      [=>...]  {} =  9.1% (89/976) finish=75min\n"
    proc("mdstat", row.format("recovery"))
    assert _title() == "Rebuilding md1"
    proc("mdstat", row.format("check"))
    assert _title() == "Checking md1 for errors"


# --- other computers ----------------------------------------------------------------------------------------

HEAD = "  sl  local_address rem_address   st tx_queue\n"


def _opened(mask):
    ops = {"o": {"server_id": {"pid": "7"}, "access_mask": mask}}
    files = {"f": {"service_path": "/mnt/tank/macs", "filename": "x.sparsebundle/bands/1", "opens": ops}}
    return {"supported": True, "open_files": smb_sessions._extract_open_files(files)[0]}


def test_a_file_another_computer_writes_in_a_shared_folder(proc, monkeypatch):
    asked, answer = [], {"now": {"open_files": []}}
    monkeypatch.setattr(smb_sessions, "list_sessions", lambda: asked.append(1) or answer["now"])
    proc("net/tcp", HEAD + "   0: 00000000:01BD 00000000:0000 0A 0\n   1: 0A00020F:0050 0A000203:D2F0 01 0\n")
    assert night_own_work.look() is None and not asked  # nobody is connected: root is not asked
    proc("net/tcp6", HEAD + f"   0: {'0' * 32}:01BD {'0' * 32}:D2F0 01 0\n")
    assert night_own_work.look() is None and asked
    answer["now"] = _opened({"hex": "0x00120089", "text": "R"})
    assert night_own_work.look() is None  # only read
    answer["now"] = _opened({"hex": "0x0012019f", "text": "RW"})
    assert _title() == "Copy or open file on another computer"


@pytest.mark.parametrize(
    ("mask", "writes"),
    [
        ({"hex": "0x00100080"}, False),
        ({"hex": "0x4"}, True),
        ({"READ_DATA": True, "WRITE_DATA": False, "APPEND_DATA": False}, False),
        ({"WRITE_DATA": True}, True),
        ({"text": "RDONLY"}, False),
        ({"text": "RDWR"}, True),
        ({"text": "WRONLY"}, True),
        ("R", False),
        ({}, True),  # not said
        (None, True),
    ],
)
def test_how_a_file_is_open(mask, writes):
    assert _opened(mask)["open_files"][0]["writes"] is writes


def test_a_file_server_that_does_not_answer_counts_as_work(proc, monkeypatch):
    def broken():
        raise RuntimeError("no answer")

    assert night_look._own in night_look.LOOKS
    monkeypatch.setattr(night_look, "LOOKS", (night_look._own,))
    monkeypatch.setattr(smb_sessions, "list_sessions", broken)
    assert night_look.work() is None
    proc("net/tcp", HEAD + "   0: 0A00020F:01BD 0A000203:D2F0 01 0\n")
    assert night_look.work() == {"code": "unread"}


def test_a_device_that_sends_files(idle, monkeypatch):
    monkeypatch.setattr(incoming, "at_work", lambda: "file")
    assert _title() == "Copy from another device"


def test_a_command_in_a_terminal_kiboto_keeps(idle, monkeypatch):
    front = {"at_prompt": True}
    holder = types.SimpleNamespace(foreground=lambda: (front["at_prompt"], ""))
    session = types.SimpleNamespace(started=True, ended="", holder=holder)
    monkeypatch.setattr(term_sessions, "_BROKER", types.SimpleNamespace(sessions={"s": session}))
    assert night_own_work.look() is None
    front["at_prompt"] = False
    assert _title() == "Command in a terminal"
    session.ended = "closed"
    assert night_own_work.look() is None


@pytest.mark.parametrize("way", ["sftp", "iscsi", "nfs", ""])
def test_the_ways_that_do_not_tell_what_is_written(monkeypatch, way):
    sftp = types.SimpleNamespace(get_config=lambda: {"enabled": way == "sftp"})
    nfs = types.SimpleNamespace(list_exports=lambda: ["/mnt/tank/media"] if way == "nfs" else [])
    monkeypatch.setattr(sftp_engine, "get_sftp_engine", lambda: sftp)
    monkeypatch.setattr(nfs_engine, "get_nfs_engine", lambda: nfs)
    monkeypatch.setattr(iscsi_target, "enabled", lambda: way == "iscsi")
    assert night_own_work.unseen() is bool(way)
