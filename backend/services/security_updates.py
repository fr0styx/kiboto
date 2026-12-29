"""Debian's security fixes on Kiboto OS, installed by themselves.

Debian's unattended-upgrades takes the fixes from Debian's security archive every day, the kernel
included. The Updates page says when a restart finishes one; Kiboto restarts the machine for it only
when a person asked for that night, or turned on "Restart when an update needs it" (night_restart). A
new kernel may only start once ZFS is built for it, so the kernel hook (packaging/kiboto-kernel-zfs.sh)
keeps the machine on the kernel it runs until then. ZFS stays held and moves with Kiboto releases
(host_set); Docker takes the fixes too.
KIBOTO_SECURITY_UPDATES=0 turns it off.

`keep_current` runs as root at every start of the host door, from the running release's files."""

import json
import os
import subprocess
from collections.abc import Callable
from typing import Any

from backend.config import logger
from backend.fsutil import json_locked
from backend.services import night_state

KERNEL = ("linux-image-amd64", "linux-headers-amd64")
# what follows Debian's security fixes while they are on: the kernel and, since 2.1.1, Docker (its
# daemon restarts for a fix; the apps with a restart rule come back, and app_watch tells otherwise)
FOLLOWS = (*KERNEL, "docker.io")
APT_CONF = "/etc/apt/apt.conf.d/52kiboto-security"
HOOKS = ("/etc/kernel/postinst.d/zzz-kiboto-zfs", "/etc/kernel/header_postinst.d/zzz-kiboto-zfs")
GRUB_CONF = "/etc/default/grub.d/90-kiboto.cfg"
FLAG = "/etc/kiboto/kernel-without-zfs"
STAMP = "/var/lib/apt/periodic/unattended-upgrades-stamp"
OFF_TEXT = (
    "// Kiboto: KIBOTO_SECURITY_UPDATES=0, so Debian's security fixes are not installed by themselves.\n"
    'APT::Periodic::Unattended-Upgrade "0";\n'
)
# started from a copy of the system kept before an update: what Debian installed would land in the
# copy, which the next start leaves behind, and could move it off what it was kept as. The copy's
# own setting waits instead; the current system's is not touched (it is another subvolume)
FROM_COPY_TEXT = (
    "// Kiboto: started from a copy of the system from before an update, so Debian's security fixes\n"
    "// wait for the restart into the current system.\n"
    'APT::Periodic::Unattended-Upgrade "0";\n'
)
Run = Callable[..., tuple[int, str]]


def _from_copy() -> bool:
    from backend.services.boot_environments import running_from_copy

    return running_from_copy()


def _choice_file() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "security_updates_choice.json")


def on() -> bool:
    """The switch on the Updates card (B6d) when it was used, else KIBOTO_SECURITY_UPDATES."""
    from backend.fsutil import read_small_file

    try:  # the web process's file, also read by root: never through a link or a pipe
        choice = json.loads(read_small_file(_choice_file(), 64 * 1024) or b"null")
    except ValueError:
        choice = None  # never set from the page: the setting decides
    if isinstance(choice, dict) and isinstance(choice.get("on"), bool):
        return choice["on"]
    from backend.config import SETTINGS

    return bool(getattr(SETTINGS, "security_updates", True))


def apply_here() -> list[str]:
    """Puts the current choice in place now (root): apt's setting and the kernel and Docker holds."""
    from backend.services import native_update

    return keep_current(os.path.join(native_update.PREFIX, "current"))


def set_choice(value: bool) -> list[str]:
    """The Updates card's switch (B6d): kept in the data folder, where on() reads it, and put in place
    at once by the host door. Returns what changed."""
    from backend import door
    from backend.fsutil import atomic_write_json

    atomic_write_json(_choice_file(), {"on": bool(value)})
    return list(door.via("packages.security", apply_here) or [])


def _run(cmd: list[str], timeout: float = 300) -> tuple[int, str]:
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)  # noqa: S603
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)
    return done.returncode, (done.stdout or "") + (done.stderr or "")


def _write(path: str, text: str, mode: int) -> bool:
    """Writes text when the file says something else. True when it changed."""
    if os.path.isfile(path) and (os.stat(path).st_mode & 0o777) == mode:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".new"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)
    return True


def _said(packages: list[str], what: str) -> list[str]:
    """ "kernel follows Debian", "Docker held": one line for each part that moved."""
    parts = [("kernel", any(p in KERNEL for p in packages)), ("Docker", "docker.io" in packages)]
    return [f"{name} {what}" for name, moved in parts if moved]


def keep_current(rel: str, run: Run | None = None, root: str = "") -> list[str]:
    """Puts this release's apt settings, kernel hook and GRUB setting in place, and lets the kernel
    follow Debian (or holds it again, when turned off). Returns what changed."""
    run = run or _run
    if not os.path.isdir(root + "/etc/apt/apt.conf.d"):
        return []
    src = os.path.join(rel, "packaging")
    try:
        with open(os.path.join(src, "kiboto-security.apt.conf"), encoding="utf-8") as f:
            apt_text = f.read()
        with open(os.path.join(src, "kiboto-kernel-zfs.sh"), encoding="utf-8") as f:
            hook = f.read()
        with open(os.path.join(src, "kiboto-grub.cfg"), encoding="utf-8") as f:
            grub = f.read()
    except OSError:
        return []  # a release from before these files
    changed = []
    from_copy = _from_copy()
    text = FROM_COPY_TEXT if from_copy else apt_text if on() else OFF_TEXT
    if _write(root + APT_CONF, text, 0o644):
        changed.append(APT_CONF)
    # the hook protects any kernel install, also one made by hand with apt, so it stays when this is off
    for path in HOOKS:
        if _write(root + path, hook, 0o755):
            changed.append(path)
    if os.path.isdir(root + "/etc/default") and _write(root + GRUB_CONF, grub, 0o644):
        changed.append(GRUB_CONF)
        code, said = run(["update-grub"], timeout=300)
        if code != 0:
            logger.warning("[Security] update-grub failed: %s", said[-300:])
    if from_copy:  # the holds stay as the copy was kept
        if changed:
            logger.info("[Security] %s (started from a copy: fixes wait)", ", ".join(changed))
        return changed
    code, said = run(["apt-mark", "showhold"], timeout=60)
    held = set(said.split()) if code == 0 else set()
    if on():
        moving = [k for k in FOLLOWS if k in held]
        if moving and run(["apt-mark", "unhold", *moving], timeout=60)[0] == 0:
            changed += _said(moving, "follows Debian")
    elif code == 0:
        moving = [k for k in FOLLOWS if k not in held]
        if moving and run(["apt-mark", "hold", *moving], timeout=60)[0] == 0:
            changed += _said(moving, "held")
    if changed:
        logger.info("[Security] %s", ", ".join(changed))
    return changed


