"""Kiboto's install image: Debian's installer that asks only for the system disk and the root password."""

import os
import re
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IMAGE = os.path.join(ROOT, "packaging", "image")


def _read(name):
    with open(os.path.join(IMAGE, name), encoding="utf-8") as f:
        return f.read()


def _answers(name="preseed.cfg"):
    """{question: value} from a preseed file."""
    out = {}
    for line in _read(name).splitlines():
        parts = line.split(None, 3)
        if len(parts) >= 3 and not line.startswith("#"):
            out[parts[1]] = parts[3] if len(parts) == 4 else ""
    return out


def test_the_three_questions_are_left_to_the_person():
    said = _answers()
    # the keyboard: a password typed on a German or French keyboard came out wrong on a fixed US one
    assert "keyboard-configuration/xkb-keymap" not in said
    assert "keyboard-configuration/xkb-keymap" not in _read("preseed-mirror-luks.cfg")
    # which disk becomes the system disk, and whether to write to it: asked every time
    assert "partman-auto/disk" not in said and "partman/confirm" not in said
    assert "partman/confirm_nooverwrite" not in said  # the confirmation for an empty disk is asked too
    assert said["partman-auto/init_automatically_partition"] == "some_device"  # the whole disk, no method question
    # the root password: typed during the install, never on the image
    assert "passwd/root-password" not in said and "passwd/root-password-crypted" not in said
    assert said["passwd/root-login"] == "true" and said["passwd/make-user"] == "false"


@pytest.mark.parametrize(
    ("name", "menu", "method"),
    [
        ("preseed.cfg", "some_device", "regular"),  # "Install Kiboto": the whole disk, not encrypted
        # "Install Kiboto with an encrypted system disk": left open, Debian's menu offered the unencrypted
        # "Guided - use entire disk" first and Enter installed without encryption
        ("preseed-mirror-luks.cfg", "some_device_crypto", "crypto"),
    ],
)
def test_each_entry_answers_the_partitioning_method_it_claims(name, menu, method):
    said = _answers(name)
    assert said["partman-auto/init_automatically_partition"] == menu
    assert said["partman-auto/method"] == method
    assert said["partman/default_filesystem"] == "btrfs"


@pytest.mark.parametrize("name", ["preseed.cfg", "preseed-mirror-luks.cfg"])
def test_no_at_the_write_question_goes_back_instead_of_asking_again(name):
    """With the partition overview answered "finish", No at "Write the changes to disks?" finished
    again at once and asked the same question: only Yes or switching off was left."""
    said = _answers(name)
    assert "partman/choose_partition" not in said
    assert "partman/confirm" not in said and "partman-auto/disk" not in said


def test_the_install_check_finishes_the_overview_itself():
    """The unattended install check answers what the image leaves to the person, the overview included."""
    with open(os.path.join(ROOT, "scripts", "iso_install_check.sh"), encoding="utf-8") as f:
        check = f.read()
    answers = check[check.index("<<ANSWERS") : check.index("\nANSWERS\n")]
    assert "d-i partman/choose_partition select finish" in answers
    assert "d-i partman/confirm boolean true" in answers


def test_the_menus_hotkeys_are_ones_grub_does_not_keep_for_itself():
    """e opens GRUB's entry editor and c its command line, so a hotkey on either never starts the entry."""
    build = _read("build-image.sh")
    keys = re.findall(r"^\s*entry (\S+) ", build, re.M) + re.findall(r"--hotkey=(\w)", build.split("entry() {")[1])
    assert keys and not {"e", "c"} & set(keys), keys
    assert len(set(keys)) == len(keys), keys
    assert 'entry l "Install Kiboto with an encrypted system disk" "$mirror_args"' in build


def test_everything_else_is_answered():
    said = _answers()
    for question in (
        "debian-installer/locale",
        "netcfg/get_hostname",
        "mirror/http/hostname",
        "apt-setup/contrib",
        "apt-setup/cdrom/set-first",
        "partman-auto/method",
        "tasksel/first",
        "grub-installer/bootdev",
        "preseed/late_command",
    ):
        assert question in said, question
    assert said["preseed/late_command"] == "sh /cdrom/kiboto/late.sh"
    assert "ssh-server" in said["tasksel/first"]


