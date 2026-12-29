"""The install image (the USB image) is installed for real in a virtual machine before Stable."""

import os
import re
import struct
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "iso_install_check.sh")


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def test_only_the_uefi_trial_answers_the_other_system_question():
    sh = _read("scripts", "iso_install_check.sh")
    answer = "d-i partman-efi/non_efi_system boolean true"
    assert sh.count(answer) == 1
    trial = sh[sh.index("\nANSWERS\n") : sh.index("# the encrypted entry: a passphrase")]
    assert 'if [ "$UEFI" = 1 ]; then' in trial and answer in trial and '>> "$WORK/answers.cfg"' in trial
    for seed in ("preseed.cfg", "preseed-mirror-luks.cfg"):
        assert "partman-efi/non_efi_system" not in _read("packaging", "image", seed)


def test_the_script_is_valid_shell_and_needs_a_digest():
    assert subprocess.run(["sh", "-n", SCRIPT]).returncode == 0
    done = subprocess.run(["sh", SCRIPT, "ghcr.io/fr0styx/kiboto:latest"], capture_output=True, text=True)
    assert done.returncode == 2 and "usage" in done.stderr


def test_the_image_is_built_as_a_release_builds_it_with_this_runs_answers_only():
    sh = _read("scripts", "iso_install_check.sh")
    assert "scripts/build_release_image.sh" in sh  # Debian's netinst, checked against Debian's key
    answers = sh[sh.index("<<ANSWERS") : sh.index("\nANSWERS\n")]
    assert "partman-auto/disk string /dev/vda" in answers and "partman/confirm boolean true" in answers
    assert "passwd/root-password-crypted password $crypted" in answers  # random and hashed, never shown
    assert "root-password password" not in answers and "root-password-again" not in answers
    assert "openssl passwd -6 -stdin" in sh
    assert "KIBOTO_ACCEPT_MAIN_BUILDS=1" in sh[sh.index('if [ "${KB_ISO_MAIN:-0}" = 1 ]') :]
    # the release itself gets none of it
    release = _read("scripts", "build_release_image.sh")
    assert '"${KIBOTO_EXTRA_PRESEED:-}"' in release
    build = _read("packaging", "image", "build-image.sh")
    assert "${KIBOTO_EXTRA_ARGS:+ $KIBOTO_EXTRA_ARGS}" in build
    # BIOS: Debian's graphical entry no longer starts by itself instead of Kiboto's
    assert "sed -e '/^default /d' -e '/menu default/d' \"$work/gtk.cfg\"" in build
    assert '-map "$work/gtk.new" /isolinux/gtk.cfg' in build
    # and Debian's speech installer no longer starts by itself after its own 30 seconds
    assert "-e '/^ontimeout /d'" in build and '-map "$work/spkgtk.new" /isolinux/spkgtk.cfg' in build


def test_it_checks_what_an_install_from_the_image_promises():
    sh = _read("scripts", "iso_install_check.sh")
    for promise in (
        "from-install-image",
        "nft list table inet kiboto",
        "sshd_config.d/kiboto.conf",
        "52kiboto-security",
        "first-run",
    ):
        assert promise in sh, promise


def test_stable_waits_for_an_install_from_the_releases_image():
    import yaml

    wf = yaml.safe_load(_read(".github", "workflows", "promote.yml"))
    jobs = wf["jobs"]
    assert "verify-iso" in jobs["promote"]["needs"]
    assert "needs.verify-iso.result == 'success'" in jobs["promote"]["if"]
    names = [s.get("name", "") for s in jobs["promote"]["steps"]]
    assert names.index("Verify and retag the soaked images") < names.index("Mark the release as the latest")
    iso_steps = jobs["verify-iso"]["steps"]
    step = next(s for s in iso_steps if s.get("name") == "Install Kiboto OS from the release's install image")
    assert 'KB_ISO_FROM="$GITHUB_WORKSPACE/release"' in step["run"] and "iso_install_check.sh" in step["run"]
    release = next(s for s in iso_steps if s.get("name") == "Checkout the release")
    assert release["with"]["ref"] == "${{ needs.pick.outputs.tag }}" and release["with"]["path"] == "release"