UPGRADE_UNIT = "apt-daily-upgrade.service"
REBOOT_FLAG = "/run/reboot-required"
REBOOT_PKGS = "/run/reboot-required.pkgs"


def last_run(run: Run | None = None) -> dict[str, Any]:
    """How Debian's last daily install of fixes ended (B6a): {"failed", "when"}. `systemctl show`
    needs no root, so the web process asks itself."""
    code, out = (run or _run)(
        ["systemctl", "show", UPGRADE_UNIT, "--property=Result,ExecMainStatus,InactiveEnterTimestamp"], timeout=20
    )
    if code != 0:
        return {"failed": False, "when": ""}
    props = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    failed = props.get("Result", "success") not in ("", "success") or props.get("ExecMainStatus", "0") not in ("", "0")
    return {"failed": failed, "when": props.get("InactiveEnterTimestamp", "").strip()}


def restart_needs(root: str = "") -> list[str] | None:
    """What Debian says waits for a restart (B6b), or None when nothing does. The flag files in /run
    are readable by everyone."""
    if not os.path.exists(root + REBOOT_FLAG):
        return None
    try:
        with open(root + REBOOT_PKGS, encoding="utf-8") as f:
            names = [line.strip() for line in f.read(4000).splitlines() if line.strip()]
    except OSError:
        names = []
    return list(dict.fromkeys(names))[:8]


def new_kernel(needs: list[str]) -> bool:
    """Whether what waits is a new Linux kernel: alerts say that, the pages name the packages."""
    return any(name.startswith("linux-image") for name in needs)


def _watch_file() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "security_watch.json")


@json_locked(lambda *a, **k: _watch_file())
def watch(run: Run | None = None, send: Callable[..., Any] | None = None, root: str = "") -> list[str]:
    """Tells, once each: a daily install of fixes that failed, and fixes that wait for a restart
    (unless a restart at night is planned, which says so itself). Told again only after the next failure, or after
    a restart. Returns what was told."""
    from backend.fsutil import atomic_write_json, read_json
    from backend.services.notifications import alert_text

    if send is None:
        from backend.services.notifications import send_notification as send
    state = read_json(_watch_file(), {}) or {}
    before = dict(state)
    told = []
    ran = last_run(run)
    if ran["failed"] and ran["when"] != state.get("failed_when"):
        send(
            title="Debian's security fixes did not install",
            message=f"The daily install of security fixes ended with an error ({ran['when'] or 'last run'}). "
            "It is tried again tomorrow; the log is in /var/log/unattended-upgrades on this machine.",
            level="warning",
            event_type="security",
            dedup_key="security-updates:failed",
            text=alert_text("security_updates_failed", when=ran["when"]),
        )
        state["failed_when"] = ran["when"]
        told.append("failed")
    elif not ran["failed"]:
        state.pop("failed_when", None)
    needs = restart_needs(root)
    if needs is not None and night_state.says_it_itself():
        state["restart"] = True  # planned for the night by the setting, which told so (night_restart)
    elif needs is not None and night_state.state()["auto"] and not state.get("seen"):
        state["seen"] = True  # the setting plans it within minutes, or cannot here: then told at the next look
    elif needs is not None and not state.get("restart"):
        alert, words = "security_updates_restart", "kernel" if new_kernel(needs) else "msg"
        waits = "Debian installed fixes that take effect after a restart."
        send(
            title="Restart to finish security updates",
            message=f"{'A new Linux kernel is waiting.' if words == 'kernel' else waits} "
            "Restart this machine in Settings, Updates: now, or tonight at 03:00.",
            level="normal",
            event_type="security",
            dedup_key="security-updates:restart",
            text={**alert_text(alert), "msg_key": f"alert.{alert}.{words}"},
        )
        state["restart"] = True
        told.append("restart")
    elif needs is None:
        state.pop("restart", None)
        state.pop("seen", None)
    if state != before:
        atomic_write_json(_watch_file(), state)
    return told


def status(root: str = "", run: Run | None = None) -> dict[str, Any]:
    """For the Updates page: on or off, when Debian last looked for fixes, a new kernel that
    waits for ZFS (the machine keeps starting the one it runs), and a daily install that failed."""
    try:
        last: float | None = os.path.getmtime(root + STAMP)
    except OSError:
        last = None
    try:
        with open(root + FLAG, encoding="utf-8") as f:
            waiting = f.read(100).strip()
    except OSError:
        waiting = ""
    return {
        "on": on(),
        "last": last,
        "kernel_without_zfs": waiting,
        "failed": last_run(run)["failed"],
        "from_copy": _from_copy(),
    }
