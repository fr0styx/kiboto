"""Debian's point releases on Kiboto OS (A10).

Debian's security fixes install by themselves (security_updates). Its point releases (fixes to
Samba, systemd, firmware and the rest that are not security fixes) came only when someone ran apt,
so a machine nobody logs into never had them. The Updates card now says how many are waiting and
installs them on a click: a copy of the system is kept first (boot_environments), the held packages
(ZFS, and the kernel and Docker while the security fixes are off) stay where they are, and the
machine is never restarted; the card says when a restart would finish them.

What is waiting is read with apt's own simulation, which needs no root. Installing runs as a unit
of its own, started through the host door, so a restart of Kiboto during it doesn't stop it.
"""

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

UNIT = "kiboto-debian-updates"
REBOOT_FLAG = "/run/reboot-required"
Run = Callable[..., tuple[int, str]]
# "Inst libc6 [2.41-12] (2.41-12+deb13u1 Debian:13.3/stable [amd64])"; a new package has no [old]
_INST = re.compile(r"^Inst (\S+) (?:\[([^\]]+)\] )?\((\S+) ([^\[)]+?)(?: \[[^\]]*\])?\)", re.M)
_REMV = re.compile(r"^Remv (\S+)", re.M)
# what apt reads to answer: the simulation is only run again when one of them changed
APT_STATE = ("/var/lib/dpkg/status", "/var/lib/apt/lists")
CURRENT = "/opt/kiboto/current"  # never a release folder, which a later update may prune
_cache: dict[str, Any] = {}


def run(cmd: list[str], timeout: float | None = 120) -> tuple[int, str]:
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
    return os.path.join(DATA_DIR, "debian_updates_result.json")


def parse_simulation(text: str) -> list[dict[str, str]]:
    """apt's simulated upgrade, one entry per package it would install."""
    out = []
    for m in _INST.finditer(text or ""):
        suite = m.group(4).strip()
        out.append(
            {
                "name": m.group(1),
                "from": m.group(2) or "",
                "to": m.group(3),
                "suite": suite,
                "security": "security" in suite.lower(),
            }
        )
    return out


def removals(text: str) -> list[str]:
    """The packages apt's simulated upgrade would remove."""
    return _REMV.findall(text or "")


def _state_key() -> tuple[float, ...]:
    out = []
    for path in APT_STATE:
        try:
            out.append(os.stat(path).st_mtime)
        except OSError:
            out.append(0.0)
    return tuple(out)


def simulate(do: Run | None = None) -> dict[str, Any]:
    """apt's simulated full upgrade: {"ok", "packages", "removes"}. Run again only when the package
    lists or what is installed changed (the card asks often)."""
    key = _state_key() if do is None else None
    if key is not None and _cache.get("key") == key:
        return _cache["value"]
    code, said = (do or run)(["apt-get", "-s", "-o", "Debug::NoLocking=1", "dist-upgrade"], timeout=120)
    value = {
        "ok": code == 0,
        "packages": parse_simulation(said) if code == 0 else [],
        "removes": removals(said) if code == 0 else [],
        "error": "" if code == 0 else (said.splitlines()[-1][:300] if said else "apt-get failed"),
    }
    if key is not None:
        _cache.update(key=key, value=value)
    return value


def waiting(do: Run | None = None) -> list[dict[str, str]]:
    """What a full upgrade would install now, from the package lists apt has (Check Debian reads them
    again). Held packages are never in it: apt keeps them back."""
    return simulate(do)["packages"]


def busy(do: Run | None = None) -> bool:
    return (do or run)(["systemctl", "is-active", UNIT])[0] == 0


def status(do: Run | None = None) -> dict[str, Any]:
    """For the Updates card. Security fixes that are waiting install by themselves (when that switch
    is on), so they are counted apart."""
    if not runtime.managed_host():
        return {"managed": False}
    sim = simulate(do)
    do = do or run
    found = sim["packages"]
    last = read_json(_result_file(), None) if os.path.exists(_result_file()) else None
    return {
        "managed": True,
        "count": sum(1 for p in found if not p["security"]),
        "security_count": sum(1 for p in found if p["security"]),
        "packages": [p["name"] for p in found if not p["security"]][:200],
        # an upgrade that would remove something is not done on a click (--no-remove): by hand
        "removes": sim["removes"][:50],
        "error": sim["error"],
        "running": busy(do),
        "restart_needed": os.path.exists(REBOOT_FLAG),
        "last": last if isinstance(last, dict) else None,
    }


def start(do: Run | None = None) -> bool:
    """Hands the install to a unit of its own; through the host door where it runs (ADR 0006).
    False when nothing is waiting or it already runs."""
    if do is None:
        from backend import door

        return bool(door.via("packages.debian_updates", _start_here))
    return _start_here(do)


def _start_here(do: Run | None = None) -> bool:
    do = do or run
    if not runtime.managed_host() or busy(do):
        return False
    package_work.refuse_while_updating()  # one at a time with a Kiboto update (ValueError, said)
    sim = simulate(do)
    if not sim["packages"] or sim["removes"]:
        return False
    here = CURRENT if os.path.isdir(CURRENT) else os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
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
            "backend.services.debian_updates",
            "apply",
        ],
        timeout=30,
    )
    if code != 0:
        logger.warning("[Debian updates] The install could not be started: %s", said)
    return code == 0


def _keep_a_copy() -> dict[str, Any]:
    from backend.services import boot_environments

    return boot_environments.create_pre_upgrade_snapshot("debian", kind="apt", data_dir=DATA_DIR)


def apply(do: Run | None = None, copy: Callable[[], dict[str, Any]] | None = None) -> dict[str, Any]:
    """The unit's work: a copy of the system, then Debian's updates. The held packages stay held;
    the configuration files you changed are kept (confold); nothing is removed; no restart."""
    do = do or run
    before = waiting(do)
    result: dict[str, Any] = {"at": time.time(), "count": len(before), "result": "nothing", "error": "", "copy": ""}
    if before:
        try:
            kept = (copy or _keep_a_copy)()
            result["copy"] = str(kept.get("name") or kept.get("reason") or "")
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            result["copy"] = f"no copy: {e}"
        code, said = do(
            [
                "apt-get",
                "-y",
                "-qq",
                "--no-remove",  # never takes anything away to make room: the card would not have said so
                "-o",
                "DPkg::Lock::Timeout=600",  # the daily security fixes may be installing just then
                "-o",
                "Dpkg::Options::=--force-confdef",
                "-o",
                "Dpkg::Options::=--force-confold",
                "dist-upgrade",
            ],
            timeout=None,  # stopping apt in the middle of dpkg (a slow ZFS build) would break it
        )
        if code != 0:
            result.update(result="failed", error=said.splitlines()[-1][:300] if said else "apt-get failed")
        else:
            result["result"] = "installed"
        result["restart_needed"] = os.path.exists(REBOOT_FLAG)
    atomic_write_json(_result_file(), result)
    for_kiboto(_result_file())
    logger.info("[Debian updates] %s: %s packages %s", result["result"], result["count"], result["error"])
    return result


def for_kiboto(path: str) -> None:
    """Written as root in its unit: handed to the data folder's owner, Kiboto's own user, who reads
    it for the card."""
    from backend import owned

    try:
        owned.like_folder(path)
    except OSError as e:
        logger.warning("[Debian updates] %s could not be handed to Kiboto: %s", path, e)


def main(argv: list[str]) -> int:
    if argv[1:2] != ["apply"]:
        return 2
    print(json.dumps(apply()))
    return 0 if read_json(_result_file(), {}).get("result") in ("installed", "nothing") else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
