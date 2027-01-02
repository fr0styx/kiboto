"""
Kiboto - Self-Update Orchestrator Subsystem
Enables automated, zero-terminal in-app system updates for both
Stable (GitHub Releases) and Edge / Rolling (Latest main commits) channels.
Safely clones and mutates container configurations across Docker Engine socket.
"""

import argparse
import http.client
import json
import logging
import os
import re
import socket
import stat
import sys
import tempfile
import time
import uuid
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from backend import legacy_names

logger = logging.getLogger("kiboto.self_updater")


# The updater only creates containers it fully controls (its helper and the app
# itself), so its creates carry the Docker proxy's elevated header (SEC-09).
ELEVATED = {"X-Kiboto-Elevated": "1"}


def _docker_request(method: str, path: str, body: dict | None = None, timeout: float = 30.0) -> tuple[int, Any]:
    """Helper for synchronous Docker Unix socket communication."""
    from backend.services.container_mutator import _docker_request as raw_req

    headers = ELEVATED if path.startswith("/containers/create") else None
    return raw_req(method, path, body=body, timeout=timeout, headers=headers)


HELPER_DATA_DIR = "/kiboto-data"
APP_DATA_DIR = "/app/data"


def persistent_data(container_name: str) -> str | None:
    """Only a writable bind or Docker volume can carry Companion's disks to the next image."""
    status, info = _docker_request("GET", f"/containers/{container_name}/json")
    if status != 200 or not isinstance(info, dict):
        return None
    return _writable_source(info, APP_DATA_DIR)


def _writable_source(info: dict, folder: str) -> str | None:
    # The helper snapshots the mount root and reads vms.json there. Companion
    # must use that same root, including after Docker applies the new image's defaults.
    if folder == APP_DATA_DIR:
        for entry in (info.get("Config") or {}).get("Env") or []:
            key, _, value = entry.partition("=")
            if key == "DATA_DIR" and value.rstrip("/") != APP_DATA_DIR:
                return None
    mounts = info.get("Mounts") or []
    # A nested mount would hide the actual inventory or disks from the helper.
    if any(
        str(m.get("Destination", "")).startswith(folder + "/lxc/")
        or m.get("Destination") in (folder + "/lxc", folder + "/vms.json")
        for m in mounts
    ):
        return None
    for m in mounts:
        if m.get("Destination") != folder or not m.get("Source") or not m.get("RW"):
            continue
        if m.get("Type") == "bind" or (m.get("Type") == "volume" and m.get("Name")):
            return str(m["Source"])
    return None


def _helper_matches_target(target: dict) -> bool:
    """Compare Docker's host paths, not mountinfo's filesystem-relative bind root."""
    from backend.runtime import own_container_hostname

    source = _writable_source(target, APP_DATA_DIR)
    prefix = own_container_hostname()
    if not source or not re.fullmatch(r"[a-f0-9]{12}", prefix):
        return False
    status, helper = _docker_request("GET", f"/containers/{prefix}/json")
    return (
        status == 200
        and isinstance(helper, dict)
        and str(helper.get("Id")).startswith(prefix)
        and _writable_source(helper, HELPER_DATA_DIR) == source
    )


def _data_identity(folder: str | None) -> tuple[int, int] | None:
    """A bind can share its parent's device. Verify the exact helper mountpoint too."""
    if not folder:
        return None
    if os.path.abspath(folder) == HELPER_DATA_DIR:
        from backend.hardware.blockdev import read_mounts

        if sum(m["mountpoint"] == HELPER_DATA_DIR for m in read_mounts()) != 1:
            return None
    try:
        entry = os.stat(folder, follow_symlinks=False)
    except OSError:
        return None
    return (entry.st_dev, entry.st_ino) if stat.S_ISDIR(entry.st_mode) else None


_HELPER = "kiboto-self-updater"
_HELPER_COMMAND = ["python3", "-m", "backend.services.self_updater", "--apply"]
_START_REJECTED = (400, 403, 404, 409, 500)


def _never_started(info: dict[str, Any] | None) -> bool:
    state = info.get("State") if isinstance(info, dict) else None
    pid = state.get("Pid") if isinstance(state, dict) else None
    return (
        isinstance(state, dict)
        and state.get("Status") == "created"
        and state.get("Running") is False
        and not state.get("Restarting")
        and not state.get("Paused")
        and not state.get("Dead")
        and isinstance(pid, int)
        and not isinstance(pid, bool)
        and pid == 0
        and state.get("StartedAt") == "0001-01-01T00:00:00Z"
        and state.get("FinishedAt") in (None, "", "0001-01-01T00:00:00Z")
    )


def _unused_helper(cid: str, info: dict[str, Any] | None, cmd: list[str], guest_token: str | None = None) -> bool:
    config = info.get("Config") if isinstance(info, dict) else None
    env = config.get("Env") if isinstance(config, dict) else None
    return (
        isinstance(info, dict)
        and isinstance(config, dict)
        and bool(re.fullmatch("[0-9a-f]{64}", cid))
        and info.get("Id") == cid
        and info.get("Name") == "/" + _HELPER
        and config.get("Cmd") == cmd
        and (not guest_token or (isinstance(env, list) and f"KIBOTO_GUEST_HANDOFF={guest_token}" in env))
        and _never_started(info)
    )


def _inactive_helpers() -> list[tuple[str, dict]] | None:
    """None means busy or unknown. A created helper may still be about to start."""
    inactive = []
    for name in (_HELPER, legacy_names.OLD_SELF_UPDATER):
        status, info = _docker_request("GET", f"/containers/{name}/json", timeout=3)
        if status == 404:
            continue
        if status != 200 or not isinstance(info, dict):
            return None
        state = info.get("State")
        if not isinstance(state, dict) or state.get("Status") not in ("dead", "exited") or state.get("Running"):
            return None
        inactive.append((name, info))
    return inactive


def helper_active() -> bool:
    """Only reopen writes on a confirmed exit or removal."""
    return _inactive_helpers() is None


def _clear_stale_helpers() -> bool:
    """Never stop another updater. Docker arbitrates concurrent creates by name."""
    inactive = _inactive_helpers()
    if inactive is None:
        return False
    for name, info in inactive:
        cid = info.get("Id")
        cmd = (info.get("Config") or {}).get("Cmd")
        if (
            info.get("Name") != "/" + name
            or not isinstance(cid, str)
            or not re.fullmatch("[0-9a-f]{64}", cid)
            or not isinstance(cmd, list)
            or cmd[: len(_HELPER_COMMAND)] != _HELPER_COMMAND
            or info["State"].get("Running") is not False
        ):
            return False
        # A restart must cause a conflict. A replacement must never be the target.
        status, _ = _docker_request("DELETE", f"/containers/{cid}")
        if status not in (204, 404):
            return False
    return True


