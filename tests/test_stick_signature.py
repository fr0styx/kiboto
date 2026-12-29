"""The release job checks the image it signed without running anything that is on it (stick_signature.sh
check), and takes nothing from the finished system's folder that is not what it should be."""

import gzip
import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SIGNATURE = ROOT / "scripts" / "stick_signature.sh"
TAG = "v9.9.9"
IDENTITY = f"https://github.com/fr0styx/kiboto/.github/workflows/ci.yml@refs/tags/{TAG}"
SYSTEM, LISTED = b"the finished system\n", b"0  ./etc/hostname\n"


def _sum(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _tool(folder: Path, name: str, does: str) -> None:
    (folder / name).write_text(f"#!/bin/bash\n{does}\n")
    (folder / name).chmod(0o755)


@pytest.fixture
def signed(tmp_path):
    """A signed image as a folder, with stand-ins for what reads it. Whatever a machine would run of it, and
    every tool that could run something out of the system, leaves a mark when it is run here."""
    image, tools, part = tmp_path / "image", tmp_path / "bin", tmp_path / "part/usr/lib/kiboto"
    ran = f'#!/bin/sh\necho "$0" >> "{tmp_path}/ran"\n'
    for name, data in {
        "kiboto/late.sh": ran.encode(),
        "kiboto/brand.cpio.gz": gzip.compress(b"parts"),
        "live/filesystem.squashfs": SYSTEM,
        "live/filesystem.sums": LISTED,
        "boot/grub/grub.cfg": b"menu\n",
        "pool/a.deb": b"Debian's\n",
    }.items():
        (image / name).parent.mkdir(parents=True, exist_ok=True)
        (image / name).write_bytes(data)
    files = [p for p in sorted(image.rglob("*")) if p.is_file()]
    sums = "".join(f"{_sum(p.read_bytes())}  {p.relative_to(image)}\n" for p in files)
    (image / "kiboto/stick.sums").write_text(sums)
    (image / "kiboto/stick.sums.sigstore.json").write_text("good")
    part.mkdir(parents=True)
    (part / "release").write_text(TAG + "\n")
    (part / "filesystem.sha256").write_text(_sum(SYSTEM) + "\n")
    (part / "filesystem.sums.sha256").write_text(_sum(LISTED) + "\n")
    (part / "os-image.sh").write_text(ran)
    (part / "os-image.sh").chmod(0o755)
    tools.mkdir()
    _tool(tools, "xorriso", f'[ "$*" = "-osirrox on -indev $4 -extract / $7" ] && cp -R "{image}" "$7"')
    _tool(tools, "cosign", f'echo "$*" >> "{tmp_path}/cosign"; [ "$(cat "$4")" = good ]')
    # the parts one after the other: unpacked at the first call, no more at the second
    _tool(tools, "cpio", f'[ ! -e usr ] || exit 2; cp -R "{tmp_path}/part/usr" .')
    for tool in ("chroot", "sudo", "mount", "unsquashfs", "python3"):
        _tool(tools, tool, f'echo {tool} >> "{tmp_path}/ran"')
    if not shutil.which("sha256sum", path="/usr/bin:/bin"):  # a Mac
        _tool(tools, "sha256sum", 'exec shasum -a 256 "$@"')
    (tmp_path / "image.iso").write_text("x")
    (tmp_path / "tmp").mkdir()
    env = os.environ | {"PATH": f"{tools}:{os.environ['PATH']}", "TMPDIR": str(tmp_path / "tmp")}
    return tmp_path, image, env


def _check(tmp_path: Path, env: dict[str, str], release: str = TAG):
    args = ["sh", SIGNATURE, "check", tmp_path / "image.iso", release]
    return subprocess.run(args, env=env, capture_output=True, text=True)


def _nothing_ran_or_stayed(tmp_path: Path) -> bool:
    return not (tmp_path / "ran").exists() and not list((tmp_path / "tmp").iterdir())


def test_a_good_image_passes_and_nothing_on_it_is_run(signed):
    tmp_path, _, env = signed
    out = _check(tmp_path, env)
    said = f"the image-based install image is signed for {TAG}, and its 6 listed files are as listed\n"
    assert (out.returncode, out.stdout) == (0, said), out.stderr
    # this workflow, for this very version, and no pattern
    assert (tmp_path / "cosign").read_text().split() == [
        "verify-blob",
        "kiboto/stick.sums",
        "--bundle",
        "kiboto/stick.sums.sigstore.json",
        "--certificate-identity",
        IDENTITY,
        "--certificate-oidc-issuer",
        "https://token.actions.githubusercontent.com",
    ]
    assert _nothing_ran_or_stayed(tmp_path)


def test_the_script_has_nothing_that_could_run_the_system():
    text = SIGNATURE.read_text(encoding="utf-8")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert not re.search(r"\b(chroot|unsquashfs|mount|sudo|python3|sh|bash)\s", code.replace("stick_signature.sh", ""))


PART = "../part/usr/lib/kiboto"


@pytest.mark.parametrize(
    ("name", "text", "said"),
    [
        ("kiboto/stick.sums.sigstore.json", "bad", f"not signed by Kiboto's build service for {TAG}"),
        ("kiboto/stick.sums.sigstore.json", None, "no signed list"),
        ("live/filesystem.squashfs", "changed", "not as the signed list says"),
        ("pool/a.deb", "changed", "not as the signed list says"),
        ("kiboto/late.sh", None, "not as the signed list says"),
        ("kiboto/authorized_keys", "added", "not the same ones"),
        (f"{PART}/release", "own\n", f"for own, not for {TAG}"),
        (f"{PART}/release", "v9.9.8\n", "for v9.9.8"),
        (f"{PART}/release", None, "for nothing"),
        (f"{PART}/filesystem.sha256", "0" * 64, "not for the system on it (filesystem.squashfs)"),
        (f"{PART}/filesystem.sums.sha256", "", "not for the system on it (filesystem.sums)"),
    ],
)
def test_an_image_a_machine_would_refuse_is_not_published(signed, name, text, said):
    tmp_path, image, env = signed
    if text is None:
        (image / name).unlink()
    else:
        (image / name).write_text(text)
    out = _check(tmp_path, env)
    assert out.returncode == 1 and said in out.stderr and out.stdout == "", out.stderr
    assert _nothing_ran_or_stayed(tmp_path)


def test_a_link_on_the_image_is_refused(signed):
    tmp_path, image, env = signed
    (image / "live/more").symlink_to("filesystem.sums")
    assert "not the same ones" in _check(tmp_path, env).stderr
    (image / "live/more").unlink()
    (image / "live").rename(image / "good")
    (image / "live").symlink_to("good")
    out = _check(tmp_path, env)
    assert out.returncode == 1 and "no folder live" in out.stderr


def test_the_check_wants_a_version(signed):
    tmp_path, _, env = signed
    for bad in ("", "own", "v9.9", "v9.9.9|x", f"{TAG}\nx", ".*"):
        assert _check(tmp_path, env, bad).returncode == 2, bad


# --- what the finished system's folder says goes into other files --------------------------------------

FOLDER = ("filesystem.squashfs", "filesystem.sums", "filesystem.packages", "filesystem.record", "live-installer.udeb")
BUILT = {"SNAPSHOT": "20261201T000000Z", "IMAGE": "image"} | dict.fromkeys(
    ("BUNDLE_SHA256", "READY_SHA256", "SHA256", "SUMS_SHA256"), "a" * 64
)


def _build(tmp_path: Path, values: dict[str, str], link: str = "") -> str:
    """What build_os_image.sh stops with, given a folder that says these values. `link`: a file that is one."""
    root, tools = tmp_path / "root", tmp_path / "bin"
    for folder in (root, tools):
        folder.mkdir(exist_ok=True)
    for tool in ("xorriso", "cpio"):
        _tool(tools, tool, "exit 9")
    for name in FOLDER:
        (root / name).write_text("x")
    (root / "filesystem.built").write_text("".join(f"{k}={v}\n" for k, v in values.items()))
    if link:
        (root / link).rename(tmp_path / "elsewhere")
        (root / link).symlink_to(tmp_path / "elsewhere")
    env = os.environ | {
        "PATH": f"{tools}:{os.environ['PATH']}",
        "KIBOTO_OS_ROOT": str(root),
        "KIBOTO_NATIVE_BUNDLE": "bundle",
        "KIBOTO_NATIVE_BUNDLE_SHA256": values["BUNDLE_SHA256"] or "a",
    }
    args = ["sh", ROOT / "scripts/build_os_image.sh", "image", "out.iso"]
    out = subprocess.run(args, cwd=tmp_path, env=env, capture_output=True, text=True)
    assert out.returncode != 0
    return out.stderr


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SNAPSHOT", "x|;w crossed"),  # ends sed's own command and begins one that writes a file
        ("SNAPSHOT", "20261201"),
        ("SNAPSHOT", ""),
        ("SNAPSHOT", "20261201T000000Z\nSNAPSHOT=x"),
        ("READY_SHA256", "a" * 63 + '"'),
        ("SHA256", "A" * 64),
        ("SUMS_SHA256", "a" * 65),
        ("BUNDLE_SHA256", ""),
    ],
)
def test_a_value_that_is_not_what_it_should_be_stops_the_build(tmp_path, name, value):
    # as it should be: it goes on to the next check, whether this is the system that was built
    assert "filesystem.squashfs is not the one that was built" in _build(tmp_path, BUILT)
    said = _build(tmp_path, BUILT | {name: value})
    assert "filesystem.built" in said and name in said, said


@pytest.mark.parametrize("name", FOLDER)
def test_a_link_in_the_finished_systems_folder_is_not_followed(tmp_path, name):
    assert f"{name} is not a plain file" in _build(tmp_path, BUILT, link=name)


@pytest.mark.parametrize("value", ["a" * 63 + '"', "$(touch crossed)".ljust(64, "x"), "a" * 64 + "\nx", "A" * 64])
def test_the_install_script_takes_a_checksum_and_nothing_else(tmp_path, value):
    (tmp_path / "install.sh").write_text("x\n")
    args = ["sh", ROOT / "scripts/os_image_installer.sh", tmp_path / "install.sh"]
    assert subprocess.run([*args, value], capture_output=True).returncode == 2
    # a good one gets as far as the script it is for
    assert subprocess.run([*args, "a" * 64], capture_output=True).returncode == 1
