"""A first start of the install image that stopped part way can run again: the Samba it installed
itself is not taken for a machine someone else set up (found by the ISO run of the OS audit)."""

import os
import subprocess
from pathlib import Path

INSTALL = Path(__file__).resolve().parents[1] / "packaging" / "install.sh"
TEXT = INSTALL.read_text(encoding="utf-8")


def _fn(name: str) -> str:
    start = TEXT.index(name + "() {")
    return TEXT[start : TEXT.index("\n}\n", start) + 3]


def _fresh(etc) -> str:
    script = (
        'die() { echo "die: $*"; exit 1; }\nETC='
        + str(etc)
        + "\n"
        + _fn("must_be_fresh")
        + "\nmust_be_fresh && echo fresh\n"
    )
    return subprocess.run(["sh", "-c", script], capture_output=True, text=True, env=dict(os.environ)).stdout.strip()


def test_a_started_install_is_let_through_before_any_check(tmp_path):
    (tmp_path / "install-started").write_text("")
    assert _fresh(tmp_path) == "fresh"


def test_the_mark_comes_after_the_check_and_goes_when_kiboto_runs():
    for branch in ("--from)", '--image | "")'):
        part = TEXT[TEXT.index(branch) :]
        part = part[: part.index(";;")]
        assert part.index("must_be_fresh; mark_started") < part.index("packages")
        assert part.rstrip().endswith('rm -f "$ETC/install-started"')


def test_what_it_installs_is_readable_by_kiboto_whatever_umask_called_it():
    head = TEXT[: TEXT.index("say() {")]
    assert "\numask 022\n" in head


CASES = TEXT[TEXT.index('case "${1:-}" in\n') : TEXT.index("\nesac\n") + 6]
STUBS = """
must_be_a_digest() { :; }; must_be_this_machine() { :; }; must_be_fresh() { :; }; stay_on_debian13() { :; }
packages() { :; }; docker_setup() { :; }; must_be_signed() { :; }; service() { :; }; wait_up() { :; }
network_to_networkd() { :; }; say_where() { :; }; docker() { :; }; code() { die "no code there"; }
must_be_signed_before_unpacking() { [ "$SIGNED" = 1 ] || die "not signed for a release"; }
code_from_image() { die "the copy out of the image failed"; }
"""


def _forced(tmp_path, args, *, managed=True, signed=False):
    """install.sh's own steps with --force, each one stubbed but the marks; the run stops where it is told."""
    etc, prefix = tmp_path / "etc", tmp_path / "opt"
    etc.mkdir(parents=True)
    if managed:
        (etc / "managed").write_text("")
        py = prefix / "current" / "venv" / "bin" / "python"
        py.parent.mkdir(parents=True)
        py.write_text("#!/bin/sh\n")
        py.chmod(0o755)
    head = TEXT[: TEXT.index('case "${1:-}" in\n')]
    script = head + f"ETC={etc}\nPREFIX={prefix}\nFORCE=1\nSIGNED={int(signed)}\n" + STUBS + f"set -- {args}\n" + CASES
    done = subprocess.run(["sh", "-c", script], capture_output=True, text=True, env=dict(os.environ))
    assert done.returncode == 1, done.stdout + done.stderr
    return (etc / "install-started").exists()


IMAGE = "ghcr.io/fr0styx/kiboto@sha256:" + "a" * 64


def test_a_forced_run_refused_before_kibotos_files_changed_leaves_the_updater_in_charge(tmp_path):
    """--force over a Kiboto that runs here, stopped at the signature check: no mark is left, so the
    next run without --force still hands the version to Kiboto's updater (a copy of the data first)."""
    assert _forced(tmp_path, f"--image {IMAGE}") is False


def test_a_forced_run_that_got_to_kibotos_files_keeps_the_mark(tmp_path):
    assert _forced(tmp_path, f"--image {IMAGE}", signed=True) is True  # the next run reinstalls
    assert _forced(tmp_path / "from", "--from /nowhere") is True


def test_a_first_install_is_marked_before_anything_is_installed(tmp_path):
    assert _forced(tmp_path, f"--image {IMAGE}", managed=False) is True  # must_be_fresh lets the retry in
