"""The boot loader's disk at an install (packaging/image/boot-files.sh disk): the one that holds the new
system's /boot, never simply the machine's first."""

import os
import pathlib
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "packaging/image/boot-files.sh"
# stands for debconf: the answer and its "seen" mark are files; the real one's channel is the output
CONFMODULE = """
if [ -z "$DEBCONF_REDIR" ]; then DEBCONF_REDIR=1; fi
db_get() { RET=$(cat "$STATE/answer"); echo "GET $1"; }
db_set() { printf '%s' "$2" > "$STATE/answer"; echo "SET $1"; }
db_fset() { echo "$3" > "$STATE/$2"; echo "FSET $1"; }
"""


@pytest.fixture
def machine(tmp_path):
    return Machine(tmp_path)


class Machine:
    """Block devices as Linux shows them in /sys, what is mounted, and the installer's answer."""

    def __init__(self, tmp: pathlib.Path):
        self.tmp, self.sys, self.root = tmp, tmp / "sys", tmp / "di"
        (self.sys / "class/block").mkdir(parents=True)
        (tmp / "confmodule").write_text(CONFMODULE)
        (tmp / "bin").mkdir()
        (tmp / "bin/logger").write_text(f'#!/bin/sh\necho "$*" >> {tmp}/log\n')
        (tmp / "bin/logger").chmod(0o755)
        (tmp / "log").write_text("")
        self.answer("", "false")  # Kiboto's answers leave it open

    def answer(self, value: str, seen: str = "true") -> None:
        (self.tmp / "answer").write_text(value)
        (self.tmp / "seen").write_text(seen + "\n")

    def _add(self, name: str, at: pathlib.Path) -> pathlib.Path:
        at.mkdir(parents=True)
        (self.sys / "class/block" / name).symlink_to(at)
        return at

    def disk(self, name: str, *parts: str) -> None:
        at = self._add(name, self.sys / "devices/pci" / name)
        (at / "device").mkdir()
        (at / "slaves").mkdir()
        for part in parts:
            (self._add(part, at / part) / "partition").write_text("1\n")

    def upper(self, name: str, *lower: str, mapped: str = "") -> None:
        at = self._add(name, self.sys / "devices/virtual/block" / name)
        for one in lower:
            (at / "slaves" / one).mkdir(parents=True)
        if mapped:
            (at / "dm").mkdir()
            (at / "dm/name").write_text(mapped + "\n")

    def btrfs(self, *devices: str) -> None:
        for one in devices:
            (self.sys / "fs/btrfs/0a1b/devices" / one).mkdir(parents=True)

    def run(self, *mounts: str, fails: bool = False) -> tuple[str, str, str]:
        (self.tmp / "mounts").write_text("".join(f"{m} btrfs rw 0 0\n" for m in ("proc /proc", *mounts)))
        env = {
            "PATH": f"{self.tmp}/bin:/usr/bin:/bin",
            "STATE": str(self.tmp),
            "KIBOTO_INSTALLER_ROOT": str(self.root),
            "KIBOTO_SYS": str(self.sys),
            "KIBOTO_MOUNTS": str(self.tmp / "mounts"),
            "KIBOTO_CONFMODULE": str(self.tmp / "confmodule"),
        }
        done = subprocess.run(["sh", SCRIPT, "disk"], env=env, capture_output=True, text=True, timeout=30)
        assert bool(done.returncode) is fails, done.stderr
        assert not [line for line in done.stdout.splitlines() if not line.startswith(("GET ", "SET ", "FSET "))]
        return (self.tmp / "answer").read_text(), (self.tmp / "seen").read_text().strip(), done.stdout


def test_the_disk_of_the_new_system_not_the_machines_first(machine):
    for pool in ("sda", "sdb"):
        machine.disk(pool, f"{pool}1")
    machine.disk("sdc", "sdc1", "sdc2")
    assert machine.run("/dev/sda1 /mnt/other", "/dev/sdc2 /target")[:2] == ("/dev/sdc", "true")
    assert "the boot loader goes to /dev/sdc" in (machine.tmp / "log").read_text()


@pytest.mark.parametrize(("disk", "part"), [("nvme1n1", "nvme1n1p2"), ("mmcblk0", "mmcblk0p2"), ("vdb", "vdb2")])
def test_other_kinds_of_names(machine, disk, part):
    machine.disk("sda", "sda1")
    machine.disk(disk, part)
    assert machine.run(f"/dev/{part} /target")[0] == f"/dev/{disk}"


def test_a_boot_part_of_its_own_beside_an_encrypted_system(machine):
    machine.disk("sda", "sda1")
    machine.disk("sdb", "sdb1", "sdb5")
    machine.upper("dm-0", "sdb5", mapped="sdb5_crypt")
    machine.upper("dm-1", "dm-0", mapped="kiboto--vg-root")
    assert machine.run("/dev/mapper/kiboto--vg-root /target", "/dev/sdb1 /target/boot")[0] == "/dev/sdb"
    machine.answer("default")
    assert machine.run("/dev/mapper/kiboto--vg-root /target")[0] == "/dev/sdb"  # and through both layers


