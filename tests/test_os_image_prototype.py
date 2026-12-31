"""The image-based install image, a prototype (ADR 0027 option 7): Debian's own live-installer copies a
finished system to the disk. Its parts are tried here one by one; the whole is proven by
scripts/iso_install_check.sh in a virtual machine, started by hand (os-image-prototype.yml)."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "ghcr.io/fr0styx/kiboto@sha256:" + "a" * 64
SUM = "b" * 64
LIST = "e" * 64
STEPS = ROOT / "packaging" / "image" / "os-image" / "installer.sh"
NOW = 1798500000  # 28 Dec 2026, the clock of the machine that installs


def _sh(*args, **kw):
    return subprocess.run(["sh", *map(str, args)], capture_output=True, text=True, **kw)


def _stamped(tmp_path: Path, bundle: bool = True) -> Path:
    more = ["kiboto-native-amd64.tar.zst", SUM] if bundle else []
    out = _sh(ROOT / "scripts" / "stamp_installer.sh", IMAGE, *more)
    assert out.returncode == 0, out.stderr
    path = tmp_path / "stamped.sh"
    path.write_text(out.stdout, encoding="utf-8")
    return path


def _image_script(tmp_path: Path, files: str = LIST) -> str:
    out = _sh(ROOT / "scripts" / "os_image_installer.sh", _stamped(tmp_path), files)
    assert out.returncode == 0, out.stderr
    return out.stdout


# --- the install script of the image ----------------------------------------------------------------


def test_the_images_install_script_is_the_releases_with_two_blocks_more(tmp_path):
    release = _stamped(tmp_path).read_text(encoding="utf-8").splitlines()
    image = _image_script(tmp_path).splitlines()
    assert _sh("-n", "/dev/stdin", input="\n".join(image)).returncode == 0
    at = next(i for i, (a, b) in enumerate(zip(release, image, strict=False)) if a != b)
    end = image.index(
        "# Kiboto runs (a step that fails ends this script before here): the image's bundle is not needed again"
    )
    more = end - len(release)
    assert 0 < more < 24 and len(image) - end == 2
    assert image[:at] + image[at + more : end] == release  # nothing of the release's is changed or left out


def test_an_install_script_without_that_place_or_a_bundle_stops_the_build(tmp_path):
    assert _sh(ROOT / "scripts" / "os_image_installer.sh", _stamped(tmp_path, bundle=False), LIST).returncode == 1
    changed = tmp_path / "changed.sh"
    text = _stamped(tmp_path).read_text(encoding="utf-8")
    changed.write_text(text.replace("  name=${KIBOTO_BUNDLE##*/}\n", ""), encoding="utf-8")
    out = _sh(ROOT / "scripts" / "os_image_installer.sh", changed, LIST)
    assert out.returncode == 1 and "install.sh changed" in out.stderr and out.stdout == ""
    assert _sh(ROOT / "scripts" / "os_image_installer.sh", _stamped(tmp_path)).returncode == 2  # no list


def _ready(tmp_path: Path, note: str = f"{SUM} {IMAGE}") -> tuple[Path, str]:
    """An unpacked bundle as scripts/os_image_root.sh leaves it, and the checksum of its list of files."""
    ready = tmp_path / "ready"
    for part in ("backend", "static", "packaging", "site-packages"):
        (ready / part).mkdir(parents=True, exist_ok=True)
    for name in ("app.py", "requirements.lock", "backend/main.py"):
        (ready / name).write_text(name)
    files = [
        p
        for p in sorted(ready.rglob("*"))
        if p.is_file() and p.parent != ready or p.name in ("app.py", "requirements.lock")
    ]
    sums = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  ./{p.relative_to(ready)}\n" for p in files)
    (ready / "image-bundle.sums").write_text(sums)
    (ready / "image-bundle.from").write_text(note + "\n")
    return ready, hashlib.sha256(sums.encode()).hexdigest()


def _take(tmp_path: Path, files: str) -> str:
    """code_of_release's first half as the image's install script has it, with the bundle in tmp_path/ready."""
    text = _image_script(tmp_path, files)
    fn = text[text.index("bundle_unpacked() {") : text.index("\n}\n", text.index("bundle_unpacked() {")) + 3]
    script = (
        "set -e\nsay() { printf '%s\\n' \"$*\"; }\nBUNDLE_DIR=''\nBUNDLE_DOWNLOADS=/nonexistent\n"
        f"KIBOTO_IMAGE={IMAGE}\nKIBOTO_BUNDLE=kiboto-native-amd64.tar.zst\nKIBOTO_BUNDLE_SHA256={SUM}\n"
        f"zstd() {{ :; }}\n{fn}\nif bundle_unpacked {IMAGE}; then echo taken=$BUNDLE_DIR; else echo not-taken; fi\n"
    )
    env = {
        **_steps_env(tmp_path),
        "KIBOTO_IMAGE_BUNDLE": str(tmp_path / "ready"),
        "KIBOTO_OFFLINE_CACHE": str(tmp_path / "none"),
    }
    return _sh("-c", script, env=env).stdout


def test_kiboto_comes_from_the_system_only_when_it_is_the_named_bundle_and_whole(tmp_path):
    ready, files = _ready(tmp_path)
    said = _take(tmp_path, files)
    # a copy: install.sh removes what it was given, and a first start that stops needs it again
    assert f"taken={ready}.copy" in said and (ready / "app.py").exists()
    # the words the install image check looks for, and no more than is true
    assert "files: from the native bundle kiboto-native-amd64.tar.zst" in said and "each file again now" in said
    assert f"taken={ready}.copy" in _take(tmp_path, files)  # what an unfinished run left is no hindrance
    for note in (f"{'c' * 64} {IMAGE}", f"{SUM} {IMAGE.replace('a', 'd')}", ""):
        assert "not-taken" in _take(tmp_path, _ready(tmp_path, note)[1]), note
    ready, files = _ready(tmp_path)
    assert "not-taken" in _take(tmp_path, LIST)  # another list
    (ready / "backend/main.py").write_text("changed")
    said = _take(tmp_path, files)
    assert "not-taken" in said and "not whole" in said and not Path(f"{ready}.copy").exists()
    (ready / "backend/main.py").unlink()
    assert "not-taken" in _take(tmp_path, files)


def test_the_bundle_goes_only_at_the_very_end_of_the_first_start(tmp_path):
    text = _image_script(tmp_path)
    last = text.index('rm -rf "${KIBOTO_IMAGE_BUNDLE:-/var/cache/kiboto/image-bundle}"')
    assert text.count('/var/cache/kiboto/image-bundle}"') == 1 and "\nset -e" in text
    for step in ("wait_up;", 'rm -f "$ETC/install-started" ;;', "\nesac\n"):
        assert text.rindex(step, 0, last) and step not in text[last:], step
    # the first start runs it without a word; taking Kiboto away again does not come by here
    assert 'case "${1:-}" in "" | --image) rm -rf' in text


# --- the steps inside Debian's installer ------------------------------------------------------------


def _steps_env(tmp_path: Path) -> dict[str, str]:
    tools = tmp_path / "bin"
    tools.mkdir(exist_ok=True)
    for name in ("udpkg", "anna-install", "chroot", "logger"):
        tool = tools / name
        tool.write_text(f'#!/bin/sh\necho "{name} $*" >> "{tmp_path}/calls"\n')
        tool.chmod(0o755)
    # the installer's own programs that must never run for real here: the clock, mounts, kernel modules.
    # The system "opened" from the stick is a folder, with the stick in it as a link
    for name, does in (
        (
            "date",
            f'case $* in +%s) cat "{tmp_path}/now" ;; "-u -s @"*) echo "${{3#@}}" > "{tmp_path}/now" ;; *) exit 9 ;; esac',
        ),
        ("modprobe", ":"),
        (
            "mount",
            'case $1 in --bind) case $3 in */stick) rmdir "$3" && ln -s "$2" "$3" ;; esac ;; -t) mkdir -p "$6/tmp" "$6/dev" ;; esac',
        ),
        ("umount", 'case $1 in */kiboto-system) rm -rf "$1" ;; */stick) rm -f "$1" ;; *) [ -d "$1" ] ;; esac'),
    ):
        (tools / name).write_text(f"#!/bin/sh\n{does}\n")
        (tools / name).chmod(0o755)
    (tmp_path / "now").write_text(f"{NOW}\n")
    if not Path("/usr/bin/sha256sum").exists():  # a Mac
        (tools / "sha256sum").write_text('#!/bin/sh\nexec shasum -a 256 "$@"\n')
        (tools / "sha256sum").chmod(0o755)
    return {
        **os.environ,
        "PATH": f"{tools}:{os.environ['PATH']}",
        "KIBOTO_TARGET": str(tmp_path / "target"),
        "KIBOTO_INSTALLER_ROOT": str(tmp_path / "di"),
        "KIBOTO_MEDIUM": str(tmp_path / "cdrom"),
    }


def test_live_installer_is_put_in_place_at_the_installers_start(tmp_path):
    assert _sh(STEPS, "start", env=_steps_env(tmp_path)).returncode == 0
    calls = (tmp_path / "calls").read_text()
    assert f"udpkg --unpack {tmp_path}/di/usr/lib/kiboto/live-installer.udeb" in calls
    assert "anna-install attr-udeb loop-modules squashfs-modules" in calls


def _stick(tmp_path: Path) -> tuple[dict[str, str], Path]:
    env = _steps_env(tmp_path)
    (tmp_path / "di/usr/lib/kiboto").mkdir(parents=True)
    (tmp_path / "cdrom/live").mkdir(parents=True)
    system = tmp_path / "cdrom/live/filesystem.squashfs"
    system.write_bytes(b"the system")
    (tmp_path / "di/usr/lib/kiboto/filesystem.sha256").write_text(hashlib.sha256(b"the system").hexdigest() + "\n")
    # what the check asks the system on the stick is tried in test_os_image_stick.py; here it finds all well
    (tmp_path / "di/usr/lib/kiboto/filesystem.sums.sha256").write_text(LIST + "\n")
    (tmp_path / "di/usr/lib/kiboto/release").write_text("v2.1.7\n")
    (tmp_path / "di/usr/lib/kiboto/made").write_text(f"{NOW - 86400}\n")
    (tmp_path / "di/usr/lib/kiboto/stick.py").write_text("")
    (tmp_path / "bin/chroot").write_text("#!/bin/sh\necho 'signed for v2.1.7: every file is as it was made'\n")
    return env, system


def test_a_changed_system_is_refused_before_a_disk_is_touched(tmp_path):
    env, system = _stick(tmp_path)
    want = tmp_path / "di/usr/lib/kiboto/filesystem.sha256"
    right = want.read_text()
    system.write_bytes(b"the systen")
    out = _sh(STEPS, "before", env=env)
    assert out.returncode == 11 and "refused" in out.stdout and "no disk was changed" in out.stdout
    system.unlink()
    assert _sh(STEPS, "before", env=env).returncode == 11  # no system, or no checksum: refused as well
    want.write_text("")
    system.write_bytes(b"")
    assert _sh(STEPS, "before", env=env).returncode == 11
    want.write_text(right)
    system.write_bytes(b"the system")
    assert _sh(STEPS, "before", env=env).returncode == 0  # the next try, with a good stick
    build = (ROOT / "scripts" / "build_os_image.sh").read_text(encoding="utf-8")
    # partman runs its init.d in order and stops at the first that fails; Debian's own begin at 01
    assert '"$rd/usr/lib/partman/init.d/00kiboto-copy"' in build and '[ -x "$rd/usr/lib/partman' in build
    refused = (ROOT / "packaging/image/os-image/refused.sh").read_text(encoding="utf-8")
    assert refused.index('sh "$STEPS" before && exit 0') < refused.index("exit 1")
    # /lib is a link to usr/lib in the installer: a folder of that name in a later archive replaces it
    assert "$rd/lib/" not in build and "$rd/sbin/" not in build and "$rd/bin/" not in build


def test_no_disk_was_changed_is_only_said_while_it_is_true(tmp_path):
    """partman runs its first steps again once it has set up encryption, and the disk is written by then."""
    env, system = _stick(tmp_path)
    assert _sh(STEPS, "before", env=env).returncode == 0
    system.write_bytes(b"a read error by now")
    again = _sh(STEPS, "before", env=env)
    assert again.returncode == 0 and "refused" not in again.stdout and "no disk was changed" not in again.stdout
    # live-installer's own question, after partitioning, never says it
    (tmp_path / "di/var/lib/kiboto-checked").unlink()
    out = _sh(STEPS, "checked", env=env)
    assert out.returncode == 11 and "refused" in out.stdout and "disk" not in out.stdout


def _copied(tmp_path: Path) -> tuple[dict[str, str], Path]:
    env, _ = _stick(tmp_path)
    target = tmp_path / "target"
    (target / "etc").mkdir(parents=True)
    (target / "usr/sbin").mkdir(parents=True)
    (target / "etc/motd").write_text("hello\n")
    sums = f"{hashlib.sha256(b'hello' + bytes([10])).hexdigest()}  ./etc/motd\n".encode()
    (tmp_path / "cdrom/live/filesystem.sums").write_bytes(sums)
    (tmp_path / "di/usr/lib/kiboto/filesystem.sums.sha256").write_text(hashlib.sha256(sums).hexdigest() + "\n")
    # a chroot that goes into the folder, and a split that hands everything to one checker
    (tmp_path / "bin/chroot").write_text(
        f"""#!/bin/sh
