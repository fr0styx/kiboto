"""A faster Kiboto OS install, ADR 0027 options 1 and 2: the start-up files (initramfs) are built once at
the end of Debian's installer, for one kernel, and once at the end of install.sh, instead of after
every package that adds to them (about eleven builds in the installer, most for two kernels, and three
at the first start). The scripts run here with stand-ins for the system's commands."""

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / "packaging" / "install.sh"
IMAGE = ROOT / "packaging" / "image"
BOOT_FILES = IMAGE / "boot-files.sh"
TEXT = INSTALL.read_text(encoding="utf-8")
STAND_IN = "# Written by Kiboto's install image (boot-files.sh)"


def _exe(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + body)
    os.chmod(path, 0o755)


# --- install.sh ------------------------------------------------------------------------------------

BLOCK = TEXT[TEXT.index("INITRAMFS_CONF=${KIBOTO_INITRAMFS_CONF") : TEXT.index("# Secure Boot: the firmware")]
DEBIAN_CONF = (
    "#\n# Configuration file for update-initramfs(8)\n#\n\nupdate_initramfs=yes\n\n#\n"
    "# backup_initramfs [ yes | no ]\n#\n\nbackup_initramfs=no\n"
)


def _install(tmp_path, body: str, *, conf=DEBIAN_CONF, build_fails=False):
    """Runs install.sh's start-up-file steps with update-initramfs and dpkg-divert as stand-ins that
    note their calls; returns (result, calls, the setting file afterwards)."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    calls = tmp_path / "calls"
    _exe(bin_ / "update-initramfs", f'echo "update-initramfs $*" >> {calls}\n' + ("exit 1\n" if build_fails else ""))
    _exe(bin_ / "dpkg-divert", f'echo "dpkg-divert $*" >> {calls}\n')
    cfg = tmp_path / "update-initramfs.conf"
    cfg.write_text(conf)
    etc = tmp_path / "etc"
    script = (
        f'ETC={etc}\nsay() {{ echo "$*"; }}\ndie() {{ echo "die: $*"; exit 1; }}\n'
        "release_debian_jobs() { :; }\n" + BLOCK + body
    )
    env = {
        **os.environ,
        "PATH": f"{bin_}:{os.environ['PATH']}",
        "KIBOTO_INITRAMFS_CONF": str(cfg),
        "KIBOTO_BOOT_TOOL": str(tmp_path / "update-initramfs-tool"),
    }
    done = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, env=env)
    said = calls.read_text().splitlines() if calls.exists() else []
    return done, said, cfg.read_text()


def test_builds_wait_during_the_install_and_one_runs_at_its_end(tmp_path):
    done, calls, conf = _install(
        tmp_path,
        "initramfs_later\n"
        'grep "^update_initramfs=" "$INITRAMFS_CONF"\n'
        'test -e "$ETC/initramfs-later" && echo marked\n'
        "initramfs_now\n",
    )
    assert done.returncode == 0, done.stderr
    assert "update_initramfs=no" in done.stdout and "marked" in done.stdout  # while the install runs
    assert conf == DEBIAN_CONF  # given back exactly as Debian ships it (dpkg's checksum still matches)
    assert calls == ["update-initramfs -u"]  # one build, at the end
    assert not (tmp_path / "etc" / "initramfs-later").exists()


def test_an_install_that_stops_gives_the_setting_back_and_builds_what_it_installed(tmp_path):
    done, calls, conf = _install(tmp_path, 'initramfs_later\ndie "no network"\n')
    assert done.returncode == 1 and "die: no network" in done.stdout
    assert conf == DEBIAN_CONF
    assert calls == ["update-initramfs -u"]
    assert not (tmp_path / "etc" / "initramfs-later").exists()


@pytest.mark.parametrize("own", ["update_initramfs=no", "update_initramfs=all"])
def test_a_setting_of_the_persons_own_is_left_alone(tmp_path, own):
    conf = DEBIAN_CONF.replace("update_initramfs=yes", own)
    done, calls, after = _install(tmp_path, "initramfs_later\ninitramfs_now\n", conf=conf)
    assert done.returncode == 0, done.stderr
    assert after == conf and calls == []  # Debian's own builds happened as they would have
    assert not (tmp_path / "etc" / "initramfs-later").exists()


def test_a_run_stopped_by_a_power_cut_is_given_back_by_the_next_try(tmp_path):
    (tmp_path / "etc").mkdir()
    (tmp_path / "etc" / "initramfs-later").write_text("")  # left by the run before
    conf = DEBIAN_CONF.replace("update_initramfs=yes", "update_initramfs=no")
    done, calls, after = _install(tmp_path, "initramfs_later\ninitramfs_now\n", conf=conf)
    assert done.returncode == 0, done.stderr
    assert after == DEBIAN_CONF and calls == ["update-initramfs -u"]


def test_a_failed_build_at_the_end_stops_the_install_loudly(tmp_path):
    done, calls, conf = _install(tmp_path, "initramfs_later\ninitramfs_now\necho not-reached\n", build_fails=True)
    assert done.returncode == 1 and "not-reached" not in done.stdout
    assert "die: the start-up files could not be built" in done.stdout
    assert conf == DEBIAN_CONF and calls == ["update-initramfs -u"]  # not a second time on the way out


def test_the_install_images_stand_in_left_behind_is_put_back(tmp_path):
    tool = tmp_path / "update-initramfs-tool"
    tool.write_text(f"#!/bin/sh\n{STAND_IN}, for the time of the install: Debian's\n")
    (tmp_path / "update-initramfs-tool.kiboto-real").write_text("debian's\n")
    done, calls, _ = _install(tmp_path, "image_boot_files_back\n")
    assert done.returncode == 0, done.stderr
    assert not tool.exists()
    assert calls == [f"dpkg-divert --quiet --local --rename --remove {tool}"]


def test_a_file_not_written_by_the_image_is_never_removed(tmp_path):
    tool = tmp_path / "update-initramfs-tool"
    tool.write_text("#!/bin/sh\n# someone else's\n")
    done, calls, _ = _install(tmp_path, "image_boot_files_back\n")  # nothing moved aside: nothing to do
    assert done.returncode == 0 and tool.exists() and calls == []


@pytest.mark.parametrize("branch", ["--from)", '--image | "")'])
def test_both_installs_hold_the_builds_from_the_packages_to_after_the_network_move(branch):
    part = TEXT[TEXT.index("\n  " + branch) :]
    part = part[: part.index(";;")]
    assert part.index("hold_debian_jobs") < part.index("initramfs_later") < part.index("packages;")
    assert part.index("network_to_networkd") < part.index("initramfs_now") < part.index("release_debian_jobs")


def test_an_update_of_an_installed_machine_changes_nothing_here():
    # Kiboto's own updater takes over before any of this (hand_off_if_managed exits)
    for name in ("hand_off_if_managed() {", "update_in_place() {"):
        fn = TEXT[TEXT.index(name) :]
        fn = fn[: fn.index("\n}\n")]
        assert "initramfs" not in fn
    for branch in ("--from)", '--image | "")'):
        part = TEXT[TEXT.index("\n  " + branch) :]
        assert part.index("hand_off_if_managed") < part.index("initramfs_later")


# --- the install image: boot-files.sh --------------------------------------------------------------

# chroot runs the command in the "new system" (the test's folder) through the stand-ins on PATH;
# in-target notes the command and plays what the real one would do to the new system's /boot
CHROOT = 'shift\nexec "$@"\n'
IN_TARGET = r"""echo "in-target $*" >> "$CALLS"
case "$1" in
  */update-initramfs.kiboto-real | update-initramfs)
    [ -n "$FAIL_BUILD" ] && exit 1
    [ "$2" = -c ] && echo built > "$T/boot/initrd.img-$4"
    exit 0 ;;
  update-grub)
    : > "$T/boot/grub/grub.cfg"
    for k in "$T"/boot/vmlinuz-*; do
      v=${k##*/vmlinuz-}; echo "linux /vmlinuz-$v" >> "$T/boot/grub/grub.cfg"
      [ -e "$T/boot/initrd.img-$v" ] && echo "initrd /initrd.img-$v" >> "$T/boot/grub/grub.cfg"
    done
    exit 0 ;;
  apt-get)
    shift 4
    for p in "$@"; do rm -f "$T/boot/vmlinuz-${p#linux-image-}" "$T/boot/initrd.img-${p#linux-image-}"; done ;;
