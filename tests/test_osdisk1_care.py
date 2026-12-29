"""osdisk-1: the System disk page's routes, and the clean-up that runs by itself: when it waits, when
it rests, and the one note it leaves."""

from __future__ import annotations

import secrets

import pytest

from backend import door, event_store, i18n, machine_key
from backend.services import drive_burn_in, drive_check, notifications, scheduler
from backend.services import system_disk_care as care
from backend.services import system_disk_clean as sdc
from backend.users_db import create_user

NOW = 1_800_000_000.0
DAY = 86400


def _result(before=86.0, after=79.0, freed=6_100_000_000, gone=("packages", "logs")):
    items = [{"id": k, "count": int(k in gone), "bytes": 0} for k in ("packages", "logs", "versions")]
    return {"waits": "", "items": items, "bytes": freed, "about": False, "before": before, "after": after}


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A Kiboto OS machine: how full it is, what a clean-up answers, what was cleaned and told."""
    is_ = {"pct": 86.0, "result": _result(), "jobs": [], "cleaned": 0, "told": []}

    def via(op, _here, **args):
        assert args == {}
        if op == "system_disk.clean":
            is_["cleaned"] += 1
            return is_["result"]
        return {"disk": {}, "waits": "", "items": [], "bytes": 0, "about": False}

    class Jobs:
        @staticmethod
        def list(everyone=False):
            return {"active": is_["jobs"] if everyone else []}

    from backend.services import jobs

    monkeypatch.setattr(care, "STATE_FILE", str(tmp_path / "system_disk.json"))
    monkeypatch.setattr(care, "_UNSAVED", {})
    monkeypatch.setattr(care.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(care.boot_environments, "detect_root_layout", dict)
    monkeypatch.setattr(sdc, "fill", lambda *_a: {"pct": is_["pct"]})
    monkeypatch.setattr(sdc, "RESULT", str(tmp_path / "result.json"))
    monkeypatch.setattr(door, "via", via)
    monkeypatch.setattr(jobs, "job_manager", Jobs)
    monkeypatch.setattr(drive_check, "active", dict)
    monkeypatch.setattr(drive_burn_in, "running_count", lambda: 0)
    monkeypatch.setattr(notifications, "send_notification", lambda *a, **k: is_["told"].append((a, k)))
    return is_


def test_it_cleans_from_85_percent_and_says_so_once(box):
    box["pct"] = 84.9
    assert care.tick(NOW) == "" and box["cleaned"] == 0
    box["pct"] = 85.0
    assert care.tick(NOW) == "cleaned" and box["cleaned"] == 1
    (title, message), more = box["told"][0]
    assert title == "The system disk was cleaned up"
    assert message == "It was 86 % full. 6.1 GB came free: update packages and old system logs. Now it is 79 % full."
    assert more["url"] == "/#/settings/system/disk" and more["level"] == "info"
    assert care.tick(NOW + 600) == "" and box["cleaned"] == 1  # it rests


def test_a_disk_that_stays_full_is_told_about_once_a_week(box):
    box["pct"], box["result"] = 92.0, _result(92.4, 92.0, 600_000_000)
    assert care.tick(NOW) == "full"
    assert care.tick(NOW + 6 * DAY) == ""
    box["result"] = _result(92.0, 92.0, 0, ())
    assert care.tick(NOW + 7 * DAY) == "full"
    first, second = box["told"]
    assert first[0][0] == second[0][0] == "The system disk is still 92 % full" and first[1]["level"] == "warning"
    assert first[0][1].endswith("old system logs. That was all Kiboto may remove by itself.")
    assert second[0][1] == "There was nothing left that Kiboto may remove by itself."


def test_it_starts_again_once_the_disk_was_under_80_percent(box):
    assert care.tick(NOW) == "cleaned"
    box["pct"] = 81.0
    care.tick(NOW + 600)
    box["pct"] = 86.0
    assert care.tick(NOW + 1200) == ""
    box["pct"] = 79.0
    care.tick(NOW + 1800)
    box["pct"] = 86.0
    assert care.tick(NOW + 2400) == "cleaned" and box["cleaned"] == 2


@pytest.mark.parametrize("kind,waits", [("backup", True), ("transfer", True), ("ai_index", False), ("faces", False)])
def test_it_waits_for_a_running_job_but_not_for_days_of_quiet_work(box, kind, waits):
    box["jobs"] = [{"kind": kind}]
    assert (care.tick(NOW) == "") is waits
    box["jobs"] = []
    care.tick(NOW + 600)
    assert box["cleaned"] == 1  # waiting is not resting


def test_it_waits_for_a_drive_check(box, monkeypatch):
    monkeypatch.setattr(drive_burn_in, "running_count", lambda: 1)
    assert care.tick(NOW) == "" and box["cleaned"] == 0


def test_an_update_at_work_is_no_clean_up(box):
    box["result"] = {"waits": "debian"}
    assert care.tick(NOW) == "" and not box["told"] and "last" not in care.state()
    box["result"] = _result()
    assert care.tick(NOW + 600) == "cleaned"


def test_switched_off_or_not_kiboto_os_it_does_nothing(box, monkeypatch):
    care.set_by_itself(False)
    assert care.tick(NOW) == "" and box["cleaned"] == 0
    care.set_by_itself(True)
    monkeypatch.setattr(care.runtime, "managed_host", lambda: False)
    assert care.tick(NOW) == "" and box["cleaned"] == 0


def test_a_disk_that_takes_nothing_does_not_make_it_repeat(box, monkeypatch):
    def full(*_a, **_k):
        raise OSError(28, "No space left on device")

    box["pct"], box["result"] = 100.0, _result(100.0, 99.0, 1)
    with monkeypatch.context() as m:
        m.setattr(care, "atomic_write_json", full)
        assert care.tick(NOW) == "full" and care.tick(NOW + 600) == ""
        assert care.state()["last"]["by_itself"] is True
    care.set_by_itself(True)  # the next save writes what was only remembered
    assert care.read_json(care.STATE_FILE, {})["alone_at"] == int(NOW) and not care._UNSAVED


def test_after_a_restart_roots_own_note_keeps_it_resting(box, monkeypatch):
    monkeypatch.setattr(sdc, "last_result", lambda: {"at": NOW - DAY, "after": 95.0})
    box["pct"] = 95.0
    assert care.tick(NOW) == "" and box["cleaned"] == 0
    box["pct"] = 70.0
    care.tick(NOW)
    box["pct"] = 90.0
    assert care.tick(NOW + 600) == "cleaned"


def test_repeats_are_one_kind_with_figures_only_and_lead_to_the_page(box):
    care.tick(NOW)
    text = box["told"][0][1]["text"]
    assert event_store.kind_of(text) == "system_disk_cleaned"
    assert event_store.link_of("system_disk_cleaned") == event_store.link_of("system_disk_full") == "machine/disk"
    # names the bell treats as readings: a month later the same note is the same card
    assert set(text["params"]) <= {"used", "freed", "pct", "value"}


@pytest.mark.parametrize("lang", ["en", "de", "es", "fr", "zh"])
@pytest.mark.parametrize("gone", [("packages",), ("logs", "versions"), ("packages", "logs", "versions"), ()])
def test_both_notes_read_whole_in_every_language(box, lang, gone):
    for after in (79.0, 92.0):
        box["told"].clear()
        if not care._tell(_result(93.0, after, 1_500_000_000, gone)):
            assert not gone and after < care.FULL_PCT  # nothing removed, and no longer full: no note
            continue
        (title, message), more = box["told"][0]
        text = more["text"]
        said = [i18n.text(text[k], "", text["params"], lang) for k in ("title_key", "msg_key")]
        assert all(said) and "{" not in "".join(said) and "alert." not in "".join(said)
        if lang == "en":
            assert said == [title, message]


def test_the_scheduler_looks_every_ten_minutes_on_kiboto_os_only(monkeypatch):
    ran = []
    monkeypatch.setattr(scheduler, "SYSTEM_DISK", {"at": 0.0})
    monkeypatch.setattr(scheduler, "on_its_own", lambda name, fn: ran.append(name))
    monkeypatch.setattr(scheduler, "_managed_host", lambda: False)
    scheduler._maybe_clean_system_disk(10_000.0)
    assert ran == []
    monkeypatch.setattr(scheduler, "_managed_host", lambda: True)
    for at in (10_000.0, 10_300.0, 10_601.0):
        scheduler._maybe_clean_system_disk(at)
    assert ran == ["system disk", "system disk"]


# --- the routes -----------------------------------------------------------------------------------
URL = "/api/system/disk"


def test_the_page_and_the_switch(box, client, auth_headers, monkeypatch):
    monkeypatch.setattr(machine_key, "active", lambda: False)
    assert client.get(URL, headers=auth_headers).status_code == 404  # not a Kiboto OS machine
    monkeypatch.setattr(machine_key, "active", lambda: True)
    monkeypatch.setattr(care, "drive", lambda: None)
    r = client.get(URL, headers=auth_headers)
    assert r.status_code == 200 and r.json()["by_itself"] is True and r.json()["last"] is None
    assert client.put(f"{URL}/by-itself", json={"on": False}, headers=auth_headers).json() == {"by_itself": False}
    assert client.get(URL, headers=auth_headers).json()["by_itself"] is False
    client.cookies.clear()
    assert client.get(URL).status_code == 401


@pytest.mark.real_confirmations
def test_a_clean_up_is_confirmed_first_and_one_at_a_time(box, client, auth_headers, monkeypatch):
    monkeypatch.setattr(machine_key, "active", lambda: True)
    r = client.post(f"{URL}/clean", headers=auth_headers)
    assert r.status_code == 428 and r.json()["action"] == "system.disk_clean" and box["cleaned"] == 0
    from backend.api import system_disk

    monkeypatch.setattr(system_disk, "confirm_or_raise", lambda *_a: None)
    r = client.post(f"{URL}/clean", headers=auth_headers)
    assert r.status_code == 200 and r.json()["bytes"] == 6_100_000_000
    assert care.state()["last"]["by_itself"] is False
    with care._ONE:
        assert client.post(f"{URL}/clean", headers=auth_headers).status_code == 409


def test_someone_who_is_not_an_administrator_gets_nothing(box, client, monkeypatch):
    monkeypatch.setattr(machine_key, "active", lambda: True)
    name = f"disk{secrets.token_hex(3)}"
    create_user(name, name, "GoodPass123!", role_id="share_user")
    r = client.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"})
    theirs = {"Authorization": f"Bearer {r.json()['token']}"}
    for call in (client.get(URL, headers=theirs), client.post(f"{URL}/clean", headers=theirs)):
        assert call.status_code == 403


def test_the_scheduler_asks_every_ten_minutes_on_kiboto_os_only(monkeypatch):
    from backend.services import scheduler

    ran, os_too = [], [False]
    monkeypatch.setitem(scheduler.SYSTEM_DISK, "at", 0.0)
    monkeypatch.setattr(scheduler, "_managed_host", lambda: os_too[0])
    monkeypatch.setattr(scheduler, "on_its_own", lambda _name, fn, *a: fn(*a))
    monkeypatch.setattr(care, "tick", lambda: ran.append(1))
    scheduler._maybe_clean_system_disk(NOW)
    assert ran == []
    os_too[0] = True
    for later in (0, 599, 601):
        scheduler._maybe_clean_system_disk(NOW + later)
    assert len(ran) == 2

    def fails():
        raise OSError("no room")

    monkeypatch.setattr(care, "tick", fails)
    scheduler._maybe_clean_system_disk(NOW + 1300)  # said in the log, and asked again later


def test_the_same_note_again_is_one_card(monkeypatch):
    """The figures and what went differ each time: the bell still shows one card with a count."""
    from backend import event_groups

    told = []
    monkeypatch.setattr(
        notifications,
        "send_notification",
        lambda title, message, level="info", text=None, **_kw: told.append({"level": level, "details": text}),
    )

    def note(after, freed, **counts):
        items = [{"id": k, "count": counts.get(k, 0)} for k in ("packages", "logs", "versions")]
        care._tell({"items": items, "bytes": freed * 1e9, "before": after + 3, "after": after})
        return event_groups.group_of(told[-1])

    cleaned = {note(80, 2, packages=9), note(82, 0.7, packages=1, logs=3), note(70, 5, versions=1)}
    full = {note(94, 1, packages=9), note(97, 0, packages=0), note(91, 0.2, logs=1)}
    assert len(told) == 6
    assert len(cleaned) == 1 and len(full) == 1 and cleaned != full
