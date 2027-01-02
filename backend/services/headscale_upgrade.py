"""The pinned upgrade of Kiboto's own Headscale server, with its way back (ADR 0029 H5).

Each Kiboto release pins one Headscale image by its digest (headscale_server). When a release moves
the pin, the server keeps running the version it has: nothing changes until an administrator taps
Update (after an admin's password on Kiboto OS, as for turning it on), or turns it on again. Then:

1. the new version is checked before anything stops: its image is downloaded by its digest and must
   be exactly the pinned one, and Kiboto's settings for its minor version pass their own check;
2. the old one is kept: the server is stopped, its state copied and sealed (headscale_copy: the copy
   the next settings backup carries, and one of its own from before the upgrade), and its container
   renamed, not removed;
3. the new container is made from the same request as turning it on, and started;
4. it must answer within READY_SECS and say the pinned version. When it does not, it goes back by
   itself: the new container removed, the copy put back (a newer Headscale may already have changed
   its database), the old container named again and started. The page says why: the container's exit
   code and its last error line, with anything like a key taken out.

When the new one answers, the old container is removed; its image stays until Docker's own clean-up.
Both outcomes are in the security log."""

from __future__ import annotations

import os
import re
import time
from typing import Any

from backend import secret_box
from backend.config import logger
from backend.services import headscale_api, headscale_config, headscale_copy, headscale_server, headscale_state
from backend.services.headscale_server import HeadscaleError

CONTAINER = headscale_api.CONTAINER
PREVIOUS = f"{CONTAINER}-previous"  # the old container while the new one starts
BEFORE = "before-upgrade.sealed"  # the copy from just before the last upgrade (beside copy.sealed)
READY_SECS = 90.0
BACK_SECS = 60.0
POLL_SECS = 2.0
VERSION_ATTEMPTS = 3
_SAID_VERSION = re.compile(r"^(?:headscale version[ :]+)?v?(\d+\.\d+\.\d+)(?=\s|$)", re.I | re.M)
# a log line never brings a key along: node, machine and auth keys, and any long opaque run of characters
_KEYISH = re.compile(r"(?:nodekey|mkey|privkey|discokey|nlpub|tskey)[:-][A-Za-z0-9_-]*|[A-Za-z0-9+/=_-]{32,}")
_PROBLEM = re.compile(r"\b(FTL|ERR|fatal|panic|error)\b", re.I)

clock = time.monotonic
sleep = time.sleep


def turn_on(
    reauth: Any = None, staging: bool = False, now: float | None = None, actor: str = "", ip: str = "", **acme: Any
):
    """Turning the server on, through the pinned upgrade when its container is of another version."""

    def swap_here(body: dict[str, Any], params: headscale_config.Params) -> None:
        _swap(body, params, time.time(), actor, ip)

    return headscale_server.turn_on(reauth, staging=staging, now=now, swap=swap_here, **acme)


def upgrade(reauth: Any = None, now: float | None = None, actor: str = "", ip: str = "", **acme: Any):
    """Update: the server moves to the version this Kiboto pins (see the module's text)."""
    st = headscale_state.state()
    c = headscale_server.container()
    if not st["enabled"]:
        raise HeadscaleError("Turn the server on first.", "headscale_off")
    if not c["exists"] or c["image"] == headscale_server.IMAGE:
        raise HeadscaleError("The server already runs the version this Kiboto brings.", "up_to_date")
    return turn_on(reauth, staging=bool(st["staging"]), now=now, actor=actor, ip=ip, **acme)


def _audit(event: str, actor: str, ip: str, **details: Any) -> None:
    from backend.users_db import log_security_event

    try:
        log_security_event(event, "success", actor_username=actor or None, actor_ip=ip or None, details=details)
    except (OSError, ValueError, RuntimeError) as e:  # the outcome is on the page and in the journal anyway
        logger.warning("[Headscale] the security log missed %s: %s", event, e)


# ------------------------------------------------------------------------------------------ docker
def _call(method: str, path: str) -> int:
    return headscale_copy.docker(method, path)[0]