echo "chroot $*" >> "{tmp_path}/calls"
if [ "$2" = sh ]; then cd "$1" && exec sh -c "$(printf '%s' "$4" | sed 's,^cd / ,cd . ,')"; fi
"""
    )
    (tmp_path / "bin/split").write_text(
        '#!/bin/sh\nfor a in "$@"; do case $a in --filter=*) exec sh -c "${a#--filter=}" ;; esac; done\nexit 9\n'
    )
    (tmp_path / "bin/nproc").write_text("#!/bin/sh\necho 4\n")
    for name in ("split", "nproc"):
        (tmp_path / "bin" / name).chmod(0o755)
    own = tmp_path / "di/proc/sys/kernel/random/uuid"
    own.parent.mkdir(parents=True)
    own.write_text("6f1c2b1e-3f0a-4d53-9b0e-0c8a5b7d9e21\n")
    return env, target


def test_the_copy_on_the_disk_is_checked_file_by_file(tmp_path):
    env, target = _copied(tmp_path)
    out = _sh(STEPS, "copied", env=env)
    assert out.returncode == 0 and "as it was built" in out.stdout, out.stdout + out.stderr
    (target / "etc/motd").write_text("hellp\n")
    out = _sh(STEPS, "copied", env=env)
    assert out.returncode == 1 and "refused" in out.stdout and "own ids" not in out.stdout
    (target / "etc/motd").unlink()
    assert _sh(STEPS, "copied", env=env).returncode == 1
    (target / "etc/motd").write_text("hello\n")
    (tmp_path / "cdrom/live/filesystem.sums").write_text("")  # a list that is not the installer's
    assert _sh(STEPS, "copied", env=env).returncode == 1


def test_a_copy_that_is_not_whole_stops_live_installer(tmp_path):
    """live-installer only logs what fails in its hook folders: the check takes a step it calls itself."""
    build = (ROOT / "scripts" / "build_os_image.sh").read_text(encoding="utf-8")
    assert '"$rd/usr/lib/live-installer/zz-kiboto"' in build and "base-installer.d" not in build
    env = _steps_env(tmp_path)
    (tmp_path / "bin/log-output").write_text('#!/bin/sh\nshift 2\nexec "$@"\n')
    (tmp_path / "bin/log-output").chmod(0o755)
    steps = tmp_path / "os-image.sh"
    steps.write_text(f'#!/bin/sh\n[ "$1" != "$(cat {tmp_path}/fails)" ]\n')
    text = (
        (ROOT / "packaging/image/os-image/copy.sh")
        .read_text(encoding="utf-8")
        .replace("/usr/lib/kiboto/os-image.sh", str(steps))
    )
    (tmp_path / "copy.sh").write_text(text)
    run = (
        "umount() { :; }\ndb_x_loadtemplatefile() { :; }\ndb_go() { :; }\ndb_input() { echo asked $2; }\n"
        f"DEBIANS. {tmp_path}/copy.sh\necho copying\nsquashfs_teardown\necho went on\n"
    )
    debians = "squashfs_teardown() { :; }\n"
    for fails, said, code in (
        ("none", "copying\nwent on\n", 0),
        ("checked", "", 1),
        ("copied", "copying\nasked kiboto/copy-damaged\n", 1),
    ):
        (tmp_path / "fails").write_text(fails)
        out = _sh("-e", "-c", run.replace("DEBIANS", debians), env=env)
        assert (out.stdout, out.returncode) == (said, code), fails
    (tmp_path / "fails").write_text("none")
    assert _sh("-e", "-c", run.replace("DEBIANS", ""), env=env).returncode == 1  # Debian's step has another name now
    templates = (ROOT / "packaging/image/os-image/refused.templates").read_text(encoding="utf-8")
    assert "Template: kiboto/copy-damaged" in templates and "Template: kiboto/copy-refused" in templates


def test_the_machines_own_ids_are_made_on_the_machine(tmp_path):
    env, target = _copied(tmp_path)
    (target / "usr/sbin/nvme").write_text("")
    (target / "usr/sbin/nvme").chmod(0o755)
    (target / "etc/machine-id").write_text("of the image\n")
    own = tmp_path / "di/proc/sys/kernel/random/uuid"
    random = own.read_text()
    own.unlink()
    assert _sh(STEPS, "copied", env=env).returncode != 0  # no random id to be had: no install without one
    own.write_text(random)
    assert _sh(STEPS, "copied", env=env).returncode == 0
    assert not (target / "etc/machine-id").exists()  # the stand-in chroot makes none: the image's is gone
    calls = (tmp_path / "calls").read_text()
    for made in ("systemd-machine-id-setup", "dbus-uuidgen --ensure"):
        assert made in calls, made
    # not from the mainboard, whose id may be blank or shared: two test machines had the same name
    assert (target / "etc/nvme/hostnqn").read_text() == "nqn.2014-08.org.nvmexpress:uuid:" + random
    assert (target / "etc/nvme/hostid").read_text() == random and "gen-hostnqn" not in calls


SWAP = "0f1e2d3c-1111-2222-3333-444455556666"


def test_what_debian_makes_from_the_machines_own_disks_is_made_there(tmp_path):
    """The swap's name as base-installer writes it, and LVM's note of the disk, which the build could not make."""
    env, target = _copied(tmp_path)
    for name, says in (
        ("block-attr", f"case $2 in /dev/dm-1 | /dev/sda5) echo {SWAP} ;; *) echo other ;; esac"),
        ("mapdevfs", 'case $1 in /dev/dm-1) echo /dev/mapper/kiboto--vg-swap_1 ;; *) echo "$1" ;; esac'),
        (
            "in-target",
            f'echo "in-target $*" >> "{tmp_path}/calls"; exit 5',
        ),  # as in lvm2's own set-up: no reason to stop
    ):
        (tmp_path / "bin" / name).write_text(f"#!/bin/sh\n{says}\n")
        (tmp_path / "bin" / name).chmod(0o755)
    swaps = tmp_path / "di/proc/swaps"
    (tmp_path / "calls").touch()
    resume = target / "etc/initramfs-tools/conf.d/resume"
    table = "Filename Type Size Used Priority\n/dev/zram0 partition 9 0 1\n{} partition 9 0 -2\n"
    swaps.write_text(table.format("/dev/dm-1"))
    assert _sh(STEPS, "settled", env=env).returncode == 0  # a machine without swap has no such file
    assert not resume.exists() and "vgcfgbackup" not in (tmp_path / "calls").read_text()  # nor LVM
    resume.parent.mkdir(parents=True)
    (target / "usr/sbin/vgcfgbackup").write_text("")
    (target / "usr/sbin/vgcfgbackup").chmod(0o755)
    for dev, want in (("/dev/dm-1", "/dev/mapper/kiboto--vg-swap_1"), ("/dev/sda5", f"UUID={SWAP}")):
        swaps.write_text(table.format(dev))
        resume.write_text(f"RESUME=UUID={SWAP}\n")
        out = _sh(STEPS, "settled", env=env)
        assert out.returncode == 0 and resume.read_text() == f"RESUME={want}\n", out.stdout + out.stderr
    assert "in-target vgcfgbackup" in (tmp_path / "calls").read_text()
    # before late.sh (07preseed), which builds the start-up file with both in it
    build = (ROOT / "scripts" / "build_os_image.sh").read_text(encoding="utf-8")
    hook = '"$rd/usr/lib/finish-install.d/06kiboto-os-image"'
    assert f"os-image.sh settled\\n' > {hook}" in build and build.count(hook) == 2  # written, and may be run


def test_the_copy_of_the_system_has_its_row_in_the_table_of_times(tmp_path):
    """live-installer stands where bootstrap-base does in the release's install"""
    menu = "Jan  5 10:%s main-menu[391]: INFO: Menu item '%s' selected\n"
    steps = (
        ("00:00", "partman-base"),
        ("00:20", "live-installer"),
        ("00:50", "grub-installer"),
        ("00:55", "finish-install"),
    )
    (tmp_path / "syslog").write_text("".join(menu % step for step in steps))
    (tmp_path / "first").write_text("")
    out = _sh(ROOT / "scripts" / "install_phases.sh", str(tmp_path / "syslog"), str(tmp_path / "first"))
    assert "| Installer: the system disk | 20 s |\n| Installer: base system and kernel | 30 s |\n" in out.stdout


