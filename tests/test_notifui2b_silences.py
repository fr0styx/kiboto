"""notifui-2b: a silence takes the card as it stood, not the worst there ever was; one made while the clock
ran ahead does not hold; a pool's alert about one drive says which drive."""

import json
import os
import time

import pytest

from backend import event_groups
from backend.hardware.pal.base import PoolMember, StoragePool
from backend.services import (
    drive_alerts,
    my_silences,
    notif_held,
    notifications,
    pool_alerts,
    silences,
    web_push,
)
from backend.state import Z_STATE
from backend.users_db import get_user_by_username
from tests.test_notifui2_silences import API, DAY, _login, _to, home  # noqa: F401
from tests.test_set13_event_store import log  # noqa: F401

with open(os.path.join(os.path.dirname(__file__), "silence_cases.json"), encoding="utf-8") as f:
    CASES = json.load(f)["cases"]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_server_and_the_page_decide_alike(case):
    now = 1_800_000_000
    at = now - case["made"]
    silence = {"at": at + 0.4, "until": 0, "rank": case["rank"], "week": case.get("week", False)}
    if "length" in case:
        silence["until"] = silence["at"] + case["length"]
    user = {"username": "x", "preferences": {"silenced": {"g": silence}}}
    reported = 0 if case["reported"] is None else now - case["reported"]
    mark = {"group": "g", "rank": event_groups.rank_of(case["level"]), "week": False, "reported": reported}
    assert silences.holds(user, mark, now) is case["silent"]


# ---- the card as it stood


def _verdict(level, verdict="now"):
    """What Drive Health says of one drive, as an alert of the household's."""
    text = {"kind": "drive_verdict", "params": {"dev": "sdc", "serial": "S1"}}
    return notifications.send_notification(f"Drive sdc: {verdict}", "x", level=level, event_type="smart", text=text)


def test_a_drive_that_got_better_was_silenced_as_that_and_worse_comes_through(home):  # noqa: F811
    _verdict("critical", "replace now")
    home.clock["t"] += 7200
    _verdict("error", "replace soon")
    group = Z_STATE.event_log[0]["group"]
    assert {e["group"] for e in Z_STATE.event_log} == {group}
    home.clock["t"] += 60
    made = my_silences.silence("ns_ida", group, "week")[group]
    assert made["rank"] == 2 and made["week"]
    # the old report is not back in the bell for being worse than that: it went with the card
    user = get_user_by_username("ns_ida")
    now = home.clock["t"]
    marks = [{**silences.mark_of(e), "reported": e["ts"]} for e in Z_STATE.event_log]
    assert [m["rank"] for m in marks] == [2, 3] and all(silences.holds(user, m, now) for m in marks)
    home.sent.clear()
    home.clock["t"] += DAY
    _verdict("error", "replace soon")
    assert _to(home, "ida") == []
    home.clock["t"] += 3600
    _verdict("critical", "replace now")
    assert _to(home, "ida") == ["push"]
    entry = Z_STATE.event_log[0]
    assert not silences.holds(user, {**silences.mark_of(entry), "reported": entry["ts"]}, home.clock["t"])


def test_what_was_only_noted_does_not_speak_for_the_card(home):  # noqa: F811
    """An entry the bell does not show (it asks for no look) can be the newest about the same thing."""
    text = {"kind": "copy", "params": {"name": "Photos"}}
    notifications.send_notification("Photos is slow", "x", level="warning", event_type="backup", text=text)
    group = Z_STATE.event_log[0]["group"]
    home.clock["t"] += 60
    notifications.send_notification("Photos went on", "x", level="info", event_type="backup", text=text)
    assert Z_STATE.event_log[0]["group"] == group and Z_STATE.event_log[0]["level"] != "warning"
    assert my_silences.silence("ns_ida", group, "day")[group]["rank"] == 1


def test_what_waits_since_before_the_silence_is_part_of_it(home, monkeypatch):  # noqa: F811
    until = home.clock["t"] + 4 * 3600
    home.person("ns_ida", notif={"apps": {"drives": {"phone": True}}, "summary": "each"})
    monkeypatch.setattr("backend.services.notif_prefs.decide", lambda *a: "hold")
    monkeypatch.setattr("backend.services.notif_prefs.release_at", lambda *a: until)
    _verdict("critical", "replace now")
    home.clock["t"] += 3600
    _verdict("error", "replace soon")
    home.clock["t"] += 60
    my_silences.silence("ns_ida", Z_STATE.event_log[0]["group"], "day")
    home.clock["t"] += 60
    _verdict("critical", "now, again")  # after it, and worse
    home.sent.clear()
    notif_held.flush(until + 1)
    assert [t for _way, who, t in home.sent if who == "ns_ida"] == ["Drive sdc: now, again"]
    assert "Alerts that waited for you: 3" in {t for _way, who, t in home.sent if who == "ns_jo"} | {
        t for _way, who, t in home.sent if who == "sam-phone"
    }


