"""lxcext4-1: a light machine on a pool of plain folders (ext4) takes no access list its pool hands down.

The pool's top folder carries a default access list for Kiboto's web user (a host number). A machine's disk made
as a plain folder there took it, and so did every file put in the disk: the machine's own programs then failed
where they copy a file with its permissions (keyboard-configuration's script: "cp: preserving permissions ...
Invalid argument", so Add a desktop stopped), and the web user could read inside the machine. A new disk folder
starts without it; a disk made before is tidied at the machine's start and before a desktop is added (walked
through held folders, never through a link); entries for the machine's own numbers stay. When apt-get still
fails inside the machine, Add a desktop says what stopped it in plain words."""

import os
import struct
import subprocess
from types import SimpleNamespace

import pytest

from backend.services import lxc_desktop, lxc_disks, lxc_host
from backend.services import lxc_rules as r

FIRST = 1048576  # the machine's root on the host
HIGH = FIRST + r.SLICE
WEB = 999  # Kiboto's web user on the host
USER_OBJ, USER, GROUP_OBJ, GROUP, MASK, OTHER = 0x01, 0x02, 0x04, 0x08, 0x10, 0x20


def acl(*entries):
    return struct.pack("<I", 2) + b"".join(struct.pack("<HHI", t, p, i) for t, p, i in entries)


def entries(raw):
    return [struct.unpack_from("<HHI", raw, at) for at in range(4, len(raw), 8)]


ANY = 0xFFFFFFFF
# what a pool's top folder hands down (default list) and what a file made under it then has (access list)
HANDED_DEFAULT = acl((USER_OBJ, 7, ANY), (USER, 7, WEB), (GROUP_OBJ, 5, ANY), (MASK, 7, ANY), (OTHER, 5, ANY))
HANDED_FILE = acl((USER_OBJ, 6, ANY), (USER, 7, WEB), (GROUP_OBJ, 5, ANY), (MASK, 4, ANY), (OTHER, 4, ANY))
# the machine's own: systemd's journal list for its adm group (gid 4 inside)
OWN = acl((USER_OBJ, 7, ANY), (GROUP_OBJ, 5, ANY), (GROUP, 5, FIRST + 4), (MASK, 5, ANY), (OTHER, 5, ANY))


# --- the lists themselves ---------------------------------------------------------------------------------


def test_a_handed_down_access_list_turns_back_into_its_mode_bits():
    out = lxc_disks.kept_acl(HANDED_FILE, FIRST, HIGH, default=False)
    # no one named is left: the group keeps only what the mask let it have (r-x & r-- = r--), and the mask goes
    assert entries(out) == [(USER_OBJ, 6, ANY), (GROUP_OBJ, 4, ANY), (OTHER, 4, ANY)]


def test_a_handed_down_default_list_goes_and_the_machines_own_lists_stay():
    assert lxc_disks.kept_acl(HANDED_DEFAULT, FIRST, HIGH, default=True) == b""
    assert lxc_disks.kept_acl(OWN, FIRST, HIGH, default=False) is None
    assert lxc_disks.kept_acl(OWN, FIRST, HIGH, default=True) is None
    mixed = acl((USER_OBJ, 7, ANY), (USER, 7, WEB), (GROUP_OBJ, 5, ANY), (GROUP, 5, FIRST + 4), (MASK, 7, ANY),
                (OTHER, 5, ANY))  # fmt: skip
    kept = entries(lxc_disks.kept_acl(mixed, FIRST, HIGH, default=False))
    assert (USER, 7, WEB) not in kept and (GROUP, 5, FIRST + 4) in kept and (MASK, 7, ANY) in kept
    assert lxc_disks.kept_acl(b"\x02\x00\x00\x00\x01", FIRST, HIGH, default=False) is None  # not a list: left alone


# --- new disks ------------------------------------------------------------------------------------------------


