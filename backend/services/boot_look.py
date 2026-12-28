"""Kiboto's start-up look on a machine installed from Kiboto's install image: the boot menu's theme
and the "Kiboto OS" entry, the splash and the console font (packaging/brand/apply.sh). The install
image puts it in place; at every start of the host door this runs the release's apply.sh again when
the release's brand files differ from the ones applied last, so a Kiboto update brings its new look.
A machine set up from a plain Debian with install.sh keeps its own start-up screens."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable

from backend.config import logger

FROM_IMAGE = "/etc/kiboto/from-install-image"  # left by packaging/image/late.sh
MARK = "/var/lib/kiboto-brand/applied"  # the brand files' fingerprint, once applied
# apply.sh notes here what is still to be written again ("grub", "initramfs"), until it is
TODO = "/var/lib/kiboto-brand/todo"
Run = Callable[..., tuple[int, str, str]]


def fingerprint(brand: str) -> str:
    h = hashlib.sha256()
    for top, dirs, files in sorted(os.walk(brand)):
        dirs.sort()
        for name in sorted(files):
            path = os.path.join(top, name)
            h.update(os.path.relpath(path, brand).encode() + b"\0")
            with open(path, "rb") as f:
                h.update(f.read())
    return h.hexdigest()


def _applied(mark: str) -> str:
    """The fingerprint of the look applied last; empty when none was (or the mark cannot be read)."""
    try:
        with open(mark, encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return ""
    except OSError as e:
        logger.debug("The boot look mark could not be read: %s", e)
        return ""


def waiting(todo: str = "") -> bool:
    """Whether the boot menu or the start-up file is still to be written again."""
    try:
        return bool(os.listdir(todo or TODO))
    except OSError:
        return False


def note_menu(todo: str = "") -> str:
    """Notes, on the disk, that the boot menu is to be written again; its path, to remove once it is."""
    path = os.path.join(todo or TODO, "grub")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        os.fsync(f.fileno())
    return path


def keep_current(
    rel: str, run: Run | None = None, from_image: str = FROM_IMAGE, mark: str = MARK, todo: str = ""
) -> bool:
    """Applies the release's look when it changed, or when a part of it still waits (root). True when
    apply.sh ran and succeeded."""
    brand = os.path.join(rel, "packaging", "brand")
    script = os.path.join(brand, "apply.sh")
    if not os.path.exists(from_image) or not os.path.isfile(script):
        return False
    digest = fingerprint(brand)
    if _applied(mark) == digest and not waiting(todo):
        return False
    if run is None:
        from backend import machine_key

        run = machine_key.run
    code, out, err = run(["sh", script, brand], timeout=900)
    if code != 0:
        logger.warning("[Look] Kiboto's start-up look could not be put in place: %s", (err or out).strip()[-300:])
        return False
    os.makedirs(os.path.dirname(mark), exist_ok=True)
    with open(mark, "w", encoding="utf-8") as f:
        f.write(digest + "\n")
    logger.info("[Look] Kiboto's start-up look is in place (%s)", out.strip()[-120:])
    return True
