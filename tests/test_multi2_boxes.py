"""Several Kiboto boxes from one place (ADR 0030), batch M2: manage.caps, manage.overview and manage.alerts
on the managed box; the console's cache, away alert and bell entries; the Boxes window's routes.

Read-only: a box given only "watch" gets the overview and the alerts and nothing more, a friend's box
gets nothing, and no secret, serial number or file name leaves the managed box. Two boxes live in one
test, as in tests/test_multi1_boxes.py."""

import json
import time

import pytest

from backend.services import boxes, boxes_console, boxes_watch, fleet, peer_link
from tests.test_multi1_boxes import A, B, Two

SECRET = "hunter2-very-secret"
SERIAL = "WD-WCC4E0SERIAL"
FILE = "/mnt/tank/photos/diary-2026.jpg"


class Boxes(Two):
    """Two boxes, each with its own kept answers (data/boxes/cache.json)."""

    def be(self, who):
        super().be(who)
        boxes_console.CACHE_FILE = str(self.dirs[who] / "boxes" / "cache.json")

    def cache(self, who):
        p = self.dirs[who] / "boxes" / "cache.json"
        return json.loads(p.read_text()) if p.exists() else {}

    def give(self, watch=True, manage=False):
        """B lets A watch (and manage) it."""
        here = self.me
        self.be(B)
        boxes.set_grants(A, watch, manage, False, "sam")
        self.be(here)


@pytest.fixture
def two(tmp_path, monkeypatch):
    monkeypatch.setattr(boxes_console, "CACHE_FILE", boxes_console.CACHE_FILE)
    return Boxes(tmp_path, monkeypatch)


@pytest.fixture
def said(monkeypatch):
    """What the notifications would have sent (title, deliver, level, text)."""
    from backend.services import notifications

    sent: list[dict] = []
    monkeypatch.setattr(
        notifications,
        "send_notification",
        lambda title, message="", **k: (
            k.get("event_type") == "health" and sent.append({"title": title, "message": message, **k}) or {}
        ),
    )
    return sent


@pytest.fixture(autouse=True)
def readings(monkeypatch, tmp_path):
    """What the managed box keeps about itself: a drive with a serial number, a damaged file, a backup
    whose settings hold a password, an app, a machine and an update waiting."""
    from backend import drive_acks
    from backend.hardware import disks
    from backend.services import (
        docker_updates,
        ha_link,
        offsite_backup,
        pool_alerts,
        status_summary,
        update_watch,
        vm_store,
    )
    from backend.state import Z_STATE

    boxes_watch._own.update(at=-1e9, overview=None)
    boxes_watch._asked.clear()
    stats = {
        "cpu": {"util": 12.5, "temp": 47.0, "model": "N100"},
        "mem": {"pct": 41, "total_gb": 16.0, "used_gb": 6.5},
        "disks": [
            {"dev": "sda", "name": "sda", "temp": 38, "standby": False, "health_label": "ok", "health_score": 98},
            {"dev": "sdb", "name": "sdb", "temp": 0, "standby": True, "health_label": "soon_replace"},
            {"dev": "sdc", "name": "sdc", "usb": True},
            "not a drive",
        ],
        "drive_bays": {"bays": ["sdb", None, "sda"], "m2": ["nvme0n1"]},
        "docker": [
            {"name": "immich", "state": "running", "env": {"DB_PASSWORD": SECRET}},
            {"name": "paperless", "state": "exited"},
            {"name": "immich.backup.1766300000", "state": "exited"},
            "junk",
        ],
    }
    monkeypatch.setattr(Z_STATE, "cached_stats", stats, raising=False)
    monkeypatch.setattr(disks, "drive_model", lambda dev: {"sda": "WDC WD40EFRX"}.get(dev, ""))
    monkeypatch.setattr(disks, "drive_serials_by_dev", lambda: {"sda": SERIAL, "sdb": "ZA1SERIAL"})
    monkeypatch.setattr(drive_acks, "acks_for", lambda serial: {"r": {}} if serial == "ZA1SERIAL" else {})
    monkeypatch.setattr(
        pool_alerts, "sizes", lambda: [{"name": "tank", "state": "HEALTHY", "size": 4000, "used": 1000}]
    )
    monkeypatch.setattr(
        docker_updates,
        "get_cached_update_status",
        lambda: {"containers": {"immich": {"name": "immich", "has_update": True, "token": SECRET}}},
    )
    vms = tmp_path / "vms.json"
    vms.write_text(
        json.dumps(
            [
                {"id": "v1", "name": "Windows", "state": "running", "os_family": "windows", "vnc_password": SECRET},
                {"id": "v2", "name": "Template", "template": True},
                {"name": "no id"},
            ]
        )
    )
    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", str(vms))
    monkeypatch.setattr(update_watch, "state", lambda: {"available": True, "latest": "2.2.0", "announced": ""})
    monkeypatch.setattr(ha_link, "role", lambda: "first")
    monkeypatch.setattr(fleet, "my_address", lambda: "https://cellar.tail1234.ts.net")
    monkeypatch.setattr(
        offsite_backup,
        "list_repos",
        lambda: [
            {
                "id": "cloud",
                "name": "Cloud",
                "last_backup": 1.0,
                "last_result": "ok",
                "password": SECRET,
                "url": "s3://b/k",
            }
        ],
    )
    items = [
        {
            "id": "drive:sdb",
            "level": "warning",
            "kind": "drive_warning",
            "subject": "sdb",
            "detail_params": {"n": 8, "x": [1], "b": True},
        },
        {
            "id": "pool:tank:damaged",
            "level": "critical",
            "kind": "damaged_files",
            "subject": "tank",
            "detail": "1",
            "files": [FILE],
            "hot": {"drives": [{"name": "sda", "temp": 60}]},
        },
        "junk",
    ]
    monkeypatch.setattr(
        status_summary, "summary", lambda can=None: {"ok": False, "items": items, "unchecked": ["power"]}
    )
    return {"stats": stats, "items": items}