# --- the finished system ----------------------------------------------------------------------------


def test_the_system_is_pinned_checked_and_without_zfs():
    sh = (ROOT / "scripts" / "os_image_root.sh").read_text(encoding="utf-8")
    assert "trusted=yes" not in sh and "allow-unauthenticated" not in sh.lower() and "no-check-gpg" not in sh
    assert sh.count("Signed-By: $KEYS") == 2 and "signed-by=%s" in sh
    assert sh.index("sha256sum -c --status") < sh.index("zstd -dcq")  # the bundle, before it is unpacked
    out = _sh(ROOT / "scripts" / "os_image_root.sh", "b.tar.zst", SUM, "kiboto:latest", "out")
    assert out.returncode == 2 and "usage" in out.stderr
    # set for the packing alone: py3compile would make files that are slower to check at each import
    assert sh.count("SOURCE_DATE_EPOCH=") == 1 and "SOURCE_DATE_EPOCH=$pinned mksquashfs" in sh
    assert "compileall" not in sh  # prepared_code.py does it on the machine and would throw these away
    pin = (ROOT / "packaging/image/os-image/snapshot").read_text(encoding="utf-8").strip()
    assert len(pin) == 16 and pin[8] == "T" and pin.endswith("Z")
    names = (ROOT / "packaging/image/os-image/packages").read_text(encoding="utf-8")
    listed = " ".join(line.split("#")[0] for line in names.splitlines()).split()
    assert "linux-image-amd64" in listed and not [p for p in listed if "zfs" in p or "headers" in p]
    # the installer brings the machine's own boot loader; one of the other kind stops it (BIOS with the shim)
    assert not [p for p in listed if p.startswith(("grub-pc", "grub-efi", "shim"))]