def test_raid_and_btrfs_over_several_disks_take_the_first_of_their_own(machine):
    for name in ("sda", "sdb", "sdc", "sdd"):
        machine.disk(name, f"{name}1", f"{name}2")
    machine.upper("md0", "sdd1", "sdc1")
    assert machine.run("/dev/sdb1 /target", "/dev/md0 /target/boot")[0] == "/dev/sdc"
    machine.btrfs("sdd2", "sdb2")
    machine.answer("default")
    assert machine.run("/dev/sdd2 /target")[0] == "/dev/sdb"


def test_what_cannot_be_told_is_asked_as_debian_asks(machine):
    machine.disk("sda", "sda1")
    machine.upper("loop0")
    machine.upper("md1", "sda1", "gone1")
    for mounts in ((), ("tmpfs /target",), ("/dev/loop0 /target",), ("/dev/md1 /target",), ("/dev/mapper/x /target",)):
        machine.answer("default")
        assert machine.run(*mounts)[:2] == ("", "false"), mounts
    # the next try works it out again; an answer given at the question stays
    assert machine.run("/dev/sda1 /target")[:2] == ("/dev/sda", "true")
    machine.answer("/dev/sdx")
    assert machine.run("/dev/sda1 /target")[0] == "/dev/sdx"


def test_a_second_try_after_the_disk_was_set_up_anew(machine):
    machine.disk("sda", "sda1")
    machine.disk("sdb", "sdb1")
    assert machine.run("/dev/sdb1 /target")[0] == "/dev/sdb"
    assert machine.run("/dev/sda1 /target")[0] == "/dev/sda"


@pytest.mark.parametrize("before", [("", "false"), ("default", "true"), ("/dev/sdb", "true")])
@pytest.mark.parametrize("broken", ["no debconf", "answer", "seen", "run"])
def test_a_step_that_fails_ends_in_a_question_never_on_the_first_disk(machine, before, broken):
    """Debian's step takes an answer without a question only when it is marked as seen."""
    machine.disk("sda", "sda1")
    machine.disk("sdb", "sdb1")
    if before[0].startswith("/dev"):  # an earlier try's
        machine.run("/dev/sdb1 /target")
    machine.answer(*before)
    conf = machine.tmp / "confmodule"
    if broken == "no debconf":
        if before[1] == "true":
            return  # nothing can be changed then, and Kiboto's own answers are not such ones
        conf.unlink()
    elif broken == "answer":
        conf.write_text(CONFMODULE + "db_set() { return 1; }\n")
    elif broken == "seen":
        conf.write_text(CONFMODULE + 'db_fset() { [ "$3" = false ] || return 1; echo "$3" > "$STATE/$2"; }\n')
    else:
        (machine.root / "run").parent.mkdir(exist_ok=True)
        if (machine.root / "run").exists():
            (machine.root / "run/kiboto-boot-disk").chmod(0o400)
            (machine.root / "run").chmod(0o500)
        else:
            (machine.root / "run").write_text("no folder")
    answer, seen, _ = machine.run("/dev/sdb1 /target", fails=os.geteuid() != 0 or broken != "run")
    assert seen == "false" or answer == "/dev/sdb"


def test_uefi_and_somebodys_own_answer_stay_as_they_are(machine):
    machine.disk("sda", "sda1")
    machine.disk("sdb", "sdb1")
    machine.answer("/dev/sda")
    assert machine.run("/dev/sdb1 /target")[0] == "/dev/sda"
    machine.answer("default")
    (machine.sys / "firmware/efi").mkdir(parents=True)
    assert machine.run("/dev/sdb1 /target") == ("default", "true", "")
    # started by UEFI, installed for BIOS (partman's question about it)
    (machine.root / "var/lib/partman").mkdir(parents=True)
    (machine.root / "var/lib/partman/ignore_uefi").write_text("")
    assert machine.run("/dev/sdb1 /target")[0] == "/dev/sdb"


def test_the_step_stands_before_debians_and_always_hands_over(tmp_path):
    env = {**os.environ, "KIBOTO_INSTALLER_ROOT": str(tmp_path)}
    subprocess.run(["sh", SCRIPT, "hooks"], env=env, check=True)
    front = tmp_path / "usr/sbin/grub-installer"  # /usr/sbin is before /usr/bin in the installer
    assert os.access(front, os.X_OK)
    text = front.read_text()
    assert "exec /usr/bin/grub-installer" in text
    debian = tmp_path / "debian"
    debian.write_text('#!/bin/sh\necho "debian $*"\nexit 10\n')
    debian.chmod(0o755)
    for script, ends in ((tmp_path / "usr/lib/kiboto-boot-files.sh", 10), (tmp_path / "missing", 10)):
        run = text.replace("/usr/bin/grub-installer", str(debian)).replace("/usr/lib/kiboto-boot-files.sh", str(script))
        done = subprocess.run(["sh", "-c", run, "x", "/target"], capture_output=True, text=True, timeout=30)
        assert (done.returncode, done.stdout) == (ends, "debian /target\n")


def test_both_answer_files_leave_the_question_open_for_this_step():
    for name in ("preseed.cfg", "preseed-mirror-luks.cfg"):
        text = (ROOT / "packaging/image" / name).read_text(encoding="utf-8")
        assert "\nd-i grub-installer/bootdev " not in text
        assert "boot-files.sh hooks" in text