def test_kiboto_is_installed_once_at_the_first_start():
    late = _read("late.sh")
    assert "cp /cdrom/kiboto/install.sh /target/root/kiboto-install.sh" in late
    assert "ConditionPathExists=|!/etc/kiboto/managed" in late and "ExecStart=/bin/sh /root/kiboto-firstboot.sh" in late
    assert "in-target systemctl enable kiboto-firstboot.service" in late
    assert "PermitRootLogin yes" in late  # the password typed at install signs in over SSH, until SSH is off
    assert "/cdrom/kiboto/authorized_keys" in late


def test_a_first_start_that_stopped_late_runs_again_at_the_next_start():
    """install.sh marks the machine as Kiboto's before it waits for Kiboto and moves the network. A
    stop after that used to leave the first-start service skipped for good; the started mark,
    which install.sh removes as its last step, now starts it again."""
    late = _read("late.sh")
    unit = late[late.index("[Unit]\nDescription=Install Kiboto") : late.index("[Service]")]
    conditions = [line for line in unit.splitlines() if line.startswith("Condition")]
    assert conditions == [
        "ConditionPathExists=|!/etc/kiboto/managed",  # "|": either one is enough
        "ConditionPathExists=|/etc/kiboto/install-started",
    ]
    with open(os.path.join(ROOT, "packaging", "install.sh"), encoding="utf-8") as f:
        install = f.read()
    assert "ETC=/etc/kiboto\n" in install
    assert 'mark_started() { mkdir -p "$ETC"; : > "$ETC/install-started"; }' in install
    service = install[install.index("\nservice() {") : install.index("\nwait_up() {")]
    assert '> "$ETC/managed"' in service  # the mark that used to end the retries is written this early
    for branch in ("--from)", '--image | "")'):
        part = install[install.index(branch) :]
        part = part[: part.index(";;")]
        assert part.index("service ") < part.index("wait_up") < part.index('rm -f "$ETC/install-started"')


def test_the_build_puts_kiboto_first_and_stamps_the_release():
    build = _read("build-image.sh")
    assert "stamp_installer.sh" in build and "-boot_image any replay" in build
    assert 'entry k "Install Kiboto" "$args"' in build and "menu default" in build
    assert "submenu --hotkey=m 'More options" in build  # Debian's own entries, behind Kiboto's
    assert "preseed/file=/cdrom/kiboto/preseed.cfg" in build


def test_the_image_says_what_it_is_made_of_and_where_debians_sources_are():
    build = _read("build-image.sh")
    assert '-map "$work/NOTICE.txt" /kiboto/NOTICE.txt' in build
    notice = _read("NOTICE.txt")
    assert "@DEBIAN_IMAGE@" in notice and "MIT licence" in notice
    assert "https://cdimage.debian.org/cdimage/release/@DEBIAN_VERSION@/source/" in notice
    assert "snapshot.debian.org" in notice and "/third-party-licences.txt" in notice
    # the written offer: three years, at cost, asked for in the open, naming the release
    assert "for three years after a Kiboto release" in notice and "no more than the cost" in notice
    assert "https://github.com/fr0styx/kiboto/issues" in notice and "Source request" in notice
    with open(os.path.join(ROOT, "Dockerfile"), encoding="utf-8") as f:
        docker = f.read()
    assert (
        "third_party.py /tmp/licences/package-lock.json /app/packaging/media/pin.env > /app/static/third-party-licences.txt"
        in docker
    )


@pytest.mark.skipif(not shutil.which("sh"), reason="no shell")
def test_the_scripts_are_valid_shell():
    for name in ("build-image.sh", "late.sh"):
        done = subprocess.run(["sh", "-n", os.path.join(IMAGE, name)], capture_output=True, text=True, check=False)  # noqa: S603,S607
        assert done.returncode == 0, (name, done.stderr)