def test_debians_lists_must_be_those_of_the_pinned_moment(tmp_path):
    """The archive is asked over https, and an older list that Debian signed once is not taken."""
    sh = (ROOT / "scripts" / "os_image_root.sh").read_text(encoding="utf-8")
    assert sh.count("https://snapshot.debian.org/") == 3 and "http://" not in sh
    assert sh.index("os_image_dates.sh") < sh.index("mksquashfs")
    env = _steps_env(tmp_path)
    if sys.platform == "darwin":  # GNU date, as in the build's Debian
        date = "import sys; from email.utils import parsedate_to_datetime as p; print(int(p(sys.argv[3].replace('UTC', '+0000')).timestamp()))"
        (tmp_path / "bin/date").write_text(f'#!/bin/sh\nexec "{sys.executable}" -c "{date}" "$@"\n')
        (tmp_path / "bin/date").chmod(0o755)
    else:
        (tmp_path / "bin/date").unlink()  # the machine's own, not the installer tests' pretend clock
    pinned = 1798329600  # 27 Dec 2026, 00:00 UTC
    good = "Date: Sat, 26 Dec 2026 20:00:00 UTC", "Valid-Until: Sat, 02 Jan 2027 20:00:00 UTC"
    for codename, made, until, ok in (
        ("trixie-security", *good, True),
        ("trixie", "Date: Sat, 14 Nov 2026 09:00:00 UTC", "", True),  # a point release's, which has no end
        ("trixie-security", "Date: Sat, 12 Dec 2026 20:00:00 UTC", "Valid-Until: Sat, 19 Dec 2026 20:00:00 UTC", False),
        ("trixie-security", "Date: Sun, 27 Dec 2026 06:00:00 UTC", "Valid-Until: Sun, 03 Jan 2027 06:00:00 UTC", False),
        ("trixie-updates", good[0], "", False),
        ("trixie", "", "", False),
    ):
        listed = tmp_path / "InRelease"
        listed.write_text(f"Codename: {codename}\n{made}\n{until}\n")
        out = _sh(ROOT / "scripts/os_image_dates.sh", listed, pinned, env=env)
        assert (out.returncode == 0) is ok, (codename, made, out.stderr)


