"""The kernel, ZFS and Docker of a machine set up for Kiboto.

Debian updates everything else through apt as on any Debian, and installs its security fixes by
itself, the kernel and Docker included (security_updates; a kernel hook keeps the machine on the
running kernel until ZFS is built for a new one). ZFS is held (packaging/install.sh), because a new ZFS
may not build for the kernel. With the security fixes off the kernel and Docker are held too. Each Kiboto release carries the versions it was
tested with (packaging/host-set.json). When the machine's versions differ and Debian offers exactly
the tested ones, Updates offers to bring them there. Never past them: a version Debian offers that
no release was tested with waits.

The move runs as a unit of its own (apt takes minutes): the held packages are let go, the tested
versions installed, held again, and it is checked that ZFS is built for every installed kernel
before a restart is suggested. Docker keeps the apps running across its own restart
(live-restore in /etc/docker/daemon.json).

`run` is the command runner; tests hand in their own."""

import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from typing import Any

from backend import runtime
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, read_json
from backend.services import package_work

# zfs-zed (ZFS's event daemon, which starts hot spares) depends on zfsutils-linux at exactly its own
# version, so it moves and is held with it
PACKAGES = ("linux-image-amd64", "linux-headers-amd64", "zfs-dkms", "zfsutils-linux", "zfs-zed", "docker.io")
ZED = "zfs-zed"
GROUPS = {"kernel": PACKAGES[:2], "zfs": PACKAGES[2:5], "docker": PACKAGES[5:]}
UNIT = "kiboto-host-set"
REBOOT_FLAG = "/run/reboot-required"
MODULES = "/lib/modules"
_VERSION = re.compile(r"^[0-9A-Za-z.+~:-]{1,64}$")
Run = Callable[..., tuple[int, str]]


def run(cmd: list[str], timeout: float = 60) -> tuple[int, str]:
    try:
        done = subprocess.run(  # noqa: S603
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env={**os.environ, "DEBIAN_FRONTEND": "noninteractive"},
        )
        return done.returncode, ((done.stdout or "") + (done.stderr or "")).strip()
    except (OSError, subprocess.SubprocessError) as e:
        return 127, str(e)


def _result_file() -> str:
    return os.path.join(DATA_DIR, "host_set_result.json")


def last_result() -> dict[str, Any] | None:
    """How the last move to the tested versions ended, or None when there was none."""
    last = read_json(_result_file(), None) if os.path.exists(_result_file()) else None
    return last if isinstance(last, dict) else None


def tested_with(root: str = "") -> dict[str, str]:
    """The versions this release was tested with: {package: version}. {} when it says nothing."""
    root = root or os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    try:
        with open(os.path.join(root, "packaging", "host-set.json"), encoding="utf-8") as f:
            said = json.load(f).get("tested_with") or {}
    except (OSError, ValueError, AttributeError):
        return {}
    return {p: v for p, v in said.items() if p in PACKAGES and isinstance(v, str) and _VERSION.match(v)}


def versions(do: Run) -> dict[str, dict[str, Any]]:
    """Per package what is installed, what apt would take by itself, and every version Debian
    offers (from the lists apt has now; Debian keeps several, e.g. the point release and backports)."""
    out = {}
    for pkg in PACKAGES:
        code, installed = do(["dpkg-query", "-W", "-f=${Version}", pkg])
        _, policy = do(["apt-cache", "policy", pkg])
        offered = re.search(r"^\s*Candidate:\s*(\S+)", policy, re.M)
        _, madison = do(["apt-cache", "madison", pkg])
        available = []
        for line in madison.splitlines():
            parts = [x.strip() for x in line.split("|")]
            if len(parts) == 3 and parts[0] == pkg and parts[2].endswith("Packages") and parts[1] not in available:
                available.append(parts[1])
        out[pkg] = {
            "installed": installed.strip() if code == 0 else "",
            "offered": offered.group(1) if offered and offered.group(1) != "(none)" else "",
            "available": available,
        }
    return out


