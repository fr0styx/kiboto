"""Kiboto's web process as the unprivileged user `kiboto` (ADR 0006 step 9), on a machine Kiboto runs.

On by default on a machine Kiboto runs: everything that
changes the machine goes through the host door (steps 1 to 8). `default` turns it on while
Kiboto is stopped: the door's unit runs it before the door starts (ExecStartPre), which is before
Kiboto starts at boot, after an install and after an update. Root's `off` is kept: it leaves a mark
(OFF_MARK) that `default` respects, and `on` takes it away. Turned on, it

- makes the system user `kiboto`, in the file server's group `users` (shared folders),
  `dialout` (the front screen's serial port) and `kvm` (virtual machines);
- gives it Kiboto's data folder, except the logs the door and the Docker proxy write, which stay
  root's so the web process cannot change what they recorded;
- lets it into the private homes with an access list, the others still out, and into each
  pool's own folder (what it makes there, a Recycle Bin, stays open to it when it goes to the
  folder's owner) and the Recycle Bins already there;
- writes a systemd drop-in that runs kiboto.service as that user with no new privileges, no
  kernel modules, kernel settings or cgroups to change, no set-id files to make, and only the
  right to use the low ports (HTTPS on 443).

Turned off, the drop-in goes and Kiboto runs as root again at its next start; the user and the
owners stay, which root does not mind.

    python -m backend.services.web_user on|off|status|default
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from collections.abc import Callable
from typing import Any

# nothing of Kiboto's at the top: importing its settings without DATA_DIR makes a data folder
# beside the code, and this is run by hand (main sets the service's folder first)
logger = logging.getLogger("Kiboto")
DATA = "/var/lib/kiboto"  # kiboto.service's DATA_DIR

USER = "kiboto"
VM_USER = "kiboto-vm"
SCRIPT_USER = "kiboto-script"
VM_RUN_DIR = "/run/kiboto-vms"
VM_TMPFILES = "/etc/tmpfiles.d/kiboto-vms.conf"
ELEVATION_TICKET_MARK = "/etc/kiboto/require-elevation-ticket"
GROUPS = ("users", "dialout", "kvm")  # shared folders, the front screen, virtual machines
DROP_IN = "/etc/systemd/system/kiboto.service.d/web-user.conf"
OFF_MARK = "/etc/kiboto/web-user.off"  # root chose root: the default leaves it so
MANAGED = "/etc/kiboto/managed"  # written by install.sh: a machine Kiboto runs
YAMA_SYSCTL = "/etc/sysctl.d/90-kiboto-yama.conf"


YAMA_PROC = "/proc/sys/kernel/yama/ptrace_scope"


def _scope(path: str) -> int | None:
    """The ptrace_scope a sysctl file or /proc says, None when there is none to read."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return None
    for line in text.splitlines():
        value = line.split("=", 1)[-1].strip()
        if value.isdigit():
            return int(value)
    return None


