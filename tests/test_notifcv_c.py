"""Notification Center part 3 (notifcv-c): each of Files' kinds has its own bell tick, and it starts
with the Files row's ticks (a one-time step at start, safe to run again)."""

import pytest

from backend.services import notif_prefs
from backend.users_db import create_user, get_user_by_username, update_user_profile

PASSWORD = "GoodPass123!"


@pytest.fixture
def people(monkeypatch, tmp_path):
    monkeypatch.setattr(notif_prefs, "KIND_BELL_MARKER", str(tmp_path / "kind_bells.json"))
    made = []

    def make(name, prefs=None):
        user = get_user_by_username(name) or create_user(name, name.title(), PASSWORD, role_id="share_user")
        update_user_profile(user["id"], preferences=prefs or {})
        made.append(user["id"])
        return get_user_by_username(name)

    yield make
    for uid in made:
        update_user_profile(uid, preferences={})


def _notif(name):
    return get_user_by_username(name)["preferences"].get("notif")


def test_a_kinds_own_bell_tick_wins_over_the_files_row():
    prefs = {"apps": {"files": {"bell": True}}, "kinds": {"files_shared": {"bell": False}}}
    assert not notif_prefs.channel_on(prefs, "files", "bell", "files_shared")
    assert notif_prefs.channel_on(prefs, "files", "bell", "files_upload")  # follows the Files row
    off = {"apps": {"files": {"bell": False}}, "kinds": {"files_upload": {"bell": True}}}
    assert notif_prefs.channel_on(off, "files", "bell", "files_upload")
    assert not notif_prefs.channel_on(off, "files", "bell", "files_shared")


def test_each_kind_starts_with_the_files_rows_ticks_and_the_step_is_safe_to_run_again(people):
    people("nc_k1", {"notif": {"apps": {"files": {"bell": False, "phone": False, "email": True}}}})
    people(
        "nc_k2",
        {
            "notif": {
                "apps": {"files": {"bell": False, "phone": True, "email": False}},
                "kinds": {"files_upload": {"bell": True, "phone": False, "email": False}},
            }
        },
    )
    people("nc_k3", {"notif": {"apps": {"signins": {"email": True}}, "seeded": True}})
    people("nc_k4", {"notif": {"summary": "daily", "apps": {"calendar": {"phone": False}}}, "files": {"view": "grid"}})
    assert notif_prefs.migrate_kind_bells() >= 2
    row = {"bell": False, "phone": False, "email": True}
    assert _notif("nc_k1")["kinds"] == {"files_shared": row, "files_upload": row}
    k2 = _notif("nc_k2")["kinds"]
    assert k2["files_upload"] == {"bell": True, "phone": False, "email": False}  # the person's own stays
    assert k2["files_shared"] == {"bell": False, "phone": True, "email": False}
    assert "kinds" not in _notif("nc_k3") and "kinds" not in _notif("nc_k4")
    before = {n: get_user_by_username(n)["preferences"] for n in ("nc_k1", "nc_k2", "nc_k3", "nc_k4")}
    assert notif_prefs.migrate_kind_bells() == 0  # safe to run again
    assert {n: get_user_by_username(n)["preferences"] for n in before} == before


def test_the_step_runs_once_per_install(people):
    people("nc_k5", {"notif": {"apps": {"files": {"bell": False}}}})
    assert notif_prefs.migrate_kind_bells_once() >= 1
    assert _notif("nc_k5")["kinds"]["files_shared"]["bell"] is False
    people("nc_k5", {"notif": {"apps": {"files": {"bell": False}}}})
    assert notif_prefs.migrate_kind_bells_once() == 0  # the marker says it ran
    assert "kinds" not in _notif("nc_k5")