def spawn_self_updater(
    target_image: str = "ghcr.io/fr0styx/kiboto:latest",
    container_name: str = "kiboto",
    delay_seconds: float = 2.5,
    restore_snapshot_id: str | None = None,
    *,
    verified_data: str | None = None,
    guest_token: str | None = None,
) -> bool:
    """
    Recreate the main container, preserving its mounts, networks, ports and devices.
    A revert uses the running version's helper: it keeps today's sign-ins, encrypted folders and
    machines' disks, and guards light machines, even when the requested image predates that.
    When that helper can't be started nothing is reverted (its image is there as long as Kiboto runs).
    """
    try:
        data_src = persistent_data(container_name)
        if not data_src or (verified_data is not None and verified_data != data_src):
            logger.error("[SelfUpdater] Cannot check virtual machines without the data folder mount.")
            return False

        if not _clear_stale_helpers():
            logger.warning("[SelfUpdater] Another helper may still be updating Kiboto.")
            return False

        cmd = [
            *_HELPER_COMMAND,
            "--target",
            container_name,
            "--image",
            target_image,
            "--delay",
            str(delay_seconds),
        ]

        binds = ["/var/run/docker.sock:/var/run/docker.sock", f"{data_src}:{HELPER_DATA_DIR}"]
        cmd.extend(["--data-dir", HELPER_DATA_DIR])
        if restore_snapshot_id:
            cmd.extend(["--restore-from", os.path.join(HELPER_DATA_DIR, "backups", "pre-update", restore_snapshot_id)])

        helper_image = target_image
        if restore_snapshot_id:
            # Only the helper stays current: an older one would put that day's passwords and lists of encrypted
            # folders back (data_snapshot). --image above still selects the requested release.
            status, info = _docker_request("GET", f"/containers/{container_name}/json")
            if status != 200 or not isinstance(info, dict) or not info.get("Image"):
                logger.error("[SelfUpdater] Cannot identify the current image for a protected revert.")
                return False
            helper_image = info["Image"]

        create_body = {
            "Image": helper_image,
            "Cmd": cmd,
            "HostConfig": {
                "Binds": binds,
                "AutoRemove": True,
            },
        }

        if guest_token:
            create_body["Env"] = [f"KIBOTO_GUEST_HANDOFF={guest_token}"]
        st, res = _docker_request("POST", f"/containers/create?name={_HELPER}", body=create_body)
        if st in (200, 201) and isinstance(res, dict):
            cid = res.get("Id")
            if isinstance(cid, str) and cid:
                st_start, _ = _change("POST", f"/containers/{cid}/start")
                # A lost reply can still mean the helper owns recovery. Never
                # restart light machines over it on the strength of a timeout.
                started = st_start in (200, 204)
                if not started:
                    info = _inspect_id(cid)
                    started = bool(info and (info.get("State") or {}).get("Running") is True)
                    if not started and st_start in _START_REJECTED and _unused_helper(cid, info, cmd, guest_token):
                        # Remove only our verified, never-started helper without force so a
                        # concurrent start still conflicts while definitive refusals recover.
                        _change("DELETE", f"/containers/{cid}")
                if started:
                    logger.info("[SelfUpdater] Successfully launched ephemeral updater container (%s)", cid[:12])
                    return True
        logger.warning(f"[SelfUpdater] Could not spawn ephemeral updater container: status={st}, res={res}")
        return False
    except Exception as exc:
        logger.error(f"[SelfUpdater] Error spawning updater container: {exc}")
        return False


def _with_sign_ins(why: str) -> str:
    """How it ended, and why today's sign-ins could not be kept when the data went back (data_snapshot)."""
    from backend.services.data_snapshot import SIGN_INS_SAID

    return "; ".join([why, *SIGN_INS_SAID])


class _UpdateFailed(Exception):
    """A replacement failed before the new container passed its health checks."""


_TRANSPORT = (OSError, RuntimeError, ValueError, http.client.HTTPException)
_TRIAL_LABEL = "net.kiboto.update-trial"
_STOP_SECS = 660  # Client wait only. Docker must never escalate Companion's SIGTERM.


def _change(method: str, path: str, body: dict | None = None, timeout: float = 30) -> tuple[int, Any]:
    """A lost response says nothing about whether Docker applied the change."""
    try:
        return _docker_request(method, path, body=body, timeout=timeout)
    except _TRANSPORT:
        logger.warning("[SelfUpdater Helper] Lost Docker response for %s %s", method, path, exc_info=True)
        return 0, {}


def _inspect_id(cid: str) -> dict[str, Any] | None:
    status, info = _docker_request("GET", f"/containers/{cid}/json")
    if status == 404:
        return None
    if status != 200 or not isinstance(info, dict) or info.get("Id") != cid:
        raise _UpdateFailed("could not verify container identity")
    return info


def _stop_companion(cid: str) -> int:
    return _change("POST", f"/containers/{cid}/stop?t=-1&signal=SIGTERM", timeout=_STOP_SECS + 30)[0]


def _stop(cid: str, seconds: int) -> int:
    return _change("POST", f"/containers/{cid}/stop?t={seconds}", timeout=seconds + 30)[0]


@dataclass
class _Swap:
    """Only mutate the inspected original and the replacement made by this helper."""

    name: str
    original: str = ""
    renamed: bool = False
    replacement: str = ""
    attempted_start: bool = False
    data_identity: tuple[int, int] | None = None
    start_rejected: bool = False
    uses_proxy: bool = False

    def set_aside(self) -> bool:
        aside = f"{self.name}-rollback"
        st, _ = _change("POST", f"/containers/{self.original}/rename?name={aside}")
        if st in (200, 204):
            self.renamed = True
            return True
        # A rename can have succeeded even when the caller timed out.
        self.renamed = True  # if the read also fails, recovery must verify the original name
        info = _inspect_id(self.original)
        self.renamed = not info or str(info.get("Name", "")).lstrip("/") != self.name
        return False

    def create(self, body: dict) -> bool:
        marker = uuid.uuid4().hex
        body["Labels"] = {**(body.get("Labels") or {}), _TRIAL_LABEL: marker}
        st, result = _change("POST", f"/containers/create?name={self.name}", body=body)
        if st in (200, 201) and isinstance(result, dict) and result.get("Id") and result["Id"] != self.original:
            self.replacement = result["Id"]
            return True
        # Never remove a bystander that acquired the name after the rename.
        status, info = _docker_request("GET", f"/containers/{self.name}/json")
        if status == 200 and isinstance(info, dict):
            labels = (info.get("Config") or {}).get("Labels") or {}
            cid = info.get("Id")
            if cid and cid != self.original and labels.get(_TRIAL_LABEL) == marker:
                self.replacement = cid
        return False

    def start_trial(self) -> bool:
        self.attempted_start = True
        status, _ = _change("POST", f"/containers/{self.replacement}/start")
        # A lost reply can leave a start pending even while inspect still says "created".
        self.start_rejected = status in _START_REJECTED
        return status in (200, 204)

    def _never_started(self) -> bool:
        return _never_started(_inspect_id(self.replacement))

    def remove_trial(self, *, companion: bool, data_dir: str | None = None) -> None:
        cid = self.replacement
        if not cid:
            return
        if self.attempted_start:
            self._stop_trial(companion, data_dir)
        st, _ = _change("DELETE", f"/containers/{cid}?v=false")
        if st not in (200, 204, 404) and _inspect_id(cid) is not None:
            raise _UpdateFailed("could not remove the replacement container")

    def _stop_trial(self, companion: bool, data_dir: str | None) -> None:
        cid = self.replacement
        # An empty process list can still have a delayed start pending.
        empty = companion and _vm_registry_empty(data_dir, self.data_identity)
        # A rejected, never-started container cannot supply a process list or receipt.
        # Delete without force so a concurrent start still blocks data restoration.
        if companion and not empty and self.start_rejected and self._never_started():
            return
        guests = _qemu_count(cid, allow_empty=empty) if companion else 0
        if companion and (guests or not empty):
            _stop_monitor_owner(cid, data_dir, guests)
        else:
            status = _stop_companion(cid) if companion else _stop(cid, 10)
            if status not in (200, 204, 304, 404):
                info = _inspect_id(cid)
                if info and (info.get("State") or {}).get("Running") is not False:
                    raise _UpdateFailed("could not confirm that the replacement stopped")
            # Older trials cannot issue a receipt. Recheck after exit in case
            # someone configured a machine while Docker was stopping the trial.
            if companion and not _vm_registry_empty(data_dir, self.data_identity):
                raise _UpdateFailed("could not confirm that the replacement's virtual machines shut down")

    def restore(self) -> None:
        if self.renamed:
            st, _ = _change("POST", f"/containers/{self.original}/rename?name={self.name}")
            if st not in (200, 204):
                info = _inspect_id(self.original)
                if not info or str(info.get("Name", "")).lstrip("/") != self.name:
                    raise _UpdateFailed("could not restore the original container name")
        st, _ = _change("POST", f"/containers/{self.original}/start")
        if st not in (200, 204, 304):
            info = _inspect_id(self.original)
            if not info or not (info.get("State") or {}).get("Running"):
                raise _UpdateFailed("could not restart the original container")

    def restore_companion(self) -> None:
        self.restore()
        healthy, why = _wait_until_healthy(self.original, require_ready=True)
        if not healthy:
            raise _UpdateFailed(f"the original container did not recover: {why}")
        if self.uses_proxy and _probe_status(self.original, _CLIENT_PROBE) != "ok":
            raise _UpdateFailed("the original container could not reach kiboto-docker")