def _err(fn, *a):
    with pytest.raises(peer_link.LinkError) as e:
        fn(*a)
    return e.value


# --- the operations on the managed box -----------------------------------------------------------------
def test_the_registered_operations_are_the_approved_read_only_ones():
    """M2 adds exactly three manage.* operations, none of which needs `manage` (M3's are listed in
    tests/test_multi3_boxes.py): a new one needs the approved table (ADR 0030) and a test changed."""
    found = {op: need for op, (_, need) in peer_link.OPS.items() if op.startswith("manage.")}
    m2 = {"manage.caps": "known", "manage.overview": "watch", "manage.alerts": "watch"}
    assert {op: found[op] for op in m2} == m2


def test_caps_says_what_this_box_was_given_and_can_do(two):
    two.link()
    two.give(watch=True)
    two.be(A)
    caps = peer_link.call(B, "manage.caps")
    assert caps["manage_v"] == 1 and caps["name"] == "cellar"
    assert caps["ops"] == sorted(op for op in peer_link.OPS if op.startswith("manage."))
    assert {"manage.alerts", "manage.caps", "manage.overview", "manage.app.start"} <= set(caps["ops"])
    assert caps["given"] == {"watch": True, "manage": False, "paused": False}
    assert set(caps["features"]) == {"vms", "lxc", "os_updates", "power", "wol"}
    assert caps["kiboto_version"] and caps["edition"] in ("os", "companion", "other")


def test_a_box_given_only_watch_gets_the_overview_and_nothing_more(two, monkeypatch):
    ran = []
    monkeypatch.setitem(peer_link.OPS, "test.act", (lambda p, a, r: ran.append("act") or {"ok": 1}, "manage"))
    two.link()
    two.give(watch=True, manage=False)
    two.be(A)
    over = peer_link.call(B, "manage.overview")
    assert over["name"] == "cellar" and over["manage_v"] == 1
    assert peer_link.call(B, "manage.alerts")["items"]
    refused = _err(peer_link.call, B, "test.act")
    assert refused.key == "refused" and refused.theirs == "not_allowed" and ran == []
    assert _err(peer_link.call, B, "manage.nothing").theirs == "unknown_op"


def test_without_watch_the_overview_is_refused_and_caps_says_so(two):
    two.link()
    two.be(A)
    assert peer_link.call(B, "manage.caps")["given"] == {"watch": False, "manage": False, "paused": False}
    for op in ("manage.overview", "manage.alerts"):
        e = _err(peer_link.call, B, op)
        assert e.key == "refused" and e.theirs == "not_allowed"


