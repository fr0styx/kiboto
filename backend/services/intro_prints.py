"""Skip intro's audio fingerprints (vidcv-f): Chromaprint's fpcalc reads the first ten minutes of an
episode's sound and prints its raw fingerprint, which video_intros compares across the season.

fpcalc is the copy in Kiboto's image (IMGDEPS, packaging/bin, found by media_tools.program) and needs
no root: it runs as the web process's own user, at the lowest processor priority (nice 19) and, where
ionice is there, the idle disk class (ionice -c 3), and it is stopped after TIMEOUT_S. Starting it is
the one program start this file holds in tests/adr6_spawn_baseline.json (ADR 0006): Skip intro's audio
fingerprints with fpcalc, no root, idle priority (owner OK 14 Dec)."""

from __future__ import annotations

import os
import shutil

from backend import media_tools
from backend.config import logger
from backend.proc import run_bounded

LENGTH_S = 600  # the first ten minutes (video_intros.LENGTH_S)
TIMEOUT_S = 180.0  # a slow drive or a damaged file never holds the pass longer
NICE = 19


def argv(path: str) -> list[str]:
    """The command for one video: ionice -c 3 (where there) and nice 19 around fpcalc; [] without fpcalc
    or for a path that is not absolute (it could read as an option)."""
    exe = media_tools.program("fpcalc")
    if not exe or not os.path.isabs(path):
        return []
    cmd = [exe, "-raw", "-json", "-length", str(LENGTH_S), path]
    nice = shutil.which("nice")
    if nice:
        cmd = [nice, "-n", str(NICE), *cmd]
    ionice = shutil.which("ionice")
    if ionice:
        cmd = [ionice, "-c", "3", *cmd]
    return cmd


def read(path: str) -> str | None:
    """What fpcalc printed for the video (its JSON), or None when it could not read it."""
    cmd = argv(path)
    if not cmd:
        return None
    done = run_bounded(cmd, timeout=TIMEOUT_S, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        logger.debug("[Videos] fpcalc could not read an episode (exit %s)", done.returncode)
        return None
    return done.stdout
