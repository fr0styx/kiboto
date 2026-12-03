"""A share nobody writes to while its folder is replaced (made snapshot-ready, rolled back by a swap).

Both put a new folder (subvolume, dataset) in the share's place by renaming. Whatever still holds the
old one keeps writing into it: an app whose container binds the share (its bind points at the old
folder until it restarts), Samba's open sessions, NFS file handles. Those writes were lost: a
conversion deleted the old folder, and a swap deleted the subvolume it replaced. So, for the time it
takes:

- the containers that bind the share (or a folder in it) are stopped, and started again after;
- Samba's sessions on the share are closed, before and after (a reconnect finds the new folder);
- the share's NFS exports are taken down and put back after (handles to the old folder go stale);
- for a long copy (freeze=True) the share is mounted read-only over itself, so even what still
  reaches it can't write; thaw() lifts that just before the rename.

Kiboto's own container is never stopped. A container that can't be stopped raises before anything
else changed (the caller then copies instead, or refuses). Everything comes back in a finally."""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable, Iterator
from typing import Any, cast

from backend.config import logger

Run = Callable[[list[str]], tuple[int, str, str]]


class NotQuiet(RuntimeError):
    """The share could not be quieted (an app using it would not stop, Docker would not say which
    apps use it); nothing was changed."""


def _no_run(cmd: list[str]) -> tuple[int, str, str]:
    return 127, "", "no runner"


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def _own(name: str, cid: str) -> bool:
    from backend import runtime

    return any(r and (cid.startswith(r) or name.lstrip("/") == r) for r in runtime.own_container_refs())


def apps_on(root: str) -> list[dict[str, str]]:
    """The running containers that bind the share or a folder in it (not Kiboto's own): [{id, name}].
    [] when there is no Docker here."""
    from backend.docker_client import docker_request

    real = os.path.realpath(root)
    try:
        st, listed = docker_request("GET", "/containers/json")
    except RuntimeError:
        return []  # no Docker on this machine: no container can hold the share
    if st != 200 or not isinstance(listed, list):
        raise NotQuiet("Docker did not list its containers, so the apps using this share are not known.")
    out = []
    for c in listed:
        cid, name = str(c.get("Id") or ""), str((c.get("Names") or [""])[0])
        if not cid or _own(name, cid):
            continue
        st, info = docker_request("GET", f"/containers/{cid}/json")
        if st != 200 or not isinstance(info, dict):
            continue
        for m in info.get("Mounts") or []:
            src = str(m.get("Source") or "")
            if src and _under(os.path.realpath(src), real):
                out.append({"id": cid, "name": name.lstrip("/") or cid[:12]})
                break
    return out


def _nfs_exports(root: str, run: Run) -> list[str]:
    """client:path of each NFS export of the share or a folder in it, as `exportfs` lists them (a long
    path stands on a line of its own, its client on the next)."""
    code, out, _ = run(["exportfs"])
    if code != 0:
        return []
    real, found, path = os.path.realpath(root), [], ""
    for line in (out or "").splitlines():
        if not line.strip():
            continue
        parts = line.split()
        if not line[0].isspace():
            path = parts[0]
            parts = parts[1:]
        for client in parts:
            if path and _under(os.path.realpath(path), real):
                found.append(f"{client}:{path}")
    return found


class Quiet:
    """What quiet_share did, to undo it: the containers it stopped, the exports it took down, whether
    the share is held read-only."""

    def __init__(self, share: str, root: str, run: Run):
        self.share, self.root, self.run = share, root, run
        self.stopped: list[dict[str, str]] = []
        self.unexported: list[str] = []
        self.frozen = False

    def thaw(self) -> None:
        """The read-only mount over the share goes (before the rename: a mount point can't move)."""
        if self.frozen:
            code, _, err = self.run(["umount", self.root])
            if code != 0:
                raise RuntimeError(f"The share's read-only hold could not be lifted ({err}); nothing was changed.")
            self.frozen = False


def _close_samba(share: str, run: Run) -> None:
    run(["smbcontrol", "all", "close-share", share])  # no Samba here: nothing to close


def _stop(apps: list[dict[str, str]]) -> list[dict[str, str]]:
    from backend.docker_client import docker_request

    stopped: list[dict[str, str]] = []
    for app in apps:
        try:
            st, _ = docker_request("POST", f"/containers/{app['id']}/stop?t=30", timeout=60.0)
        except RuntimeError:
            st = 0
        if st not in (204, 304):
            _start(stopped)
            raise NotQuiet(f"The app {app['name']} could not be stopped, so nothing was changed.")
        stopped.append(app)
    return stopped


def _start(apps: list[dict[str, str]]) -> None:
    from backend.docker_client import docker_request

    for app in apps:
        try:
            st, _ = docker_request("POST", f"/containers/{app['id']}/start", timeout=60.0)
        except RuntimeError:
            st = 0
        if st not in (204, 304):
            logger.warning("[Shares] the app %s could not be started again; start it from Apps", app["name"])


@contextlib.contextmanager
def quiet_share(share: str, root: str, run: Run | None = None, freeze: bool = False) -> Iterator[Quiet]:
    """Nobody writes to the share inside the block (see the module). Raises NotQuiet, with nothing
    changed, when an app using it can't be stopped."""
    q = Quiet(share, root, run or _no_run)
    q.stopped = _stop(apps_on(root))
    try:
        _close_samba(share, q.run)
        for export in _nfs_exports(root, q.run):
            if q.run(["exportfs", "-u", export])[0] == 0:
                q.unexported.append(export)
        if freeze:
            if q.run(["mount", "--bind", root, root])[0] == 0:
                if q.run(["mount", "-o", "remount,bind,ro", root])[0] == 0:
                    q.frozen = True
                else:
                    q.run(["umount", root])
            if not q.frozen:
                logger.info("[Shares] %s could not be held read-only; what changes meanwhile is copied after", share)
        yield q
    finally:
        with contextlib.suppress(RuntimeError):
            q.thaw()
        if q.unexported:
            q.run(["exportfs", "-ra"])
        _close_samba(share, q.run)  # sessions that reopened meanwhile see the new folder
        _start(q.stopped)


def runner_of(pal: Any) -> Run | None:
    """The adapter's own command runner (the root service's on Kiboto OS), when it has one."""
    run = getattr(pal, "_run_cmd", None)
    return cast(Run, run) if callable(run) else None