def ensure_ptrace_scope(path: str = YAMA_SYSCTL, do: Run | None = None, proc: str = YAMA_PROC) -> bool:
    """At least kernel.yama.ptrace_scope=1, so same-UID sandboxed units cannot ptrace the web process.
    A stricter value the admin set (2 or 3, now or in this file) is never lowered, and nothing is
    written when the machine already has what it needs."""
    current = _scope(proc)
    want = max(1, current or 0, _scope(path) or 0)
    try:
        if _scope(path) != want:
            os.makedirs(os.path.dirname(path), mode=0o755, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(f"kernel.yama.ptrace_scope = {want}\n")
        if do is not None and current is not None and current < want:
            do(["sysctl", "-w", f"kernel.yama.ptrace_scope={want}"])
        return True
    except OSError:
        return False


ROOTS_LOGS = ("door-audit.log", "docker-proxy-audit.log")  # written by root, read by people
ACL = f"u:{USER}:rwX"
BIN = ".RecycleBin"  # services/recycle_bin.BIN
POOL_COPY = ".kiboto"  # services/pool_copy.FOLDER: the settings copy on each pool
UNIT = f"""# ADR 0006 step 9: Kiboto's web process without root (backend/services/web_user.py)
[Service]
User={USER}
Group={USER}
SupplementaryGroups={" ".join(GROUPS)}
NoNewPrivileges=yes
ProtectKernelModules=yes
ProtectKernelTunables=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
LockPersonality=yes
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
AmbientCapabilities=CAP_NET_BIND_SERVICE
"""

Run = Callable[..., tuple[int, str]]


def run(cmd: list[str], timeout: float = 600) -> tuple[int, str]:
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return done.returncode, (done.stdout or "") + (done.stderr or "")
    except (OSError, subprocess.SubprocessError) as e:
        return 127, str(e)


def is_on(drop_in: str = DROP_IN) -> bool:
    return os.path.exists(drop_in)


def _homes() -> str:
    try:
        from backend import places

        return places.homes_root()
    except (OSError, ValueError, ImportError):
        return ""


def _pool_roots() -> list[str]:
    try:
        from backend.hardware.pal import pool_registry

        return sorted({str(r.get("mountpoint") or "") for r in pool_registry.load()} - {""})
    except (OSError, ValueError, ImportError):
        return []


def _plain_below(top: str, folder: str) -> bool:
    """`folder` is a folder below `top` reached through no link. The Recycle Bins and the settings
    copy sit where Kiboto's own user and the shares' people may write: any of them could leave a
    link there, and root giving the web user rights on it would give them on wherever it led."""
    rest = os.path.relpath(folder, top)
    return (
        not rest.startswith("..")
        and os.path.isdir(folder)
        and os.path.realpath(folder) == os.path.join(os.path.realpath(top), rest)
    )


def _bins(root: str) -> list[str]:
    found = [os.path.join(root, BIN)] if _plain_below(root, os.path.join(root, BIN)) else []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return found
    return found + [os.path.join(root, n, BIN) for n in names if _plain_below(root, os.path.join(root, n, BIN))]


def _apps_root() -> str:
    try:
        from backend.services import apps_place

        return apps_place.root()[0]
    except (OSError, ValueError, ImportError):
        return ""


def _vm_folders(data_dir: str) -> list[str]:
    try:
        from backend.services import pool_places

        return sorted({pool_places.vms_root(data_dir), pool_places.iso_dir(data_dir)} - {""})
    except (OSError, ValueError, ImportError):
        return []


def _let_into_apps(do: Run, root: str) -> None:
    """The apps' folder, each app's folder and the files directly in it (its compose file and
    settings, which Kiboto writes); not the apps' own data further down."""
    if not root or not os.path.isdir(root):
        return
    _let_in(do, root)
    for name in sorted(os.listdir(root)):
        app = os.path.join(root, name)
        if not os.path.isdir(app) or os.path.islink(app):
            continue
        _let_in(do, app)
        for f in sorted(os.listdir(app)):
            path = os.path.join(app, f)
            if os.path.isfile(path) and not os.path.islink(path):
                do(["setfacl", "-m", ACL, path])


def _let_in(do: Run, folder: str, recursive: bool = False) -> bool:
    """An access list for the web user on `folder`: what is there, and what is made in it later.
    Never on a link: setfacl changes what a link given to it leads to, and with -P a walk follows
    no link either."""
    if os.path.islink(folder):
        logger.warning("[WebUser] %s is a link; Kiboto's user is not let in through it", folder)
        return False
    deep = ["-R", "-P"] if recursive else []
    return all(do(["setfacl", *deep, *acl, folder])[0] == 0 for acl in (["-m", ACL], ["-d", "-m", ACL]))


def let_into_pools(roots: list[str] | None = None, do: Run | None = None, drop_in: str = DROP_IN) -> int:
    """The web user's access list on each pool's top folder, its Recycle Bin and its settings copy,
    as turn_on gives the pools there when it runs. A pool made or imported afterwards had none: Kiboto
    could not make its Recycle Bin, and a delete there could only be for good. Only while the web user
    is on; the folders themselves, not what is in them (their default list covers what comes later).
    Returns how many pools were let into."""
    if not is_on(drop_in):
        return 0
    do = do or run
    done = 0
    for root in _pool_roots() if roots is None else roots:
        if not root or not os.path.isdir(root):
            continue
        done += bool(_let_in(do, root))
        bin_dir = os.path.join(root, BIN)
        for folder in (
            bin_dir,
            os.path.join(bin_dir, "files"),
            os.path.join(bin_dir, "info"),
            os.path.join(root, POOL_COPY),
        ):
            if _plain_below(root, folder):
                _let_in(do, folder)
    return done


def turn_on(do: Run | None = None, drop_in: str = DROP_IN, data_dir: str = "", mark: str = OFF_MARK) -> list[str]:
    """Everything above; returns what could not be done (empty when all went well)."""
    if os.path.exists(mark):  # root asked for it again
        os.remove(mark)
    do = do or run
    data_dir = data_dir or os.environ.get("DATA_DIR") or DATA
    if not os.path.isdir(data_dir):
        return [f"there is no data folder at {data_dir}"]
    problems = []
    if do(["id", "-u", USER])[0] != 0:
        code, said = do(
            ["useradd", "--system", "--home-dir", data_dir, "--no-create-home", "--shell", "/usr/sbin/nologin", USER]
        )
        if code != 0:
            return [f"the user {USER} could not be made: {said.strip()[-200:]}"]
    # its home is the data folder (Sigstore keeps its trust root there), also for a user made before
    if do(["usermod", "--home", data_dir, USER])[0] != 0:
        problems.append(f"the home of {USER} is not {data_dir}")
    for group in GROUPS:
        if do(["getent", "group", group])[0] == 0 and do(["usermod", "-aG", group, USER])[0] != 0:
            problems.append(f"{USER} is not in {group}")
    if do(["chown", "-R", f"{USER}:{USER}", data_dir])[0] != 0:
        problems.append(f"{data_dir} was not given to {USER}")
    for name in ROOTS_LOGS:
        path = os.path.join(data_dir, name)
        if os.path.exists(path):
            do(["chown", f"root:{USER}", path])  # root's, read by the web process's group only
            do(["chmod", "640", path])
    homes = _homes()
    if homes and os.path.isdir(homes) and not _let_in(do, homes, recursive=True):
        problems.append(f"{USER} could not be let into {homes} (setfacl)")
    for root in _pool_roots():
        if os.path.isdir(root) and not _let_in(do, root):
            problems.append(f"{USER} could not be let into {root} (setfacl)")
        for recycle in _bins(root):
            _let_in(do, recycle, recursive=True)
        if _plain_below(root, os.path.join(root, POOL_COPY)):  # made by root before: Kiboto writes its copy there
            _let_in(do, os.path.join(root, POOL_COPY), recursive=True)
    _let_into_apps(do, _apps_root())
    for folder in _vm_folders(data_dir):  # a few large disk images: all of it
        if os.path.isdir(folder) and not _let_in(do, folder, recursive=True):
            problems.append(f"{USER} could not be let into {folder} (setfacl)")
    _ensure_sandbox_users(do, data_dir, on_host=(drop_in == DROP_IN))
    if drop_in == DROP_IN:
        ensure_ptrace_scope(do=do)
        _write_elevation_marker(ELEVATION_TICKET_MARK)
    os.makedirs(os.path.dirname(drop_in), exist_ok=True)
    with open(drop_in + ".new", "w", encoding="utf-8") as f:
        f.write(UNIT)
    os.replace(drop_in + ".new", drop_in)
    do(["systemctl", "daemon-reload"], timeout=60)
    logger.warning("[WebUser] kiboto.service runs as %s from its next start", USER)
    return problems


def _write_elevation_marker(mark: str) -> bool:
    """The marker the Docker proxy reads: with it, an elevated request needs a ticket from the root
    service, never the bare header the web process could send itself. Written whole; True when it
    was written now."""
    if os.path.isfile(mark) and not os.path.islink(mark) and os.path.getsize(mark) == len("enabled\n"):
        return False  # there already (a link in its place is replaced, never written through)
    try:
        os.makedirs(os.path.dirname(mark), mode=0o755, exist_ok=True)
        part = f"{mark}.part"
        with open(part, "w", encoding="utf-8") as f:
            f.write("enabled\n")
        os.replace(part, mark)
        return True
    except OSError:
        logger.warning("[WebUser] the Docker proxy's ticket marker could not be written", exc_info=True)
        return False


def ensure_elevation_marker(drop_in: str = DROP_IN, managed: str = MANAGED, mark: str = ELEVATION_TICKET_MARK) -> bool:
    """At every start of the root service: a machine Kiboto runs, whose web process runs as its own
    user, has the marker. turn_on wrote it only on a fresh install (the hand-over runs once), so a
    machine updated in place from before 2.1.2 kept accepting the bare header from the web process:
    a privileged container, and root, for whoever took the web process over. Kiboto's own elevated
    containers (the GPU for the AI pack, the VPN helpers, the tier mover) get their ticket from the
    root service, so nothing of Kiboto's own needs the header alone."""
    if not os.path.exists(managed) or not is_on(drop_in):
        return False
    wrote = _write_elevation_marker(mark)
    if wrote:
        logger.warning("[WebUser] Docker requests for elevated containers now need the root service's ticket")
    return wrote


def _ensure_sandbox_users(do: Run, data_dir: str, *, on_host: bool = False) -> None:
    """Provisions dedicated unprivileged VM and script accounts so ProtectProc=invisible hides
    kiboto.service from VMs and user scripts, and sets up group-shared /run/kiboto-vms."""
    if not on_host:
        return
    for acct, extra_groups in ((VM_USER, ("kvm", USER)), (SCRIPT_USER, ("users",))):
        if do(["id", "-u", acct])[0] != 0:
            do(
                [
                    "useradd",
                    "--system",
                    "--home-dir",
                    "/nonexistent",
                    "--no-create-home",
                    "--shell",
                    "/usr/sbin/nologin",
                    acct,
                ]
            )
        for grp in extra_groups:
            if do(["getent", "group", grp])[0] == 0:
                do(["usermod", "-aG", grp, acct])
    try:
        os.makedirs(VM_RUN_DIR, mode=0o770, exist_ok=True)
        do(["chown", f"{VM_USER}:{USER}", VM_RUN_DIR])
        do(["chmod", "2770", VM_RUN_DIR])
        os.makedirs(os.path.dirname(VM_TMPFILES), mode=0o755, exist_ok=True)
        with open(VM_TMPFILES, "w", encoding="utf-8") as f:
            f.write(f"d {VM_RUN_DIR} 2770 {VM_USER} {USER} -\n")
    except OSError:
        logger.debug("[WebUser] could not configure %s", VM_RUN_DIR, exc_info=True)
    for folder in _vm_folders(data_dir):
        if os.path.isdir(folder) and not os.path.islink(folder):
            for acl in (["-m", f"u:{VM_USER}:rwX"], ["-d", "-m", f"u:{VM_USER}:rwX"]):
                do(["setfacl", "-R", "-P", *acl, folder])


def turn_off(do: Run | None = None, drop_in: str = DROP_IN, mark: str = OFF_MARK) -> list[str]:
    do = do or run
    os.makedirs(os.path.dirname(mark), exist_ok=True)
    with open(mark, "w", encoding="utf-8") as f:
        f.write("Kiboto's web process runs as root: chosen with `web_user off`; `web_user on` undoes it.\n")
    if os.path.exists(drop_in):
        os.remove(drop_in)
        do(["systemctl", "daemon-reload"], timeout=60)
        logger.warning("[WebUser] kiboto.service runs as root again from its next start")
    return []


def status(drop_in: str = DROP_IN, mark: str = OFF_MARK) -> dict[str, Any]:
    return {"on": is_on(drop_in), "user": USER, "kept_off": os.path.exists(mark)}


def default(
    do: Run | None = None, drop_in: str = DROP_IN, mark: str = OFF_MARK, managed: str = MANAGED, data_dir: str = ""
) -> str:
    """Turns it on unless it is on, root turned it off, this is not a machine Kiboto runs, or
    Kiboto is running (its files would be written as root after the hand-over: the next start
    of the door, with Kiboto stopped, does it). Returns which of these it was."""
    do = do or run
    if is_on(drop_in):
        return "already on"
    if os.path.exists(mark):
        return "kept off by root"
    if not os.path.exists(managed):
        return "not a machine Kiboto runs"
    if do(["systemctl", "is-active", "kiboto.service"], timeout=30)[1].strip() == "active":
        return "Kiboto is running: at the next start"
    problems = turn_on(do, drop_in, data_dir, mark)
    for p in problems:
        logger.warning("[WebUser] %s", p)
    return "turned on" + (f" ({len(problems)} problems)" if problems else "")


def main(argv: list[str]) -> int:
    os.environ.setdefault("DATA_DIR", DATA)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    what = argv[1] if len(argv) > 1 else "status"
    if what not in ("on", "off", "status", "default"):
        print("usage: python -m backend.services.web_user on|off|status|default")
        return 2
    if what == "status":
        print(status())
        return 0
    if what == "default":  # before the door starts, Kiboto stopped: nothing to stop or start here
        print("[WebUser] " + default())
        return 0
    # Kiboto stopped first: running as root it would write files into the data folder after it
    # was handed over, and the new user could not open them
    run(["systemctl", "stop", "kiboto.service"], timeout=180)
    problems = turn_on() if what == "on" else turn_off()
    run(["systemctl", "start", "kiboto.service"], timeout=120)
    for p in problems:
        print(p)
    print("Kiboto was started again as " + (USER if what == "on" else "root"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