@pytest.fixture
def lists(monkeypatch):
    """The file system's access lists as a table by inode, reached the ways the code reaches them: a path (its last
    part never followed), a held folder's descriptor, or /proc/self/fd/<held folder>/<name>. Every change recorded."""
    table, changes = {}, []

    def where(target, follow_symlinks=True):
        if isinstance(target, int):
            return os.fstat(target).st_ino
        if target.startswith("/proc/self/fd/"):
            fd, name = target[len("/proc/self/fd/") :].split("/", 1)
            return os.stat(name, dir_fd=int(fd), follow_symlinks=False).st_ino
        return os.stat(target, follow_symlinks=follow_symlinks).st_ino

    def get(target, name, follow_symlinks=True):
        try:
            return table[(where(target, follow_symlinks), name)]
        except KeyError:
            raise OSError(61, "No data available") from None

    def put(target, name, value, follow_symlinks=True):
        changes.append(("set", where(target, follow_symlinks), name))
        table[(where(target, follow_symlinks), name)] = value

    def drop(target, name, follow_symlinks=True):
        key = (where(target, follow_symlinks), name)
        changes.append(("drop", *key))
        if key not in table:
            raise OSError(61, "No data available")
        del table[key]

    monkeypatch.setattr(os, "getxattr", get, raising=False)
    monkeypatch.setattr(os, "setxattr", put, raising=False)
    monkeypatch.setattr(os, "removexattr", drop, raising=False)

    def give(path, name, value):
        table[(os.lstat(path).st_ino, name)] = value

    def of(path, name):
        return table.get((os.lstat(path).st_ino, name))

    return SimpleNamespace(table=table, changes=changes, give=give, of=of)


ACCESS, DEFAULT = lxc_disks.ACLS


def test_a_new_plain_folder_disk_starts_without_what_its_pool_hands_down(tmp_path, monkeypatch, lists):
    pool = tmp_path / "docs"
    (pool / "lxc").mkdir(parents=True)
    monkeypatch.setattr(lxc_host, "companion", lambda: False)
    monkeypatch.setattr(lxc_host, "check_pool", lambda p: str(p))
    monkeypatch.setattr(lxc_host, "_mount_of", lambda p: ("ext4", "/dev/sdb1"))
    real_mkdir = os.mkdir

    def mkdir(path, mode=0o777, **kw):  # what the kernel does under a folder with a default list
        real_mkdir(path, mode, **kw)
        lists.give(path, ACCESS, HANDED_FILE)
        lists.give(path, DEFAULT, HANDED_DEFAULT)

    monkeypatch.setattr(os, "mkdir", mkdir)
    disk = lxc_host.make_disk("web-1", str(pool))
    assert disk["backing"] == "dir"
    assert lists.of(disk["rootfs"], ACCESS) is None and lists.of(disk["rootfs"], DEFAULT) is None
    # an extra disk beside it too
    rec = {"spec": r.checked_spec({"name": "web-1", "distro": "debian", "release": "trixie", "cpus": 1,
                                   "memory_mb": 512, "network": "nat", "shares": [], "nesting": False,
                                   "autostart": False}),  # fmt: skip
           "disk": disk, "id_base": os.getuid(), "id_index": 0}  # fmt: skip
    monkeypatch.setattr(os, "chown", lambda *a, **k: None)
    extra = lxc_disks.make_extra(rec, "d1", 0, lambda *a, **k: None)
    assert lists.of(extra["path"], ACCESS) is None and lists.of(extra["path"], DEFAULT) is None


# --- disks made before -------------------------------------------------------------------------------------


@pytest.fixture
def old_disk(tmp_path, lists):
    """A disk made before the fix: every file and folder with what the pool handed down; the journal with the
    machine's own list; a link to a folder outside (with a list of its own) that must never be followed."""
    top = tmp_path / "lxc" / "web-1"
    (top / "etc" / "default").mkdir(parents=True)
    (top / "var" / "log" / "journal").mkdir(parents=True)
    (top / "etc" / "default" / "keyboard").write_text('XKBLAYOUT="us"\n')
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret").write_text("x")
    os.symlink(outside, top / "etc" / "elsewhere")
    os.symlink(outside / "secret", top / "etc" / "secret-link")
    for d in (top, top / "etc", top / "etc" / "default", top / "var", top / "var" / "log"):
        lists.give(d, ACCESS, HANDED_FILE)
        lists.give(d, DEFAULT, HANDED_DEFAULT)
    lists.give(top / "etc" / "default" / "keyboard", ACCESS, HANDED_FILE)
    lists.give(top / "var" / "log" / "journal", ACCESS, OWN)
    lists.give(top / "var" / "log" / "journal", DEFAULT, OWN)
    for p in (outside, outside / "secret"):
        lists.give(p, ACCESS, HANDED_FILE)
        lists.give(p, DEFAULT, HANDED_DEFAULT)
    return SimpleNamespace(top=str(top), outside=outside)