def test_a_friends_box_gets_nothing_even_with_a_hand_edited_grant(two):
    for who in (A, B):  # a friend's link needs Friends' Kiboto on at both ends (fix5-1)
        two.be(who)
        peer_link.set_switch(True)
    two.link(origin="federation", grants=("sharing",))
    two.write_link(B, A, grants=["sharing", "watch", "manage"])
    two.be(A)
    assert _err(peer_link.call, B, "manage.caps").theirs == "not_household"
    for op in ("manage.overview", "manage.alerts"):
        assert _err(peer_link.call, B, op).theirs == "not_allowed"
    two.be(A)
    assert boxes_console.look(B) is None  # a friend's box is no box of this household here either
    assert boxes_console.listing()["boxes"] == []


def test_nothing_is_answered_once_the_managed_box_turns_the_switch_off(two):
    two.link()
    two.give(watch=True)
    two.be(B)
    boxes.set_enabled(False, "sam")
    two.be(A)
    assert _err(peer_link.call, B, "manage.overview").key == "off"
    entry = boxes_console.look(B, force=True)
    assert entry["state"] == "off"


def test_caps_refuses_a_household_link_while_the_switch_is_off_but_the_link_is_up(two, monkeypatch):
    """Friends' Kiboto alone still answers the link; Manage several boxes off means no caps."""
    two.link()
    two.be(B)
    monkeypatch.setattr(peer_link, "boxes_enabled", lambda: False)
    rec = two.links(B)[A]
    assert _err(boxes_watch._op_caps, A, {}, rec).key == "off"


def test_the_overview_is_read_from_caches_and_carries_no_secret(two):
    two.link()
    two.give(watch=True)
    two.be(A)
    over = peer_link.call(B, "manage.overview")
    assert over["now"] == {"cpu_pct": 12.5, "cpu_temp": 47.0, "mem_pct": 41.0, "mem_total_gb": 16.0}
    assert over["pools"] == [{"name": "tank", "state": "HEALTHY", "size": 4000, "used": 1000}]
    drives = {d["name"]: d for d in over["drives"]}
    assert set(drives) == {"sda", "sdb"}  # the USB stick and junk are left out
    assert drives["sda"]["bay"] == 3 and drives["sda"]["model"] == "WDC WD40EFRX" and drives["sda"]["temp"] == 38
    assert (
        drives["sdb"]["asleep"] is True and drives["sdb"]["temp"] is None and drives["sdb"]["verdict"] == "soon_replace"
    )
    assert over["apps"] == [
        {"name": "immich", "state": "running", "update": True},
        {"name": "paperless", "state": "exited", "update": False},
    ]
    assert over["machines"] == [{"id": "v1", "name": "Windows", "kind": "vm", "os": "windows", "state": "running"}]
    assert over["kiboto_update"] == {"waiting": True, "latest": "2.2.0"}
    assert over["backups"] == [{"id": "cloud", "name": "Cloud", "last_backup": 1.0, "last_result": "ok"}]
    assert over["ha_role"] == "first" and over["addresses"] == ["https://cellar.tail1234.ts.net"]
    assert over["unread"] == []
    text = json.dumps(over)
    for never in (SECRET, SERIAL, "ZA1SERIAL", FILE, "s3://", "token", "password"):
        assert never not in text


def test_alerts_keep_only_what_a_console_shows(two):
    two.link()
    two.give(watch=True)
    two.be(A)
    got = peer_link.call(B, "manage.alerts")
    assert got["ok"] is False and got["unchecked"] == ["power"]
    first, second = got["items"]
    assert first == {
        "id": "drive:sdb",
        "level": "warning",
        "kind": "drive_warning",
        "subject": "sdb",
        "detail_params": {"n": 8},
        "acked": 1,
    }
    assert second == {
        "id": "pool:tank:damaged",
        "level": "critical",
        "kind": "damaged_files",
        "subject": "tank",
        "detail": "1",
    }
    text = json.dumps(got)
    for never in (FILE, SERIAL, "ZA1SERIAL", '"files"', '"hot"'):
        assert never not in text


