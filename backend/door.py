"""The host door's client (ADR 0006): how the rest of Kiboto asks for what changes the machine.

On a machine Kiboto runs, a separate root service (services/host_door.py, kiboto-door.service)
does the work the web process should not do itself, from a fixed list of operations. This module
only speaks to it: one JSON line out, one back, over a Unix socket. Where there is no door (a
container, the tests, a machine set up before it existed) `available()` is False and the caller
does the work itself, as before. Inside the door process it is False too, so an operation the door
runs does not ask the door again."""

from __future__ import annotations

import json
import os
import socket
import time
from collections.abc import Callable
from typing import Any

SOCK = "/run/kiboto-door/door.sock"
DOCKER_SOCK = "/run/kiboto-door/docker.sock"  # the Docker allow-list proxy the door runs (ADR 0006 step 7)
IN_DOOR = "KIBOTO_IN_DOOR"  # set in the door process itself
MAX_REPLY = 1 << 20
LONG = {  # seconds an operation may take, where the default is too short
    "storage.create_pool": 900,
    "vm.iommu_flags": 600,  # update-grub
    "vm.reserve_pci": 900,  # update-initramfs
    "storage.import_pool": 900,
    "storage.export_pool": 600,
    "storage.erase_pool": 900,
    "storage.allow_changes": 600,
    "update.start": 900,  # downloads nothing (the image is there) but makes a Python environment
    "packages.add_missing": 1800,
    "packages.check": 360,
    "replication.run": 2 * 86400,  # a first copy of a large pool takes hours
    "replication.bring_back": 2 * 86400,  # a whole copy back from the replica
    "vm.place_convert": 6 * 3600,  # a machine's disks copied into a dataset of their own
    "vm.place_drop": 900,
    "vm.place_top": 12 * 3600,  # every machine's disks copied into the machines' new dataset
    "sysmove.copy": 12 * 3600,  # what stayed on the system disk copied to a pool and compared
    "sysmove.drop": 3600,
    "sysmove.halt": 900,
    "system_disk.look": 300,  # a block map of every downloaded package and old log
    "sysreset.look": 300,  # adds up what would be kept closed
    "sysdisks.measure": 1100,  # adds up everything on the system disk but the copies to start from
    "sysdisks.move": 900,  # adds up everything that moves before it begins
    "sysdisks.stop": 900,
    "system_disk.clean": 1800,  # a deleted copy's room comes back in the background
    "button.wait": 3700,  # waits for a press of the COPY button, up to an hour
    "media_pool.create": 3600,  # formats and mounts every drive of a new media pool (mkt-v)
    "media_pool.replace": 1200,
    "media_pool.remove": 600,  # stops the pool's mount units (mkt-v2)
    "merge.add": 300,  # moves the folder aside and waits for the merge to come up
    "merge.remove": 300,
    "merge.ensure": 300,
    "tier.move": 6 * 3600 + 120,  # one night's run, at most RUN_LIMIT_SECS
    "offsite.read": 6 * 3600 + 300,  # an off-site backup's restic, at most offsite_reader.LIMIT_SECS
    "offsite.restore": 6 * 3600 + 300,
    "snapshots.rollback": 6 * 3600,  # a share copied back from its snapshot
    "snapshots.convert": 6 * 3600,  # a share copied into a new dataset
    "scripts.run": 12 * 3600 + 300,  # a user script, at most user_scripts.MAX_TIMEOUT_MIN
    "drive_check.write_span": 900,  # 512 MiB written or read back (drive_write_pass.SPAN), slow drives too
    "storage.copy_to_spare": 600,  # an encrypted pool's spare is made a LUKS container first (slow on small CPUs)
    "kept_copies.count": 3600,  # a kept copy of a whole share counted
    "kept_copies.delete": 6 * 3600,  # and deleted
    "lxc.create": 2400,  # an image downloaded, checked and unpacked
    "lxc.stop": 660,  # a clean shutdown gets its own time (up to 10 minutes)
    "lxc.configure": 900,  # extra disks made or erased, a disk's owner numbers moved
    "lxc.configure_admin": 900,
    "lxc.delete": 900,  # a container's disk removed
    "lxc.desktop": 2500,  # Add a desktop's install step: Xfce, TigerVNC and xrdp from the machine's own servers
    "packages.netboot": 1500,  # Debian's package lists read again, then dnsmasq-base and ipxe
    "storage.btrfs_compsize": 2 * 3600 + 120,  # every file of a Btrfs pool read, at most btrfs_compsize.LIMIT_SECS
}