def lower(do: Run) -> Callable[[str, str], bool]:
    """a < b as Debian orders versions."""
    return lambda a, b: do(["dpkg", "--compare-versions", a, "lt", b])[0] == 0


def kernel_follows_debian() -> bool:
    from backend.services import security_updates

    return security_updates.on()


def following() -> tuple[str, ...]:
    """The packages that take Debian's own fixes instead of the tested versions: while security
    fixes are on, the kernel and Docker (security_updates.FOLLOWS). Docker was left out here, so a
    move to the tested set held it again and it went without fixes until the next start (A5)."""
    if not kernel_follows_debian():
        return ()
    from backend.services import security_updates

    return tuple(p for p in PACKAGES if p in security_updates.FOLLOWS)


def held() -> list[str]:
    return [p for p in PACKAGES if p not in following()]


def plan(
    found: dict[str, dict[str, Any]],
    tested: dict[str, str],
    older: Callable[[str, str], bool],
    follows: tuple[str, ...] = (),
) -> dict[str, Any]:
    """`move`: the tested version is on offer and newer than the installed one. `waiting`: Debian
    offers something newer than both, that no release was tested with yet. `ahead`: installed is
    already newer than tested (a fresh install takes what Debian has); it is left alone, never moved back."""
    move, waiting, ahead = [], [], []
    for pkg, v in found.items():
        if pkg in follows:
            continue  # Debian's security fixes move it, not a tested version
        want, have = tested.get(pkg, ""), v["installed"]
        if want and have and have != want:
            if not older(have, want):
                ahead.append(pkg)
            elif want in v.get("available", []):
                move.append(pkg)  # a tested version that is not on offer (yet) can only wait
        top = want if want and (not have or older(have, want)) else have
        if v["offered"] and top and older(top, v["offered"]):
            waiting.append(pkg)
    return {"move": move, "waiting": waiting, "ahead": ahead}


def busy(do: Run) -> bool:
    return do(["systemctl", "is-active", UNIT])[0] == 0


def status(do: Run | None = None) -> dict[str, Any]:
    """For the page. Where Kiboto is a guest only `managed: false`: these belong to the host."""
    do = do or run
    if not runtime.managed_host():
        return {"managed": False}
    from backend.services import security_updates

    tested = tested_with()
    found = versions(do)
    return {
        "managed": True,
        "tested": bool(tested),
        "packages": [
            {"name": p, "installed": found[p]["installed"], "offered": found[p]["offered"], "tested": tested.get(p, "")}
            for p in PACKAGES
        ],
        **plan(found, tested, lower(do), following()),
        "follows_debian": list(following()),
        "security": security_updates.status(),
        "running": busy(do),
        "restart_needed": os.path.exists(REBOOT_FLAG),
        "last": last_result(),
        "debian": _debian(do),
    }


def _debian(do: Run) -> dict[str, Any]:
    """Debian's point releases waiting (A10), for the same card."""
    from backend.services import debian_updates

    try:
        return debian_updates.status(do)
    except (OSError, ValueError) as e:
        logger.warning("[HostSet] Debian's waiting updates could not be read: %s", e)
        return {"managed": True, "count": 0, "error": str(e)[:200]}


def check(do: Run | None = None) -> bool:
    """Asks Debian what it offers now (apt-get update). The person asked for it. Through the host
    door where it runs (ADR 0006)."""
    if do is None:
        from backend import door

        return bool(door.via("packages.check", _check_here))
    return _check_here(do)


def _check_here(do: Run | None = None) -> bool:
    do = do or run
    return runtime.managed_host() and do(["apt-get", "update", "-qq"], timeout=300)[0] == 0


def start(do: Run | None = None) -> bool:
    """Hands the move to a unit of its own. False when there is nothing to move or one already runs.
    Through the host door where it runs (ADR 0006)."""
    if do is None:
        from backend import door

        return bool(door.via("packages.host_set", _start_here))
    return _start_here(do)