def test_stable_waits_for_the_update_from_the_previous_release_with_default_settings():
    """CI's own update trial runs before the release is signed, so it tells the machine to take
    unsigned images. Promotion also tries the update a real machine on the previous release
    takes: its own settings, the release's tag signature."""
    import yaml

    wf = yaml.safe_load(_read(".github", "workflows", "promote.yml"))
    jobs = wf["jobs"]
    assert "verify-upgrade" in jobs["promote"]["needs"]
    assert "needs.verify-upgrade.result == 'success'" in jobs["promote"]["if"]
    upd_step = next(
        s
        for s in jobs["verify-upgrade"]["steps"]
        if s.get("name") == "Update from the previous release with default settings"
    )
    assert (
        'KB_OS_FROM="$IMAGE@$FROM_DIGEST" KB_OS_SIGNED=1 sh scripts/os_install_check.sh "$IMAGE@$DIGEST"'
        in upd_step["run"]
    )
    pick_run = "\n".join(str(s.get("run", "")) for s in jobs["pick"]["steps"])
    assert "$0 == v {exit}" in pick_run  # only a release before this one


def test_a_signed_update_keeps_the_machines_own_settings():
    with open(os.path.join(ROOT, "scripts", "os_install_check.sh"), encoding="utf-8") as f:
        text = f.read()
    start = text.index('stage "The update to this build through the root service"')
    block = text[start : text.index("before=$(", start)]
    signed = block.index('if [ "${KB_OS_SIGNED:-0}" = 1 ]; then')
    loosen = block.index("KIBOTO_ACCEPT_MAIN_BUILDS=1")
    assert block.index("else", signed) < loosen < block.index("fi", loosen)


def test_a_releases_tree_gets_everything_the_image_build_reads(tmp_path):
    """v2.1.1's promotion stopped at "can't cd to .../brand": the copy of the release's installer
    files left out the branding (and the encrypted entry's answers) that build-image.sh reads."""
    import subprocess

    with open(SCRIPT, encoding="utf-8") as f:
        text = f.read()
    start = text.index('if [ -n "${KB_ISO_FROM:-}" ]; then')
    block = text[start : text.index("\nfi\n", start) + 4]
    here, rel, work = tmp_path / "here", tmp_path / "release", tmp_path / "work"
    for base in (here, rel):
        (base / "packaging" / "image").mkdir(parents=True)
    (here / "scripts").mkdir()
    (here / "packaging" / "image" / "build-image.sh").write_text("tools")
    for f in ("preseed.cfg", "preseed-mirror-luks.cfg", "late.sh", "boot-files.sh", "NOTICE.txt"):
        (here / "packaging" / "image" / f).write_text("main")
    (here / "packaging" / "brand").mkdir()
    (here / "packaging" / "brand" / "banner.png").write_text("main")
    (rel / "packaging" / "install.sh").write_text("release")
    for f in ("preseed.cfg", "late.sh", "NOTICE.txt"):  # an older release: no encrypted entry, no branding
        (rel / "packaging" / "image" / f).write_text("release")
    env = {"HERE": str(here), "WORK": str(work), "KB_ISO_FROM": str(rel), "PATH": "/usr/bin:/bin"}
    subprocess.run(["sh", "-c", "say() { :; }\n" + block], env=env, check=True)
    src = work / "src" / "packaging"
    assert (src / "image" / "preseed.cfg").read_text() == "release"
    assert (src / "image" / "preseed-mirror-luks.cfg").read_text() == "main"
    assert (src / "image" / "boot-files.sh").read_text() == "main"  # build-image.sh puts it on every image
    assert (src / "brand" / "banner.png").read_text() == "main"
    (rel / "packaging" / "brand").mkdir()
    (rel / "packaging" / "brand" / "banner.png").write_text("release")
    subprocess.run(["sh", "-c", "say() { :; }\n" + block], env=env, check=True)
    assert (src / "brand" / "banner.png").read_text() == "release"  # the release's own when it has them