def _rec(top, privileged=False):
    spec = r.checked_spec({"name": "web-1", "distro": "debian", "release": "trixie", "cpus": 1, "memory_mb": 512,
                           "network": "nat", "shares": [], "nesting": False, "autostart": False})  # fmt: skip
    if privileged:
        spec["privileged"] = True
    return {"spec": spec, "disk": {"rootfs": top, "backing": "dir"}, "id_base": FIRST, "id_index": 0}


def test_an_old_disk_loses_what_was_handed_down_and_keeps_its_own(old_disk, lists):
    changed = lxc_disks.tidy_acls(_rec(old_disk.top))
    top = old_disk.top
    assert changed == 11  # five folders' two lists each, and the keyboard file's
    for d in (top, f"{top}/etc", f"{top}/etc/default", f"{top}/var", f"{top}/var/log"):
        assert lists.of(d, DEFAULT) is None
        assert entries(lists.of(d, ACCESS)) == [(USER_OBJ, 6, ANY), (GROUP_OBJ, 4, ANY), (OTHER, 4, ANY)]
    assert entries(lists.of(f"{top}/etc/default/keyboard", ACCESS)) == [(USER_OBJ, 6, ANY), (GROUP_OBJ, 4, ANY),
                                                                         (OTHER, 4, ANY)]  # fmt: skip
    assert lists.of(f"{top}/var/log/journal", ACCESS) == OWN and lists.of(f"{top}/var/log/journal", DEFAULT) == OWN
    # nothing through a link: the folder and file outside keep theirs
    assert lists.of(old_disk.outside, DEFAULT) == HANDED_DEFAULT
    assert lists.of(old_disk.outside / "secret", ACCESS) == HANDED_FILE
    # the top folder last (a stop half-way is finished next time), and a tidied disk is not walked again
    assert lists.changes[-1][1] == os.lstat(top).st_ino
    lists.changes.clear()
    assert lxc_disks.tidy_acls(_rec(old_disk.top)) == 0 and lists.changes == []


def test_a_privileged_machine_and_a_missing_disk_are_left_alone(old_disk, lists, tmp_path):
    assert lxc_disks.tidy_acls(_rec(old_disk.top, privileged=True)) == 0
    assert lxc_disks.tidy_tree(str(tmp_path / "gone"), FIRST, HIGH) == 0
    assert lxc_disks.tidy_tree(f"{old_disk.top}/etc/elsewhere", FIRST, HIGH) == 0  # a link, not a folder
    assert lists.changes == []


def test_the_start_tidies_and_a_failure_never_stops_it(monkeypatch):
    seen = []
    monkeypatch.setattr(lxc_disks, "tidy_acls", lambda rec: seen.append(rec) or 3)
    lxc_host._tidy_acls({"spec": {"name": "web-1"}})
    assert seen
    monkeypatch.setattr(lxc_disks, "tidy_acls", lambda rec: (_ for _ in ()).throw(OSError(13, "denied")))
    lxc_host._tidy_acls({"spec": {"name": "web-1"}})  # logged, the machine starts


# --- Add a desktop: tidied first; what stopped apt-get, in plain words ---------------------------------------


@pytest.fixture
def guest(monkeypatch):
    calls, answers = [], {}

    def run_bounded(cmd, timeout, input=b"", capture_output=True):
        calls.append(list(cmd))
        inner = cmd[cmd.index("--") + 1 :]
        rc, out = answers.get(inner[0], (0, b""))
        if inner[0] == "df":
            out = b"Filesystem 1024-blocks Used Available Capacity Mounted on\nrootfs 9000000 1 8000000 1% /\n"
        return subprocess.CompletedProcess(cmd, rc, out, b"")

    from backend import proc

    monkeypatch.setattr(proc, "run_bounded", run_bounded)
    monkeypatch.setattr(lxc_host, "read_record", lambda name: {"spec": {"distro": "debian"}})
    monkeypatch.setattr(lxc_host, "state_of", lambda name: "running")
    monkeypatch.setattr(lxc_host, "lxcpath", lambda: "/var/lib/kiboto/lxc")
    return SimpleNamespace(calls=calls, answers=answers)