def test_a_retry_knows_when_it_was_reported(home, monkeypatch):  # noqa: F811
    home.cfg["enabled"] = False  # phones only
    monkeypatch.setattr(web_push, "send", lambda sub, msg, **kw: 503)
    monkeypatch.setattr(web_push.push_queue, "put", lambda *a: None)
    text = {"kind": "drive_verdict", "params": {"dev": "sdc"}}
    notifications.send_notification("now", "x", level="critical", event_type="smart", text=text)
    group = Z_STATE.event_log[0]["group"]
    home.clock["t"] += 20
    # it got better, and was silenced as that, before the push could go out
    notifications.send_notification("soon", "x", level="error", event_type="smart", text=text)
    home.clock["t"] += 20
    assert my_silences.silence("ns_ida", group, "day")[group]["rank"] == 2
    monkeypatch.setattr(web_push, "send", lambda sub, msg, **kw: home.sent.append(("push", sub["user"], "")) or 201)
    home.sent.clear()
    assert notifications.retry_outbox(home.clock["t"] + 120)["sent"]
    assert "ns_ida" not in {who for _w, who, _t in home.sent} and home.sent


# ---- the list


def test_a_full_list_says_so_apart(client, home, monkeypatch):  # noqa: F811
    home.person("ns_api")
    h = _login(client, "ns_api")
    monkeypatch.setattr(my_silences, "MOST", 1)
    assert client.put(f"{API}/signin.wrong", json={"span": "day"}, headers=h).status_code == 200
    r = client.put(f"{API}/signin.device", json={"span": "day"}, headers=h)
    assert r.status_code == 409 and "notification settings" in r.json()["detail"]
    assert client.put(f"{API}/signin.wrong", json={"span": "week"}, headers=h).status_code == 200  # the same one again


# ---- a pool's alert about one drive


def _pool(*members, **kw):
    base = {"id": "tank", "name": "tank", "pool_type": "zfs_pool", "fs_type": "zfs", "total_bytes": 1000}
    return StoragePool(**{**base, "used_bytes": 1, "used_pct": 1.0, "members": list(members), **kw})


def _groups(serials, **member):
    m = PoolMember(**{"name": "sdc", "device": "sdc", **member})
    items = pool_alerts.problems([_pool(m)], serials=serials)
    assert len(items) == 1
    text = pool_alerts._what(items[0])["text"]
    return event_groups.group_of({"level": items[0]["level"], "details": text}), text["params"]


@pytest.mark.parametrize("state", [{"num_errors": 4}, {"status": "FAULTED"}])
def test_a_new_drive_at_the_old_name_is_another_card(state):
    old, params = _groups({"sdc": "OLD1"}, **state)
    assert params["serial"] == "OLD1" and params["pool"] == "sdc (tank)"
    assert event_groups.about({"level": "error", "details": {"kind": "pool.x", "params": params}}) == {
        "about": "sdc (tank)"
    }
    assert _groups({"sdc": "NEW2"}, **state)[0] != old
    assert _groups({"sdc": "OLD1"}, **state)[0] == old
    # the pool names the drive by its serial number itself, where it is not plugged in any more
    assert _groups({}, **{**state, "device": "", "id": "ata-WDC_WD40-OLD1"})[1]["serial"] == "ata-WDC_WD40-OLD1"
    # a partition is its drive's
    assert _groups({"sdc": "OLD1"}, **{**state, "device": "/dev/sdc1", "id": "sdc1"})[1]["serial"] == "OLD1"


@pytest.mark.parametrize("ident", ["", "sdc", "sdc1", "/dev/sdc"])
def test_where_no_serial_number_is_known_the_name_is_all_there_is(ident):
    assert "serial" not in _groups({}, id=ident, num_errors=4)[1]


def test_a_drive_swapped_while_kiboto_was_off_is_told(tmp_path, monkeypatch):
    monkeypatch.setattr(pool_alerts, "_state_file", lambda: str(tmp_path / "pool_alerts.json"))
    monkeypatch.setitem(pool_alerts._last_check, "at", 0.0)
    here = {"serial": "OLD1", "id": "sdc"}
    monkeypatch.setattr(pool_alerts, "_serials", lambda: {"sdc": here["serial"]} if here["serial"] else {})
    monkeypatch.setattr(pool_alerts, "_out_of_use", dict)
    monkeypatch.setattr(
        pool_alerts, "_read", lambda: ([_pool(PoolMember(name="sdc", device="sdc", id=here["id"], num_errors=2))], {})
    )
    sent = []

    def check(serial, ident="sdc"):
        here.update(serial=serial, id=ident)
        sent.clear()
        pool_alerts.check_and_alert(now=time.time(), send=lambda **kw: sent.append(kw["text"]["params"].get("serial")))
        return list(sent)

    assert check("OLD1") == ["OLD1"]
    assert check("OLD1") == [] and check("") == [] and check("", "ata-WDC_WD40-OLD1") == []  # the same drive
    assert check("NEW2") == ["NEW2"]
    assert check("NEW2") == []


