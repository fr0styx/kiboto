"""ZFS added to Kiboto OS when it is first needed (ADR 0027, option 5).

A fresh Kiboto OS has no ZFS: Debian ships it only as source (zfs-dkms), and building it was about a
third of every install. btrfs is the default pool, so ZFS comes the first time someone wants it:
a new ZFS pool, a ZFS pool found on the drives, or settings brought back with ZFS pools in them.
A machine that already has ZFS keeps it exactly as it is; nothing here removes or changes it.

The switch is one narrow host-door operation, `packages.zfs` (ADR 0006), with no argument: the
packages are this module's own fixed list, never the caller's. The door starts a unit of its own
(the build takes minutes) that runs this module's `main`, which installs exactly what install.sh
installed before: the running kernel's headers (and Debian's headers package, so later kernels get
ZFS built too), zfs-dkms, then zfsutils-linux, then zfs-zed at exactly the tools' version, all held
as install.sh holds them, and loads the module. Each step is written to a file the page and the
Jobs centre read. With Secure Boot on, the module is signed with the machine's own key, which the
firmware does not know yet: the key is queued exactly as at an install before (secure_boot), and
the person is told that a restart with the blue key screen comes before ZFS loads.

Programs are started only through host_set.run (the runner the host packages already use).
"""

import os
import re
import sys
import time
from collections.abc import Callable
from typing import Any

from backend import runtime
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, read_json

DOOR_OP = "packages.zfs"
UNIT = "kiboto-zfs-add"
# what makes ZFS "there" (dpkg keeps a file list for each installed package)
PACKAGES = ("zfs-dkms", "zfsutils-linux")
ZED = "zfs-zed"
HELD = ("zfs-dkms", "zfsutils-linux", "zfs-zed")  # packaging/install.sh HELD
HEADERS = "linux-headers-amd64"  # Debian's headers package: each new kernel brings its headers, DKMS builds ZFS
DPKG_INFO = "/var/lib/dpkg/info"
MODULE = "/sys/module/zfs"
APT = ("apt-get", "install", "-y", "-qq", "--no-install-recommends", "-o", "DPkg::Lock::Timeout=600")
_KERNEL = re.compile(r"^[0-9][0-9A-Za-z.+~-]{0,63}$")
_DEB_VERSION = re.compile(r"^[0-9][0-9A-Za-z.+~:-]{0,63}$")
# the steps the page and the Jobs centre show, with how far the work is when each starts
STEPS = {
    "lists": 5,  # Debian's package lists read again
    "headers": 15,  # the running kernel's headers, with the compiler they need
    "build": 30,  # zfs-dkms: ZFS built for the kernel (most of the time)
    "tools": 80,  # zfsutils-linux
    "events": 88,  # zfs-zed, ZFS's event daemon (hot spares)
    "load": 94,  # the module loaded
    "key": 97,  # Secure Boot: the machine's key queued for the firmware
    "pools": 98,  # ZFS pools in Kiboto's list brought back
}
WORDS = {
    "lists": "Reading Debian's package lists",
    "headers": "Getting the files for this kernel",
    "build": "Building ZFS for this kernel (this takes a few minutes)",
    "tools": "Installing ZFS's tools",
    "events": "Installing ZFS's event daemon",
    "load": "Loading ZFS",
    "key": "Asking the firmware to trust this machine's key (Secure Boot)",
    "pools": "Bringing back the ZFS pools Kiboto knows",
}
RESTART_SAID = (
    "Secure Boot is on: ZFS is built and signed with this machine's own key. Restart the machine; at its"
    " screen a blue key screen asks to enroll the key with the code shown there. ZFS is ready after that."
)
Run = Callable[..., tuple[int, str]]


def _run(cmd: list[str], timeout: float = 60) -> tuple[int, str]:
    from backend.services import host_set

    return host_set.run(cmd, timeout=timeout)


def _progress_file() -> str:
    return os.path.join(DATA_DIR, "zfs_add.json")


def installed(info: str = "") -> bool:
    """ZFS's module source and its tools are installed."""
    return all(os.path.exists(os.path.join(info or DPKG_INFO, f"{p}.list")) for p in PACKAGES)