def test_the_notice_names_the_finished_system_and_the_firmware():
    notice = (ROOT / "packaging/image/os-image/NOTICE.txt").read_text(encoding="utf-8")
    for named in (
        "live/filesystem.squashfs",
        "firmware for network cards",
        "non-free-firmware",
        "live-installer",
        "system.record",
    ):
        assert named in notice, named
    release = (ROOT / "packaging/image/NOTICE.txt").read_text(encoding="utf-8")
    offer = release[release.index("Written offer:") : release.index("The Debian packages under")]
    assert offer in notice  # the same promise
    assert "NOTICE.txt" in (ROOT / "scripts/build_os_image.sh").read_text(encoding="utf-8")


def test_the_build_fails_closed_and_records_what_went_in():
    sh = (ROOT / "scripts" / "os_image_root.sh").read_text(encoding="utf-8")
    assert 'APT::Update::Error-Mode "any"' in sh  # a list that cannot be checked is an error, not a warning
    record = sh[sh.index("record=$out/filesystem.record") :]
    assert "InRelease" in record and "SHA256" in record
    assert record.index("in none of Debian's signed lists") < record.index("mksquashfs")
    build = (ROOT / "scripts" / "build_os_image.sh").read_text(encoding="utf-8")
    assert "/kiboto/system.record" in build
    for path in ("scripts/os_image_root.sh", "scripts/build_os_image.sh", "packaging/image/os-image/installer.sh"):
        text = (ROOT / path).read_text(encoding="utf-8").lower()
        for word in ("trusted=yes", "allowunauthenticated", "allow-unauthenticated", "no-check-gpg", "allow-insecure"):
            assert word not in text, (path, word)