def _rename(name: str, to: str) -> bool:
    return _call("POST", f"/containers/{name}/rename?name={to}") in (200, 204)


def _remove(name: str) -> bool:
    _call("POST", f"/containers/{name}/stop?t=10")
    return _call("DELETE", f"/containers/{name}?force=true") in (204, 404)


def _scrubbed(line: str) -> str:
    return " ".join(_KEYISH.sub("…", line).split())[:240]


def last_problem() -> str:
    """The container's last error line (or its last line), with anything like a key taken out."""
    from backend.docker_client import DockerError, raw_request
    from backend.services.app_after_start import demux

    try:
        st, raw = raw_request("GET", f"/containers/{CONTAINER}/logs?stdout=1&stderr=1&tail=40", timeout=10.0)
    except DockerError:
        return ""
    if st != 200:
        return ""
    lines = [ln for ln in demux(raw).splitlines() if ln.strip()]
    found = [ln for ln in lines if _PROBLEM.search(ln)]
    return _scrubbed((found or lines or [""])[-1])


def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _why_stopped() -> str:
    st, info = headscale_copy.docker("GET", f"/containers/{CONTAINER}/json")
    state = _obj(_obj(info).get("State")) if st == 200 else {}
    code = state.get("ExitCode")
    said = last_problem() or _scrubbed(str(state.get("Error") or ""))
    head = f"It stopped (exit code {code})" if isinstance(code, int) else "It stopped"
    return f"{head}: {said}" if said else f"{head}."


def _reported_version() -> str:
    from backend.docker_client import execute_in_container

    res = execute_in_container(CONTAINER, ["headscale", "version"])
    if not res.get("success") or res.get("exit_code") != 0:
        return ""
    m = _SAID_VERSION.search(str(res.get("output") or ""))
    return m.group(1) if m else ""


def _answers(within: float, expected: str = "") -> str:
    """Health and version share one deadline. The restored server only has to answer."""
    from backend.docker_client import verified_probes

    adapter = headscale_api.adapter(headscale_server.MINOR)
    until = clock() + within
    attempts = 0
    with verified_probes(lambda: until - clock()):
        while clock() < until:
            running = headscale_copy.container_info()["running"]
            if clock() >= until:
                break
            if not running:
                return _why_stopped()
            healthy = adapter.ping()
            if clock() >= until:
                break
            if healthy:
                if not expected:
                    return ""
                attempts += 1
                version = _reported_version()
                if clock() >= until:
                    break
                if version == expected:
                    return ""
                if version:
                    return f"It says it is version {version}, not {expected}."
                if attempts >= VERSION_ATTEMPTS:
                    break
            remaining = until - clock()
            if remaining > 0:
                sleep(min(POLL_SECS, remaining))
    if attempts:
        return f"It answered, but Kiboto could not confirm version {expected} in time."
    return f"It did not answer within {int(within)} seconds."


def _start_and_check() -> str:
    if _call("POST", f"/containers/{CONTAINER}/start") not in (204, 304):
        return _why_stopped()
    return _answers(READY_SECS, headscale_server.VERSION)


# -------------------------------------------------------------------------------------------- swap
def _check_new(params: headscale_config.Params) -> None:
    """Before anything stops: the image is the pinned one, and the settings for it pass their check."""
    try:
        headscale_config.render(headscale_server.MINOR, params)
    except headscale_config.ConfigRefused as e:
        raise HeadscaleError(
            f"Kiboto's settings for Headscale {headscale_server.VERSION} were refused: {e}", "bad_config"
        ) from None
    headscale_server.pull_image()
    st, info = headscale_copy.docker("GET", f"/images/{headscale_server.IMAGE}/json")
    digests = info.get("RepoDigests") if st == 200 and isinstance(info, dict) else None
    if not isinstance(digests, list) or headscale_server.IMAGE not in digests:
        raise HeadscaleError(
            "The downloaded server is not the one this Kiboto pins, so nothing was changed.", "not_pinned"
        )


