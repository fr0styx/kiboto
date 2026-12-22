"""An update held back by running light machines.

Kiboto Companion is not replaced while a light machine runs: the light machines live in its data
folder and would be cut off (lxc_update.handoff, and the updater's own last look before it stops
Kiboto, self_updater._check_guests). Kiboto OS updates beside them, so nothing is held there.

Such a hold is said, not only logged: Settings › Updates names the running machines (GET
/api/system/updates, `held_by`) with "Stop them and update"; the daily check, and an update the
updater left alone for that reason, send one notification for each held version (never again at the
next check). Stopping them is the same clean shut-down as Stop in Machines; the machines set to start
with Kiboto start again when the new version starts (lxc_machines.autostart), or at once when the
update could not begin."""

from __future__ import annotations

import os
from typing import Any

from backend.config import DATA_DIR, logger

# what the updater writes when it found a light machine running (self_updater._REASONS, lxc_stop)
UPDATER_SAID = "could not confirm that all light machines are off"


def running() -> list[str]:
    """The light machines that hold an update here, by name ([] on Kiboto OS, or when none runs).
    A machine whose state can't be read is counted: the updater would not go on either."""
    from backend.services import lxc_host

    if not lxc_host.companion():
        return []
    try:
        saved = lxc_host.companion_records()
    except (OSError, ValueError) as e:  # DiskSafety: the folder is a link; the update says so itself
        logger.warning("[Update] The light machines could not be read: %s", e)
        return []
    names = [str(rec["spec"]["name"]) for rec in saved]
    return sorted(n for n in names if lxc_host.state_of(n) != "stopped")


def note(version: str, names: list[str]) -> bool:
    """Once for each held version: a line in the log and a notification naming the machines. True
    when it was said now (False: said already, or nothing holds it)."""
    from backend.services import update_watch

    if not version or not names or not update_watch.mark_held(version):
        return False
    listed = ", ".join(names)
    logger.warning("[Update] Kiboto %s waits: light machines are running (%s).", version, listed)
    from backend.services.notifications import send_notification

    send_notification(
        title="A Kiboto update is waiting",
        message=(
            f"Kiboto {version} waits while these light machines run: {listed}. "
            "Open Settings, then Updates, to stop them and update."
        ),
        level="warning",
        event_type="update",
        dedup_key=f"kiboto-update-held-{version}",
        text={
            "title_key": "alert.update_held.title",
            "msg_key": "alert.update_held.msg",  # gitleaks:allow (a text key)
            "params": {"version": version, "names": listed},
        },
    )
    return True


def from_updater(data_dir: str = DATA_DIR) -> bool:
    """The updater left Kiboto alone because a light machine ran (an update started here, or by a
    deploy from outside): Kiboto kept running, so nothing else reports it. Said once, as note() says
    a held version, and marked reported so the next start does not say it again."""
    from backend.fsutil import atomic_write_json
    from backend.services import self_updater

    data = self_updater.last_update_result(data_dir)
    if not data or data.get("reported") or data.get("result") != "not_applied":
        return False
    if str(data.get("reason") or "") != UPDATER_SAID:
        return False
    names = running()
    if not names:  # stopped since: the update was not applied, said as any such update is
        return bool(self_updater.report_last_update_result(data_dir))
    image = str(data.get("to_image") or "")
    version = image.rsplit(":", 1)[-1] if ":" in image.rsplit("/", 1)[-1] else image
    said = note(version or "the new version", names)
    data["reported"] = True
    atomic_write_json(os.path.join(data_dir, self_updater.RESULT_FILE), data)
    return said


def stop_for_update() -> list[str]:
    """Shuts the running light machines down the way Stop in Machines does (their terminals end, each
    gets its own shut-down time). The names stopped; a machine that does not stop is named in the
    refusal, and the ones that did stop and start with Kiboto are started again."""
    from backend.services import lxc_host, lxc_machines
    from backend.services.lxc_rules import DiskSafety

    stopped: list[str] = []
    for name in running():
        try:
            lxc_machines.stop(name, False)
        except (OSError, ValueError, RuntimeError, LookupError) as e:
            logger.warning("[Update] %s did not shut down for the update: %s", name, e)
        if lxc_host.state_of(name) != "stopped":
            start_again(stopped)
            raise DiskSafety(
                f"Shut down {name} in Machines and check that it is off before updating Kiboto.",
                "lxc_off_first",
                name=name,
            )
        stopped.append(name)
    if stopped:
        logger.info("[Update] Light machines shut down for the update: %s", ", ".join(stopped))
    return stopped


def start_again(names: list[str]) -> list[str]:
    """Of the machines stopped for an update that did not begin, those set to start with Kiboto start
    again now (the new version would have started them). Never raises; the names started."""
    from backend.services import lxc_machines

    if not names:
        return []
    try:
        due = {c["name"] for c in lxc_machines.containers() if c.get("autostart")}
    except (OSError, ValueError, RuntimeError, LookupError) as e:
        logger.warning("[Update] The light machines to start again could not be read: %s", e)
        return []
    started = []
    for name in (n for n in names if n in due):
        try:
            lxc_machines.start(name)
            started.append(name)
        except (OSError, ValueError, RuntimeError, LookupError) as e:
            logger.warning("[Update] %s did not start again: %s", name, e)
    return started


def held(offer: dict[str, Any]) -> dict[str, Any]:
    """An update check's answer with the machines that hold it (`held_by`, only when one is offered)."""
    if not offer.get("update_available"):
        return offer
    return {**offer, "held_by": running()}
