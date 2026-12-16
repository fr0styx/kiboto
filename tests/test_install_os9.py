"""OS9-OSIMAGE-5, -6, -7, -8, -10, -13, -15: the install image never takes other disks apart or writes
unasked, keeps the root password to the home network, recovers from a restart in the package step,
finds contrib on a Debian set up by hand, and the uninstall takes its start-up look off again."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
IMAGE = ROOT / "packaging" / "image"
INSTALL = (ROOT / "packaging" / "install.sh").read_text(encoding="utf-8")
LATE = (IMAGE / "late.sh").read_text(encoding="utf-8")


def _answers(name: str) -> dict[str, str]:
    out = {}
    for line in (IMAGE / name).read_text(encoding="utf-8").splitlines():
        parts = line.split(None, 3)
        if len(parts) >= 3 and not line.startswith("#"):
            out[parts[1]] = parts[3] if len(parts) == 4 else ""
    return out


@pytest.mark.parametrize("name", ["preseed.cfg", "preseed-mirror-luks.cfg"])
def test_raid_arrays_and_volume_groups_on_the_disk_are_asked_about(name):
    said = _answers(name)
    assert "partman-lvm/device_remove_lvm" not in said and "partman-md/device_remove_md" not in said
    assert "partman/confirm" not in said and "partman/confirm_nooverwrite" not in said


def test_the_encrypted_entry_asks_before_it_writes():
    assert "partman-lvm/confirm" not in _answers("preseed-mirror-luks.cfg")
    assert _answers("preseed-mirror-luks.cfg")["partman/default_filesystem"] == "btrfs"
    doc = (ROOT / "docs" / "KIBOTO_OS.md").read_text(encoding="utf-8")
    assert "its system disk is ext4 (so it keeps no copies)" not in doc  # it is btrfs, as the preseed says


def test_the_root_password_signs_in_over_ssh_from_the_home_network_only():
    conf = LATE[LATE.index("<<'SSHD'\n") + 9 : LATE.index("\nSSHD\n")]
    lines = [ln.strip() for ln in conf.splitlines() if ln.strip() and not ln.startswith("#")]
    assert lines[0] == "PermitRootLogin prohibit-password"  # a key from anywhere
    assert lines[1].startswith("Match Address ") and lines[2] == "PermitRootLogin yes" and lines[3] == "Match all"
    nets = lines[1].split(None, 2)[2].split(",")
    for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fe80::/10", "fc00::/7"):
        assert net in nets
    assert not [n for n in nets if n in ("0.0.0.0/0", "::/0", "2000::/3")]
    assert "sshd_config.d/kiboto.conf" in LATE


def test_a_restart_in_the_package_step_is_finished_first():
    body = INSTALL[INSTALL.index("\npackages() {") :]
    body = body[: body.index("\n}\n")]
    assert body.index("dpkg --configure -a") < body.index("apt_get update")
    assert "apt-get check >/dev/null 2>&1 || apt_get -f install -y -qq" in body
    assert "TimeoutStartSec=10800" in LATE and "TimeoutStartSec=3600" not in LATE


def _contrib(tmp_path: Path, files: dict[str, str]) -> Path:
    apt = tmp_path / "apt"
    (apt / "sources.list.d").mkdir(parents=True)
    for name, text in files.items():
        (apt / name).write_text(text, encoding="utf-8")
    start = INSTALL.index("contrib_sources() {")
    fn = INSTALL[start : INSTALL.index("\n}\n", start) + 3]
    subprocess.run(["sh", "-c", fn + f'contrib_sources "{apt}"'], check=True)  # noqa: S603,S607
    return apt / "sources.list.d" / "kiboto-contrib.sources"


@pytest.mark.skipif(not shutil.which("sh") or not shutil.which("grep"), reason="no shell")
@pytest.mark.parametrize(
    "files",
    [
        {"sources.list": "deb http://deb.debian.org/debian/ trixie main non-free-firmware\n"},  # Debian's netinst
        {
            "sources.list.d/debian.sources": (
                "Types: deb\nURIs: http://deb.debian.org/debian\nSuites: trixie trixie-updates\n"
                "Components: main non-free-firmware\n"
            )
        },
        {"sources.list": "# deb http://deb.debian.org/debian/ trixie main contrib\n"},  # a comment says nothing
    ],
)
def test_contrib_comes_from_a_file_of_kibotos_own(tmp_path, files):
    made = _contrib(tmp_path, files)
    text = made.read_text(encoding="utf-8")
    assert "Components: contrib" in text and "Suites: trixie trixie-updates" in text and "trixie-security" in text
    for name, before in files.items():
        assert (tmp_path / "apt" / name).read_text(encoding="utf-8") == before  # the person's files as they were


@pytest.mark.skipif(not shutil.which("sh") or not shutil.which("grep"), reason="no shell")
@pytest.mark.parametrize(
    "files",
    [
        {"sources.list": "deb http://deb.debian.org/debian/ trixie main contrib non-free-firmware\n"},
        {"sources.list.d/debian.sources": "Types: deb\nSuites: trixie\nComponents: main contrib\n"},
    ],
)
def test_contrib_listed_already_is_left_alone(tmp_path, files):
    assert not _contrib(tmp_path, files).exists()


def test_the_install_check_prepares_contrib_the_same_way():
    check = (ROOT / "scripts" / "os_install_check.sh").read_text(encoding="utf-8")
    assert "\ncontrib_sources\n" in check and "Components: main contrib non-free-firmware" not in check
    assert "sed -i 's/^Components: main$/" not in INSTALL


def test_an_offline_folder_without_packages_still_waits_for_the_network():
    first = LATE[LATE.index("cat > /target/root/kiboto-firstboot.sh") :]
    wait = first[first.index("OFF=/var/cache/kiboto/offline") : first.index("rm -f /run/kiboto-install.rc")]
    # the full two minutes unless Debian's own signed lists are on the medium (ADR 0027 option 4)
    assert "\nwait=60\n" in first[: first.index("OFF=/var/cache/kiboto/offline")]
    assert '[ -f "$OFF/debian/dists/trixie/InRelease" ] && wait=10' in wait
    assert "getent ahosts deb.debian.org" in wait and '[ "$i" -ge "$wait" ]' in wait
    good = first[first.index('if [ "$rc" != 0 ]; then') :]
    good = good[good.index("else") : good.index("\nfi\n")]
    assert 'rm -rf "$OFF"' in good  # only after a good install: a failed one tries again with it


@pytest.mark.skipif(not shutil.which("sh"), reason="no shell")
def test_the_firstboot_script_is_valid_shell(tmp_path):
    first = LATE[LATE.index("<<'RUN'\n") + 8 : LATE.index("\nRUN\n")]
    script = tmp_path / "firstboot.sh"
    script.write_text(first, encoding="utf-8")
    assert subprocess.run(["sh", "-n", str(script)], check=False).returncode == 0  # noqa: S603,S607


def test_uninstall_takes_the_start_up_look_off_again():
    from backend.services import boot_look

    body = re.search(r"\nuninstall\(\) \{\n(.*?)\n\}\n", INSTALL, re.S).group(1)
    apply = (ROOT / "packaging" / "brand" / "apply.sh").read_text(encoding="utf-8")
    assert "/usr/lib/kiboto/grub/10_linux.debian" in apply
    divert = body.index("dpkg-divert --local --rename --remove /etc/grub.d/10_linux")
    assert body.index("rm -f /etc/grub.d/10_linux") < divert < body.index("update-grub")
    for path in (
        "/etc/default/grub.d/91-kiboto-look.cfg",
        "/etc/systemd/system/getty@.service.d/kiboto-issue.conf",
        "/boot/grub/themes/kiboto",
        "/var/lib/kiboto-brand",
    ):
        assert path in body and path in apply + boot_look.MARK, path  # the paths apply.sh and boot_look write
    assert "nft delete table inet kiboto" in body
