"""Whether light machines (LXC containers) can run here, and if not, why.

On Kiboto OS they can once the lxc tools are installed (install.sh's TOOLS; an update adds them).
In Companion, Kiboto is itself a Docker container, and unprivileged containers inside it need what
Docker does not give by default: a cgroup namespace of its own Kiboto may write to, and an
AppArmor profile that lets it mount (the commented-out lines in docker-compose.yml; they loosen
Kiboto's own container's isolation from its host, docs/INSTALLATION.md). So Companion offers light
machines only when every check below passes, and says which did not:

- userns: a user namespace can be made and mapped (unshare --user --map-root-user);
- cgroup: /sys/fs/cgroup is cgroup v2, in a namespace of Kiboto's own ("0::/"), with the cpu and
  memory controllers, and Kiboto may write to it (or remount it: AppArmor leaves it unconfined);
- apparmor: no AppArmor profile confines Kiboto (docker-default refuses the mounts LXC makes);
- net_admin: Kiboto may make network devices (CAP_NET_ADMIN: the bridge and each container's link);
- idmap_tools: newuidmap and newgidmap are there;
- lxc_tools: lxc-create, lxc-start, lxc-stop, lxc-info, tar and xz are there (the full image only);
- pivot_root: Docker's seccomp filter lets Kiboto call pivot_root (its default filter has no rule
  for it, and lxc-start needs it to switch into a machine's own files): asked with a path that does
  not exist, an allowed call says "no such file", a filtered one "not permitted".

Reads files and runs one harmless program; the result is kept until Kiboto restarts.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from typing import Any

from backend import runtime

# tar and xz: lxc-create's local template unpacks the .tar.xz images with them, and refuses without them
LXC_TOOLS = ("lxc-create", "lxc-start", "lxc-stop", "lxc-info", "tar", "xz")
IDMAP_TOOLS = ("newuidmap", "newgidmap")
CHECKS = ("userns", "cgroup", "apparmor", "net_admin", "idmap_tools", "lxc_tools", "pivot_root")
CAP_NET_ADMIN = 12
PIVOT_ROOT = {"x86_64": 155, "amd64": 155, "aarch64": 41, "arm64": 41}  # syscall numbers
CGROUP = "/sys/fs/cgroup"
PROC = "/proc"

_kept: dict[str, Any] = {}


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(65536)
    except OSError:
        return ""


def _mount_writable(mountinfo: str, where: str) -> bool:
    for raw in mountinfo.splitlines():
        parts = raw.split()
        if len(parts) > 5 and parts[4] == where:
            return "rw" in parts[5].split(",")
    return False


def apparmor_ok(proc: str = PROC) -> bool:
    """No AppArmor profile confines this process (or AppArmor is not there at all)."""
    label = (
        _read(os.path.join(proc, "self", "attr", "apparmor", "current"))
        or _read(os.path.join(proc, "self", "attr", "current"))
    ).strip()
    return label in ("", "unconfined") or label.startswith("unconfined")


def cgroup_ok(cgroup: str = CGROUP, proc: str = PROC, unconfined: bool | None = None) -> bool:
    controllers = _read(os.path.join(cgroup, "cgroup.controllers")).split()
    if not {"cpu", "memory"} <= set(controllers):
        return False  # not cgroup v2, or the controllers were not handed down
    if _read(os.path.join(proc, "self", "cgroup")).strip() != "0::/":
        return False  # the host's tree (cgroup: host), not a namespace of Kiboto's own
    writable = _mount_writable(_read(os.path.join(proc, "self", "mountinfo")), cgroup) and os.access(cgroup, os.W_OK)
    return writable or (apparmor_ok(proc) if unconfined is None else unconfined)


def net_admin_ok(proc: str = PROC) -> bool:
    for raw in _read(os.path.join(proc, "self", "status")).splitlines():
        if raw.startswith("CapEff:"):
            try:
                return bool(int(raw.split()[1], 16) >> CAP_NET_ADMIN & 1)
            except (IndexError, ValueError):
                return False
    return False


def pivot_root_ok(machine: str | None = None, call: Callable[[int, bytes, bytes], int] | None = None) -> bool:
    """pivot_root is not filtered: on a path that does not exist an allowed call fails with ENOENT
    (nothing is moved), Docker's seccomp filter answers EPERM. An unknown CPU is not judged."""
    import ctypes
    import errno
    import platform
    import sys

    number = PIVOT_ROOT.get((machine or platform.machine()).lower())
    if number is None or (call is None and not sys.platform.startswith("linux")):
        return True  # the numbers are Linux's
    gone = b"/nonexistent-kiboto-pivot-check"
    if call is not None:
        return call(number, gone, gone) != -errno.EPERM
    libc = ctypes.CDLL(None, use_errno=True)
    return libc.syscall(number, gone, gone) == 0 or ctypes.get_errno() != errno.EPERM


def userns_ok(run: Callable[..., Any]) -> bool:
    try:
        done = run(["unshare", "--user", "--map-root-user", "true"], timeout=10, capture_output=True, text=True)
    except (OSError, ValueError):
        return False
    return done.returncode == 0


def check(
    run: Callable[..., Any] | None = None,
    which: Callable[[str], str | None] = shutil.which,
    cgroup: str = CGROUP,
    proc: str = PROC,
) -> dict[str, bool]:
    """Every check's result, by its id."""
    from backend.proc import run_bounded

    unconfined = apparmor_ok(proc)
    return {
        "userns": userns_ok(run or run_bounded),
        "cgroup": cgroup_ok(cgroup, proc, unconfined),
        "apparmor": unconfined,
        "net_admin": net_admin_ok(proc),
        "idmap_tools": all(which(t) for t in IDMAP_TOOLS),
        "lxc_tools": all(which(t) for t in LXC_TOOLS),
        "pivot_root": pivot_root_ok(),
    }


def status(fresh: bool = False, **kw: Any) -> dict[str, Any]:
    """{"here": bool, "edition": "os"|"companion"|"other", "why": "", "checks": [...]} for the page.
    why: "tools_missing" (Kiboto OS before the update that brings lxc), "companion_setup" (a
    Companion check failed), "not_supported" (Kiboto started by hand on some Linux)."""
    edition = runtime.edition()
    if edition == "os":
        here = all((kw.get("which") or shutil.which)(t) for t in LXC_TOOLS)
        return {"here": here, "edition": edition, "why": "" if here else "tools_missing", "checks": []}
    if edition != "companion":
        return {"here": False, "edition": edition, "why": "not_supported", "checks": []}
    if fresh or "checks" not in _kept:
        _kept["checks"] = check(**kw)
    checks = dict(_kept["checks"])
    here = all(checks.get(c) for c in CHECKS)
    return {
        "here": here,
        "edition": edition,
        "why": "" if here else "companion_setup",
        "checks": [{"id": c, "ok": bool(checks.get(c))} for c in CHECKS],
    }


def forget() -> None:
    _kept.clear()
