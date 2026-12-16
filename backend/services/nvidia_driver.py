"""Settings › Hardware & power › Graphics: NVIDIA's own (closed-source) driver, on Kiboto OS only.

Debian starts an NVIDIA card on its open driver (nouveau), which cannot convert videos or run CUDA.
NVIDIA's own driver comes from Debian's non-free component. The switch (off by default, admins
only) goes through one narrow host-door operation, `packages.nvidia` (ADR 0006): its only argument
is on/off, and it installs or removes exactly PACKAGES, never a package or path named by the
caller. The door starts a unit of its own (apt takes minutes) that runs this module's `main`. The
page also shows the same commands to run by hand, and links the docs. Kiboto never restarts the
machine by itself; the driver loads after the next start. With Secure Boot on, DKMS signs the
module with the machine key Kiboto already enrolled for ZFS (secure_boot.py). On Kiboto Companion
the host's own system owns its drivers.

Programs are started only through host_set.run (the runner the host packages already use).
"""

import contextlib
import os
import sys
import time
from collections.abc import Callable
from typing import Any

from backend import runtime
from backend.config import DATA_DIR, HOST_SYS, logger
from backend.fsutil import atomic_write_json, read_json

NVIDIA = "10de"
DOOR_OP = "packages.nvidia"
UNIT = "kiboto-nvidia"
DOCS = "https://github.com/fr0styx/kiboto/blob/main/docs/HARDWARE.md#nvidia-graphics-cards"
PACKAGES = ("nvidia-kernel-dkms", "nvidia-driver", "firmware-misc-nonfree")
# any of these installed means NVIDIA's kernel module is there (the open-module packages too)
KERNEL_PACKAGES = ("nvidia-kernel-dkms", "nvidia-open-kernel-dkms", "nvidia-kernel-open-dkms")
DPKG_INFO = "/var/lib/dpkg/info"
OS_RELEASE = "/etc/os-release"
SOURCES = "/etc/apt/sources.list.d/kiboto-nvidia.sources"
# removing takes back what turning on added; the firmware stays (other cards' firmware is in it too)
REMOVE = ("nvidia-kernel-dkms", "nvidia-driver")
APT_WAIT = ("-o", "DPkg::Lock::Timeout=600")  # Debian's daily security fixes may be installing just then
Run = Callable[..., tuple[int, str]]


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(4096).strip()
    except OSError:
        return ""


def cards(sys_roots: tuple[str, ...] | None = None) -> list[dict[str, str]]:
    """NVIDIA graphics cards (PCI class 03, vendor 10de) with the kernel driver bound to each, from
    the same sysfs data the hardware inventory reads. The first root that lists PCI devices wins."""
    for base in sys_roots or (HOST_SYS, "/sys"):
        root = os.path.join(base, "bus", "pci", "devices")
        try:
            slots = sorted(os.listdir(root))
        except OSError:
            continue
        found = []
        for slot in slots:
            dev = os.path.join(root, slot)
            if _read(os.path.join(dev, "vendor")).removeprefix("0x").lower() != NVIDIA:
                continue
            if not _read(os.path.join(dev, "class")).removeprefix("0x").startswith("03"):
                continue  # the card's sound part (HDMI audio) and USB-C parts are not graphics
            link = os.path.join(dev, "driver")
            driver = os.path.basename(os.readlink(link)) if os.path.islink(link) else ""
            device = _read(os.path.join(dev, "device")).removeprefix("0x").lower()
            found.append({"slot": slot, "pci_id": f"{NVIDIA}:{device}", "driver": driver})
        return found
    return []


def installed(info: str = DPKG_INFO) -> bool:
    """NVIDIA's kernel module package is installed (dpkg keeps a file list for each package)."""
    return any(os.path.exists(os.path.join(info, f"{p}.list")) for p in KERNEL_PACKAGES)


def codename(path: str = OS_RELEASE) -> str:
    """Debian's release name (trixie on Kiboto OS), for the package source line."""
    for line in _read(path).splitlines():
        key, _, value = line.partition("=")
        if key == "VERSION_CODENAME":
            name = value.strip().strip('"')
            if name.isalnum() and name.islower():
                return name
    return "trixie"


def sources(release: str) -> str:
    """Debian's non-free component only, in a file of its own (the main sources stay as they are)."""
    return (
        f"Types: deb\nURIs: http://deb.debian.org/debian\nSuites: {release} {release}-updates\n"
        f"Components: non-free\n\nTypes: deb\nURIs: http://security.debian.org/debian-security\n"
        f"Suites: {release}-security\nComponents: non-free\n"
    )


def commands(release: str) -> list[str]:
    """What an administrator runs at the machine's command line (SSH) to install the driver."""
    stanza = sources(release).replace("\n", "\\n")
    return [
        f"printf '{stanza}' | sudo tee {SOURCES}",
        "sudo apt-get update",
        f"sudo apt-get install -y {' '.join(PACKAGES)}",
    ]


def _run(cmd: list[str], timeout: float = 60) -> tuple[int, str]:
    from backend.services import host_set

    return host_set.run(cmd, timeout=timeout)