def test_network_firmware_is_in_with_its_licences_and_three_packages_are_not():
    text = (ROOT / "packaging/image/os-image/firmware").read_text(encoding="utf-8")
    listed = " ".join(line.split("#")[0] for line in text.splitlines()).split()
    expected = {
        "atmel-firmware",
        "firmware-atheros",
        "firmware-bnx2",
        "firmware-bnx2x",
        "firmware-brcm80211",
        "firmware-cavium",
        "firmware-intel-misc",
        "firmware-iwlwifi",
        "firmware-libertas",
        "firmware-mediatek",
        "firmware-misc-nonfree",
        "firmware-myricom",
        "firmware-netxen",
        "firmware-qlogic",
        "firmware-realtek",
        "firmware-ti-connectivity",
        "firmware-intel-graphics",
        "firmware-amd-graphics",
        "intel-microcode",
        "amd64-microcode",
    }
    assert set(listed) == expected
    for left_out in ("firmware-ipw2x00", "firmware-zd1211", "firmware-netronome"):
        assert left_out not in listed and left_out in text
    sh = (ROOT / "scripts" / "os_image_root.sh").read_text(encoding="utf-8")
    assert "without its licence" in sh
    check = (ROOT / "scripts" / "iso_install_check.sh").read_text(encoding="utf-8")
    assert "every firmware package and its copyright file are installed" in check
    assert "packaging/image/os-image/firmware" in check


