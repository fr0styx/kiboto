"""App Center's household settings, gathered in one place (App Center → Settings → Household).

- The default for new versions of an app (`notify` "tell me only", `auto`, `off`): the "default"
  entry of docker_update_policies.json, which the daily look already honoured but nobody could
  set. A household that chose one keeps it; one that never did gets DEFAULT_POLICY.
- The hour of the daily look for new versions (`check_hour`, 0-23). None keeps the look every 24
  hours from the start, as before.
- Sign-ins to image registries (private images, Docker Hub's pull limit): app_registries, written
  and never read back.
- The choices other parts of Kiboto follow (app_center_prefs): the days an update can be undone,
  tidying up on removal, the scheduled cleanup of unused images, Ask to install, the household's
  news about apps, the grace time on power loss and the address range of Kiboto's networks.
- Where apps keep their data: Kiboto's own place (app_catalog.default_storage_root), shown; the pool
  picked for apps installed from now on and the shared folders an install offers are apps_new_place's
  (changed through their own routes, administrators only).
"""

from __future__ import annotations

import os
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, json_locked, read_json
from backend.services import app_center_prefs, app_registries

SETTINGS_FILE = os.path.join(DATA_DIR, "app_center.json")
POLICIES = ("notify", "auto", "off")
DEFAULT_POLICY = "notify"  # tell me only: nothing is installed by itself unless chosen


def _settings_path() -> str:
    return SETTINGS_FILE  # read at call time: tests point it elsewhere


def check_hour() -> int | None:
    """The hour of the daily look for new versions; None: every 24 hours from the start."""
    data = read_json(_settings_path(), {})
    hour = data.get("check_hour") if isinstance(data, dict) else None
    return hour if isinstance(hour, int) and not isinstance(hour, bool) and 0 <= hour <= 23 else None


def default_policy() -> tuple[str, bool]:
    """(the household's default for new versions, whether the household chose it)."""
    from backend.services.docker_updates import get_container_update_policies

    stored = get_container_update_policies().get("default")
    if stored in POLICIES:
        return str(stored), True
    return DEFAULT_POLICY, False


def _data_folder() -> str:
    from backend.services.app_catalog import default_storage_root

    try:
        return default_storage_root()
    except (OSError, ValueError, RuntimeError):
        return ""


def view() -> dict[str, Any]:
    from backend.services import apps_new_place

    policy, chosen = default_policy()
    prefs = app_center_prefs.read()
    return {
        "default_policy": policy,
        "default_chosen": chosen,
        "check_hour": check_hour(),
        "way_back_days": prefs["keep_days"],
        "data_folder": _data_folder(),
        "registries": app_registries.registries(),
        **prefs,
        **apps_new_place.view(),
    }


@json_locked(lambda *a, **k: _settings_path())
def _save_hour(hour: int | None) -> None:
    data = read_json(_settings_path(), {})
    data = data if isinstance(data, dict) else {}
    data["check_hour"] = hour
    atomic_write_json(_settings_path(), data)


def change(fields: dict[str, Any]) -> dict[str, Any]:
    """Saves the fields sent (default_policy, check_hour and app_center_prefs' choices); a field
    not sent stays as it is."""
    if "docker_range" in fields:
        from backend.services import docker_range

        fields = {**fields, "docker_range": docker_range.checked(str(fields["docker_range"] or ""))}
    prefs = app_center_prefs.checked({k: fields[k] for k in (*app_center_prefs.DEFAULTS, "alerts") if k in fields})
    if "default_policy" in fields:
        policy = str(fields["default_policy"] or "")
        if policy not in POLICIES:
            raise ValueError("The default must be notify, auto or off.")
        from backend.services.docker_updates import set_container_update_policy

        set_container_update_policy("default", policy)
    if "check_hour" in fields:
        hour = fields["check_hour"]
        if hour is not None and (not isinstance(hour, int) or isinstance(hour, bool) or not 0 <= hour <= 23):
            raise ValueError("The hour must be 0 to 23.")
        _save_hour(hour)
    if prefs:
        app_center_prefs.save(prefs)
    return view()


def daily_look_due(now: float, last: float, every: float) -> bool:
    """Whether the daily look for new versions is due: every `every` seconds from the start, or
    once a day in the chosen hour (local time)."""
    import time as _time

    hour = check_hour()
    if hour is None:
        return now - last >= every
    return now - last >= 3 * 3600 and _time.localtime(now).tm_hour == hour