esac
exit 0
"""
LINUX_VERSION = r"""case "$1" in
  list) for k in "$T"/boot/vmlinuz-*; do [ -e "$k" ] && echo "${k##*/vmlinuz-}"; done ;;
  sort) sort -V ;;
esac
"""
DPKG_QUERY = r"""case "$1" in
  -S) v=${2##*/vmlinuz-}; [ -e "$T/boot/vmlinuz-$v" ] && echo "linux-image-$v: $2" ;;
  -W) cat "$T/meta-depends" 2>/dev/null ;;
esac
"""


def _new_system(tmp_path, kernels=("6.12.57+deb13-amd64", "6.12.63+deb13-amd64"), depends=None, man=True):
    t = tmp_path / "target"
    for d in ("boot/grub", "var/lib/dpkg", "usr/sbin", "usr/bin", "etc/initramfs-tools", "var/lib/man-db"):
        (t / d).mkdir(parents=True, exist_ok=True)
    for v in kernels:
        (t / "boot" / f"vmlinuz-{v}").write_text("kernel")
    newest = sorted(kernels)[-1] if kernels else ""
    (t / "meta-depends").write_text(depends if depends is not None else f"linux-image-{newest} (= 1)")
    if man:
        _exe(t / "usr" / "bin" / "mandb", "")
        (t / "var" / "lib" / "man-db" / "auto-update").write_text("")
    return t


def _boot_files(tmp_path, step, t, *, lsmod="", in_installer=True, fail_build=False, in_target=IN_TARGET):
    bin_ = tmp_path / "bin"
    bin_.mkdir(exist_ok=True)
    calls = tmp_path / "calls"
    _exe(bin_ / "chroot", CHROOT)
    _exe(bin_ / "linux-version", LINUX_VERSION)
    _exe(bin_ / "dpkg-query", DPKG_QUERY)
    _exe(bin_ / "dpkg-divert", f'echo "dpkg-divert $*" >> {calls}\n')
    _exe(bin_ / "debconf-set-selections", f'echo "debconf $(cat)" >> {calls}\n')
    _exe(bin_ / "lsmod", f"printf '%s' '{lsmod}'\n")
    if in_installer:
        _exe(bin_ / "in-target", in_target)
    installer = tmp_path / "installer"
    installer.mkdir(exist_ok=True)
    env = {
        **os.environ,
        "PATH": f"{bin_}:{os.environ['PATH']}",
        "KIBOTO_TARGET": str(t),
        "KIBOTO_INSTALLER_ROOT": str(installer),
        "T": str(t),
        "CALLS": str(calls),
        "FAIL_BUILD": "1" if fail_build else "",
    }
    done = subprocess.run(["/bin/sh", str(BOOT_FILES), step], capture_output=True, text=True, env=env)
    said = calls.read_text().splitlines() if calls.exists() else []
    return done, said, installer


def test_the_installer_runs_the_two_steps_from_its_own_hooks(tmp_path):
    t = _new_system(tmp_path)
    done, _, installer = _boot_files(tmp_path, "hooks", t)
    assert done.returncode == 0, done.stderr
    assert (installer / "usr/lib/kiboto-boot-files.sh").read_text() == BOOT_FILES.read_text()
    base = (installer / "usr/lib/base-installer.d/50kiboto-boot-files").read_text()
    finish = (installer / "usr/lib/finish-install.d/15kiboto-boot-files").read_text()
    assert "kiboto-boot-files.sh later" in base and "kiboto-boot-files.sh after" in finish
    # after finish-install's 10update-initramfs (Debian's own last build), before the final message
    assert "10update-initramfs" < "15kiboto-boot-files" < "20final-message"
    assert os.access(installer / "usr/lib/base-installer.d/50kiboto-boot-files", os.X_OK)


def test_once_the_base_system_is_there_builds_wait(tmp_path):
    t = _new_system(tmp_path)
    done, calls, installer = _boot_files(tmp_path, "later", t)
    assert done.returncode == 0, done.stderr
    real = "/usr/sbin/update-initramfs.kiboto-real"
    assert calls == [f"dpkg-divert --quiet --local --rename --divert {real} --add /usr/sbin/update-initramfs"]
    stand_in = (t / "usr/sbin/update-initramfs").read_text()
    assert stand_in.splitlines()[1].startswith(STAND_IN) and f"exec {real} " in stand_in
    assert (installer / "run/kiboto-initramfs-later").exists()  # in the installer's memory only
    assert not (t / "run/kiboto-initramfs-later").exists()
    assert not (t / "var/lib/man-db/auto-update").exists()  # the man pages' index waits too


def test_without_a_base_system_nothing_is_moved(tmp_path):
    t = tmp_path / "empty"
    t.mkdir()
    done, calls, installer = _boot_files(tmp_path, "later", t)
    assert done.returncode == 0 and calls == [] and not (installer / "run/kiboto-initramfs-later").exists()


def _stand_in(tmp_path, installer_root: Path, *args):
    """The stand-in the image writes, run as written: Debian's update-initramfs is a recorder."""
    t = _new_system(tmp_path)
    _boot_files(tmp_path, "later", t)
    text = (t / "usr/sbin/update-initramfs").read_text()
    real = tmp_path / "real"
    _exe(real, f'echo "real $*" >> {tmp_path}/real-calls\n')
    text = text.replace("/proc/1/root", str(installer_root)).replace(
        "/usr/sbin/update-initramfs.kiboto-real", str(real)
    )
    stand_in = tmp_path / "stand-in"
    _exe(stand_in, text.split("\n", 1)[1])
    done = subprocess.run([str(stand_in), *args], capture_output=True, text=True)
    calls = (tmp_path / "real-calls").read_text().splitlines() if (tmp_path / "real-calls").exists() else []
    return done, calls