def _restore_for_revert(source: str, data_dir: str, introduced: set[str]) -> None:
    """Remember entries restored into previously empty names, even on a partial restore."""
    from backend.services.data_snapshot import failures, restore_snapshot

    before = set(os.listdir(data_dir))
    try:
        restore_snapshot(source, data_dir)
    except failures() as exc:
        raise _UpdateFailed(f"could not restore the earlier data: {exc}") from exc
    finally:
        # Only take responsibility for entries in this snapshot. Other writers
        # can still add unrelated files to the data mount while the app is off.
        added = set(os.listdir(data_dir)) - before
        introduced.update(name for name in added if os.path.lexists(os.path.join(source, name)))


def _rollback_container(
    app: _Swap,
    snapshot: str | None,
    data_dir: str | None,
    box: _Swap,
    introduced: set[str],
) -> None:
    """Restore data with both versions stopped. Never start the original after an incomplete undo."""
    app.remove_trial(companion=True, data_dir=data_dir)
    if app.data_identity != _data_identity(data_dir):
        raise _UpdateFailed("the data mount changed before rollback")
    try:
        if snapshot and data_dir:
            from backend.services.data_snapshot import restore_snapshot

            # Restoring a snapshot overlays existing files. Park entries brought
            # back only by the revert, so obsolete settings don't become live again.
            if introduced:
                parked = tempfile.mkdtemp(prefix="failed-revert-", dir=snapshot)
                for name in introduced:
                    path = os.path.join(data_dir, name)
                    if os.path.lexists(path):
                        os.rename(path, os.path.join(parked, name))
            restore_snapshot(snapshot, data_dir)
    finally:
        if box.original:
            _restore_docker_box(box)
    app.restore_companion()


# Container settings that normally come from the image. They are carried over only
# when the user overrode them (they differ from the old image), so the new image's
# own command, healthcheck, workdir etc. take effect (OPS-01).
_IMAGE_DEFAULT_KEYS = ("Cmd", "Entrypoint", "Healthcheck", "WorkingDir", "User", "ExposedPorts", "StopSignal", "Shell")
HEALTH_TIMEOUT_SECS = 300
STABLE_RUN_SECS = 20
APP_OK_DWELL_SECS = 60  # the new version must report "ok" this long before the old one is removed (OPS-6)
MIN_OK_DWELL_SECS = 10  # the least --ok-dwell may ask for (the CI update test waits less than 60 s)
RESULT_FILE = "update_result.json"  # in the data folder: what the last update did (OPS-7)

_HEALTH_PROBE = (
    "import urllib.request, urllib.error, os, sys\n"
    "u = 'http://127.0.0.1:%s/api/health' % os.environ.get('PORT', '8082')\n"
    "try:\n    body = urllib.request.urlopen(u, timeout=4).read()\n"
    "except urllib.error.HTTPError as e:\n    body = e.read()\n"
    "except Exception:\n    body = b''\n"
    "sys.stdout.write(body.decode('utf-8', 'replace'))\n"
)


# The new helper may have been launched by an older Companion which did not check
# its guests. Only the original container can see its own LXC runtime. Ask there,
# immediately before stopping it. No guest names are interpolated into the program.
_LXC_PROBE = """
import json, os
from backend.services import lxc_host, lxc_rules
names = [n for n in os.listdir(lxc_host.lxcpath()) if lxc_rules.NAME.fullmatch(n)]
off = all(lxc_host.read_record(n) and lxc_host.state_of(n) == 'stopped' for n in names)
print(json.dumps({'status': 'off' if off else 'busy'}))
"""


def _vm_registry_empty(data_dir: str | None, expected: tuple[int, int] | None = None) -> bool:
    """A new installation either has no registry yet or has written an empty list."""
    from backend.fsutil import read_data_file

    identity = _data_identity(data_dir)
    if not data_dir or identity is None or (expected is not None and identity != expected):
        raise _UpdateFailed("could not check for running virtual machines")
    try:
        empty = json.loads(read_data_file(data_dir, "vms.json", 4096)) == []
    except FileNotFoundError:
        empty = True  # only the file may be missing
    except (OSError, ValueError, RecursionError):
        empty = False  # unreadable, malformed, oversized or linked: require the owner's receipt
    if _data_identity(data_dir) != identity:
        raise _UpdateFailed("could not check for running virtual machines")
    return empty


def _qemu_count(cid: str, *, allow_empty: bool) -> int:
    # Use Docker's view even if the registry is missing. A stopped container
    # loses its process list, so only trust that after a receipt or with no VMs.
    st, top = _docker_request("GET", f"/containers/{cid}/top?ps_args=-eo%20pid%2Ccomm")
    if st == 204 and allow_empty:
        return 0
    if st != 200 or not isinstance(top, dict) or not top.get("Processes"):
        if allow_empty:
            info = _inspect_id(cid)
            if info is None or (info.get("State") or {}).get("Running") is False:
                return 0
        raise _UpdateFailed("could not check for running virtual machines")
    count = 0
    for row in top["Processes"]:
        if not isinstance(row, list) or len(row) != 2:
            raise _UpdateFailed("could not identify running virtual machines")
        if str(row[1]).startswith(("qemu-system", "qemu-kvm")):
            count += 1
    return count


_TRIAL_SHUTDOWN = ".trial-shutdown.tmp"  # shared with Companion, excluded from snapshots


def _shutdown_message(data_dir: str, name: str = _TRIAL_SHUTDOWN) -> dict:
    from backend.fsutil import read_data_file

    try:
        message = json.loads(read_data_file(data_dir, name, 512))
    except (OSError, ValueError):
        return {}
    return message if isinstance(message, dict) else {}