def test_nothing_of_one_machine_may_be_in_the_system():
    sh = (ROOT / "scripts" / "os_image_root.sh").read_text(encoding="utf-8")
    audit = sh[sh.index("# The build stops when anything of the kind is still there") :]
    for secret in (
        "etc/machine-id",
        "etc/ssh/ssh_host_*",
        "var/lib/systemd/random-seed",
        "etc/nvme/hostid",
        "var/lib/samba/private/*",
        "etc/shadow",
        "PRIVATE KEY",
    ):
        assert secret in audit, secret
    # nor anything everyone may write to: a build container may start with umask 0
    assert "umask 022" in sh and "-perm -0002" in audit
    assert audit.index('die "the image holds something of one machine"') < audit.index("mksquashfs")


# --- beside the release, never in it ----------------------------------------------------------------


def test_the_prototype_is_started_by_hand_and_publishes_nothing():
    text = (ROOT / ".github/workflows/os-image-prototype.yml").read_text(encoding="utf-8")
    wf = yaml.safe_load(text)
    assert list(wf[True]) == ["workflow_dispatch"]
    assert set(wf["permissions"].values()) == {"read"}
    assert "permissions" not in wf["jobs"]["prototype"]
    # all kinds one after the other were too long for one job: each is a job of its own
    kinds = wf[True]["workflow_dispatch"]["inputs"]["installs"]["options"]
    job = wf["jobs"]["prototype"]
    steps = "\n".join(step.get("run", "") for step in job["steps"])
    for kind in kinds[1:]:
        assert f'"{kind}"' in job["strategy"]["matrix"]["install"] and f"\n  {kind}) set --" in steps, kind
    for word in ("upload-artifact", "gh release", "docker push", "cosign", "secrets."):
        assert word not in text, word


def test_releases_build_and_check_their_image_as_before():
    others = [p for p in (ROOT / ".github/workflows").glob("*.y*ml") if p.name != "os-image-prototype.yml"]
    assert {
        "ci.yml",
        "promote.yml",
        "iso-check.yml",
        "nightly.yml",
        "os-nightly.yml",
        "os-install.yml",
        "public-iso.yml",
    } <= {p.name for p in others}
    # a release makes the image-based one too, beside its usual one, in steps of its own that cannot stop it
    # (test_os_image_release.py); no other workflow, and none of a release's other steps, knows of it
    words = ("os_image", "KB_ISO_ROOT", "os-image", "KIBOTO_OS_ROOT")
    for path in others:
        text = path.read_text(encoding="utf-8")
        if path.name == "ci.yml":
            jobs = yaml.safe_load(text)["jobs"]
            assert [n for n, job in jobs.items() if any(w in str(job) for w in words)] == [
                "finished-system",
                "create-release",
            ]
            for step in jobs["create-release"]["steps"]:
                assert step.get("continue-on-error") or not any(w in str(step) for w in words), step["name"]
        else:
            assert not [w for w in words if w in text], path.name
    for name in ("build_release_image.sh", "offline_pool.sh", "stamp_installer.sh"):
        assert "os-image" not in (ROOT / "scripts" / name).read_text(encoding="utf-8"), name
    check = (ROOT / "scripts" / "iso_install_check.sh").read_text(encoding="utf-8")
    assert "BUILDER=build_release_image.sh" in check
    assert 'if [ -n "${KB_ISO_ROOT:-}" ]; then\n  BUILDER=build_os_image.sh\n' in check


def test_the_changed_stick_is_tried_on_the_image_based_one_only():
    env = {**os.environ, "KB_ISO_TAMPER": "1"}
    out = _sh(ROOT / "scripts/iso_install_check.sh", IMAGE, env=env)
    assert out.returncode == 2 and "image-based" in out.stderr  # a release's image holds no finished system


# --- the same machine as one installed today --------------------------------------------------------

COMPARE = ROOT / "scripts" / "os_image_compare.py"
FACTS = {
    "file /boot/grub/grub.cfg": "a 644 0:0",
    "file /etc/grub.d/10_linux": "b 755 0:0",
    "file /etc/machine-id": "c 444 0:0",
    "unit ssh.service": "enabled",
    "package systemd": "257.13-1~deb13u1 ii ",
    "boot main/usr/share/plymouth/themes/kiboto/kiboto.script": "d",
}


def _compare(tmp_path, ours, theirs=None):
    for name, facts in (("theirs", theirs or FACTS), ("ours", ours)):
        (tmp_path / name).write_text("".join(f"{k}\t{v}\n" for k, v in facts.items()))
    return subprocess.run(
        [sys.executable, COMPARE, "compare", tmp_path / "theirs", tmp_path / "ours"], capture_output=True, text=True
    )