@pytest.mark.parametrize(
    "args", [["-u"], ["-u", "-k", "all"], ["-c", "-k", "6.12.63+deb13-amd64"], ["-k", "all", "-u"]]
)
def test_inside_the_installer_a_build_or_an_update_waits(tmp_path, args):
    done, calls = _stand_in(tmp_path, tmp_path / "installer", *args)
    assert done.returncode == 0 and calls == []
    assert "waits for the end of the install" in done.stdout


@pytest.mark.parametrize("args", [["-d", "-k", "6.12.57+deb13-amd64"], ["--version"]])
def test_a_removal_or_a_question_runs_as_asked(tmp_path, args):
    done, calls = _stand_in(tmp_path, tmp_path / "installer", *args)
    assert done.returncode == 0 and calls == ["real " + " ".join(args)]


def test_on_the_installed_machine_a_stand_in_left_behind_does_what_it_is_asked(tmp_path):
    elsewhere = tmp_path / "running-machine"  # its /run has no installer's mark
    elsewhere.mkdir()
    done, calls = _stand_in(tmp_path, elsewhere, "-u")
    assert done.returncode == 0 and calls == ["real -u"]


def _later_then_now(tmp_path, t, **kw):
    _boot_files(tmp_path, "later", t)
    (tmp_path / "calls").unlink()
    (t / "usr/sbin/update-initramfs.kiboto-real").write_text("debian's\n")  # where dpkg put it
    return _boot_files(tmp_path, "now", t, **kw)