@pytest.fixture
def tank(tmp_path, monkeypatch):
    """A pool with one failed drive; `now` is what the drive list and the pool say about it."""
    now = {"listed": "S1", "id": "ata-WDC-S1", "status": "FAULTED"}
    monkeypatch.setattr(pool_alerts, "_state_file", lambda: str(tmp_path / "pool_alerts.json"))
    monkeypatch.setitem(pool_alerts._last_check, "at", 0.0)
    monkeypatch.setitem(pool_alerts._cache, "at", 0.0)  # the test's clock is behind the one of the last read
    monkeypatch.setattr(pool_alerts, "_serials", lambda: {"sdc": now["listed"]} if now["listed"] else {})
    monkeypatch.setattr(pool_alerts, "_out_of_use", dict)
    member = lambda: PoolMember(name="sdc", device="sdc", id=now["id"], status=now["status"])  # noqa: E731
    monkeypatch.setattr(pool_alerts, "_read", lambda: ([_pool(member())], {}))
    return now


@pytest.mark.parametrize("pools_name", ["ata-WDC-S1", "wwn-0x50014ee2b1", "sdc", ""])
def test_a_silenced_drive_that_drops_out_of_the_drive_list_stays_silent(home, tank, pools_name):  # noqa: F811
    def check():
        home.sent.clear()
        did = pool_alerts.check_and_alert(now=home.clock["t"], send=notifications.send_notification)
        return did, {who for _way, who, _t in home.sent}

    did, told = check()
    assert len(did["new"]) == 1 and "ns_ida" in told
    card = Z_STATE.event_log[0]["group"]
    home.clock["t"] += 60
    my_silences.silence("ns_ida", card, "week")
    tank.update(listed="", id=pools_name)  # the drive died: the list has it no more
    home.clock["t"] += DAY
    did, told = check()
    assert len(did["reminded"]) == 1 and not did["new"]
    assert told and "ns_ida" not in told
    assert Z_STATE.event_log[0]["group"] == card
    tank.update(listed="S1")  # and back in the list
    home.clock["t"] += DAY
    did, told = check()
    assert len(did["reminded"]) == 1 and "ns_ida" not in told
    tank.update(listed="S2", id="ata-WDC-S2")  # a new drive in its place, and it fails too
    home.clock["t"] += 60
    did, told = check()
    assert len(did["new"]) == 1 and "ns_ida" in told
    assert Z_STATE.event_log[0]["group"] != card


def test_a_drive_the_list_knows_only_later_is_the_same_one(home, tank):  # noqa: F811
    def check():
        return pool_alerts.check_and_alert(now=home.clock["t"], send=notifications.send_notification)

    tank.update(listed="", id="wwn-0x50014ee2b1")
    assert check()["new"]
    card = Z_STATE.event_log[0]["group"]
    tank.update(listed="S1")
    home.clock["t"] += DAY
    assert check()["reminded"] and Z_STATE.event_log[0]["group"] == card
    tank.update(listed="S2")
    home.clock["t"] += 60
    assert check()["new"]


@pytest.mark.parametrize("before", [{"serial": "ata-WDC-S1"}, {"serial": "wwn-0x50014ee2b1"}, {}])
@pytest.mark.parametrize("listed", ["S1", ""])
def test_the_update_tells_nothing_again(home, tank, before, listed):  # noqa: F811
    tank.update(listed=listed)
    now = home.clock["t"]
    item = {"id": "pool:tank:disk:sdc", "level": "critical", "kind": "disk_disabled", "subject": "sdc (tank)", **before}
    kept = {"first": now, "last_sent": now, "level": "critical", "title": "x", "item": item}
    problems = {i["id"]: dict(kept, item=dict(item, id=i["id"], kind=i["kind"])) for i in pool_alerts.current(0, now)}
    assert "pool:tank:disk:sdc" in problems
    pool_alerts.atomic_write_json(pool_alerts._state_file(), problems)
    for _ in range(2):
        home.clock["t"] += 600
        did = pool_alerts.check_and_alert(now=home.clock["t"], send=notifications.send_notification)
        assert did == {"new": [], "reminded": [], "fixed": []}


def test_the_missing_drives_alert_still_knows_the_pool_told_it():
    m = PoolMember(name="disk2", device="", id="B2", status="DISK_NP_MISSING")
    items = pool_alerts.problems([_pool(m)])
    assert drive_alerts._pool_telling({"dev": "sdb", "serial": "B2"}, items) == "tank"