def handle_trial_shutdown(data_dir: str, start_lock: AbstractContextManager) -> bool:
    """Return whether this was a trial request. Only a fresh receipt confirms a clean shutdown."""
    from backend.fsutil import write_data_json
    from backend.services import vm_qemu, vm_store
    from backend.state import Z_STATE

    request = _shutdown_message(data_dir)
    token = request.get("request")
    if not isinstance(token, str) or not re.fullmatch("[0-9a-f]{32}", token):
        return False
    # Close admission, then wait for any launch already admitted to publish its
    # handle. Do not hold up refused starts while the guests power down.
    Z_STATE.shutting_down = True
    with start_lock:
        entries = vm_store._RUNNING_QEMU_PROCS.copy()
    # The liveness probe drops exited guests from the registry. Keep the original
    # Popen handles so a crash during shutdown cannot be mistaken for a clean exit.
    processes = [entry.get("proc") for entry in entries.values() if not entry.get("unit")]
    tracked = len(processes) == request.get("guests") and all(
        proc is not None and proc.poll() is None for proc in processes
    )
    # A save would belong to the data we are about to replace. Require a clean shutdown instead.
    outcome = vm_qemu.shut_down_all(turn_off=False, keep_own_units=True, save=False)
    stopped = outcome.get("shut_down")
    if (
        tracked
        and isinstance(stopped, list)
        and len(stopped) == len(processes)
        and all(proc is not None and proc.poll() == 0 for proc in processes)
        and outcome.get("turned_off") == []
        and not outcome.get("still_running")
        and not outcome.get("not_recorded")
    ):
        write_data_json(data_dir, _TRIAL_SHUTDOWN, {"confirmed": token, "starts_blocked": True})
    else:
        logger.warning("Could not confirm clean shutdown of all trial guests")
    return True


def _stop_monitor_owner(cid: str, data_dir: str | None, guests: int) -> None:
    """A stopped container loses its process list even when a guest ignored shutdown.
    Require a fresh acknowledgement from the QMP owner before trusting Docker's exit.
    """
    from backend.fsutil import write_data_json

    failure = "could not confirm that the replacement's virtual machines shut down"
    if not data_dir:
        raise _UpdateFailed(failure)
    token = uuid.uuid4().hex
    write_data_json(data_dir, _TRIAL_SHUTDOWN, {"request": token, "guests": guests})
    try:
        # Never let Docker escalate to SIGKILL. Bound the helper's wait instead.
        _stop_companion(cid)
        if _shutdown_message(data_dir) != {"confirmed": token, "starts_blocked": True}:
            raise _UpdateFailed(failure)
    finally:
        Path(data_dir, _TRIAL_SHUTDOWN).unlink(missing_ok=True)
    # A lost response can still mean success. Verify by ID even on a 204.
    info = _inspect_id(cid)
    if info is None:
        return
    state = info.get("State") or {}
    if (
        state.get("Running") is not False
        or state.get("Restarting")
        or state.get("Pid")
        or _qemu_count(cid, allow_empty=True)
    ):
        raise _UpdateFailed(failure)


def _app_status(cid: str) -> str | None:
    """The app's own health status inside the container ("ok", "starting", "degraded", or "" when
    it doesn't answer yet); None when it can't be asked (no exec support)."""
    return _probe_status(cid, _HEALTH_PROBE)


def _probe_status(cid: str, program: str) -> str | None:
    st, ex = _docker_request(
        "POST",
        f"/containers/{cid}/exec",
        body={"Cmd": ["python3", "-c", program], "AttachStdout": True, "AttachStderr": False, "Tty": True},
    )
    if st not in (200, 201) or not isinstance(ex, dict) or not ex.get("Id"):
        return None
    st, out = _docker_request("POST", f"/exec/{ex['Id']}/start", body={"Detach": False, "Tty": True}, timeout=20)
    if st != 200 or not isinstance(out, dict):
        return ""
    return str(out.get("status") or "")


ROLLBACK_REPO = "kiboto-rollback"
OLD_ROLLBACK_REPO = legacy_names.OLD_ROLLBACK_REPO  # tags made before the rebrand: still pruned


def _container_build(inspect_data: dict[str, Any], version: str) -> str:
    """The build a container runs: version plus short commit from its BUILD_COMMIT."""
    env = (inspect_data.get("Config") or {}).get("Env") or []
    commit = next((e.split("=", 1)[1] for e in env if e.startswith("BUILD_COMMIT=")), "")[:7]
    base = version or "unknown"
    return f"{base}+{commit}" if commit else base