def test_it_waits_for_the_first_start_and_checks_the_network_after_a_restart():
    """/api/health answers before the first start has finished, and the network moves to networkd
    after it: the checks ran before the move, never saw networkd manage the port, and never
    restarted the machine, so a broken .network or .link file would have shipped green."""
    sh = _read("scripts", "iso_install_check.sh")
    wait = sh.index("systemctl show -p ActiveState --value kiboto-firstboot")
    assert wait < sh.index('check "Kiboto\'s service and its root service are running"')
    assert "systemctl show -p Result --value kiboto-firstboot" in sh and "/etc/kiboto/install-started" in sh
    assert sh.count("networkctl list --no-legend") == 2  # before and after the restart
    restart = sh.index('$SSH "systemctl reboot"')
    assert restart < sh.index('check "after a restart: systemd-networkd manages the network port"')
    assert sh.index('stage "Result"') > restart


def test_the_encrypted_disk_and_the_start_from_a_copy_are_asked_for_by_name():
    """The plain first menu entry stays what is checked by default; the encrypted entry's answers and a
    start from a copy kept before an update are options, refused where they cannot work."""
    path = os.path.join(ROOT, "scripts", "iso_install_check.sh")
    image = "ghcr.io/fr0styx/kiboto@sha256:" + "a" * 64

    def run(**env):
        return subprocess.run(["sh", path, image], env={**os.environ, **env}, capture_output=True, text=True)

    out = run(KB_ISO_DISK="raid5")
    assert out.returncode == 2 and "plain or luks" in out.stderr
    out = run(KB_ISO_DISK="luks", KB_ISO_COPIES="1")
    assert out.returncode == 2 and "its /boot is apart" in out.stderr
    sh = _read("scripts", "iso_install_check.sh")
    assert (
        "DISK=${KB_ISO_DISK:-plain}" in sh
        and "COPIES=${KB_ISO_COPIES:-0}" in sh
        and "UEFI=${KB_ISO_UEFI:-$COPIES}" in sh
    )
    # the passphrase goes to the machine on standard input, never as an argument
    assert "printf '%s' \"$PASSPHRASE\" | docker exec -i" in sh
    # nor any letter GRUB's menu takes as a command (c, e), or that moves on a German or French keyboard
    letters = re.search(r"LC_ALL=C tr -dc '([^']+)' \| cut -c1-16", sh).group(1)
    kept = subprocess.run(
        ["tr", "-dc", letters],
        input="abcdefghijklmnopqrstuvwxyz",
        capture_output=True,
        text=True,
        env={**os.environ, "LC_ALL": "C"},
    ).stdout
    assert kept == "bdfghjklnoprstuv"


def test_the_passphrase_waits_for_the_system_that_was_told_to_restart(tmp_path):
    """A system on its way down may still answer SSH: the typing must not take it for the new one."""
    sh = _read("scripts", "iso_install_check.sh")
    unlock = sh[sh.index("\nunlock() {") : sh.index("\n}\n", sh.index("\nunlock() {")) + 3]
    answers = tmp_path / "answers"
    answers.mkdir()
    # the old system twice, then nothing (the prompt), then the new one
    (answers / "ssh").write_text(
        f"""#!/bin/sh
n=$(($(cat {tmp_path}/n 2>/dev/null || echo 0) + 1)); echo $n > {tmp_path}/n
case $n in 1 | 2) echo old ;; 3 | 4) exit 255 ;; *) echo new ;; esac
"""
    )
    (answers / "docker").write_text(
        f"#!/bin/sh\ncat >/dev/null; echo typed after $(cat {tmp_path}/n) >> {tmp_path}/typed\n"
    )
    for f in ("ssh", "docker"):
        (answers / f).chmod(0o755)
    run = f'sleep() {{ :; }}\nDISK=luks WORK={tmp_path} NAME=x PASSPHRASE=b SSH=ssh\n{unlock}unlock "$1"\nwait\n'
    env = {"PATH": f"{answers}:/usr/bin:/bin"}
    subprocess.run(["sh", "-c", run, "sh", "old"], env=env, check=True, timeout=60)
    assert (tmp_path / "typed").read_text().splitlines() == ["typed after 3", "typed after 4"]
    assert (tmp_path / "n").read_text().strip() == "5"
    assert 'unlock "$boot_before"' in sh