def test_a_part_that_cannot_be_read_is_named_not_taken_as_empty(monkeypatch):
    from backend.services import pool_alerts

    def broken():
        raise OSError("zpool hung")

    monkeypatch.setattr(pool_alerts, "sizes", broken)
    over = boxes_watch.overview()
    assert over["pools"] == [] and over["unread"] == ["pools"]
    monkeypatch.setattr(boxes_watch, "_acked", lambda: (_ for _ in ()).throw(OSError("no list")))
    got = boxes_watch.alerts()
    assert got["ok"] is False and "acks" in got["unchecked"]


def test_the_overview_is_read_at_most_every_thirty_seconds(monkeypatch):
    asked = []
    monkeypatch.setattr(boxes_watch, "_summary", lambda: asked.append(1) or {"name": "cellar"})
    boxes_watch.overview(now=1000.0)
    boxes_watch.overview(now=1010.0)
    assert len(asked) == 1
    boxes_watch.overview(now=1031.0)
    assert len(asked) == 2


def test_each_box_may_look_thirty_times_a_minute(two):
    for i in range(boxes_watch.WATCH_PER_MIN):
        boxes_watch._count(A, now=100.0 + i)
    e = _err(boxes_watch._count, A, 129.5)
    assert e.key == "busy" and e.wait > 0
    boxes_watch._count(B, now=129.5)  # another box has its own count
    boxes_watch._count(A, now=161.0)  # a minute later


def test_pool_sizes_come_from_the_pool_checks_cache(monkeypatch):
    from backend.services import pool_alerts

    class P:
        id, name, status, total_bytes, used_bytes = "tank", "tank", "DEGRADED", 10, 4

    monkeypatch.undo()  # the real sizes(), not the readings fixture's
    monkeypatch.setattr(pool_alerts, "_read", lambda: ([P()], {"tank": None}))
    monkeypatch.setattr(pool_alerts, "_out_of_use", lambda: {})
    monkeypatch.setattr(pool_alerts, "problems", lambda *a: [])
    monkeypatch.setattr(pool_alerts, "_cache", {"at": 0.0, "items": [], "ok": True, "failures": 0})
    assert pool_alerts.sizes(now=1_000_000.0) == [{"name": "tank", "state": "DEGRADED", "size": 10, "used": 4}]


def test_drive_model_reads_the_cached_list(monkeypatch):
    from backend.hardware import disks

    monkeypatch.undo()
    monkeypatch.setattr(disks, "_discover_disks", lambda: [{"dev": "sda", "model": "WDC WD40EFRX"}])
    assert disks.drive_model("sda") == "WDC WD40EFRX" and disks.drive_model("sdz") == ""


# --- the console ------------------------------------------------------------------------------------------
def test_the_console_keeps_what_it_saw_and_no_secret(two, said, monkeypatch):
    two.link()
    two.give(watch=True)
    two.be(A)
    entry = boxes_console.look(B, now=1000.0)
    assert entry["state"] == "ok" and entry["overview"]["name"] == "cellar"
    assert entry["caps"]["given"]["watch"] is True and entry["checked_at"] == 1000.0
    kept = two.cache(A)[B]
    assert kept["overview"]["apps"][0]["name"] == "immich"
    text = (two.dirs[A] / "boxes" / "cache.json").read_text()
    rec = two.links(A)[B]
    day_key = peer_link._b64(peer_link._key(rec, int(rec.get("tx_e") or 0)) or b"")
    sealed = [k["k"] for k in rec["keys"].values()]
    for never in (SECRET, SERIAL, FILE, "s3://", day_key, *sealed):
        assert never not in text
    # asked again only once the answer is 30 seconds old
    asked_ops = []
    real = peer_link.call
    monkeypatch.setattr(peer_link, "call", lambda *a, **k: asked_ops.append(a[1]) or real(*a, **k))
    boxes_console.look(B, now=1010.0)
    assert not asked_ops
    boxes_console.look(B, now=1031.0)
    assert asked_ops == ["manage.overview", "manage.alerts"]  # caps is kept for an hour