class DoorError(RuntimeError):
    """The door refused or failed an operation; the message says why. `kind` is what the operation
    raised there ("value" for a refusal, "runtime" for a failure), `text` a refusal's words in the
    reader's language (SaidError), so the caller can raise the same kind of error here."""

    def __init__(self, message: str, kind: str = "", text: Any = None):
        super().__init__(message)
        self.kind, self.text = kind, text

    def as_error(self) -> Exception:
        if self.kind == "value":
            err = ValueError(str(self))
            err.text = self.text  # type: ignore[attr-defined]  # read as getattr(e, "text", None)
            return err
        if self.kind == "runtime":
            return RuntimeError(str(self))
        if self.kind == "not_found":
            return FileNotFoundError(str(self))
        if self.kind == "permission":
            return PermissionError(str(self))
        return self


class DoorLost(DoorError):
    """The door had the request and the answer did not come (a timeout, a door that stopped): the
    operation may still be running there, so the caller must not read it as "not done"."""

    def __init__(self, message: str):
        super().__init__(message, "runtime")

    def as_error(self) -> Exception:
        return self  # a RuntimeError already, and the caller can still tell it apart


def inside() -> bool:
    return os.environ.get(IN_DOOR) == "1"


def available(sock: str | None = None) -> bool:
    """Whether operations go through the door here."""
    return not inside() and os.path.exists(sock or SOCK)


def call(op: str, *, timeout: float | None = None, sock: str | None = None, **args: Any) -> Any:
    """Runs one operation in the door and returns its result; DoorError when it was refused or
    failed, OSError when the door could not be reached. Once the door has the request, losing
    it (a timeout, a door that stopped) is a DoorError too: the operation may be running."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout or LONG.get(op, 120))
        s.connect(sock or SOCK)  # read now, not when the module was loaded
        try:
            data = _exchange(s, json.dumps({"op": op, "args": args}).encode() + b"\n")
        except OSError as e:
            raise DoorLost(f"the door did not finish answering ({e.__class__.__name__})") from e
    return _result(data)


def _result(data: bytes) -> Any:
    try:
        reply = json.loads(data or b"{}")
    except ValueError as e:
        raise DoorError("the door gave no answer") from e
    if reply.get("ok"):
        return reply.get("result")
    raise DoorError(str(reply.get("error") or "the door refused it"), str(reply.get("kind") or ""), reply.get("text"))


class DoorStopped(DoorError):
    """The caller stopped a watched operation (call_watched): the door ends it when the connection closes."""

    def __init__(self) -> None:
        super().__init__("stopped by its caller", "stopped")


def call_watched(op: str, stop: Callable[[], bool], *, every: float = 1.0, sock: str | None = None, **args: Any) -> Any:
    """call() for a long operation its caller may stop (an operation the door gives `gone`): `stop()`
    is asked every `every` seconds while it runs, and once it says yes the connection is closed, which
    the door takes as Cancel, and DoorStopped is raised."""
    end = time.monotonic() + LONG.get(op, 120)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(every)
        s.connect(sock or SOCK)
        s.sendall(json.dumps({"op": op, "args": args}).encode() + b"\n")
        data = b""
        while not data.endswith(b"\n"):
            if stop():
                raise DoorStopped()  # leaving `with` closes the connection: the door sees it
            if time.monotonic() >= end:
                raise DoorLost("the door did not finish answering (timeout)")
            try:
                chunk = s.recv(65536)
            except TimeoutError:
                continue
            except OSError as e:
                raise DoorLost(f"the door did not finish answering ({e.__class__.__name__})") from e
            if not chunk:
                break
            data += chunk
            if len(data) > MAX_REPLY:
                raise DoorError("the door's answer was too long")
    return _result(data)


def _exchange(s: socket.socket, request: bytes) -> bytes:
    s.sendall(request)
    data = b""
    while not data.endswith(b"\n"):
        chunk = s.recv(65536)
        if not chunk:
            break
        data += chunk
        if len(data) > MAX_REPLY:
            raise DoorError("the door's answer was too long")
    return data


def version(root: str = "") -> str:
    """Which code the door runs: the build, and the size and time of every file of the backend
    (the door runs many of them; a change without a new build, on a test machine, counts too). Only
    file facts are read, not the files. The door answers door.version with its own."""
    import hashlib

    from backend import settings

    root = root or os.path.dirname(os.path.abspath(__file__))
    facts = hashlib.sha256()
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for name in sorted(f for f in files if f.endswith(".py")):
            try:
                st = os.stat(os.path.join(folder, name))
            except OSError:
                continue
            facts.update(
                f"{os.path.relpath(os.path.join(folder, name), root)}:{st.st_size}:{st.st_mtime_ns}\n".encode()
            )
    return f"{settings.current('build_commit') or ''}:{facts.hexdigest()[:12]}"


def current(sock: str | None = None) -> bool:
    """Whether the door that answers runs this same code; False when it does not answer."""
    try:
        return call("door.version", timeout=5, sock=sock) == version()
    except (OSError, DoorError):
        return False


def wait_open(timeout: float = 10.0, sock: str | None = None) -> bool:
    """Whether the door answers within `timeout` seconds. Right after it was (re)started its socket
    comes a moment later, and an operation asked in that moment would be done here instead."""
    end = time.monotonic() + timeout
    while not _answers(sock):
        if time.monotonic() >= end:
            return False
        time.sleep(0.2)
    return True


def _answers(sock: str | None) -> bool:
    try:
        return call("door.ping", timeout=2, sock=sock) == "pong"
    except (OSError, DoorError):  # not open yet
        return False


def answers(sock: str | None = None) -> bool:
    """Whether the door answers now (a short ping)."""
    return _answers(sock)


DOWN = "Kiboto's root service is not running, so this can't be done now. Restart the machine; if it stays, the diagnostics file says why."


class RootServiceDown(PermissionError):
    """Something needed root while the door was down, in a web process without root (Kiboto OS):
    said in plain words, not as the tool's own permission error."""

    def __init__(self) -> None:
        super().__init__(DOWN)
        self.text = {"msg_key": "srv.root_service_down", "params": {}}  # gitleaks:allow (a text key)