def test_the_install_image_is_built_with_the_look_in_the_debian_container_too():
    """build-image.sh needs cpio for Kiboto's part of the installer's initrd. The Debian container the
    check falls back to had none: the image was built with that part empty, and the check went on."""
    sh = _read("scripts", "iso_install_check.sh")
    assert "Needs xorriso, cpio and gzip" in _read("packaging", "image", "build-image.sh")
    assert "command -v cpio" in sh and "--no-install-recommends xorriso cpio " in sh


INSTALLER_LOG = """\
Dec 27 23:58:00 syslogd started: BusyBox v1.37.0
Dec 27 23:58:30 main-menu[280]: INFO: Menu item 'netcfg' selected
Dec 27 23:59:00 main-menu[280]: INFO: Menu item 'partman-base' selected
Dec 27 23:59:20 main-menu[280]: INFO: Menu item 'bootstrap-base' selected
Dec 28 00:00:20 main-menu[280]: INFO: Menu item 'apt-setup-udeb' selected
Dec 28 00:00:30 main-menu[280]: INFO: Menu item 'pkgsel' selected
Dec 28 00:01:30 main-menu[280]: INFO: Menu item 'grub-installer' selected
Dec 28 00:01:35 main-menu[280]: INFO: Menu item 'finish-install' selected
Dec 28 00:02:15 finish-install: info: Running /usr/lib/finish-install.d/94save-logs
"""
FIRST_START_LOG = """\
-- Boot 0123456789abcdef --
1000.100000 kiboto systemd[1]: Starting kiboto-firstboot.service - Install Kiboto (first start)...
1003.100000 kiboto sh[900]: Installing the tools Kiboto drives (this takes a few minutes)...
1043.200000 kiboto sh[900]: Fetching Kiboto (its native bundle, from the install medium)...
1053.200000 kiboto sh[900]: Checking that Kiboto's own build service signed example.org/kiboto@sha256:00...
1055.200000 kiboto sh[900]: Putting Kiboto 9.9.9 in /opt/kiboto/releases/9.9.9...
1067.200000 kiboto sh[900]: Kiboto is running. Open https://192.0.2.9:8082 in a browser (it warns once).
1067.300000 kiboto sh[900]:     (code not shown)
1069.200000 kiboto sh[900]: Moving this machine's network (ens3) to systemd-networkd, so Kiboto can change it...
1075.200000 kiboto sh[900]: Building the start-up files (initramfs) once, with everything the install added...
1095.200000 kiboto systemd[1]: Finished kiboto-firstboot.service - Install Kiboto (first start).
"""


def test_the_time_of_each_part_comes_from_the_machines_own_logs(tmp_path):
    (tmp_path / "syslog").write_text(INSTALLER_LOG)
    (tmp_path / "first").write_text(FIRST_START_LOG)
    script = os.path.join(ROOT, "scripts", "install_phases.sh")
    done = subprocess.run(
        ["sh", script, str(tmp_path / "syslog"), str(tmp_path / "first")], capture_output=True, text=True, check=True
    )
    rows = [tuple(c.strip() for c in line.strip("|").split("|")) for line in done.stdout.splitlines()]
    assert rows == [
        ("Installer: detection, network, answers", "60 s"),
        ("Installer: the system disk", "20 s"),
        ("Installer: base system and kernel", "70 s"),  # past midnight
        ("Installer: updates and packages", "60 s"),
        ("Installer: boot menu", "5 s"),
        ("Installer: finishing, Kiboto's own files", "40 s"),
        ("First start: waiting for the network", "3 s"),
        ("First start: Debian's packages for Kiboto", "40 s"),
        ("First start: Kiboto's files", "10 s"),
        ("First start: signature", "2 s"),
        ("First start: files in place, Kiboto starts", "12 s"),
        ("First start: after Kiboto answered", "2 s"),
        ("First start: network move", "6 s"),
        ("First start: start-up files (initramfs)", "20 s"),
    ]
    assert "192.0.2.9" not in done.stdout  # times and names only
    (tmp_path / "none").write_text("")
    done = subprocess.run(
        ["sh", script, str(tmp_path / "none"), str(tmp_path / "none")], capture_output=True, text=True, check=True
    )
    assert done.stdout == ""