def test_a_box_that_does_not_let_this_one_watch_shows_only_its_state(two, said):
    two.link()
    two.be(A)
    entry = boxes_console.look(B, now=1000.0)
    assert entry["state"] == "not_watched" and "overview" not in entry
    card = boxes_console.listing()["boxes"][0]
    assert card["state"] == "not_watched" and card["there"] == {"watch": False, "manage": False, "paused": False}
    assert card["name"] == "cellar" and card["fingerprint"].startswith("kb-")
    assert said == []


def test_watch_given_just_after_a_look_shows_at_once(two, said, monkeypatch):
    """A box that said "not watched" is asked again the next time its page asks, not 30 seconds later:
    the person who just gave watch there sees the health here at once (boxlook-1)."""
    two.link()
    two.be(A)
    assert boxes_console.look(B, now=1000.0)["state"] == "not_watched"
    two.give(watch=True)
    two.be(A)
    entry = boxes_console.look(B, now=1005.0)
    assert entry["state"] == "ok" and entry["overview"]["name"] == "cellar"
    # an answer that lets this box watch is kept for FRESH_SECS as before
    asked_ops = []
    real = peer_link.call
    monkeypatch.setattr(peer_link, "call", lambda *a, **k: asked_ops.append(a[1]) or real(*a, **k))
    boxes_console.look(B, now=1010.0)
    assert not asked_ops
    # and a watch taken back there shows here once the kept answer is old, then is asked each time
    monkeypatch.setattr(peer_link, "call", real)
    two.give(watch=False)
    two.be(A)
    assert boxes_console.look(B, now=1020.0)["state"] == "ok"
    assert boxes_console.look(B, now=1036.0)["state"] == "not_watched"
    monkeypatch.setattr(peer_link, "call", lambda *a, **k: asked_ops.append(a[1]) or real(*a, **k))
    boxes_console.look(B, now=1037.0)
    assert asked_ops == ["manage.caps"]
    # the box's page (GET /api/boxes/{id}) asks the same way
    monkeypatch.setattr(peer_link, "call", real)
    two.give(watch=True)
    two.be(A)
    assert boxes_console.detail(B)["state"] == "ok"


def test_a_box_with_its_switch_off_is_asked_again_each_time(two, said, monkeypatch):
    two.link()
    two.give(watch=True)
    two.be(B)
    boxes.set_enabled(False, "sam")
    two.be(A)
    assert boxes_console.look(B, now=1000.0)["state"] == "off"
    two.be(B)
    boxes.set_enabled(True, "sam")
    two.be(A)
    assert boxes_console.look(B, now=1001.0)["state"] in ("ok", "not_watched")


def test_an_older_box_is_named_old(two, monkeypatch):
    """A box from before M2 does not know manage.caps: the card says to update it."""
    two.link()
    two.give(watch=True)
    for op in ("manage.caps", "manage.overview", "manage.alerts"):
        monkeypatch.delitem(peer_link.OPS, op)
    two.be(A)
    assert boxes_console.look(B, now=1.0)["state"] == "old"


def test_states_from_refusals():
    def err(key, theirs=""):
        e = peer_link.LinkError(key, "x")
        e.theirs = theirs
        return e

    assert boxes_console._state_of(err("unreachable")) == "away"
    assert boxes_console._state_of(err("clock")) == "clock"
    assert boxes_console._state_of(err("outside")) == "refused"
    assert boxes_console._state_of(err("refused", "not_allowed")) == "not_watched"
    assert boxes_console._state_of(err("refused", "off")) == "off"
    assert boxes_console._state_of(err("refused", "something_new")) == "refused"


def _unreachable(two, monkeypatch):
    def gone(url, envelope):
        raise peer_link.LinkError("unreachable", "The other box did not answer.")

    monkeypatch.setattr(peer_link, "_post", gone)