def test_at_the_end_the_older_kernel_goes_and_one_build_is_made_and_checked(tmp_path):
    t = _new_system(tmp_path)
    done, calls, _ = _later_then_now(tmp_path, t)
    assert done.returncode == 0, done.stderr
    real = "/usr/sbin/update-initramfs.kiboto-real"
    assert calls == [
        "in-target apt-get -y -q purge linux-image-6.12.57+deb13-amd64",
        f"in-target {real} -c -k 6.12.63+deb13-amd64",
        "in-target update-grub",
        "debconf man-db man-db/auto-update boolean true",
        "in-target mandb -q",
    ]
    assert sorted(p.name for p in (t / "boot").iterdir() if p.is_file()) == [
        "initrd.img-6.12.63+deb13-amd64",
        "vmlinuz-6.12.63+deb13-amd64",
    ]
    assert "initrd /initrd.img-6.12.63+deb13-amd64" in (t / "boot/grub/grub.cfg").read_text()
    assert (t / "var/lib/man-db/auto-update").exists()
    assert "start-up files built once, for 6.12.63+deb13-amd64" in done.stdout


def test_with_one_kernel_nothing_is_removed(tmp_path):
    t = _new_system(tmp_path, kernels=("6.12.63+deb13-amd64",), man=False)
    done, calls, _ = _later_then_now(tmp_path, t)
    assert done.returncode == 0, done.stderr
    assert not [c for c in calls if "purge" in c]
    assert calls[0].endswith("-c -k 6.12.63+deb13-amd64") and not [c for c in calls if "mandb" in c]