def test_a_release_builds_the_install_image_from_checked_debian_files():
    with open(os.path.join(ROOT, "scripts", "build_release_image.sh"), encoding="utf-8") as f:
        build = f.read()
    assert "DEBIAN_CD_KEY=DF9B9C49EAA9298432589D76DA87E80D6294BE9B" in build  # pinned public fingerprint gitleaks:allow
    assert "VALIDSIG $DEBIAN_CD_KEY" in build and "sha256sum -c" in build
    assert build.index("sha256sum -c") < build.index("build-image.sh")  # nothing is built from an unchecked file
    with open(os.path.join(ROOT, ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
        ci = f.read()
    step = ci[ci.index("- name: Build the install image") : ci.index("- name: Create Release")]
    assert "continue-on-error: true" in step and "scripts/build_release_image.sh" in step
    assert "gh release upload" in ci


def test_a_release_without_its_install_image_is_red():
    """v2.0.6 went out green with no install image: the two steps that make and attach it may fail
    without failing the job. The last step asks the release itself, and has no way to pass quietly."""
    with open(os.path.join(ROOT, ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
        ci = f.read()
    attach = ci[
        ci.index("- name: Attach the install image") : ci.index("- name: The release carries the install image")
    ]
    assert "--clobber" in attach  # a second run replaces what a first one left
    check = ci[ci.index("- name: The release carries the install image") :]
    assert "continue-on-error" not in check and "\n        if:" not in check
    assert "gh release view" in check and ".assets[].name" in check
    assert 'grep -qxF "$iso"' in check and "exit 1" in check
    assert check.index("exit 0") < check.index("::error title=No install image::") < check.index("exit 1")


def test_the_first_start_says_on_the_screen_what_happens():
    late = _read("late.sh")
    run = late[late.index("<<'RUN'") : late.index("\nRUN\n")]
    assert "sh /root/kiboto-install.sh" in run and 'exit "$rc"' in run  # a failure fails the service: it tries again
    assert "Setting up Kiboto" in run and "Kiboto could not finish setting up" in run
    assert "restart with Ctrl+Alt+Del" in run and "agetty --reload" in run
    assert (
        'install -m 600 /dev/null "$LOG"' in run and "umask" not in run
    )  # the log holds the code; install.sh keeps its own umask
    assert "KIBOTO_ACCEPT_MAIN_BUILDS" in run and ". /etc/kiboto/kiboto.env" not in run  # read, never run


def test_the_ssh_generator_does_not_bury_the_code():
    late = _read("late.sh")
    assert "ln -sf /dev/null /target/etc/systemd/system-generators/systemd-ssh-generator" in late


def test_a_finished_first_start_draws_the_code_again_below_its_last_lines():
    late = _read("late.sh")
    run = late[late.index("<<'RUN'") : late.index("\nRUN\n")]
    tail = run[run.index('if [ "$rc" != 0 ]; then') :]
    ok = tail[tail.index("\nelse\n") : tail.index("\nfi\n")]
    assert "agetty --reload" in ok


def _installer():
    with open(os.path.join(ROOT, "packaging", "install.sh"), encoding="utf-8") as f:
        return f.read()


def _install_functions(tmp_path, arch="amd64", cosign_body="#!/bin/sh\nexit 0\n", verify_rc=0):
    """install.sh's functions with dpkg, curl and the downloaded cosign replaced by stand-ins."""
    sh = _installer()
    funcs = tmp_path / "f.sh"
    funcs.write_text(sh[: sh.index('case "${1:-}" in\n')])
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "dpkg").write_text(f"#!/bin/sh\necho {arch}\n")
    body = tmp_path / "body"
    body.write_text(cosign_body.replace("RC", str(verify_rc)))
    # curl writes the stand-in cosign where -o says, and notes what it was asked for
    (bin_ / "curl").write_text(
        f'#!/bin/sh\nwhile [ $# -gt 0 ]; do case $1 in -o) out=$2; shift;; https*) echo "$1" >> {tmp_path}/asked;; esac; shift; done\n'
        f'cp {body} "$out"\n'
    )
    for f in ("dpkg", "curl"):
        os.chmod(bin_ / f, 0o755)
    return funcs, bin_


def _run(tmp_path, funcs, bin_, script):
    env = {"PATH": f"{bin_}:/usr/bin:/bin", "HOME": str(tmp_path)}
    return subprocess.run(["sh", "-c", f". {funcs}; {script}"], env=env, capture_output=True, text=True)


@pytest.mark.skipif(shutil.which("sha256sum") is None, reason="needs sha256sum")
def test_an_image_the_script_does_not_name_needs_the_pinned_cosign(tmp_path):
    funcs, bin_ = _install_functions(tmp_path)
    r = _run(tmp_path, funcs, bin_, "must_be_signed_before_unpacking ghcr.io/x/y@sha256:" + "a" * 64)
    # the stand-in is not the cosign the script names: nothing of the image is looked at
    assert r.returncode != 0 and "is not the one this script names" in r.stderr + r.stdout
    asked = (tmp_path / "asked").read_text()
    assert asked.strip() == "https://github.com/sigstore/cosign/releases/download/v3.1.4/cosign-linux-amd64"


def test_the_named_image_and_an_unsigned_build_skip_it(tmp_path):
    funcs, bin_ = _install_functions(tmp_path)
    image = "ghcr.io/x/y@sha256:" + "b" * 64
    r = _run(tmp_path, funcs, bin_, f"KIBOTO_IMAGE={image}; must_be_signed_before_unpacking {image}; echo went-on")
    assert r.returncode == 0 and "went-on" in r.stdout and not (tmp_path / "asked").exists()
    r = _run(tmp_path, funcs, bin_, f"must_be_signed_before_unpacking {image} --unsigned; echo went-on")
    assert r.returncode == 0 and "went-on" in r.stdout and not (tmp_path / "asked").exists()


def test_a_processor_without_a_pinned_cosign_is_refused(tmp_path):
    funcs, bin_ = _install_functions(tmp_path, arch="riscv64")
    r = _run(tmp_path, funcs, bin_, "must_be_signed_before_unpacking ghcr.io/x/y@sha256:" + "c" * 64)
    assert r.returncode != 0 and "--unsigned" in r.stderr + r.stdout and not (tmp_path / "asked").exists()


def test_the_check_comes_before_anything_is_unpacked():
    sh = _installer()
    order = sh[sh.index('--image | "")') :]
    assert order.index("must_be_signed_before_unpacking") < order.index('code_from_image "$image"')
    step = sh[sh.index("must_be_signed_before_unpacking() {") : sh.index("must_be_signed() {")]
    # a release only, unless main builds are asked for; the signer is this project's CI
    assert "tags/v[0-9][^/]*$" in step and "KIBOTO_ACCEPT_MAIN_BUILDS:-0" in step
    assert "--certificate-oidc-issuer https://token.actions.githubusercontent.com" in step
    assert len(set(sh.split("COSIGN_SHA256_AMD64=")[1][:64])) > 4  # a real checksum, written in


def test_the_automated_checks_answer_the_keyboard():
    """CI's install check builds the image with its own answers: without the keyboard one it would
    wait at the question."""
    from pathlib import Path

    check = (Path(__file__).resolve().parents[1] / "scripts" / "iso_install_check.sh").read_text()
    assert "d-i keyboard-configuration/xkb-keymap select us" in check


def _stop_line(text):
    late = _read("late.sh")
    start = late.index("stop_line() {")
    fn = late[start : late.index("\n}\n", start) + 3]
    done = subprocess.run(["sh", "-c", fn + "stop_line"], input=text, capture_output=True, text=True, check=True)  # noqa: S603,S607
    return done.stdout.rstrip("\n")


@pytest.mark.skipif(not shutil.which("sh") or not shutil.which("awk"), reason="no shell")
def test_the_failure_banner_shows_the_reason_whole_or_cut_after_a_sentence():
    late = _read("late.sh")
    assert "tail -1 | stop_line | sed" in late and "cut -c1-200" not in late
    # every message the install script stops with fits whole, and so does a 200-character one (it was cut mid-word)
    with open(os.path.join(ROOT, "packaging", "install.sh"), encoding="utf-8") as f:
        dies = re.findall(r'\bdie "([^"$]+)"', f.read())
    assert len(dies) > 10
    for message in [*dies, "The download stopped. " * 11]:
        line = "Kiboto was not installed: " + message.strip()
        assert _stop_line(line) == line
    # a longer line ends after its last sentence that fits
    first = "Something went wrong while fetching the packages. " * 5  # 250 characters, five sentences
    tail = "The rest of this line goes on and on " * 4
    cut = _stop_line(first + tail)
    assert cut == first.rstrip() and len(cut) <= 320
    # no sentence end that fits: after the last whole word, never inside one
    words = " ".join(["unreachable"] * 40)  # 479 characters, no full stop
    cut = _stop_line(words)
    assert cut.endswith("unreachable ...") and len(cut) <= 324
    assert cut[: -len(" ...")].split(" ") == ["unreachable"] * len(cut[: -len(" ...")].split(" "))
    # one long word: cut at the limit, said to go on
    assert _stop_line("x" * 400) == "x" * 320 + "..."