def test_the_steps_it_times_are_the_ones_the_install_script_says():
    said = _read("packaging", "install.sh")
    for step in (
        "Installing the tools Kiboto drives",
        "Fetching Kiboto",
        "Checking that Kiboto's own build service signed",
        "Putting Kiboto",
        "Kiboto is running.",
        "Moving this machine's network",
        "Building the start-up files",
    ):
        assert f'say "{step}' in said, step


def test_the_pages_first_answer_has_a_time_of_its_own():
    sh = _read("scripts", "iso_install_check.sh")
    answered = sh.index("to the page's first answer**")
    assert sh.index('until $SSH "curl -fs -m 5 http://127.0.0.1:8082/api/health"') < answered
    assert answered < sh.index("First start, to setup finished") < sh.index('scripts/install_phases.sh"')


HELD = "ghcr.io/o/r@sha256:" + "a" * 64


def _bundle_step(tmp_path, assets, sums="good", holds=HELD):
    """Runs promote.yml's step for the release's native bundle, with `gh` standing in."""
    import hashlib

    import yaml

    wf = yaml.safe_load(_read(".github", "workflows", "promote.yml"))
    steps = wf["jobs"]["verify-iso"]["steps"]
    step = next(s for s in steps if s.get("id") == "bundle")
    install = next(s for s in steps if s.get("name") == "Install Kiboto OS from the release's install image")
    assert install["env"]["KB_ISO_BUNDLE"] == "${{ steps.bundle.outputs.path }}"
    assert steps.index(step) < steps.index(install)
    assert step["env"]["DIGEST"] == "${{ needs.pick.outputs.digest }}"  # through env, not into the script
    digest = hashlib.sha256(b"bundle\n").hexdigest() if sums == "good" else "0" * 64
    tools = tmp_path / "bin"
    tools.mkdir(parents=True)
    (tools / "gh").write_text(
        "#!/bin/sh\n"
        f'if [ "$2" = view ]; then printf "%s\\n" {assets}; exit 0; fi\n'
        'while [ "$1" != -D ]; do shift; done; mkdir -p "$2"; cd "$2"\n'
        "echo bundle > kiboto-v9.9.9-native-amd64.tar.zst\n"
        f'printf "%s  %s\\n" {"1" * 64} install.sh {digest} kiboto-v9.9.9-native-amd64.tar.zst > SHA256SUMS\n'
    )
    # the bundle here is a word: its native.env is what `tar` stands in with
    (tools / "zstd").write_text('#!/bin/sh\n[ "$1" = -dcq ] && cat "$2"\n')
    (tools / "tar").write_text(
        f'#!/bin/sh\ncat > /dev/null\n[ "$*" = "-xOf - native.env" ] && printf "PYTHON=3.13\\n{holds and "IMAGE=" + holds}\\n"\n'
    )
    for tool in ("gh", "zstd", "tar"):
        (tools / tool).chmod(0o755)
    env = {
        "IMAGE": "ghcr.io/o/r",
        "DIGEST": "sha256:" + "a" * 64,
        "PATH": f"{tools}:{os.environ['PATH']}",
        "TAG": "v9.9.9",
        "GITHUB_REPOSITORY": "o/r",
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "GITHUB_OUTPUT": str(tmp_path / "output"),
    }
    done = subprocess.run(["bash", "-e", "-c", step["run"]], env=env, capture_output=True, text=True)
    out = (tmp_path / "output").read_text() if (tmp_path / "output").exists() else ""
    return done.returncode, out, done.stdout