def test_the_away_alert_once_after_thirty_minutes_and_once_when_back(two, said, monkeypatch):
    two.link()
    two.give(watch=True)
    two.be(A)
    boxes_console.look(B, now=1000.0)
    said.clear()
    _unreachable(two, monkeypatch)
    entry = boxes_console.look(B, now=1100.0, force=True)
    assert entry["state"] == "away" and entry["away_since"] == 1100.0
    assert entry["overview"]["name"] == "cellar"  # the last answer is still shown
    boxes_console.look(B, now=1100.0 + 600, force=True)
    assert said == []
    boxes_console.look(B, now=1100.0 + 1800, force=True)
    away = [s for s in said if s["text"]["title_key"] == "ev.boxes_away.title"]
    assert (
        len(away) == 1 and away[0]["deliver"] is True and away[0]["text"]["params"] == {"box": "cellar", "minutes": 30}
    )
    assert away[0]["title"] == "cellar does not answer" and away[0]["url"] == "/#/boxes"
    boxes_console.look(B, now=1100.0 + 2400, force=True)
    assert len(said) == 1
    monkeypatch.setattr(peer_link, "_post", two.send)
    entry = boxes_console.look(B, now=1100.0 + 3000, force=True)
    assert entry["state"] == "ok" and entry["away_since"] is None
    assert [s["text"]["title_key"] for s in said] == ["ev.boxes_away.title", "ev.boxes_back.title"]


def test_a_box_never_watched_is_not_told_away(two, said, monkeypatch):
    two.link()
    two.be(A)
    _unreachable(two, monkeypatch)
    boxes_console.look(B, now=1000.0)
    entry = boxes_console.look(B, now=1000.0 + 3600, force=True)
    assert entry["state"] == "away" and said == []


def test_the_bell_gets_new_alerts_once_and_never_the_channels(two, said, readings):
    two.link()
    two.give(watch=True)
    two.be(A)
    boxes_console.look(B, now=1000.0)
    assert len(said) == 1
    bell = said[0]
    assert bell["deliver"] is False and bell["event_type"] == "health" and bell["level"] == "critical"
    assert bell["text"] == {
        "title_key": "ev.boxes_alert.title",
        "msg_key": "ev.boxes_alert.msg",
        "params": {"box": "cellar", "count": 2},
    }
    assert bell["title"] == "cellar needs a look"
    boxes_console.look(B, now=1100.0, force=True)
    assert len(said) == 1  # the same items: told already
    readings["items"].append({"id": "backup:x", "level": "warning", "kind": "backup_overdue", "subject": "Cloud"})
    boxes_watch._own.update(at=-1e9, overview=None)
    boxes_console.look(B, now=1200.0, force=True)
    assert len(said) == 2 and said[1]["level"] == "warning" and said[1]["text"]["params"]["count"] == 1


def test_the_bell_entry_leads_to_the_boxes_window():
    from backend import event_store

    assert event_store.link_of(event_store.kind_of({"title_key": "ev.boxes_alert.title"})) == "boxes"
    assert event_store.link_of("boxes_away") == "boxes"


def test_a_watch_taken_back_drops_what_was_kept_after_a_week(two, said):
    two.link()
    two.give(watch=True)
    two.be(A)
    boxes_console.look(B, now=1000.0)
    two.give(watch=False)
    two.be(A)
    entry = boxes_console.look(B, now=2000.0, force=True)
    assert entry["state"] == "not_watched" and entry["overview"]  # kept, shown greyed
    entry = boxes_console.look(B, now=1000.0 + boxes_console.KEEP_SECS + 10, force=True)
    assert "overview" not in entry and "alerts" not in entry


def test_the_background_look_asks_every_household_box_and_forgets_unlinked_ones(two, said):
    two.link()
    two.give(watch=True)
    two.be(A)
    boxes_console._put("ffffffffffffffff", {"state": "ok"})
    assert boxes_console.poll_all(now=1000.0) == 1
    kept = two.cache(A)
    assert set(kept) == {B} and kept[B]["state"] == "ok"
    boxes.set_enabled(False, "sam")
    assert boxes_console.poll_all(now=2000.0) == 0


def test_the_background_look_survives_a_failing_box(two, monkeypatch):
    two.link()
    two.be(A)
    monkeypatch.setattr(boxes_console, "look", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("bug")))
    assert boxes_console.poll_all(now=1.0) == 1


def test_off_by_default_nothing_is_read_or_kept(two, monkeypatch):
    two.be(A)
    monkeypatch.setattr(boxes_watch, "overview", lambda: pytest.fail("read while off"))
    assert boxes_console.listing() == {"enabled": False, "this": None, "boxes": []}
    assert boxes_console.poll_all() == 0
    assert boxes_console.detail(B) is None
    assert not (two.dirs[A] / "boxes").exists()