def loaded(module: str = "") -> bool:
    """ZFS's module runs in the kernel now."""
    return os.path.isdir(module or MODULE)


def ready() -> bool:
    """A ZFS pool can be made or imported here now: ZFS is installed and loaded, and its add has
    ended (after the module loads it still installs the event daemon and holds the packages). Where
    Kiboto is a guest the host has its own ZFS, and nothing is asked of it."""
    return not runtime.managed_host() or (installed() and loaded() and not busy())


def last() -> dict[str, Any]:
    """The last add's record ({} before the first)."""
    got = read_json(_progress_file(), {})
    return got if isinstance(got, dict) else {}


def busy(do: Run | None = None) -> bool:
    return (do or _run)(["systemctl", "is-active", "--quiet", UNIT])[0] == 0


def waiting_pools() -> list[str]:
    """ZFS pools in Kiboto's list (made here before, or brought back with restored settings)."""
    from backend.hardware.pal import pool_registry

    rows = pool_registry.load()
    return sorted({str(r.get("name")) for r in rows if r.get("fs_type") == "zfs" and r.get("name")})


def members() -> list[dict[str, Any]]:
    """ZFS pools on the drives, seen by the drives' own type without ZFS (pool_probe)."""
    from backend.hardware.pal import pool_probe
    from backend.hardware.pal_storage import get_storage_platform

    return pool_probe.zfs_members(get_storage_platform()._run_cmd)  # type: ignore[attr-defined]


def state_of(there: bool, running: bool, record: dict[str, Any], sb: str) -> str:
    """ "ready", "adding", "restart" (Secure Boot's key waits for the screen), "failed" or "absent".
    A running add wins over a loaded module: installing the tools loads ZFS, and the add still has
    the event daemon, the holds and the pools to do after that."""
    if running:
        return "adding"
    if there:
        return "ready"
    result = record.get("result")
    if sb == "waiting" and (result == "restart" or installed()):
        return "restart"
    if result in ("failed", "running"):  # "running" with no unit left: it was stopped half way
        return "failed"
    return "absent"


def status(do: Run | None = None, drives: bool = False) -> dict[str, Any]:
    """What the page shows. `drives`: also the ZFS pools seen on the drives (reads lsblk; never
    opens a pool, never wakes a drive)."""
    if not runtime.managed_host():
        return {"managed": False, "ready": True}
    from backend.services import secure_boot

    have, up = installed(), loaded()
    running = busy(do)
    record = last()
    sb = secure_boot.status()
    out: dict[str, Any] = {
        "managed": True,
        "installed": have,
        "loaded": up,
        "ready": have and up and not running,
        "busy": running,
        "state": state_of(have and up, running, record, sb),
        "step": str(record.get("step") or ""),
        "done_steps": [s for s in record.get("done_steps") or [] if s in STEPS],
        "percent": record.get("percent"),
        "error": str(record.get("error") or "") if record.get("result") == "failed" and not running else "",
        "secure_boot": sb,
    }
    if not out["ready"]:
        out["waiting"] = waiting_pools()
        out["members"] = members() if drives else []
    return out


def start(do: Run | None = None) -> str:
    """Adds ZFS in a unit of its own: "started", "running" (one runs already) or "there" (nothing to
    do). Through the host door where it runs (ADR 0006): `packages.zfs` takes no argument."""
    if do is None:
        from backend import door

        return str(door.via(DOOR_OP, _start_here))
    return _start_here(do)


def _start_here(do: Run | None = None) -> str:
    do = do or _run
    if not runtime.managed_host():
        raise ValueError("ZFS belongs to the system Kiboto runs on.")
    from backend.services import package_work

    package_work.refuse_while_updating()  # one at a time with a Kiboto update (ValueError, said)
    from backend.services.boot_environments import FROM_COPY_SAID, running_from_copy

    if running_from_copy():  # installed into the copy, it is gone at the next start (OS10-OS-4)
        raise ValueError(FROM_COPY_SAID[0])
    if busy(do):
        return "running"
    if installed() and loaded():
        return "there"
    said = package_work.debian_at_work(do)  # another apt or dpkg at work: never two at once
    if said:
        raise ValueError(said)
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    code, out = do(
        [
            *["systemd-run", "--unit", UNIT, "--collect", "--quiet"],
            f"--working-directory={here}",
            f"--setenv=DATA_DIR={DATA_DIR}",
            *[sys.executable, "-m", "backend.services.zfs_add", "apply"],
        ],
        timeout=30,
    )
    if code != 0:
        logger.warning("[ZFS] The unit that adds ZFS could not be started: %s", out)
        raise RuntimeError("ZFS could not be added now: its job did not start.")
    return "started"