def test_debians_kernel_package_decides_which_kernel_stays(tmp_path):
    # linux-image-amd64 names the older one (a newer kernel came from somewhere else): both stay
    t = _new_system(tmp_path, depends="linux-image-6.12.57+deb13-amd64 (= 1)", man=False)
    done, calls, _ = _later_then_now(tmp_path, t)
    assert done.returncode == 0, done.stderr
    assert not [c for c in calls if "purge" in c]
    assert len([c for c in calls if " -c -k " in c]) == 2  # each kernel gets its start-up file
    assert "kept every kernel" in done.stdout


def test_versions_are_compared_as_versions(tmp_path):
    t = _new_system(
        tmp_path,
        kernels=("6.12.9+deb13-amd64", "6.12.10+deb13-amd64"),
        depends="linux-image-6.12.10+deb13-amd64",
        man=False,
    )
    done, calls, _ = _later_then_now(tmp_path, t)
    assert done.returncode == 0, done.stderr
    assert calls[0] == "in-target apt-get -y -q purge linux-image-6.12.9+deb13-amd64"


def test_the_drivers_debians_last_build_adds_are_in_the_one_build(tmp_path):
    t = _new_system(tmp_path, man=False)
    (t / "etc/initramfs-tools/modules").write_text("# modules\n")
    done, _, _ = _later_then_now(tmp_path, t, lsmod="Module Size Used\nbochs 16384 0\nvirtio_net 1 0\n")
    assert done.returncode == 0, done.stderr
    assert (t / "etc/initramfs-tools/modules").read_text() == "# modules\nbochs\n"


def test_a_failed_build_stops_the_installer_with_an_error(tmp_path):
    t = _new_system(tmp_path, man=False)
    done, calls, _ = _later_then_now(tmp_path, t, fail_build=True)
    assert done.returncode == 1
    assert "could not finish the start-up files: update-initramfs failed" in done.stderr
    assert "in-target update-grub" not in calls


