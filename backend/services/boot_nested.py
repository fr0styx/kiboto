"""Subvolumes inside the system's subvolume (people's private folders) and the copies of the system.

On a btrfs system disk each person's private folder may be a subvolume of its own inside @rootfs
(<storage>/homes/<name>). A snapshot never takes the subvolumes inside it along: a copy of the system
has an empty folder where each of them is. So:

- a copy notes which ones it left out (its mark), and the page says private folders are not in it;
- "Make permanent" carries each of them from the system that was main into the same place in the new
  one at the start that swaps it in (a rename on the same disk: nothing is copied, nothing deleted),
  and also the ones a copy still holds that the running system lacks (a copy that was the main
  system before this existed). Only an empty folder is replaced: a place with anything in it keeps
  what is there, and the subvolume stays where it is and is named in the answer;
- a copy that still holds one is never deleted, and the refusal says whose folder it holds;
- an administrator brings such folders back into the running system without rolling it back
  (bring_back: the same rule, only into an empty place, one rename each).

Root runs all of this; nothing here reads a pool's drives."""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from typing import Any

from backend.config import logger

Run = Callable[[list[str]], subprocess.CompletedProcess[str]]
_LIST_LINE = re.compile(r"^ID \d+ .*?\bpath (.+)$")


def parse_list(text: str, subvol: str) -> list[str]:
    """`btrfs subvolume list -o <top>/<subvol>` as paths inside `subvol` ("mnt/storage/homes/sam").
    Older and newer btrfs-progs print the path from the top level, with or without <FS_TREE>/; a
    subvolume inside another one listed is left out (it moves with it)."""
    found: list[str] = []
    for line in (text or "").splitlines():
        m = _LIST_LINE.match(line.strip())
        if not m:
            continue
        path = m.group(1).strip()
        path = path.removeprefix("<FS_TREE>/")
        path = path.removeprefix(subvol.strip("/") + "/")
        norm = os.path.normpath(path)
        if not path or norm.startswith(("/", "..")) or norm == "." or "\n" in norm:
            continue
        found.append(norm)
    found = sorted(set(found))
    return [p for p in found if not any(p.startswith(q + "/") for q in found if q != p)]


def nested(top: str, subvol: str, runner: Run) -> list[str]:
    """The subvolumes right inside `subvol` (a name at the disk's top level mounted at `top`)."""
    btrfs = shutil.which("btrfs") or "/usr/bin/btrfs"
    try:
        res = runner([btrfs, "subvolume", "list", "-o", os.path.join(top, subvol)])
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning("[Boot envs] the folders inside %s could not be listed: %s", subvol, e)
        return []
    return parse_list(res.stdout or "", subvol)


def _homes_roots() -> list[str]:
    """Where people's folders are, as paths inside the system (root's own record first)."""
    from backend import config, places

    roots = [places.homes_root(), os.path.join(getattr(config, "POOL_PATH", "/mnt/user"), "homes")]
    return [os.path.normpath(r) for r in roots if r]


def label(rel: str) -> dict[str, str]:
    """A folder for the page: its path in the system, and whose private folder it is ("" for another)."""
    path = "/" + rel.strip("/")
    for root in _homes_roots():
        if os.path.dirname(path) == root:
            return {"path": path, "person": os.path.basename(path)}
    return {"path": path, "person": ""}


def _empty_place(path: str) -> bool:
    """A place a folder may be moved into: not there, or an empty folder (never a link)."""
    if os.path.islink(path):
        return False
    if not os.path.lexists(path):
        return True
    try:
        return os.path.isdir(path) and not os.listdir(path)
    except OSError:
        return False


def plan(top: str, current: str, source: str, new_root: str, runner: Run) -> dict[str, list[dict[str, str]]]:
    """What "Make permanent" carries into the new system (`new_root`, the staged copy): the folders
    inside the running system (`current`), then those the chosen copy (`source`) holds that the
    running system lacks. A place in the new system with anything in it keeps what is there."""
    move: list[dict[str, str]] = []
    stay: list[dict[str, str]] = []
    taken: set[str] = set()
    found = {where: nested(top, where, runner) for where in (current, source)}
    for where in (current, source):
        for rel in found[where]:
            item = {**label(rel), "from": where}
            if rel in taken:  # the running system's own folder goes there; the copy keeps this one
                stay.append({**item, "why": "same_place"})
                continue
            taken.add(rel)
            # a folder the chosen copy holds is an empty place in its snapshot (the staged copy)
            if rel in found[source] or _empty_place(os.path.join(new_root, rel)):
                move.append(item)
            else:
                stay.append({**item, "why": "not_empty"})
    return {"move": move, "stay": stay}