def test_stable_is_checked_with_the_bundle_people_install(tmp_path):
    """The promotion installed Kiboto from its container image, while the release's install image
    carries the native bundle: what people get was not what was checked."""
    name = "kiboto-v9.9.9-native-amd64.tar.zst"
    code, out, _ = _bundle_step(tmp_path / "a", f"install.sh {name} SHA256SUMS")
    assert (code, out) == (0, f"path={tmp_path}/a/native-bundle/{name}\n")
    code, out, _ = _bundle_step(tmp_path / "c", f"install.sh {name}", sums="wrong")
    assert code != 0 and out == ""


def test_a_release_without_its_bundle_or_with_another_images_is_not_promoted(tmp_path):
    code, out, said = _bundle_step(tmp_path / "a", "install.sh SHA256SUMS")
    assert code != 0 and out == "" and "::error::v9.9.9 has no native bundle" in said
    name = "kiboto-v9.9.9-native-amd64.tar.zst"
    for i, holds in enumerate(("ghcr.io/o/r@sha256:" + "b" * 64, "ghcr.io/x/r@sha256:" + "a" * 64, "")):
        code, out, said = _bundle_step(tmp_path / str(i), f"install.sh {name}", holds=holds)
        assert code != 0 and out == "" and "::error::" in said and "sha256:" + "a" * 64 in said


def test_an_install_out_of_the_container_image_is_still_tried():
    """The way the install script takes when a bundle cannot be used: the Kiboto OS job of every main
    build installs without one, and says which way it was."""
    job = _read(".github", "workflows", "os-install.yml")
    assert 'run: sh scripts/os_install_check.sh "$IMAGE_REF"' in job and "KB_OS_BUNDLE" not in job
    assert "came out of the image" in _read("scripts", "os_install_check.sh")


def test_the_copys_name_is_found_wherever_the_log_line_lands():
    """SSH keeps the order within what is printed and within what is logged, not between the two"""
    sh = _read("scripts", "iso_install_check.sh")
    step = sh[sh.index("  said=$(envs ") : sh.index('  $SSH "touch /root/after-the-copy"')]
    name = "@kiboto-pre-check-20260102-030405"
    log = f"2026-01-02 03:04:05,678 - Kiboto - INFO - [Boot envs] kept {name} before the update"
    for lines, found in (([name, log], name), ([log, name], name), ([log, "{'ok': False}"], "")):
        said = "\n".join(lines)
        script = f"envs() {{ cat <<'X'\n{said}\nX\n}}\nsay() {{ :; }}\n{step}printf %s \"$copy\""
        done = subprocess.run(["sh", "-c", script], capture_output=True, text=True, check=True)
        assert done.stdout == found


def test_the_installs_other_disk_holds_a_pool_and_room_for_a_boot_loader(tmp_path):
    sh = _read("scripts", "iso_install_check.sh")
    program = sh[sh.index("<<'POOL'\n") + 8 : sh.index("\nPOOL\n")]
    pool = os.urandom(255 << 20 >> 8) + bytes((255 << 20) - (255 << 20 >> 8))
    (tmp_path / "pool-part.raw").write_bytes(pool)
    subprocess.run([sys.executable, "-c", program.replace("/vm/", f"{tmp_path}/")], check=True)
    disk = (tmp_path / "pool.raw").read_bytes()
    assert len(disk) == 256 << 20 and disk[510:512] == b"\x55\xaa"
    kind, start, sectors = disk[450], *struct.unpack("<II", disk[454:462])
    assert (kind, start * 512, sectors * 512) == (0x83, 1 << 20, 255 << 20)
    assert not any(disk[:446]) and not any(disk[462:510]) and not any(disk[512 : 1 << 20])
    assert disk[1 << 20 :] == pool