class _Progress:
    """The record the page and the Jobs centre read, written after every step."""

    def __init__(self) -> None:
        now = time.time()
        self.record: dict[str, Any] = {
            "id": f"zfs:{int(now)}",
            "started": now,
            "at": now,
            "step": "",
            "done_steps": [],
            "percent": 0,
            "result": "running",
            "error": "",
        }

    def step(self, name: str) -> None:
        if self.record["step"]:
            self.record["done_steps"].append(self.record["step"])
        self.record.update(step=name, percent=STEPS[name])
        self._write()
        logger.info("[ZFS] %s", WORDS[name])

    def end(self, result: str, error: str = "") -> dict[str, Any]:
        if self.record["step"] and result != "failed":
            self.record["done_steps"].append(self.record["step"])
        self.record.update(result=result, error=error[:300], at=time.time())
        if result != "failed":
            self.record["percent"] = 100
        self._write()
        logger.info("[ZFS] Adding ZFS ended: %s %s", result, error)
        return self.record

    def _write(self) -> None:
        self.record["at"] = time.time()
        atomic_write_json(_progress_file(), self.record)
        from backend.services.debian_updates import for_kiboto

        for_kiboto(_progress_file())  # written as root in its unit: Kiboto's user reads it


def _missing(do: Run, pkg: str) -> bool:
    code, said = do(["dpkg-query", "-W", "-f=${Status}", pkg], timeout=20)
    return code != 0 or "ok installed" not in said


def _last_line(said: str, fallback: str) -> str:
    lines = [x for x in (said or "").splitlines() if x.strip()]
    return lines[-1] if lines else fallback


def _install(do: Run, progress: _Progress) -> str:
    """The packages, as install.sh installed them; "" when all went in, else what went wrong."""
    progress.step("lists")
    do(["apt-get", "update", "-qq"], timeout=600)  # a source that did not answer shows below
    _code, policy = do(["apt-cache", "policy", "zfs-dkms"], timeout=60)
    if not re.search(r"Candidate: [0-9]", policy or ""):
        return (
            "Debian's package servers could not be reached, or ZFS's part of Debian (contrib) is not in"
            " the package sources."
        )
    progress.step("headers")
    kernel = os.uname().release
    if not _KERNEL.match(kernel):
        return "The running kernel's name could not be read."
    headers = [p for p in (f"linux-headers-{kernel}", HEADERS) if _missing(do, p)]
    if headers:
        code, said = do([*APT, *headers], timeout=1800)
        if code != 0:
            return (
                f"Debian no longer offers the files for the kernel this machine runs ({kernel}): update Debian, "
                f"restart, and add ZFS again. {_last_line(said, '')}"
            ).strip()
    # the module first, then the tools: in one go dpkg may set up the tools first, and their service
    # tries to load a module that is not built yet
    for step, pkg in (("build", "zfs-dkms"), ("tools", "zfsutils-linux")):
        progress.step(step)
        if _missing(do, pkg):
            code, said = do([*APT, pkg], timeout=3600)
            if code != 0:
                return _last_line(said, f"{pkg} could not be installed.")
    progress.step("events")
    if _missing(do, ZED):
        _c, version = do(["dpkg-query", "-W", "-f=${Version}", "zfsutils-linux"], timeout=20)
        version = (version or "").strip()
        # exactly the tools' version, so it never pulls ZFS past what is held
        exact = [*APT, "--allow-change-held-packages", f"{ZED}={version}"]
        if not _DEB_VERSION.match(version) or do(exact, timeout=600)[0] != 0:
            logger.warning("[ZFS] ZFS's event daemon could not be installed now; Kiboto tries again at its next start")
    do(["apt-mark", "hold", *[p for p in HELD if not _missing(do, p)]], timeout=60)
    return ""