def test_a_machine_that_differs_from_one_installed_today_is_named(tmp_path):
    out = _compare(tmp_path, {**FACTS, "file /etc/machine-id": "e 444 0:0"})  # each machine's own
    assert (
        out.returncode == 0
        and "expected, 1: the machine's own ids" in out.stdout
        and "1 differ as expected, 0 not" in out.stdout
    )
    left = "file /var/lib/kiboto-brand/todo/grub"
    for key, value, said in (
        ("file /boot/grub/grub.cfg", "x 644 0:0", "differs"),
        ("file /etc/grub.d/10_linux", "b 644 0:0", "differs"),  # only its rights
        (left, "f 644 0:0", "only on the image-based one"),
        ("unit kiboto-screen.timer", "enabled", "only on the image-based one"),
    ):
        out = _compare(tmp_path, {**FACTS, key: value})
        assert out.returncode == 1 and f"{said}: {key}" in out.stdout
    out = _compare(tmp_path, FACTS, {**FACTS, "diversion local diversion of /etc/grub.d/10_linux": "yes"})
    assert out.returncode == 1 and "only on the release's: diversion" in out.stdout


def test_what_each_machine_has_of_its_own_must_be_on_both(tmp_path):
    note = "file /etc/lvm/backup/kiboto-vg"
    assert _compare(tmp_path, {**FACTS, note: "a"}, {**FACTS, note: "b"}).returncode == 0
    out = _compare(tmp_path, FACTS, {**FACTS, note: "b"})
    assert out.returncode == 1 and f"only on the release's: {note}" in out.stdout


def test_packages_of_another_version_are_named_first(tmp_path):
    """The image is Debian of a pinned moment: later the release's kind of image installs newer packages."""
    ours = {**FACTS, "package systemd": "257.12-1 ii ", "file /etc/grub.d/10_linux": "z 755 0:0"}
    out = _compare(tmp_path, ours)
    assert out.returncode == 1 and "os-image/snapshot" in out.stdout and "package systemd: 257.13" in out.stdout
    assert "10_linux" not in out.stdout  # what follows from the newer packages is not listed as a fault
    # more or fewer packages than the known ones is a fault
    assert (
        _compare(tmp_path, {**FACTS, "package firmware-realtek": "1 ii ", "package atmel-firmware": "1 ii "}).returncode
        == 0
    )
    assert _compare(tmp_path, {**FACTS, "package gcc": "14 ii "}).returncode == 1


def test_a_list_with_a_part_missing_is_no_proof(tmp_path):
    for gone in FACTS:
        if gone != "file /etc/machine-id":
            short = {k: v for k, v in FACTS.items() if k != gone}
            assert _compare(tmp_path, short, short).returncode == 1, gone


def test_the_list_holds_names_and_checksums_with_the_disks_ids_taken_out(tmp_path, capsys):
    sys.path.insert(0, str(ROOT / "scripts"))
    import os_image_compare as c

    for name, disk in (("a", "0f1e2d3c-1111-2222-3333-444455556666"), ("b", "9f1e2d3c-1111-2222-3333-444455556667")):
        (tmp_path / name / "etc").mkdir(parents=True)
        (tmp_path / name / "etc/fstab").write_text(
            f"UUID={disk} / btrfs\nUUID={name.upper() * 4}-12EF /boot/efi vfat\n"
        )
        (tmp_path / name / "etc/link").symlink_to("fstab")
    a, b = (c.tree("file", str(tmp_path / n), str(tmp_path / n)) for n in "ab")
    unit = r"dev-disk-by\x2duuid-59411457\x2dfc15\x2d4af9\x2d975f\x2df4c2adfa928b.swap"
    assert c.UNIT_ID.sub("an-id", unit) == r"dev-disk-by\x2duuid-an-id.swap"
    assert a == b and len(a) == 2 and a[1] == "link etc/link\tfstab" and "btrfs" not in a[0]


def test_the_two_machines_are_compared_in_the_run_that_compares_their_times():
    text = (ROOT / ".github/workflows/os-image-prototype.yml").read_text(encoding="utf-8")
    first, second = text.index('KB_ISO_FACTS="$RUNNER_TEMP/release.facts"'), text.index("set -- KB_ISO_SAME_AS=")
    assert first < second < text.index('check KB_ISO_ROOT="$RUNNER_TEMP/os-root" "$@"')
    assert "true-tamper) ;;" in text and "true-*)" in text  # every install that ends in a machine
    check = (ROOT / "scripts" / "iso_install_check.sh").read_text(encoding="utf-8")
    # a copy of the system that the first start may have kept goes before the list is made, on both
    assert (
        check.index("b.delete_copy(") < check.index('"python3 - facts"')
        and "KB_ISO_ROOT" not in (check[check.index("b.delete_copy(") : check.index('"python3 - facts"')])
    )
    own = check[check.index('if [ -n "$FAST" ]; then\n  check') :]
    assert "ls /var/lib/kiboto-brand/todo" in own[: own.index("\nfi\n")]