def _result_file() -> str:
    return os.path.join(DATA_DIR, "nvidia_driver_result.json")


def busy(do: Run | None = None) -> bool:
    return (do or _run)(["systemctl", "is-active", "--quiet", UNIT])[0] == 0


def start(on: bool, do: Run | None = None) -> bool:
    """Installs (on) or removes NVIDIA's driver in a unit of its own. False when one already runs.
    Through the host door where it runs (ADR 0006): the door's `packages.nvidia` takes only on/off."""
    if do is None:
        from backend import door

        return bool(door.via(DOOR_OP, _start_here, on=bool(on)))
    return _start_here(bool(on), do)


def _start_here(on: bool, do: Run | None = None) -> bool:
    do = do or _run
    if not isinstance(on, bool):
        raise ValueError("on must be true or false")
    if not runtime.managed_host():
        raise ValueError("Graphics drivers belong to the system Kiboto runs on.")
    from backend.services import package_work

    package_work.refuse_while_updating()  # one at a time with a Kiboto update (ValueError, said)
    from backend.services.boot_environments import FROM_COPY_SAID, running_from_copy

    if running_from_copy():  # installed into the copy, it is gone at the next start (OS10-OS-4)
        raise ValueError(FROM_COPY_SAID[0])
    if on and not cards():
        raise ValueError("No NVIDIA graphics card was found.")
    if busy(do):
        return False
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    code, said = do(
        [
            *["systemd-run", "--unit", UNIT, "--collect", "--quiet"],
            f"--working-directory={here}",
            f"--setenv=DATA_DIR={DATA_DIR}",
            *[sys.executable, "-m", "backend.services.nvidia_driver", "install" if on else "remove"],
        ],
        timeout=30,
    )
    if code != 0:
        logger.warning("[NVIDIA] The driver's unit could not be started: %s", said)
    return code == 0


def apply(on: bool, do: Run | None = None, sources_path: str = SOURCES, os_release: str = OS_RELEASE) -> dict[str, Any]:
    """The unit's work, as root: Debian's non-free component and exactly PACKAGES (on), or REMOVE
    and that component again (off). The result is kept for the page."""
    do = do or _run
    result: dict[str, Any] = {"at": time.time(), "action": "install" if on else "remove", "result": "done", "error": ""}
    if on:
        with open(sources_path, "w", encoding="utf-8") as f:
            f.write(sources(codename(os_release)))
        os.chmod(sources_path, 0o644)
        do(["apt-get", "update", "-qq"], timeout=600)
        code, said = do(["apt-get", "install", "-y", "-qq", *APT_WAIT, *PACKAGES], timeout=3600)
    else:
        code, said = do(["apt-get", "remove", "-y", "-qq", *APT_WAIT, *REMOVE], timeout=1800)
        if code == 0:
            with contextlib.suppress(FileNotFoundError):  # turned off before it was ever on
                os.remove(sources_path)
            do(["apt-get", "update", "-qq"], timeout=600)
    if code != 0:
        result.update(result="failed", error=said.splitlines()[-1][:300] if said else "apt-get failed")
    atomic_write_json(_result_file(), result)
    from backend.services.debian_updates import for_kiboto

    for_kiboto(_result_file())  # written as root in its unit: Kiboto's user reads it for the page
    logger.info("[NVIDIA] %s: %s %s", result["action"], result["result"], result["error"])
    return result


def last() -> dict[str, Any]:
    """What the last install or removal ended with ({} before the first)."""
    got = read_json(_result_file(), {})
    return got if isinstance(got, dict) else {}


def main(argv: list[str]) -> int:
    if argv[1:2] not in (["install"], ["remove"]):
        return 2
    return 0 if apply(argv[1] == "install")["result"] == "done" else 1


def status(
    sys_roots: tuple[str, ...] | None = None,
    info: str = DPKG_INFO,
    os_release: str = OS_RELEASE,
    do: Run | None = None,
) -> dict[str, Any]:
    """What the Graphics page shows. `in_use`: a card runs on NVIDIA's driver now; `restart`:
    installed but the machine has not started on it yet; `busy`: the unit installs or removes it."""
    found = cards(sys_roots)
    managed = runtime.managed_host()
    out: dict[str, Any] = {"managed": managed, "cards": found, "docs": DOCS}
    if not managed:
        return out  # Kiboto Companion: the host installs drivers
    from backend.services import secure_boot

    in_use = any(c["driver"] == "nvidia" for c in found)
    have = installed(info)
    running = bool(found) and busy(do)
    done = last()
    out.update(
        {
            "installed": have,
            "in_use": in_use,
            "restart": have and bool(found) and not in_use,
            "busy": running,
            # the last try's error while it still stands (installed by hand since: no longer)
            "failed": str(done.get("error") or "")
            if done.get("result") == "failed" and (done.get("action") == "install") != have
            else "",
            "secure_boot": secure_boot.status(),
            "can_switch": bool(found) and not running,
            "commands": commands(codename(os_release)),
        }
    )
    return out


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