def _queue_key(do: Run) -> str:
    """Secure Boot on and the module does not load: the machine's DKMS key is queued for the firmware
    under a one-time code, as install.sh did at the install (secure_boot_key). "" when queued (or
    already waiting), else why not."""
    from backend.services import secure_boot

    if not os.path.exists(secure_boot.KEY):
        do(["dkms", "generate_mok"], timeout=120)
    if not os.path.exists(secure_boot.KEY):
        return "Secure Boot is on, and no key could be made to sign ZFS with (dkms generate_mok)."
    _code, said = do(["mokutil", "--test-key", secure_boot.KEY], timeout=30)
    if "already enrolled" in said:
        return (
            "ZFS was built and signed with this machine's key, which the firmware knows, but it still does"
            " not load on this kernel."
        )
    asked = "enrollment request" in said
    if secure_boot.waiting() and (asked or secure_boot.queue_again(do)):
        return ""  # waiting under the code shown on the screen: a new code would not match it
    if asked:  # a request under a code no longer known: withdrawn, so only the new one is asked for
        do(["mokutil", "--revoke-import"], timeout=30)
    if not secure_boot.start_enrolling(do):
        return "Secure Boot is on, and the key ZFS is signed with could not be handed to the firmware (mokutil)."
    return ""


def apply(do: Run | None = None) -> dict[str, Any]:
    """The unit's work, as root: ZFS installed, held and loaded; with Secure Boot, the key queued and
    a restart asked for. Pools in Kiboto's list come back once it loads."""
    do = do or _run
    progress = _Progress()
    why = _install(do, progress)
    if why:
        return progress.end("failed", why)
    progress.step("load")
    if do(["modprobe", "zfs"], timeout=120)[0] != 0:
        from backend.services import secure_boot

        if not secure_boot.on():
            return progress.end("failed", "ZFS was built but does not load on this kernel.")
        progress.record["step"] = ""  # it did not load: not listed as done
        progress.step("key")
        why = _queue_key(do)
        return progress.end("failed", why) if why else progress.end("restart", RESTART_SAID)
    do(["systemctl", "reset-failed", "zfs-load-module.service"], timeout=30)
    progress.step("pools")
    try:
        from backend.services import pools_at_boot, web_user

        logger.info("[ZFS] Pools brought back: %s", pools_at_boot.bring_back())
        web_user.let_into_pools()  # Kiboto's own user into the pools that came back
    except (OSError, ValueError, RuntimeError) as e:  # ZFS is there: the pools come back at the next start
        logger.warning("[ZFS] The pools in Kiboto's list did not all come back now: %s", e)
    return progress.end("done")


def jobs() -> list[Any]:
    """The Jobs centre's row for the last add (zfs:<started>): running, done or failed."""
    from backend.services.jobs import Job

    record = last()
    if not record.get("id"):
        return []
    result = record.get("result")
    running = result == "running" and busy()
    step = str(record.get("step") or "")
    if result == "restart":
        detail = RESTART_SAID
    elif result == "failed" or (result == "running" and not running):
        detail = str(record.get("error") or "Stopped before it finished.")
    else:
        detail = WORDS.get(step, "")
    status_ = "running" if running else {"done": "done", "restart": "done"}.get(str(result), "error")
    return [
        Job(
            id=str(record["id"]),
            kind="zfs_add",
            title="Adding ZFS",
            title_id="jobs.t.zfs_add",
            status=status_,
            percent=record.get("percent"),
            detail=detail,
            detail_id=(
                "zfsadd.restart" if result == "restart" else f"zfsadd.step_{step}" if running and step in STEPS else ""
            ),
            started_at=record.get("started"),
            finished_at=None if running else record.get("at"),
            error=detail if status_ == "error" else None,
        )
    ]


def main(argv: list[str]) -> int:
    if argv[1:2] != ["apply"]:
        return 2
    return 0 if apply()["result"] in ("done", "restart") else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