def _other_disk(
    tmp_path, before: bytes, after: bytes, log: str, drive: str = "yes", uefi: str = "0"
) -> tuple[int, str]:
    sh = _read("scripts", "iso_install_check.sh")
    part = sh[sh.index('[ -z "$POOL_DISK" ] || grep') : sh.index('rm -f "$WORK/pool.raw"')]
    (tmp_path / "pool-before.raw").write_bytes(before)
    (tmp_path / "pool.raw").write_bytes(after)
    (tmp_path / "syslog.log").write_text(log)
    run = f"set -eu\nWORK={tmp_path} POOL_DISK={drive} UEFI={uefi}\nsay() {{ printf '%s\\n' \"$*\"; }}\n{part}"
    done = subprocess.run(["sh", "-c", run], capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout


def test_a_boot_loader_on_another_disk_fails_the_install_check(tmp_path):
    seen = "Dec 29 10:00:00 kernel: [    2.100000] sd 0:0:0:0: [sda] Attached SCSI disk\n"
    wrote = "Dec 29 10:09:00 grub-installer: info: Installing grub on '/dev/{}'\n"
    disk = bytes(4 << 20)
    rc, said = _other_disk(tmp_path, disk, disk, seen + wrote.format("vda"))
    assert rc == 0 and "the boot loader went to: /dev/vda" in said and "as it was, byte for byte" in said
    rc, said = _other_disk(tmp_path, disk, b"GRUB" + disk[4:], seen + wrote.format("sda"))
    assert rc == 1 and "went to: /dev/sda" in said and "in its first MiB, where a boot loader goes" in said
    # the disk is unchanged, but the boot loader went somewhere else than to the system's
    rc, said = _other_disk(tmp_path, disk, disk, seen + wrote.format("sda"))
    assert rc == 1 and "did not go to the system's disk" in said
    rc, said = _other_disk(tmp_path, disk, disk, seen)
    assert rc == 1 and "went to: not in the log" in said
    # with UEFI no disk is chosen for it, and Debian's log names one that means nothing
    rc, said = _other_disk(tmp_path, disk, disk, seen + wrote.format("sda"), uefi="1")
    assert rc == 0 and "boot loader" not in said and "as it was, byte for byte" in said
    rc, said = _other_disk(tmp_path, disk, disk[:-1] + b"x", seen)
    assert rc == 1 and "after its first MiB" in said
    rc, said = _other_disk(tmp_path, disk, disk, "")
    assert rc == 1 and "did not see the machine's other disk" in said
    # an older release's installer, checked without one
    rc, said = _other_disk(tmp_path, disk, disk, wrote.format("vda"), drive="")
    assert rc == 0 and "without another disk" in said and "ok" not in said
    sh = _read("scripts", "iso_install_check.sh")
    known = "grep -qs '^boot_disk() {' \"$SRC/packaging/image/boot-files.sh\""
    assert known in sh and "\nboot_disk() {\n" in _read("packaging", "image", "boot-files.sh")
    # an older release's answers never call the step, whatever boot-files.sh came with them
    choose = sh[sh.index("if " + known) : sh.index('else POOL_DISK=""; fi') + len('else POOL_DISK=""; fi')]
    (tmp_path / "packaging/image").mkdir(parents=True)
    for script, answers, there in (("boot_disk() {", "sh boot-files.sh hooks", True), ("boot_disk() {", "", False), ("", "sh boot-files.sh hooks", False)):  # fmt: skip
        (tmp_path / "packaging/image/boot-files.sh").write_text(script + "\n")
        (tmp_path / "packaging/image/preseed.cfg").write_text(answers + "\n")
        run = f'SRC={tmp_path}\n{choose}\nprintf %s "$POOL_DISK"'
        done = subprocess.run(["sh", "-c", run], capture_output=True, text=True, check=True)
        assert bool(done.stdout) is there
    install = sh[sh.index('stage "Debian\'s installer, with no questions"') :]
    assert "$POOL_DISK" in install[install.index('\nvm "') :].split("\n")[1]  # there during the install
    assert (
        "POOL_DISK" not in sh[sh.index('stage "The machine starts from its disk') :]
    )  # and gone when the machine starts from its own disk