def test_the_check_step_tidies_the_disk_first(guest, monkeypatch):
    seen = []
    monkeypatch.setattr(lxc_disks, "tidy_acls", lambda rec: seen.append(rec) or 0)
    assert lxc_desktop.step_here("lab", "check", "sam", "") == {"step": "check"}
    assert seen == [{"spec": {"distro": "debian"}}]
    monkeypatch.setattr(lxc_disks, "tidy_acls", lambda rec: (_ for _ in ()).throw(KeyError("disk")))
    assert lxc_desktop.step_here("lab", "check", "sam", "") == {"step": "check"}  # goes on; apt says the rest


SETUP_FAILED = b"""Setting up keyboard-configuration (1.242~deb13u1) ...
cp: preserving permissions for '/etc/default/keyboard.tmp': Invalid argument
dpkg: error processing package keyboard-configuration (--configure):
 installed keyboard-configuration package post-installation script subprocess returned error exit status 1
Errors were encountered while processing:
 keyboard-configuration
E: Sub-process /usr/bin/dpkg returned an error code (1)
"""


@pytest.mark.parametrize(
    ("said", "rc", "code", "words"),
    [
        (SETUP_FAILED, 100, "failed", "The package keyboard-configuration could not be set up inside lab."),
        (
            b"dpkg: error processing archive /var/cache/apt/archives/xrdp_0.10.1-3_amd64.deb (--unpack):\n",
            100,
            "failed",
            "The package xrdp could not be unpacked inside lab.",
        ),  # fmt: skip
        (
            b"E: Could not get lock /var/lib/dpkg/lock-frontend. It is held by process 412 (unattended-upgr)\n",
            100,
            "failed",
            "Another program is installing software inside lab. Try again when it has finished.",
        ),  # fmt: skip
        (
            b"E: You don't have enough free space in /var/cache/apt/archives/.\n",
            100,
            "disk",
            "lab ran out of space while installing.",
        ),  # fmt: skip
        (b"E: Unable to locate package xorgxrdp\n", 100, "failed", "The package servers of lab don't offer xorgxrdp."),
        (
            b"E: dpkg was interrupted, you must manually run 'dpkg --configure -a' to correct the problem.\n",
            100,
            "failed",
            "An earlier install inside lab was interrupted. Run dpkg --configure -a in its terminal, then try again.",
        ),  # fmt: skip
        (b"", 124, "failed", "apt-get inside lab took too long and was stopped."),
        (b"E: something new\n", 100, "failed", "Installing software inside lab stopped (apt-get exit 100)."),
    ],
)
def test_a_failed_install_says_what_stopped_it(guest, said, rc, code, words):
    guest.answers["apt-get"] = (rc, said)
    with pytest.raises(lxc_desktop.DesktopError) as got:
        lxc_desktop.step_here("lab", "install", "sam", "")
    assert lxc_desktop.code_of(got.value) == code
    assert lxc_desktop.words_of(got.value) == words


def test_other_programs_and_offline_package_lists_keep_their_words(guest):
    guest.answers["apt-get"] = (100, b"Temporary failure resolving 'deb.debian.org'\n")
    with pytest.raises(lxc_desktop.DesktopError, match="no_network"):
        lxc_desktop.step_here("lab", "lists", "sam", "")
    guest.answers["systemctl"] = (1, b"Failed to restart\n")
    with pytest.raises(lxc_desktop.DesktopError) as got:
        lxc_desktop.step_here("lab", "start", "sam", "")
    assert lxc_desktop.words_of(got.value) == "systemctl failed inside lab (exit 1)."


def test_a_file_with_a_second_name_is_left_alone(old_disk, lists):
    """A hostile machine could hard-link a household file it sees through a shared folder on the same pool into its
    own disk: its people's named entries are not the machine's to change, so a file with two names is skipped."""
    top = old_disk.top
    shared = old_disk.outside / "household.txt"
    shared.write_text("ours")
    lists.give(shared, ACCESS, HANDED_FILE)
    os.link(shared, f"{top}/etc/household-link")
    os.mkfifo(f"{top}/etc/pipe")
    lxc_disks.tidy_acls(_rec(top))
    assert lists.of(shared, ACCESS) == HANDED_FILE  # untouched through its second name
    assert entries(lists.of(f"{top}/etc/default/keyboard", ACCESS)) == [(USER_OBJ, 6, ANY), (GROUP_OBJ, 4, ANY),
                                                                         (OTHER, 4, ANY)]  # fmt: skip
