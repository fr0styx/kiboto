# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Kiboto Authors
"""
The offline C checker, built with AddressSanitizer and UndefinedBehaviorSanitizer and
compared with the reference decoder.

Needs a C compiler (CC, else cc). Without one the tests are skipped, unless
SPLASH_REQUIRE_CC=1 (as in CI), which makes that a failure.
"""

import os
import random
import shlex
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

from contrib.splash import kbsa
from contrib.splash.tests import clips

HERE = Path(__file__).resolve().parents[1]
ASSETS = sorted((HERE / "assets").glob("*.kbsa"))
W, H = 640, 172
SANITIZER_EXIT = 99  # distinct from the checker's own 1 (refused) and 2 (usage)


@pytest.fixture(scope="module")
def checker(tmp_path_factory) -> Path:
    cc = shlex.split(os.environ.get("CC", "cc"))
    if not shutil.which(cc[0]):
        if os.environ.get("SPLASH_REQUIRE_CC") == "1":
            pytest.fail("SPLASH_REQUIRE_CC=1 but there is no C compiler")
        pytest.skip("no C compiler")
    binary = tmp_path_factory.mktemp("kbsa") / "kbsa_check"
    # ELF PIE can collide with ASan shadow mappings on high-ASLR Linux kernels.
    # Keep both sanitizers active, using a fixed executable address on Linux.
    elf_flags = ["-fno-pie", "-no-pie"] if sys.platform == "linux" else []
    done = subprocess.run(
        [*cc, "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined",
         "-fno-sanitize-recover=all", *elf_flags, "-o", str(binary), str(HERE / "kbsa_check.c")],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    return binary


def run(checker: Path, *arguments) -> subprocess.CompletedProcess:
    env = os.environ | {
        "ASAN_OPTIONS": f"exitcode={SANITIZER_EXIT}",
        "UBSAN_OPTIONS": f"exitcode={SANITIZER_EXIT}:print_stacktrace=1",
    }
    done = subprocess.run(
        [str(checker), *map(str, arguments)], capture_output=True, text=True, env=env, timeout=120, check=False
    )
    assert done.returncode in (0, 1, 2) and "Sanitizer" not in done.stderr and "runtime error" not in done.stderr, (
        done.returncode,
        done.stderr,
    )
    return done


@pytest.mark.parametrize("asset", ASSETS, ids=lambda p: p.stem)
def test_every_frame_of_each_asset_matches_the_reference_decoder(checker, tmp_path, asset):
    out = tmp_path / "frames.bgrx"
    data = kbsa.read(asset)
    assert run(checker, "--verify", asset).stdout == f"verified {kbsa.validate(data).frames} frames\n"
    done = run(checker, "--dump", asset, out)
    assert done.returncode == 0, done.stderr
    with out.open("rb") as f:
        for index, expected in enumerate(kbsa.decode(data)):
            assert f.read(len(expected)) == expected, index
        assert f.read(1) == b""
    out.unlink()


def test_the_positive_control_is_accepted(checker, tmp_path):
    clip = tmp_path / "clip.kbsa"
    clip.write_bytes(clips.valid(W, H))
    assert run(checker, "--verify", clip).returncode == 0


@pytest.mark.parametrize("name", list(clips.malformed(W, H)))
def test_malformed_files_are_refused_and_leave_no_output(checker, tmp_path, name):
    clip, out = tmp_path / "clip.kbsa", tmp_path / "frames.bgrx"
    data, _, reason = clips.malformed(W, H)[name]
    clip.write_bytes(data)
    # The last output cannot be created, so naming the clip's fault there shows that
    # the whole clip is checked before any output is attempted.
    for arguments in (("--verify", clip), ("--dump", clip, out), ("--dump", clip, tmp_path / "no-folder" / "out")):
        done = run(checker, *arguments)
        assert done.returncode == 1 and done.stderr.startswith("kbsa_check: "), done.stderr
        assert reason in done.stderr, done.stderr
    assert not out.exists()


def test_other_geometry_is_refused(checker, tmp_path):
    clip = tmp_path / "clip.kbsa"
    for width, height in [(172, 640), (639, 172), (640, 173)]:
        clip.write_bytes(clips.valid(width, height))
        assert kbsa.validate(clip.read_bytes())  # fine for the format, not for this checker
        done = run(checker, "--verify", clip)
        assert done.returncode == 1 and "geometry" in done.stderr


def test_dump_never_overwrites(checker, tmp_path):
    clip = tmp_path / "clip.kbsa"
    clip.write_bytes(clips.valid(W, H))
    existing, target = tmp_path / "existing", tmp_path / "target"
    existing.write_bytes(b"keep me")
    link = tmp_path / "link"
    link.symlink_to(target)  # dangling: following it would create the target
    for output in (existing, link, clip, os.devnull):
        done = run(checker, "--dump", clip, output)
        assert done.returncode == 1 and "must not exist" in done.stderr, output
    assert existing.read_bytes() == b"keep me" and not target.exists()
    assert clip.read_bytes() == clips.valid(W, H)


def test_input_must_be_a_regular_file(checker, tmp_path):
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    for clip in (fifo, tmp_path, os.devnull):
        done = run(checker, "--verify", clip)
        assert done.returncode == 1 and "input path is not a regular file" in done.stderr, clip
    done = run(checker, "--verify", tmp_path / "missing")
    assert done.returncode == 1 and "cannot stat clip" in done.stderr


@pytest.mark.parametrize("arguments", [(), ("--verify",), ("--dump", "a"), ("--unknown", "a"), ("--verify", "a", "b")])
def test_there_is_no_other_command(checker, arguments):
    done = run(checker, *arguments)
    assert done.returncode == 2 and "usage:" in done.stderr


def test_damaged_files_get_the_same_verdict_as_the_reference_decoder(checker, tmp_path):
    rng = random.Random(20261130)
    total = W * H
    frames = [clips.PIXEL * total]
    for _ in range(2):
        screen = bytearray(frames[-1])
        at = rng.randrange(total - 40)
        screen[at * 4 : (at + 40) * 4] = rng.randbytes(160)
        frames.append(bytes(screen))
    good = kbsa.encode(frames, W, H, 30)
    clip, out = tmp_path / "clip.kbsa", tmp_path / "frames.bgrx"
    verdicts = set()
    for case in range(250):
        damaged = bytearray(good)
        # alternately the header and the first bytes of the body, or anywhere in the file
        span = 96 if case % 2 else len(damaged)
        for _ in range(rng.randint(1, 3)):
            damaged[rng.randrange(span)] = rng.randrange(256)
        if rng.random() < 0.2:
            del damaged[rng.randrange(len(damaged)) :]
        elif len(damaged) >= 32:
            struct.pack_into("<I", damaged, 28, zlib.crc32(damaged[32:]))  # get past the CRC check
        data = bytes(damaged)
        clip.write_bytes(data)
        try:
            header = kbsa.validate(data)
            expected = b"".join(kbsa.decode(data)) if (header.width, header.height) == (W, H) else None
        except kbsa.KBSAError:
            expected = None
        out.unlink(missing_ok=True)
        done = run(checker, "--dump", clip, out)
        assert done.returncode == (1 if expected is None else 0), (case, done.stderr)
        assert (not out.exists()) if expected is None else out.read_bytes() == expected, case
        verdicts.add(done.returncode)
    assert verdicts == {0, 1}  # the run exercised both outcomes