def _tag_name(build: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", build)[:120] or "previous"


def _protect_rollback_image(image_id: str, build: str, data_dir: str) -> None:
    """Tags the previous image so `docker image prune` can't remove a rollback target, and drops
    the tags whose snapshot is gone (OPS-5)."""
    from backend.services.data_snapshot import list_snapshots

    tag = _tag_name(build)
    _docker_request("POST", f"/images/{image_id}/tag?repo={ROLLBACK_REPO}&tag={tag}")
    keep = {_tag_name(str(s.get("from_build"))) for s in list_snapshots(data_dir) if s.get("from_build")} | {tag}
    for repo in (ROLLBACK_REPO, OLD_ROLLBACK_REPO):
        st, images = _docker_request("GET", f"/images/json?filters={json.dumps({'reference': [repo]})}")
        for img in images if st == 200 and isinstance(images, list) else []:
            for ref in img.get("RepoTags") or []:
                if ref.startswith(repo + ":") and (repo != ROLLBACK_REPO or ref.split(":", 1)[1] not in keep):
                    _docker_request("DELETE", f"/images/{ref}?noprune=1")


# The reasons the updater records, as values the activity log and System -> Updates show in the
# reader's language (ev.update_reason.<kind>). A reason not listed here is shown as it was written.
_REASONS = (
    (r"could not snapshot the data folder: (?P<error>.*)", "snapshot"),
    (r"could not restore the earlier data: (?P<error>.*)", "restore"),
    (r"could not confirm that all light machines are off", "lxc_stop"),
    (r"the light machine data mount changed", "lxc_mount"),
    (r"could not keep the current version aside", "keep_aside"),
    (r"could not keep the kiboto-docker container aside", "box_aside"),
    (r"the new version's kiboto-docker container did not start", "box_not_started"),
    (r"the new version's container could not be created", "create"),
    (r"could not connect network (?P<network>.+)", "network"),
    (r"the new version did not start", "not_started"),
    (r"container exited \(code (?P<code>[^)]*)\)", "exited"),
    (r"healthcheck reported unhealthy", "unhealthy"),
    (r"the app reported a failed part \(degraded\)", "degraded"),
    (r"the machine stopped during rollback", "rollback_interrupted"),
    (r"timed out waiting for the app to report ok", "timeout"),
)


def reason_words(reason: str) -> Any:
    """A recorded reason as a value of a sentence: one the updater writes is translated (also when
    an older updater wrote it), any other stays as it is."""
    from backend import i18n

    for pattern, kind in _REASONS:
        found = re.fullmatch(pattern, reason or "", re.S)
        if found:
            return i18n.ref(f"ev.update_reason.{kind}", reason, found.groupdict())
    return reason


def write_update_result(data_dir: str | None, result: str, reason: str = "", **extra: Any) -> None:
    """Records how the update ended, for the app to report after it starts (OPS-7)."""
    if not data_dir:
        return
    try:
        from backend.fsutil import write_data_json

        write_data_json(  # the folder's owner must read it and mark it reported, also when root writes it
            data_dir,
            RESULT_FILE,
            {"result": result, "reason": reason, "at": time.time(), "reported": False, **extra},
        )
    except Exception as e:
        logger.error(f"[SelfUpdater Helper] Could not record the update result: {e}")


def _image_config(image_ref: str) -> dict[str, Any]:
    st, data = _docker_request("GET", f"/images/{image_ref}/json")
    if st == 200 and isinstance(data, dict):
        return dict(data.get("Config") or {})
    return {}


BOX_START_SECS = 30  # how long a new kiboto-docker container has to be running steadily
BOX_STEADY_SECS = 3


def _image_id(image_ref: str) -> str:
    st, data = _docker_request("GET", f"/images/{image_ref}/json")
    return str(data.get("Id") or "") if st == 200 and isinstance(data, dict) else ""


# The helper sees the raw Docker socket. Ask inside the replacement, using its
# configured listener, so the proxy must forward the request to the engine.
# Keep this compatible with images that predate docker_box's readiness check.
_PING = r"""
import http.client, json, socket
with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
    sock.settimeout(2)
    sock.connect(LISTEN)
    sock.sendall(b"GET /_ping HTTP/1.0\r\nHost: docker\r\n\r\n")
    with http.client.HTTPResponse(sock) as response:
        response.begin()
        ok = response.status == 200 and response.read(32).strip() == b"OK"
print(json.dumps({"status": "ok" if ok else "failed"}))
"""


_BOX_PROBE = "from backend.docker_proxy import LISTEN\n" + _PING
_CLIENT_PROBE = "from backend import legacy_names\nLISTEN = legacy_names.getenv('KIBOTO_DOCKER_SOCK')\n" + _PING


def _uses_proxy(info: dict[str, Any]) -> bool:
    names = {"KIBOTO_DOCKER_SOCK", legacy_names.old_env_name("KIBOTO_DOCKER_SOCK")}
    env = (info.get("Config") or {}).get("Env") or []
    return any(key in names and value for key, _, value in (entry.partition("=") for entry in env))


def _box_runs(cid: str) -> bool:
    """Require a steady run and a working Docker API, even when the image lacks a healthcheck."""
    deadline = time.time() + BOX_START_SECS
    since: float | None = None
    while time.time() < deadline:
        st, data = _docker_request("GET", f"/containers/{cid}/json")
        state = (data.get("State") or {}) if st == 200 and isinstance(data, dict) else {}
        if state.get("Status") in ("exited", "dead"):
            return False
        if state.get("Running"):
            since = since or time.time()
            if time.time() - since >= BOX_STEADY_SECS and _probe_status(cid, _BOX_PROBE) == "ok":
                return True
        else:
            since = None
        time.sleep(1)
    return False


def _swap_docker_box(image: str, box: _Swap) -> None:
    """Keep the original ID available to rollback from the first mutation onward."""
    st, info = _docker_request("GET", f"/containers/{box.name}/json")
    if st != 200 or not isinstance(info, dict):
        return
    new_id = _image_id(image)
    if new_id and info.get("Image") == new_id:
        return
    old_ref = str(info.get("Image") or "")
    plan, extra = build_recreate_plan(info, _image_config(old_ref) if old_ref else {}, image)
    box.original = str(info.get("Id") or "")
    if not box.original or _stop(box.original, 10) not in (200, 204, 304) or not box.set_aside():
        raise _UpdateFailed("could not keep the kiboto-docker container aside")
    ok = box.create(plan)
    for net_name, endpoint in extra.items():
        body = {"Container": box.replacement, "EndpointConfig": endpoint}
        ok = ok and _docker_request("POST", f"/networks/{net_name}/connect", body=body)[0] in (200, 201, 204)
    if not ok or not box.start_trial() or not _box_runs(box.replacement):
        raise _UpdateFailed("the new version's kiboto-docker container did not start")


def _restore_docker_box(box: _Swap) -> None:
    box.remove_trial(companion=False)
    box.restore()
    if not _box_runs(box.original):
        raise _UpdateFailed("the original kiboto-docker container did not recover")


def _endpoint_settings(net: dict[str, Any], container_id: str) -> dict[str, Any]:
    ep: dict[str, Any] = {}
    aliases = [a for a in (net.get("Aliases") or []) if a and not container_id.startswith(a)]
    if aliases:
        ep["Aliases"] = aliases
    if net.get("IPAMConfig"):
        ep["IPAMConfig"] = net["IPAMConfig"]
    if net.get("Links"):
        ep["Links"] = net["Links"]
    if net.get("DriverOpts"):
        ep["DriverOpts"] = net["DriverOpts"]
    if net.get("MacAddress") and net.get("IPAMConfig"):
        ep["MacAddress"] = net["MacAddress"]
    return ep


# SEC-24: an update narrows the device rules of older installs to what the app opens
_DROP_RULES = {"c 1:* rwm"}  # /dev/port, /dev/kmem, /dev/kmsg: never used
_MISC_RULES = ["c 10:232 rwm", "c 10:238 rwm", "c 10:200 rwm", "c 10:196 rwm", "c 10:229 rwm"]


def narrow_device_rules(rules: list[str] | None) -> list[str] | None:
    """The container's device cgroup rules without the ones nothing uses (SEC-24)."""
    if not rules:
        return rules
    out: list[str] = []
    for r in rules:
        r = str(r).strip()
        if r in _DROP_RULES:
            continue
        for x in _MISC_RULES if r == "c 10:* rwm" else [r]:
            if x not in out:
                out.append(x)
    return out


# Variables older templates wrote with an old default: dropped on update, so the image's own
# default applies. LCD_FPS=10 was the default before 5 (PERF-20); any other value is kept.
RETIRED_ENV = frozenset({"LCD_FPS=10"})


_RAW_RULE = "c 1:1 rwm"  # /dev/mem


def raw_hardware_access(host_config: dict[str, Any], keep: bool) -> dict[str, Any]:
    """SEC-24 step 2: Kiboto's container with (keep) or without SYS_RAWIO, the /dev/mem device rule and
    a /dev/mem device; without them only the hardware helper reaches the fans and the button."""
    hc = dict(host_config)
    caps = [str(c) for c in hc.get("CapAdd") or []]
    rules = [str(r).strip() for r in hc.get("DeviceCgroupRules") or []]
    has_cap = any(c.upper().removeprefix("CAP_") == "SYS_RAWIO" for c in caps)
    if keep:
        if not has_cap:
            caps.append("SYS_RAWIO")
        if _RAW_RULE not in rules:
            rules.append(_RAW_RULE)
    else:
        caps = [c for c in caps if c.upper().removeprefix("CAP_") != "SYS_RAWIO"]
        rules = [r for r in rules if r != _RAW_RULE]
        hc["Devices"] = [
            d for d in hc.get("Devices") or [] if not (isinstance(d, dict) and d.get("PathOnHost") == "/dev/mem")
        ]
    hc["CapAdd"] = caps or None
    hc["DeviceCgroupRules"] = rules or None
    return hc


def _helper_answers(sock_path: str) -> bool:
    import socket

    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(1.0)
            s.connect(sock_path)
            s.sendall(b'{"op": "ping"}\n')
            return b'"ok": true' in s.recv(256)
    except OSError:
        return False


def raw_hardware_decision(data_dir: str | None) -> bool | None:
    """What the update does with Kiboto's raw hardware access (SEC-24 step 2): False leaves it out (the
    hardware helper is on and answers), True puts it back (it was left out and the helper is off now),
    None leaves the container as it is. The choice is recorded in hw_helper.json."""
    if not data_dir:
        return None
    path = os.path.join(data_dir, "hw_helper.json")
    try:
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(cfg, dict):
        return None
    decision: bool | None = None
    if cfg.get("enabled") and _helper_answers(os.path.join(data_dir, "hw", "hw.sock")):
        decision = False
    elif cfg.get("dropped") and not cfg.get("enabled"):
        decision = True
    if decision is not None:
        cfg["dropped"] = decision is False
        try:
            from backend.fsutil import atomic_write_json

            atomic_write_json(path, cfg)
        except OSError:
            logger.warning("[SelfUpdater Helper] Could not record the hardware access choice")
    return decision


def _keep_data_volume(info: dict[str, Any], host: dict[str, Any]) -> None:
    """An image VOLUME or --mount without a source gets a new empty volume on create.
    Pin Docker's actual name. Keep explicit bind options and volume options intact."""
    for mount in info.get("Mounts") or []:
        if mount.get("Destination") != APP_DATA_DIR or mount.get("Type") != "volume" or not mount.get("Name"):
            continue
        name = mount["Name"]
        mounts = [dict(m) for m in host.get("Mounts") or []]
        for item in mounts:
            if item.get("Target") == APP_DATA_DIR:
                if not item.get("Source"):
                    item["Source"] = name
                    host["Mounts"] = mounts
                return
        binds = list(host.get("Binds") or [])
        for index, bind in enumerate(binds):
            if bind == APP_DATA_DIR:
                binds[index] = f"{name}:{APP_DATA_DIR}"
                host["Binds"] = binds
                return
            if bind.split(":")[1:2] == [APP_DATA_DIR]:
                return
        mode = "rw" if mount.get("RW", True) else "ro"
        host["Binds"] = [*binds, f"{name}:{APP_DATA_DIR}:{mode}"]


def build_recreate_plan(
    inspect_data: dict[str, Any], old_image_cfg: dict[str, Any], image: str, raw_hw: bool | None = None
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Returns (create body, extra networks to connect after create)."""
    config = dict(inspect_data.get("Config") or {})
    host_config = dict(inspect_data.get("HostConfig") or {})
    _keep_data_volume(inspect_data, host_config)
    container_id = str(inspect_data.get("Id") or "")

    body: dict[str, Any] = {k: v for k, v in config.items() if k != "Image"}
    # Docker's default hostname is the container id; a new container gets its own.
    if body.get("Hostname") and container_id.startswith(str(body["Hostname"])):
        body.pop("Hostname")
    for key in _IMAGE_DEFAULT_KEYS:
        if key in body and body[key] == old_image_cfg.get(key):
            body.pop(key)

    # Only the variables the user added or changed; the new image supplies its own.
    image_env = set(old_image_cfg.get("Env") or [])
    body["Env"] = [e for e in (config.get("Env") or []) if e not in image_env and e not in RETIRED_ENV]

    image_labels = old_image_cfg.get("Labels") or {}
    labels = {
        k: v
        for k, v in (config.get("Labels") or {}).items()
        # Unraid's labels belong to the container (its template made them): kept even when the old
        # image had the same one, since newer images don't carry net.unraid.docker.managed
        if (image_labels.get(k) != v or k.startswith("net.unraid.docker."))
        and not k.startswith("org.opencontainers.image.")
        and k not in ("com.docker.compose.image", "com.docker.compose.config-hash")
    }
    body["Labels"] = labels
    body["Image"] = image
    if host_config.get("DeviceCgroupRules"):
        host_config["DeviceCgroupRules"] = narrow_device_rules(host_config["DeviceCgroupRules"])
    if raw_hw is not None:  # SEC-24 step 2: the hardware helper holds /dev/mem, or not any more
        host_config = raw_hardware_access(host_config, keep=raw_hw)
    body["HostConfig"] = host_config

    networks = dict((inspect_data.get("NetworkSettings") or {}).get("Networks") or {})
    mode = str(host_config.get("NetworkMode") or "")
    extra: dict[str, dict[str, Any]] = {}
    if networks and not mode.startswith("container:") and mode not in ("host", "none"):
        primary = mode if mode in networks else next(iter(networks))
        body["NetworkingConfig"] = {"EndpointsConfig": {primary: _endpoint_settings(networks[primary], container_id)}}
        for name, net in networks.items():
            if name != primary:
                extra[name] = _endpoint_settings(net, container_id)
    return body, extra


def _wait_until_healthy(cid: str, dwell: float | None = None, *, require_ready: bool = False) -> tuple[bool, str]:
    """Healthy once the app itself reports "ok" and keeps doing so for APP_OK_DWELL_SECS (or
    `dwell`), without the container exiting (OPS-6). "starting" doesn't count. If the app can't be
    asked at all (no exec support), the image healthcheck or a steady run stands in, for the same
    dwell. Recovery requires a positive app or image health signal."""
    hold = APP_OK_DWELL_SECS if dwell is None else max(MIN_OK_DWELL_SECS, dwell)
    deadline = time.time() + HEALTH_TIMEOUT_SECS
    good_since: float | None = None
    while time.time() < deadline:
        st, data = _docker_request("GET", f"/containers/{cid}/json")
        state = (data.get("State") or {}) if st == 200 and isinstance(data, dict) else {}
        if require_ready and (st != 200 or not isinstance(data, dict) or data.get("Id") != cid):
            raise _UpdateFailed("could not verify the original container")
        if not state.get("Running"):
            if state.get("Status") in ("exited", "dead"):
                return False, f"container exited (code {state.get('ExitCode')})"
            good_since = None
        else:
            health = (state.get("Health") or {}).get("Status")
            if health == "unhealthy":
                return False, "healthcheck reported unhealthy"
            app = _app_status(cid)
            if app == "degraded":
                return False, "the app reported a failed part (degraded)"
            if app is None:  # can't ask the app: the image healthcheck, or a steady run, decides
                good = health == "healthy" or (not require_ready and not health)
            else:
                good = app == "ok"
            if good:
                good_since = good_since or time.time()
                if time.time() - good_since >= hold:
                    return True, f"ok for {hold:g} s" if app is not None else "running"
            else:
                good_since = None
        time.sleep(3)
    return False, "timed out waiting for the app to report ok"


def apply_update_from_helper(
    target: str,
    image: str,
    delay: float = 2.5,
    data_dir: str | None = None,
    restore_from: str | None = None,
    ok_dwell: float | None = None,
):
    """
    Executed inside the ephemeral helper container
    to recreate the target container. The old container is kept, renamed, until
    the new one is healthy, and restored if anything fails (OPS-01/02/04).
    """
    # An older caller can launch this helper without a mount. Refuse before
    # stopping Companion: rollback could not rule out a delayed VM start.
    identity = _data_identity(data_dir)
    if not data_dir or identity is None:
        logger.error("[SelfUpdater Helper] Cannot check virtual machines without the data folder mount.")
        sys.exit(1)
    data_dir = os.path.abspath(data_dir)
    if os.path.lexists(os.path.join(data_dir, "lxc")):
        from backend.services.lxc_update import disk_lock

        with disk_lock(data_dir, exclusive=True):
            _replace(target, image, delay, data_dir, restore_from, ok_dwell, identity=identity, check_mount=True)
    else:
        _replace(target, image, delay, data_dir, restore_from, ok_dwell, identity=identity, check_mount=False)


def _check_guests(target: str, image: str, data_dir: str | None) -> None:
    if _probe_status(target, _LXC_PROBE) != "off":
        logger.error("[SelfUpdater Helper] Light machines might still be running. Leaving Companion alone.")
        write_update_result(
            data_dir, "not_applied", "could not confirm that all light machines are off", to_image=image
        )
        sys.exit(1)


def guest_handoff_needed(data_dir: str) -> bool:
    from backend.services import vm_store

    return bool(vm_store._RUNNING_QEMU_PROCS) or (
        os.path.lexists(os.path.join(data_dir, "vms.json")) and not _vm_registry_empty(data_dir)
    )


def _guest_file(token: str) -> str:
    return f".update-guests-{token}.tmp"


def _finish_guests(guests: int, resume: list[str]) -> bool:
    from backend.services import vm_qemu, vm_save, vm_store

    entries = vm_store._RUNNING_QEMU_PROCS.copy()
    processes = {key: entry.get("proc") for key, entry in entries.items() if not entry.get("unit")}
    if len(processes) != guests or any(proc is None or proc.poll() is not None for proc in processes.values()):
        return False
    if not guests:
        return True
    resume.extend(processes)
    outcome = vm_qemu.shut_down_all(turn_off=False, keep_own_units=True)
    records = {vm.get("id"): vm for vm in vm_qemu._load_vms()}
    saved = 0
    for key, proc in processes.items():
        record = records.get(key, {})
        if record.get("state") != "stopped" or not record.get("start_again") or proc is None:
            return False
        code = proc.poll()
        if code is None:
            return False
        if record.get("loadvm_next_start") == vm_save.SAVED:
            saved += 1
        elif code != 0:
            return False
    return outcome.get("turned_off") == [] and len(outcome.get("shut_down", [])) + saved == guests


def watch_handoff(data_dir: str, token: str, start_lock: AbstractContextManager, resume: list[str]) -> None:
    """The old process still owns its guests until it gets SIGTERM. If the helper
    exits before then the caller must resume the machines it stopped."""
    from backend.fsutil import write_data_json
    from backend.state import Z_STATE

    def active() -> bool:
        try:
            return helper_active()
        except _TRANSPORT:
            return True  # Docker has not confirmed the end of the update.

    name = _guest_file(token)
    while not Z_STATE.shutting_down and active():
        request = _shutdown_message(data_dir, name) if token else {}
        if "guests" in request:
            # Hold the same lock as manual and delayed launches until SIGTERM
            # closes admission, or until this helper is definitely gone.
            with start_lock:
                if Z_STATE.shutting_down or _shutdown_message(data_dir, name) != request or not active():
                    continue
                try:
                    write_data_json(data_dir, name, {"saving": True})
                    ready = _finish_guests(request["guests"], resume)
                    write_data_json(data_dir, name, {"ready": ready})
                except (OSError, RuntimeError, ValueError, TypeError, LookupError):
                    logger.exception("[SelfUpdater] Could not finish guest shutdown.")
                    try:
                        write_data_json(data_dir, name, {"ready": False})
                    except OSError:
                        logger.exception("[SelfUpdater] Could not notify helper.")
                while not Z_STATE.shutting_down and active():
                    time.sleep(0.5)
                return
        time.sleep(0.5)


def _prepare_original(cid: str, data_dir: str) -> None:
    """Ask the process holding the QMP handles, only after all mount and LXC checks.
    Older callers have no handshake. Never signal one with a running guest."""
    from backend.fsutil import write_data_json

    guests = _qemu_count(cid, allow_empty=False)
    token = os.environ.get("KIBOTO_GUEST_HANDOFF", "")
    if not token and not guests:
        return
    failure = "could not confirm that the original virtual machines shut down"
    if not re.fullmatch("[a-f0-9]{32}", token):
        raise _UpdateFailed(failure)
    name = _guest_file(token)
    write_data_json(data_dir, name, {"guests": guests})
    try:
        # If the owner disappears even mid-save, abandon the update without
        # signalling it. Allow for serial saves and a final graceful shutdown.
        deadline = time.monotonic() + 60
        save_deadline = deadline + 600 + 3600 * guests
        while True:
            reply = _shutdown_message(data_dir, name)
            if reply == {"ready": True}:
                if not _qemu_count(cid, allow_empty=False):
                    return
                break
            if "ready" in reply or time.monotonic() >= (save_deadline if reply.get("saving") else deadline):
                break
            time.sleep(0.25)
        raise _UpdateFailed(failure)
    finally:
        Path(data_dir, name).unlink(missing_ok=True)


def _stop_for_replacement(app: _Swap, image: str, data_dir: str | None, check_mount: bool) -> None:
    if check_mount:
        _check_guests(app.original, image, data_dir)
    if app.data_identity is None or _data_identity(data_dir) != app.data_identity:
        logger.error("[SelfUpdater Helper] The data mount changed. Leaving Companion alone.")
        sys.exit(1)
    try:
        if not data_dir:
            raise _UpdateFailed("missing data mount")
        _prepare_original(app.original, data_dir)
        if _data_identity(data_dir) != app.data_identity:
            raise _UpdateFailed("changed data mount")
    except (*_TRANSPORT, _UpdateFailed):
        logger.exception("[SelfUpdater Helper] Could not prepare guests. Leaving Companion running.")
        sys.exit(1)
    logger.info("[SelfUpdater Helper] Gracefully stopping container '%s'...", app.name)
    try:
        status = _stop_companion(app.original)
        info = _inspect_id(app.original)
        state = (info or {}).get("State") or {}
        if (
            status in (200, 204, 304)
            and state.get("Running") is False
            and not state.get("Restarting")
            and not state.get("Pid")
        ):
            return
    except (*_TRANSPORT, _UpdateFailed):
        logger.exception("[SelfUpdater Helper] Lost confirmation of shutdown.")
    logger.error("[SelfUpdater Helper] Stop was not confirmed. Leaving data alone.")
    _restart_unchanged(app, image, data_dir, "could not keep the current version aside")
    sys.exit(1)


def _restart_unchanged(app: _Swap, image: str, data_dir: str | None, reason: str) -> None:
    """Start is idempotent, including after a lost reply to stop."""
    try:
        app.restore_companion()
    except (*_TRANSPORT, _UpdateFailed):
        logger.exception("[SelfUpdater Helper] Could not restart the original container.")
        reason += "; rollback failed: could not restart the original container"
        write_update_result(data_dir, "not_applied", reason, to_image=image, rollback_failed=True)
    else:
        write_update_result(data_dir, "not_applied", reason, to_image=image)


def _same_data_mount(old: dict[str, Any], new_id: str) -> bool:
    previous = next((m.get("Source") for m in old.get("Mounts") or [] if m.get("Destination") == APP_DATA_DIR), None)
    return bool(previous and persistent_data(new_id) == previous)


def _replace(
    target: str,
    image: str,
    delay: float,
    data_dir: str | None,
    restore_from: str | None,
    ok_dwell: float | None,
    *,
    identity: tuple[int, int],
    check_mount: bool,
) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    logger.info("[SelfUpdater Helper] Initialized. Waiting %ss for caller HTTP completion...", delay)
    time.sleep(max(1.0, delay))

    st, inspect_data = _docker_request("GET", f"/containers/{target}/json")
    if st != 200 or not isinstance(inspect_data, dict) or not inspect_data.get("Id"):
        logger.error(f"[SelfUpdater Helper] Target container '{target}' not found (status={st})")
        sys.exit(1)

    if _data_identity(data_dir) != identity or (
        data_dir == HELPER_DATA_DIR and not _helper_matches_target(inspect_data)
    ):
        logger.error("[SelfUpdater Helper] Cannot verify Companion's data mount. Leaving it running.")
        sys.exit(1)

    old_image_ref = str(inspect_data.get("Image") or (inspect_data.get("Config") or {}).get("Image") or "")
    old_image_cfg = _image_config(old_image_ref) if old_image_ref else {}
    raw_hw = raw_hardware_decision(data_dir)
    if raw_hw is not None:
        logger.info(
            "[SelfUpdater Helper] Raw hardware access: %s",
            "back in Kiboto" if raw_hw else "with the hardware helper only",
        )
    create_body, extra_networks = build_recreate_plan(inspect_data, old_image_cfg, image, raw_hw)

    # An existing rollback name may be the last recoverable copy from a
    # previous attempt. Let the rename refuse a conflict, never force-delete it.
    from backend.services.docker_box import CONTAINER

    app = _Swap(target, inspect_data["Id"], data_identity=identity, uses_proxy=_uses_proxy(inspect_data))
    box = _Swap(CONTAINER)
    _stop_for_replacement(app, image, data_dir, check_mount)

    snapshot = None
    if data_dir and _data_identity(data_dir) == identity:
        try:
            from backend.services.data_snapshot import current_build, is_stable_tag, take_snapshot

            from_version = str((old_image_cfg.get("Labels") or {}).get("org.opencontainers.image.version") or "")
            from_tag = str((inspect_data.get("Config") or {}).get("Image") or "")
            from_build = _container_build(inspect_data, from_version)
            snapshot = take_snapshot(
                data_dir,
                label=f"from-{from_build}",
                extra={
                    "from_version": from_version,
                    "from_build": from_build,
                    "to_build": current_build(),
                    "from_image": old_image_ref,
                    "from_tag": from_tag,
                    "stable": is_stable_tag(from_tag),
                    "to_image": image,
                    "kind": "revert" if restore_from else "update",
                },
                protect=restore_from,
            )
        except Exception as e:
            logger.error(f"[SelfUpdater Helper] Could not snapshot the data folder ({e}); not updating.")
            _restart_unchanged(app, image, data_dir, f"could not snapshot the data folder: {e}")
            sys.exit(1)
    else:
        logger.error("[SelfUpdater Helper] The data folder disappeared during shutdown.")
        _restart_unchanged(app, image, None, "could not snapshot the data folder: missing data folder")
        sys.exit(1)

    # From the first restore onward, even a Docker transport exception must undo
    # the revert. An ordinary update cannot have changed data before creation.
    introduced: set[str] = set()
    try:
        if restore_from and data_dir:
            _restore_for_revert(restore_from, data_dir, introduced)

        _swap_docker_box(image, box)
        if not app.set_aside():
            raise _UpdateFailed("could not keep the current version aside")
        if not app.create(create_body):
            raise _UpdateFailed("the new version's container could not be created")
        new_cid = app.replacement
        if (check_mount or data_dir == HELPER_DATA_DIR) and not _same_data_mount(inspect_data, new_cid):
            raise _UpdateFailed("the light machine data mount changed")

        for net_name, endpoint in extra_networks.items():
            st, _ = _docker_request(
                "POST", f"/networks/{net_name}/connect", body={"Container": new_cid, "EndpointConfig": endpoint}
            )
            if st not in (200, 201, 204):
                raise _UpdateFailed(f"could not connect network {net_name}")

        if not app.start_trial():
            raise _UpdateFailed("the new version did not start")
        healthy, why = _wait_until_healthy(new_cid, ok_dwell)
        if not healthy:
            raise _UpdateFailed(why)
        # Older images may report ok without checking the shared socket. Verify
        # the app side too before removing either rollback container.
        if app.uses_proxy and _probe_status(new_cid, _CLIENT_PROBE) != "ok":
            raise _UpdateFailed("the new version's kiboto-docker container did not start")
    except Exception as exc:
        logger.exception("[SelfUpdater Helper] Replacement failed, restoring the previous version.")
        reason = str(exc) if isinstance(exc, _UpdateFailed) else "the new version did not start"
        try:
            _rollback_container(
                app, snapshot if restore_from or app.attempted_start else None, data_dir, box, introduced
            )
        except Exception as error:
            logger.exception("[SelfUpdater Helper] Rollback failed. Keeping the snapshots.")
            detail = str(error) if isinstance(error, _UpdateFailed) else "could not restore the previous version"
            failure = f"{reason}; rollback failed: {detail}"
            if _data_identity(data_dir) == identity:
                write_update_result(data_dir, "not_applied", failure, to_image=image, rollback_failed=True)
        else:
            write_update_result(
                data_dir, "rolled_back" if app.renamed else "not_applied", _with_sign_ins(reason), to_image=image
            )
        sys.exit(1)

    logger.info("[SelfUpdater Helper] '%s' is %s. Removing the rollback container...", target, why)
    for swap in (app, box):
        if swap.renamed:
            _change("DELETE", f"/containers/{swap.original}?v=false")
    if snapshot and old_image_ref and data_dir:
        _protect_rollback_image(old_image_ref, _container_build(inspect_data, ""), data_dir)
    write_update_result(data_dir, "reverted" if restore_from else "updated", _with_sign_ins(why), to_image=image)
    logger.info("[SelfUpdater Helper] OTA update complete for '%s'.", target)


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description="Kiboto Ephemeral Self-Updater Helper")
    parser.add_argument("--apply", action="store_true", help="Execute container recreate sequence")
    parser.add_argument("--target", default="kiboto", help="Target container name")
    parser.add_argument("--image", default="ghcr.io/fr0styx/kiboto:latest", help="Target Docker image")
    parser.add_argument("--delay", type=float, default=2.5, help="Delay seconds before stopping caller")
    parser.add_argument("--data-dir", default=None, help="Target's data folder mounted into the helper")
    parser.add_argument("--restore-from", default=None, help="Snapshot to restore before starting (revert)")
    parser.add_argument(
        "--ok-dwell",
        type=float,
        default=None,
        help=f"Seconds the new version must report ok (default {APP_OK_DWELL_SECS}, at least {MIN_OK_DWELL_SECS}); "
        "the updater never passes it, the CI update test does",
    )
    args = parser.parse_args(argv)

    if args.apply:
        apply_update_from_helper(
            args.target,
            args.image,
            args.delay,
            data_dir=args.data_dir,
            restore_from=args.restore_from,
            ok_dwell=args.ok_dwell,
        )
    else:
        print("Self-updater helper invoked without --apply. Exiting.")


if __name__ == "__main__":
    main()


def last_update_result(data_dir: str) -> dict[str, Any] | None:
    from backend.fsutil import read_json

    data = read_json(os.path.join(data_dir, RESULT_FILE), None)
    return data if isinstance(data, dict) and data.get("result") else None


def report_last_update_result(data_dir: str) -> dict[str, Any] | None:
    """Once after an update: an event for every result, and a notification when the update did
    not take (OPS-7). Returns the result that was reported, if any."""
    data = last_update_result(data_dir)
    if not data or data.get("reported"):
        return None
    from backend.fsutil import atomic_write_json
    from backend.state import add_event, event_text

    target = str(data.get("to_image") or "the new version")
    reason = str(data.get("reason") or "")
    if data["result"] in ("rolled_back", "not_applied"):
        title = "Update rolled back" if data["result"] == "rolled_back" else "Update not applied"
        if data.get("rollback_failed"):
            # The long event text promises that the previous version is running.
            target, reason = f"{target}: {reason}", ""
        message = f"{target}: {reason}. The previous version is running." if reason else f"{target}."
        rb = data["result"] == "rolled_back"
        details = (
            event_text("update_rolled_back" if rb else "update_not_applied", target=target, reason=reason_words(reason))
            if reason
            else event_text("update_rolled_back_short" if rb else "update_not_applied_short", target=target)
        )
        add_event("error", title, message, details)
        try:
            from backend.services.notifications import send_notification

            send_notification(
                title,
                message,
                level="warning",
                event_type="system_update",
                dedup_key=f"update-{data.get('at')}",
                record=False,
                entry={"level": "error", "details": details},
                text=details,
            )
        except Exception as e:
            logger.warning(f"[SelfUpdater] Could not send the update notification: {e}")
    else:
        done = data["result"] == "updated"
        name = "update_done" if done else "update_reverted"
        add_event(
            "info",
            "Update complete" if done else "Reverted",
            f"Now running {target}.",
            event_text(name, version=target),
        )
    data["reported"] = True
    atomic_write_json(os.path.join(data_dir, RESULT_FILE), data)
    return data