def _keep_old(old: dict[str, Any], now: float) -> dict[str, bytes]:
    """The old server stopped, its state copied and sealed twice, its container renamed."""
    if old["running"] and not headscale_copy.stop():
        raise HeadscaleError("The server could not be stopped for its update.", "stop_failed")
    try:
        kept = headscale_copy.gather(True)
        headscale_copy.seal(kept, old["version"], now)
        headscale_copy.seal(kept, old["version"], now, path=os.path.join(headscale_state.HOME, BEFORE))
        headscale_state.update(copy_at=now, copy_error="")
    except (headscale_copy.CopyError, OSError, ValueError, secret_box.SecretBoxError) as e:
        if old["running"]:
            headscale_copy.start()
        raise HeadscaleError(
            f"No copy of the server could be kept, so it was not updated: {e}", "copy_failed"
        ) from None
    _remove(PREVIOUS)  # one left from an update that was cut off
    if not _rename(CONTAINER, PREVIOUS):
        if old["running"]:
            headscale_copy.start()
        raise HeadscaleError("The server's container could not be set aside, so it was not updated.", "rename_failed")
    return kept


def _swap(body: dict[str, Any], params: headscale_config.Params, now: float, actor: str, ip: str) -> None:
    """Called under the lifecycle lock held by headscale_server.turn_on."""
    _check_new(params)
    try:
        old = headscale_copy.container_info(require_state=True)
    except headscale_copy.CopyError as e:
        raise HeadscaleError(str(e), "inspect_failed") from None
    kept = _keep_old(old, now)
    try:
        headscale_server.write_files(params)
        headscale_server.create_container(body)
        why = _start_and_check()
    except HeadscaleError as e:
        why = str(e)
    except (OSError, ValueError) as e:
        why = f"Its settings could not be written ({e})."
    was = old["version"] or "the version before"
    if not why:
        _remove(PREVIOUS)
        headscale_state.update(
            upgrade={"from": old["version"], "to": headscale_server.VERSION, "at": now, "error": "", "back": False}
        )
        logger.info("[Headscale] updated from %s to %s", was, headscale_server.VERSION)
        _audit("headscale.upgraded", actor, ip, version=headscale_server.VERSION, before=old["version"])
        return
    back = _go_back(kept, old)
    headscale_state.update(
        upgrade={"from": old["version"], "to": headscale_server.VERSION, "at": now, "error": why, "back": back}
    )
    _audit("headscale.upgrade_failed", actor, ip, version=headscale_server.VERSION, before=old["version"], back=back)
    if back:
        msg = f"Headscale {headscale_server.VERSION} did not start, so the server went back to {was}. {why}"
        logger.warning("[Headscale] %s", msg)
        raise HeadscaleError(msg, "upgrade_failed")
    msg = f"Headscale {headscale_server.VERSION} did not start ({why}), and going back to {was} did not work either."
    logger.error("[Headscale] %s", msg)
    headscale_state.update(last_error=msg)
    raise HeadscaleError(msg, "upgrade_back_failed")


def _go_back(kept: dict[str, bytes], old: dict[str, Any]) -> bool:
    """The new container out, the copy and the old container back, started if it ran. True when the
    old server answers again (or did not run before)."""
    # put_back empties the database directory. Require Docker to confirm the
    # name is absent even after a successful delete. A failed probe is not proof.
    if not _remove(CONTAINER) or _call("GET", f"/containers/{CONTAINER}/json") != 404:
        logger.error("[Headscale] removal unconfirmed, leaving the database and recovery copy untouched")
        return False
    try:
        headscale_copy.put_back(kept)
    except (headscale_copy.CopyError, OSError) as e:
        logger.error("[Headscale] the copy from before the update could not be put back: %s", e)
        return False
    if not _rename(PREVIOUS, CONTAINER):
        logger.error("[Headscale] the old server's container could not be named again")
        return False
    if not old["running"]:
        return True
    if not headscale_copy.start():
        return False
    return _answers(BACK_SECS) == ""