def _here(here: Callable[..., Any], args: dict[str, Any]) -> Any:
    """`here(**args)` in this process. Where this process has no root (Kiboto OS), a door that does
    not answer cannot be stood in for: a permission error then says the root service is down."""
    import errno
    import subprocess

    try:
        return here(**args)
    except (OSError, subprocess.CalledProcessError) as e:
        from backend import runtime

        # what root's tools say without root: a refusal, a read-only system folder (the service's
        # ProtectSystem), or the tool itself exiting non-zero (btrfs, grub-editenv run as the web user)
        lacks_root = isinstance(e, (PermissionError, subprocess.CalledProcessError)) or (
            isinstance(e, OSError) and e.errno == errno.EROFS
        )
        if lacks_root and runtime.without_root() and not isinstance(e, RootServiceDown):
            raise RootServiceDown() from e
        raise


def via(op: str, here: Callable[..., Any], **args: Any) -> Any:
    """`op` in the door where it runs, else `here(**args)` in this process. A refusal or failure in
    the door comes back as the same kind of error; a door that does not answer means doing it
    here, which only works where this process has root (Companion); on Kiboto OS a permission
    error then says the root service is down (D3)."""
    if not available():
        return _here(here, args)
    try:
        return call(op, **args)
    except DoorError as e:
        if not e.kind and str(e).startswith("no such operation"):  # a door of the version before
            return here(**args)  # it runs: a permission error here is not "the door is down"
        raise e.as_error() from None
    except OSError:
        return _here(here, args)


def chown_app_dir(target: str, uid: int, gid: int) -> bool:
    """Hands an app data directory to its non-root container UID:GID, via host_door when
    unprivileged. False (logged) when it can't be done: the caller goes on as before."""
    try:
        os.chown(target, int(uid), int(gid))
        return True
    except PermissionError:
        if not available():
            return False
        try:
            call("apps.chown_app_dir", target=target, uid=int(uid), gid=int(gid))
            return True
        except (DoorError, OSError) as e:
            from backend.config import logger

            logger.info("[Door] %s was not handed to %s:%s: %s", target, uid, gid, e)
            return False
    except OSError:
        return False