def test_the_scheduler_looks_every_five_minutes_only_while_on(monkeypatch):
    from backend.services import scheduler

    started = []
    monkeypatch.setattr(scheduler, "on_its_own", lambda name, fn, *a: started.append(name) or True)
    monkeypatch.setattr(scheduler, "BOXES_LOOK", {"at": 0.0})
    monkeypatch.setattr(peer_link, "boxes_enabled", lambda: False)
    scheduler._maybe_look_at_boxes(10_000.0)
    assert started == []
    monkeypatch.setattr(peer_link, "boxes_enabled", lambda: True)
    scheduler._maybe_look_at_boxes(10_000.0)
    scheduler._maybe_look_at_boxes(10_100.0)
    scheduler._maybe_look_at_boxes(10_301.0)
    assert started == ["other boxes", "other boxes"]


def test_the_tidy_bounds_what_another_box_sent():
    deep: dict = {"a": {"b": {"c": {"d": {"e": {"f": 1}}}}}}
    out = boxes_console._tidy({"x" * 99: "y" * 999, "l": list(range(200)), "deep": deep, "o": object(), "t": True})
    assert len(next(iter(out))) == 40 and len(out["x" * 40]) == boxes_console.TEXT_MAX
    assert len(out["l"]) == boxes_console.LIST_MAX and out["o"] is None and out["t"] is True
    assert out["deep"]["a"]["b"]["c"]["d"] is None
    assert boxes_console._only("not a dict", ("a",)) == {}


def test_a_broken_bell_does_not_stop_the_look(two, monkeypatch):
    from backend.services import notifications

    monkeypatch.setattr(notifications, "send_notification", lambda *a, **k: (_ for _ in ()).throw(OSError("db")))
    two.link()
    two.give(watch=True)
    two.be(A)
    assert boxes_console.look(B, now=1.0)["state"] == "ok"


# --- the routes -------------------------------------------------------------------------------------------
def test_the_routes_list_the_boxes_and_a_box(client, auth_headers, two, said):
    two.link()
    two.give(watch=True)
    two.be(A)
    r = client.get("/api/boxes", headers=auth_headers)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["enabled"] is True and out["this"]["state"] == "ok" and out["this"]["id"] == A
    assert [b["state"] for b in out["boxes"]] == ["new"]  # the list asks no box
    r = client.get(f"/api/boxes/{B}", headers=auth_headers)
    assert r.status_code == 200 and r.json()["state"] == "ok" and r.json()["overview"]["apps"]
    assert client.get("/api/boxes", headers=auth_headers).json()["boxes"][0]["state"] == "ok"
    for bad in ("ffffffffffffffff", "nope", "managers2"):
        assert client.get(f"/api/boxes/{bad}", headers=auth_headers).status_code == 404
    assert client.get("/api/boxes/managers", headers=auth_headers).status_code == 200  # still M1's route


def test_the_routes_while_off_and_without_the_right(client, auth_headers, two):
    two.be(A)
    r = client.get("/api/boxes", headers=auth_headers)
    assert r.json() == {"enabled": False, "this": None, "boxes": []}
    assert client.get(f"/api/boxes/{B}", headers=auth_headers).status_code == 404


def test_a_viewer_without_the_apps_right_sees_no_apps_or_machines(client, two, said):
    import secrets

    from tests.test_docker_unmask import _token_for

    two.link()
    two.give(watch=True)
    two.be(A)
    # Tests on the same worker share the accounts database.
    suffix = secrets.token_hex(4)
    headers = _token_for(client, f"boxesviewer{suffix}", "auditor")
    out = client.get("/api/boxes", headers=headers).json()
    assert "apps" not in out["this"]["overview"] and "machines" not in out["this"]["overview"]
    assert out["this"]["overview"]["pools"]
    box = client.get(f"/api/boxes/{B}", headers=headers).json()
    assert "apps" not in box["overview"] and "machines" not in box["overview"] and box["overview"]["drives"]
    kid = _token_for(client, f"boxeschild{suffix}", "kid")
    assert client.get("/api/boxes", headers=kid).status_code == 403