def test_a_build_that_made_nothing_stops_it_too(tmp_path):
    t = _new_system(tmp_path, man=False)
    _boot_files(tmp_path, "later", t)
    (t / "usr/sbin/update-initramfs.kiboto-real").write_text("debian's\n")
    says_yes = 'echo "in-target $*" >> "$CALLS"\nexit 0\n'  # says yes, makes nothing
    done, _, _ = _boot_files(tmp_path, "now", t, in_target=says_yes)
    assert done.returncode == 1 and "no start-up file was made" in done.stderr


def test_outside_debians_installer_nothing_is_removed(tmp_path):
    t = _new_system(tmp_path)
    done, calls, _ = _boot_files(tmp_path, "now", t, in_installer=False)
    assert done.returncode == 1 and "only inside Debian's installer" in done.stderr
    assert not [c for c in calls if "purge" in c or "update-initramfs" in c]
    assert (t / "boot/vmlinuz-6.12.57+deb13-amd64").exists()


def test_after_the_installers_last_steps_update_initramfs_is_debians_again(tmp_path):
    t = _new_system(tmp_path, kernels=("6.12.63+deb13-amd64",))
    _later_then_now(tmp_path, t)
    (tmp_path / "calls").unlink()
    done, calls, installer = _boot_files(tmp_path, "after", t)
    assert done.returncode == 0, done.stderr
    assert not (t / "usr/sbin/update-initramfs").exists()  # the stand-in; dpkg-divert moves Debian's back
    assert calls == ["dpkg-divert --quiet --local --rename --remove /usr/sbin/update-initramfs"]
    assert not (installer / "run/kiboto-initramfs-later").exists()


def test_after_builds_what_a_late_command_without_late_sh_left_out(tmp_path):
    t = _new_system(tmp_path, kernels=("6.12.63+deb13-amd64",))
    _boot_files(tmp_path, "later", t)
    (t / "usr/sbin/update-initramfs.kiboto-real").write_text("debian's\n")
    (tmp_path / "calls").unlink()
    done, calls, _ = _boot_files(tmp_path, "after", t)
    assert done.returncode == 0, done.stderr
    assert calls[1:] == ["in-target update-initramfs -c -k 6.12.63+deb13-amd64", "in-target update-grub"]


# --- how the pieces are wired ----------------------------------------------------------------------


@pytest.mark.parametrize("name", ["preseed.cfg", "preseed-mirror-luks.cfg"])
def test_both_install_entries_hold_the_builds_and_the_man_index(name):
    text = (IMAGE / name).read_text(encoding="utf-8")
    assert "d-i preseed/early_command string sh /cdrom/kiboto/boot-files.sh hooks || true\n" in text
    assert "man-db man-db/auto-update boolean false\n" in text


def test_late_sh_builds_last_and_stops_when_that_fails():
    late = (IMAGE / "late.sh").read_text(encoding="utf-8")
    assert late.startswith("#!/bin/sh") and "\nset -e\n" in late
    assert late.rstrip().endswith("sh /cdrom/kiboto/boot-files.sh now")
    assert late.index("brand/apply.sh") < late.index("boot-files.sh now")  # the splash is in the one build


def test_the_image_and_its_check_carry_the_script():
    build = (IMAGE / "build-image.sh").read_text(encoding="utf-8")
    assert '-map "$work/boot-files.sh" /kiboto/boot-files.sh' in build
    assert 'cp "$here/boot-files.sh" "$work/boot-files.sh"' in build
    check = (ROOT / "scripts" / "iso_install_check.sh").read_text(encoding="utf-8")
    assert re.search(r"for f in [^;]*\bboot-files\.sh\b[^;]*; do", check)


@pytest.mark.parametrize("path", [BOOT_FILES, INSTALL, IMAGE / "late.sh"])
def test_the_scripts_are_valid_shell(path):
    done = subprocess.run(["sh", "-n", str(path)], capture_output=True, text=True, check=False)  # noqa: S603,S607
    assert done.returncode == 0, done.stderr