def _start_here(do: Run | None = None) -> bool:
    do = do or run
    package_work.refuse_while_updating()  # one at a time with a Kiboto update (ValueError, said)
    from backend.services.boot_environments import FROM_COPY_SAID, running_from_copy

    if running_from_copy():  # installed into the copy, it is gone at the next start (OS10-OS-4)
        raise ValueError(FROM_COPY_SAID[0])
    st = status(do)
    if not st.get("managed") or st["running"] or not st["move"]:
        return False
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    code, said = do(
        [
            "systemd-run",
            "--unit",
            UNIT,
            "--collect",
            "--quiet",
            f"--working-directory={here}",
            f"--setenv=DATA_DIR={DATA_DIR}",
            sys.executable,
            "-m",
            "backend.services.host_set",
            "apply",
        ],
        timeout=30,
    )
    if code != 0:
        logger.warning("[HostSet] The move could not be started: %s", said)
    return code == 0


def zfs_built_for_every_kernel(do: Run, modules: str = "") -> list[str]:
    """The installed kernels ZFS has no module for. A restart into one of them comes up without pools.
    None on a machine without ZFS (ADR 0027: added when first needed): DKMS knows no ZFS there."""
    modules = modules or MODULES
    try:
        kernels = sorted(k for k in os.listdir(modules) if os.path.isdir(os.path.join(modules, k, "kernel")))
    except OSError:
        return []
    _, said = do(["dkms", "status", "zfs"])
    if not re.search(r"^zfs/", said or "", re.M) and do(["dpkg-query", "-W", "zfs-dkms"])[0] != 0:
        return []  # dpkg never had ZFS's module source here: nothing to build
    built = {m.group(1) for m in re.finditer(r"zfs/[^,]+, ([^,]+), [^:]+: installed", said)}
    return [k for k in kernels if k not in built]


def apply(do: Run | None = None) -> dict[str, Any]:
    """The unit's work. Moves the held packages to the tested versions and holds them again."""
    do = do or run
    tested = tested_with()
    found = versions(do)
    moving = plan(found, tested, lower(do), following())["move"]
    zed = found.get(ZED) or {}
    if "zfsutils-linux" in moving and not zed.get("installed") and tested.get(ZED) in zed.get("available", []):
        moving = [*moving, ZED]  # an install without the event daemon gets it with the tools it needs (B7)
    result: dict[str, Any] = {"at": time.time(), "moved": moving, "result": "nothing", "error": ""}
    if moving:
        do(["apt-mark", "unhold", *moving])
        code, said = do(
            [
                *["apt-get", "install", "-y", "-qq", "--no-install-recommends"],
                *["-o", "DPkg::Lock::Timeout=600"],  # Debian's daily security fixes may be installing just then
                *[f"{p}={tested[p]}" for p in moving],
            ],
            timeout=3600,
        )
        there = {p for p, v in found.items() if v["installed"]} | set(moving)
        # held again whatever happened; only what is installed (a hold on a package not installed
        # would refuse its later install)
        do(["apt-mark", "hold", *[p for p in held() if p in there]])
        if code != 0:
            result.update(result="failed", error=said.splitlines()[-1][:300] if said else "apt-get failed")
        else:
            missing = zfs_built_for_every_kernel(do)
            if missing:
                result.update(
                    result="zfs_missing",
                    error="ZFS is not built for " + ", ".join(missing) + ". Do not restart into it.",
                )
            else:
                result["result"] = "moved"
    atomic_write_json(_result_file(), result)
    from backend.services.debian_updates import for_kiboto

    for_kiboto(_result_file())  # written as root in its unit: Kiboto's user reads it for the card
    logger.info("[HostSet] %s: %s %s", result["result"], ", ".join(moving), result["error"])
    return result


def main(argv: list[str]) -> int:
    if argv[1:2] != ["apply"]:
        return 2
    return 0 if apply()["result"] in ("moved", "nothing") else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