def holds(top: str, name: str, here: set[str], runner: Run) -> list[dict[str, Any]]:
    """The folders the copy `name` still holds, each with whether it can be brought back now (the
    running system, whose own ones are `here`, has an empty folder or nothing in its place)."""
    out: list[dict[str, Any]] = []
    for rel in nested(top, name, runner):
        back = rel not in here and _empty_place(os.path.join(top, "@rootfs", rel))
        out.append({"path": rel, "back": back})
    return out


def _inside(path: str, root: str) -> bool:
    """`path`'s folder is really inside `root` (no link on the way leads elsewhere)."""
    real = os.path.realpath(os.path.dirname(path))
    base = os.path.realpath(root)
    return real == base or real.startswith(base + os.sep)


def bring_back(top: str, name: str, runner: Run) -> dict[str, list[dict[str, str]]]:
    """Root: the folders the copy `name` holds go into the running system (@rootfs), each into the same
    place, without rolling the system back. Only into an empty folder or a missing place; one rename
    on the same disk each (os.rename never copies); anything else stays in the copy and is said.
    Run again after a power cut, it finishes what is left: a folder moved is no longer in the copy."""
    here = set(nested(top, "@rootfs", runner))
    system = os.path.join(top, "@rootfs")
    moved: list[dict[str, str]] = []
    stay: list[dict[str, str]] = []
    for rel in nested(top, name, runner):
        item = label(rel)
        src, dst = os.path.join(top, name, rel), os.path.join(system, rel)
        if rel in here:
            stay.append({**item, "why": "same_place"})
            continue
        if not _empty_place(dst) or not _inside(dst, system):
            stay.append({**item, "why": "not_empty"})
            continue
        try:
            if os.path.isdir(dst):
                os.rmdir(dst)  # refused by the kernel unless it is empty
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.rename(src, dst)
        except OSError as e:
            logger.warning("[Boot envs] %s stays in %s: %s", item["path"], name, e)
            if not os.path.lexists(dst):
                with contextlib.suppress(OSError):
                    os.mkdir(dst)  # its empty place, as it was
            stay.append({**item, "why": "failed"})
            continue
        logger.warning("[Boot envs] brought %s back from %s", item["path"], name)
        moved.append(item)
    return {"moved": moved, "stay": stay}


def holds_refusal(rels: list[str]) -> tuple[str, str, dict[str, Any]]:
    """Why a copy that still holds folders is not deleted: (sentence, key, params) for SaidError."""
    items = [label(r) for r in rels]
    people = [i["person"] for i in items if i["person"]]
    others = [i["path"] for i in items if not i["person"]]
    if people:
        names = ", ".join(people + others)
        return (
            f"This copy still holds the private folder of {names}. Bring it back first (Bring these private "
            "folders back): Kiboto never deletes a private folder with a copy.",
            "boot_delete_holds_homes",
            {"names": names},
        )
    paths = ", ".join(others)
    return (
        f"This copy still holds {paths}, kept apart from the system. Bring it back first (Bring these "
        "private folders back): Kiboto never deletes such a folder with a copy.",
        "boot_delete_holds",
        {"paths": paths},
    )


# The finishing start's part (boot_environments.finish_script): run as root by the new system, before
# Kiboto and Docker. $TOP is the disk's top level, $1 the name the folders are in now. A rename never
# copies (os.rename, not mv: mv copies and deletes when a rename is refused), and is done again at the
# next start when power went half way: a folder already moved is no longer in $1.
FINISH_PART = r"""
# the subvolumes right inside $1, as paths inside it
nested() {
  btrfs subvolume list -o "$TOP/$1" 2>/dev/null |
    awk '/^ID [0-9]/ { i = index($0, " path "); if (i) print substr($0, i + 6) }' |
    sed -e 's|^<FS_TREE>/||' -e "s|^$1/||"
}
# $1/$2 into the same place in @rootfs, replacing only an empty folder
carry() {
  src="$TOP/$1/$2"; dst="$TOP/@rootfs/$2"
  case "$2" in /*|*..*|"") return 0 ;; esac
  btrfs subvolume show "$src" >/dev/null 2>&1 || return 0
  if [ -L "$dst" ] || btrfs subvolume show "$dst" >/dev/null 2>&1; then
    say "kept /$2 in $1: the new system has another folder there"; return 0
  fi
  if [ -d "$dst" ]; then
    rmdir "$dst" 2>/dev/null || { say "kept /$2 in $1: the new system has files there"; return 0; }
  elif [ -e "$dst" ]; then
    say "kept /$2 in $1: the new system has a file there"; return 0
  fi
  mkdir -p "$(dirname "$dst")"
  if python3 -I -c 'import os, sys; os.rename(sys.argv[1], sys.argv[2])' "$src" "$dst"; then
    say "moved /$2 into the new system"
  else
    mkdir -p "$dst"; say "could not move /$2: it is still in $1"
  fi
}
carry_all() {
  nested "$1" | while IFS= read -r p; do carry "$1" "$p"; done
}
"""
