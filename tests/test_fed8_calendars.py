"""Friends' Kiboto F8 (ADR 0028): calendars shared between friends' boxes, read and write.

Two boxes live in one test, as in test_fed2_pairing: each request to the other box runs that box's
code on its own files (its link, its shares, its calendar file). Proven here: a friend's box never
gets more than this box's trust and the share allow; busy only never lets a title, place, note,
person or file leave the sharing box; a change from the friend's box is refused when the share is
read only, and otherwise made on the sharing box through its own rules."""

import json

import pytest

from backend.services import calendar_store as cs
from backend.services import fed_calendar, fed_pairing, peer_link
from backend.services.calendar_store import CalendarError, Who
from backend.services.peer_link import LinkError

A, B = "1111111111111111", "eeeeeeeeeeeeeeee"
ADDR = {A: "100.64.0.1", B: "100.64.0.2"}
NAMES = {A: "attic", B: "cellar"}
SAM = Who("u-sam", "adult")  # on the sharing box
ADA = Who("u-ada", "admin", True)
DEN = Who("u-den", "adult")  # on the friend's box
KIT = Who("u-kit", "kid")
GUS = Who("u-gus", "guest")
PEOPLE = [
    {"id": "u-sam", "name": "sam", "kind": "adult"},
    {"id": "u-ada", "name": "ada", "kind": "adult"},
    {"id": "u-den", "name": "den", "kind": "adult"},
    {"id": "u-kit", "name": "kit", "kind": "kid"},
]
SECRETS = ("Dentist", "Secret street", "private notes", "u-ada", "plan.pdf", "Override words", "a@x.example")


class Boxes:
    """Two boxes; `be` switches whose files the code reads; requests go to the box at the address."""

    def __init__(self, tmp_path, monkeypatch, people=True):
        self.dirs = {b: tmp_path / b for b in (A, B)}
        self.me = A
        self.away: set[str] = set()
        self.said: list[str] = []  # every message sealed, as plain text (what crossed the link)
        for name in ("SETTINGS_FILE", "IDENTITY_FILE", "LINKS_FILE", "PINS_FILE", "BLOCKED_FILE"):
            monkeypatch.setattr(peer_link, name, getattr(peer_link, name))
        monkeypatch.setattr(fed_pairing, "PAIRING_FILE", fed_pairing.PAIRING_FILE)
        monkeypatch.setattr(fed_calendar, "SHARES_FILE", fed_calendar.SHARES_FILE)
        monkeypatch.setattr(cs, "DATA_FILE", cs.DATA_FILE)
        monkeypatch.setattr(peer_link, "ID_SOURCE", [lambda: self.me])
        monkeypatch.setattr(peer_link, "audit", lambda e, d, a: None)
        monkeypatch.setattr(peer_link, "_post", self.send)
        monkeypatch.setattr(peer_link, "my_name", lambda: NAMES[self.me])
        monkeypatch.setattr(fed_pairing, "my_address", lambda: ADDR[self.me])
        if people:  # else the real accounts (the routes' tests)
            monkeypatch.setattr(cs, "people", lambda: [dict(p) for p in PEOPLE])
            monkeypatch.setattr(cs, "names", lambda: {p["id"]: p["name"] for p in PEOPLE})
        sealed = peer_link.seal

        def seal(key, sender, receiver, seq, epoch, message, reply_to=""):
            self.said.append(json.dumps(message))
            return sealed(key, sender, receiver, seq, epoch, message, reply_to)

        monkeypatch.setattr(peer_link, "seal", seal)
        for name, empty in (("_pulled", {}), ("_wanted", set()), ("_told", {"gen": -1}), ("_to_tell", set())):
            monkeypatch.setattr(fed_calendar, name, empty)
        peer_link._last.clear()
        from backend import rate_limit

        rate_limit.reset()
        self.be(A)

    def be(self, who):
        self.me = who
        d = self.dirs[who]
        peer_link.SETTINGS_FILE = str(d / "federation.json")
        peer_link.IDENTITY_FILE = str(d / "federation" / "identity.json")
        peer_link.LINKS_FILE = str(d / "federation" / "links.json")
        peer_link.PINS_FILE = str(d / "federation" / "pins.json")
        peer_link.BLOCKED_FILE = str(d / "federation" / "blocked.json")
        fed_pairing.PAIRING_FILE = str(d / "federation" / "pairing.json")
        fed_calendar.SHARES_FILE = str(d / "federation" / "calendars.json")
        cs.DATA_FILE = str(d / "calendar_data.json")

    def send(self, url, body):
        target = next(b for b, ip in ADDR.items() if f"//{ip}:" in url)
        if target in self.away:
            raise LinkError("unreachable", "The other box did not answer.")
        caller = self.me
        self.be(target)
        try:
            if url.endswith(fed_pairing.PAIR_PATH):
                return fed_pairing.answer_pair(body, ADDR[caller])
            return peer_link.answer_call(body, ADDR[caller])
        finally:
            self.be(caller)

    def pair(self, grants=("sharing",)):
        """A and B paired as friends; A allows B what `grants` says. Ends on A."""
        for b in (A, B):
            self.be(b)
            peer_link.set_switch(True)
        self.be(A)
        text = fed_pairing.make_invite("sam")["invite"]
        self.be(B)
        fed_pairing.join(text, "den")
        self.be(A)
        fed_pairing.confirm(B, True, "sam")
        self.be(B)
        fed_pairing.confirm(A, True, "den")
        self.be(A)
        fed_pairing.set_trust(B, list(grants))


@pytest.fixture
def boxes(tmp_path, monkeypatch):
    b = Boxes(tmp_path, monkeypatch)
    b.pair()
    return b


def _event(cal_id, **kw):
    ev = {"id": cs.new_id(), "calendar": cal_id, "by": "u-sam", "created_at": 1.0, "updated_at": 1.0}
    ev.update({"title": "Football", "date": "2026-12-07", "time": "18:00", "end_date": "2026-12-07"})
    ev.update({"end_time": "19:00", "location": "", "notes": "", "rrule": "", "exdates": [], "overrides": {}})
    ev.update({"reminders": [], "notify": [], "invitees": []})
    ev.update(kw)
    cs.transact(lambda s: s.setdefault("events", []).append(ev))
    return ev


def _own(who=SAM):
    return cs.transact(lambda s: cs.personal_of(s, who.uid)["id"])


def _family():
    return cs.transact(lambda s: cs.family_of(s)["id"])


def _share(boxes, cal_id, detail="full", level="write", who=SAM):
    boxes.be(A)
    return fed_calendar.share(who, cal_id, B, "Holiday", detail, level, "sam")


def _take(boxes, members=("u-den",), ours="write", everyone=False):
    """B reads what A shares and its administrator picks the people; B's copy of the calendar."""
    boxes.be(B)
    fed_calendar.pull(A)
    cal = fed_calendar.theirs(cs.load(), A)[0]
    return fed_calendar.set_people(cal["id"], list(members), everyone, ours, None)


def _store_on(boxes, box):
    here = boxes.me
    boxes.be(box)
    try:
        return cs.load()
    finally:
        boxes.be(here)


def _copies(store, cal_id):
    return [e for e in store.get("events", []) if e.get("calendar") == cal_id]


# --- busy only never leaks ------------------------------------------------------------------------------
def test_busy_only_sends_nothing_but_the_times(boxes):
    cal = _own()
    _event(
        cal,
        title="Dentist",
        location="Secret street 1",
        notes="private notes",
        rrule="FREQ=WEEKLY;BYDAY=MO;COUNT=4",
        invitees=[{"user": "u-ada", "answer": ""}],
        outside=["a@x.example"],
        files=[{"id": "0" * 16, "path": "/mnt/user/den/plan.pdf", "name": "plan.pdf"}],
        reminders=[30],
        overrides={"2026-12-14": {"title": "Override words", "time": "10:00", "end_time": "11:00"}},
    )
    shared = _share(boxes, cal, detail="busy", level="write")
    assert shared["level"] == "read"  # busy only is always read
    copy = _take(boxes)
    store = cs.load()
    text = json.dumps(store)
    assert not [s for s in SECRETS if s in text]
    assert not [s for s in SECRETS for m in boxes.said if s in m]  # nor anything that crossed the link
    (ev,) = _copies(store, copy["id"])
    assert ev["busy"] is True and ev["title"] == ev["location"] == ev["notes"] == ""
    assert ev["time"] == "18:00" and ev["rrule"] == "FREQ=WEEKLY;BYDAY=MO;COUNT=4"
    assert ev["overrides"] == {"2026-12-14": {"time": "10:00", "end_time": "11:00"}}
    assert ev["invitees"] == [] and "files" not in ev and "outside" not in ev and ev["by"] == ""


def test_the_friends_box_keeps_busy_only_even_when_sent_more():
    raw = {"id": "e1", "date": "2026-12-07", "time": "09:00", "title": "Leak", "location": "x", "notes": "y"}
    raw["overrides"] = {"2026-12-08": {"title": "Leak too", "time": "10:00"}}
    ev = fed_calendar.clean_event(raw, busy=True)
    assert ev is not None and ev["title"] == ev["location"] == ev["notes"] == ""
    assert ev["overrides"] == {"2026-12-08": {"time": "10:00"}}


@pytest.mark.parametrize(
    "raw",
    [
        None,
        {"id": "../x", "date": "2026-12-07"},
        {"id": "e1", "date": "tomorrow"},
        {"id": "e1", "date": "2026-12-07", "rrule": "FREQ=SOMETIMES"},
        {"id": "e1", "date": "2026-12-07", "exdates": ["soon"]},
        {"id": "e1", "date": "2026-12-07", "title": "x" * 300},
        {"id": "e1", "date": "2026-12-07", "overrides": {"2026-12-08": {"time": "25:99"}}},
        {"id": "e1", "date": "2026-12-07", "overrides": {"someday": {}}},
    ],
)
def test_what_the_other_box_sends_is_checked(raw):
    assert fed_calendar.clean_event(raw, busy=False) is None


def test_full_details_send_the_words_but_never_people_files_or_reminders(boxes):
    cal = _own()
    _event(cal, title="Lunch", location="Cafe", invitees=[{"user": "u-ada"}], reminders=[30], files=[{"path": "/x"}])
    _share(boxes, cal, detail="full", level="read")
    copy = _take(boxes)
    (ev,) = _copies(cs.load(), copy["id"])
    assert (ev["title"], ev["location"]) == ("Lunch", "Cafe")
    assert ev["invitees"] == [] and ev["reminders"] == [] and "files" not in ev and "u-ada" not in json.dumps(ev)


# --- who sees it on the friend's box ---------------------------------------------------------------------
def test_nobody_sees_a_friends_calendar_until_its_people_are_picked(boxes):
    cal = _own()
    _event(cal)
    _share(boxes, cal)
    boxes.be(B)
    fed_calendar.pull(A)
    store = cs.load()
    (copy,) = fed_calendar.theirs(store, A)
    assert copy["members"] == [] and not cs.can_read(copy, DEN) and not cs.can_read(copy, ADA)
    fed_calendar.set_people(copy["id"], ["u-den", "u-kit", "u-nobody"], None, "write", "green")
    copy = fed_calendar.theirs(cs.load(), A)[0]
    assert copy["members"] == ["u-den", "u-kit"] and copy["colour"] == "green"
    assert cs.can_change(copy, DEN) and cs.can_read(copy, KIT) and not cs.can_change(copy, KIT)  # kids look
    fed_calendar.set_people(copy["id"], None, True, None, None)
    copy = fed_calendar.theirs(cs.load(), A)[0]
    assert cs.can_read(copy, ADA) and not cs.can_read(copy, GUS)  # everyone at home, guests never
    with pytest.raises(CalendarError):
        fed_calendar.set_people(copy["id"], None, None, "admin", None)
    with pytest.raises(CalendarError):
        fed_calendar.set_people(copy["id"], None, None, None, "pink")
    with pytest.raises(CalendarError):
        fed_calendar.set_people("f" * 16, None, None, None, None)
    rows = fed_calendar.incoming(cs.load())
    assert rows[0]["box"] == "attic" and rows[0]["detail"] == "full" and "events" not in rows[0]


@pytest.mark.parametrize(
    ("detail", "theirs", "ours", "may"),
    [
        ("full", "write", "write", True),
        ("full", "write", "read", False),
        ("full", "read", "write", False),
        ("busy", "write", "write", False),
    ],
)
def test_each_person_gets_the_lower_of_both_levels(detail, theirs, ours, may):
    cal = {"id": "c", "kind": cs.FRIEND, "detail": detail, "theirs": theirs, "ours": ours, "members": ["u-den"]}
    cal["level"] = fed_calendar.level_of(cal)
    assert cs.can_change(cal, DEN) is may
    assert cs.can_change(cal, Who("u-den", "kid")) is False


def test_tasks_and_notes_never_go_into_a_friends_calendar(boxes):
    _share(boxes, _own())
    copy = _take(boxes)
    with pytest.raises(CalendarError) as e:
        cs.transact(lambda s: cs.changeable_or_refuse(s, copy["id"], DEN))
    assert e.value.code == "fedcal_events_only"


# --- trust and the share allow ---------------------------------------------------------------------------
def test_sharing_needs_the_trust_set_here(boxes):
    fed_pairing.set_trust(B, [])
    with pytest.raises(LinkError) as e:
        _share(boxes, _own())
    assert e.value.key == "no_sharing"
    fed_pairing.set_trust(B, ["sharing"])
    own = _own()
    for who in (KIT, GUS, ADA):  # a kid, a guest, an administrator: none shares another's own calendar
        with pytest.raises(CalendarError):
            fed_calendar.share(who, own, B, "x", "full", "read")
    with pytest.raises(LinkError):
        fed_calendar.share(SAM, own, "2" * 16, "x", "full", "read")  # no such friend
    with pytest.raises(CalendarError):
        fed_calendar.share(SAM, own, B, "x", "most", "read")
    with pytest.raises(CalendarError):
        fed_calendar.share(SAM, _family(), B, "Family", "full", "read")  # Family: administrators only
    assert fed_calendar.share(ADA, _family(), B, "Family", "busy", "read")["detail"] == "busy"


def test_a_friends_box_gets_nothing_once_the_trust_is_lowered(boxes):
    cal = _own()
    _event(cal, title="Lunch")
    share = _share(boxes, cal)
    copy = _take(boxes)
    assert _copies(cs.load(), copy["id"])
    boxes.be(A)
    fed_pairing.set_trust(B, [])
    boxes.be(B)
    for op, args in (("cal.list", {}), ("cal.pull", {"share": share["id"]}), ("cal.write", {"share": share["id"]})):
        with pytest.raises(LinkError) as e:
            peer_link.call(A, op, args)
        assert e.value.key == "refused"
    fed_calendar.pull(A)
    store = cs.load()
    assert fed_calendar.theirs(store, A) == [] and _copies(store, copy["id"]) == []


def test_a_friends_box_sees_only_what_is_shared_with_it(boxes):
    mine, family = _own(), _family()
    _event(family, title="Pizza night")
    share = _share(boxes, mine)
    boxes.be(B)
    said = peer_link.call(A, "cal.list", {})
    assert [s["id"] for s in said["shares"]] == [share["id"]]
    assert peer_link.call(A, "cal.pull", {"share": "0" * 16}) == {"gone": True}
    assert "Pizza" not in json.dumps(peer_link.call(A, "cal.pull", {"share": share["id"]}))


def test_stopping_a_share_takes_the_copy_away(boxes):
    share = _share(boxes, _own())
    copy = _take(boxes)
    boxes.be(A)
    fed_calendar.stop_share(SAM, share["id"], "sam")
    assert fed_calendar.nudge_due() == 1  # told at once
    boxes.be(B)
    assert A in fed_calendar._wanted
    fed_calendar.pull_due()
    assert cs.calendar(cs.load(), copy["id"]) is None


# --- writes ----------------------------------------------------------------------------------------------
WHEN = {"date": "2026-12-09", "time": "12:00", "end_date": "2026-12-09", "end_time": "13:00"}


def test_writes_are_refused_when_the_share_is_read_only(boxes):
    cal = _own()
    ev = _event(cal)
    share = _share(boxes, cal, detail="full", level="read")
    copy = _take(boxes, ours="write")
    assert copy["level"] == "read"
    with pytest.raises(CalendarError) as e:
        fed_calendar.add_event(DEN, copy["id"], {"title": "BBQ", **WHEN}, "den")
    assert e.value.status == 403
    # a box that asks anyway, past its own rules, is refused by the sharing box
    forged = {"share": share["id"], "do": "add", "fields": {"title": "BBQ", **WHEN}}
    assert peer_link.call(A, "cal.write", forged) == {"refused": "read_only"}
    change = {"share": share["id"], "do": "delete", "event": ev["id"], "version": cs.version_of(ev)}
    assert peer_link.call(A, "cal.write", change) == {"refused": "read_only"}
    events = _store_on(boxes, A)["events"]
    assert [e["title"] for e in events] == ["Football"]


def test_busy_only_takes_no_writes_whatever_is_asked(boxes):
    cal = _own()
    share = _share(boxes, cal, detail="busy", level="write")
    boxes.be(B)
    forged = {"share": share["id"], "do": "add", "fields": {"title": "BBQ", **WHEN}}
    assert peer_link.call(A, "cal.write", forged) == {"refused": "read_only"}


def test_a_friends_change_is_made_on_the_sharing_box_as_its_person(boxes):
    cal = _own()
    _share(boxes, cal)
    copy = _take(boxes)
    made = fed_calendar.add_event(DEN, copy["id"], {"title": "BBQ", "location": "Garden", **WHEN}, "den")
    assert made is not None and made["title"] == "BBQ" and made["calendar"] == copy["id"]
    there = next(e for e in _store_on(boxes, A)["events"] if e["title"] == "BBQ")
    assert there["by"] == f"fed:{B}" and there["by_friend"] == "den on cellar" and there["calendar"] == cal
    assert there["invitees"] == [] and there["reminders"] == []
    changed = fed_calendar.change_event(DEN, made["id"], {"title": "Barbecue"}, "all", "", cs.version_of(made), "den")
    assert changed is not None and changed["title"] == "Barbecue"
    there = next(e for e in _store_on(boxes, A)["events"] if e["id"] == there["id"])
    assert there["title"] == "Barbecue" and there["changed_by_friend"] == "den on cellar"
    assert fed_calendar.delete_event(DEN, made["id"], "all", "", "den") == "all"
    store_a = _store_on(boxes, A)
    assert not [e for e in store_a["events"] if e["id"] == there["id"]]
    boxes.be(A)
    assert [d["item"]["title"] for d in cs.deleted_for(store_a, SAM)] == ["Barbecue"]  # kept 30 days there
    boxes.be(B)
    assert _copies(cs.load(), copy["id"]) == []


def test_a_change_made_from_an_older_copy_is_refused(boxes):
    cal = _own()
    ev = _event(cal)
    _share(boxes, cal)
    copy = _take(boxes)
    (mine,) = _copies(cs.load(), copy["id"])
    with pytest.raises(CalendarError) as e:  # older than the copy here
        fed_calendar.change_event(DEN, mine["id"], {"title": "x"}, "all", "", "0.5", "den")
    assert e.value.status == 409
    boxes.be(A)
    cs.transact(lambda s: next(x for x in s["events"] if x["id"] == ev["id"]).update(title="Moved", updated_at=9.0))
    boxes.be(B)
    with pytest.raises(CalendarError) as e:  # changed on the sharing box since the copy was read
        fed_calendar.change_event(DEN, mine["id"], {"title": "Mine"}, "all", "", None, "den")
    assert e.value.code == "calendar_changed"
    assert next(x for x in _store_on(boxes, A)["events"] if x["id"] == ev["id"])["title"] == "Moved"


def test_a_forged_write_reaches_only_the_shared_calendar_and_the_events_words(boxes):
    mine, family = _own(), _family()
    other = _event(family, title="Pizza night")
    ev = _event(mine)
    share = _share(boxes, mine)
    boxes.be(B)
    base = {"share": share["id"], "do": "change", "scope": "all", "occ": ""}
    other_args = {**base, "event": other["id"], "version": cs.version_of(other), "fields": {"title": "x"}}
    assert peer_link.call(A, "cal.write", other_args) == {"refused": "gone"}
    for fields in ({"invitees": ["u-ada"]}, {"reminders": [5]}, {"calendar": family}, {"files": []}):
        said = peer_link.call(
            A, "cal.write", {**base, "event": ev["id"], "version": cs.version_of(ev), "fields": fields}
        )
        assert said["refused"] == "bad"
    said = peer_link.call(A, "cal.write", {**base, "do": "rename", "event": ev["id"], "version": cs.version_of(ev)})
    assert said == {"refused": "bad"}
    said = peer_link.call(A, "cal.write", {**base, "scope": "most", "event": ev["id"], "version": cs.version_of(ev)})
    assert said == {"refused": "bad"}
    assert peer_link.call(A, "cal.write", {"share": "0" * 16}) == {"refused": "gone"}
    assert {e["title"] for e in _store_on(boxes, A)["events"]} == {"Pizza night", "Football"}


def test_a_friends_box_makes_a_limited_number_of_events(boxes, monkeypatch):
    _share(boxes, _own())
    copy = _take(boxes)
    monkeypatch.setattr(fed_calendar, "MAX_FRIEND_ITEMS", 1)
    fed_calendar.add_event(DEN, copy["id"], {"title": "One", **WHEN}, "den")
    with pytest.raises(CalendarError) as e:
        fed_calendar.add_event(DEN, copy["id"], {"title": "Two", **WHEN}, "den")
    assert e.value.code == "fedcal_full"


def test_one_date_of_a_repeating_event_changes_on_its_own(boxes):
    cal = _own()
    _event(cal, rrule="FREQ=WEEKLY;BYDAY=MO;COUNT=4")
    _share(boxes, cal)
    copy = _take(boxes)
    (mine,) = _copies(cs.load(), copy["id"])
    fed_calendar.change_event(DEN, mine["id"], {"title": "Away game"}, "one", "2026-12-14", None, "den")
    (there,) = [e for e in _store_on(boxes, A)["events"] if e["calendar"] == cal]
    assert there["overrides"]["2026-12-14"]["title"] == "Away game" and there["title"] == "Football"
    assert fed_calendar.delete_event(DEN, mine["id"], "one", "2026-12-21", "den") == "one"
    assert "2026-12-21" in next(e for e in _store_on(boxes, A)["events"] if e["calendar"] == cal)["exdates"]


def test_a_box_that_is_away_refuses_changes_and_keeps_the_copy(boxes):
    cal = _own()
    _event(cal)
    _share(boxes, cal)
    copy = _take(boxes)
    boxes.away.add(A)
    with pytest.raises(CalendarError) as e:
        fed_calendar.add_event(DEN, copy["id"], {"title": "BBQ", **WHEN}, "den")
    assert e.value.status == 503 and "attic" in str(e.value)
    assert fed_calendar.pull(A) == 0
    store = cs.load()
    assert len(_copies(store, copy["id"])) == 1 and fed_calendar.theirs(store, A)[0]["away_since"]


# --- telling, unpairing --------------------------------------------------------------------------------
def test_a_change_on_the_sharing_box_reaches_the_friend_within_a_look(boxes):
    cal = _own()
    _share(boxes, cal)
    copy = _take(boxes)
    boxes.be(A)
    assert fed_calendar.nudge_due() == 1  # the share was new
    assert fed_calendar.nudge_due() == 0  # nothing changed since
    _event(cal, title="New one")
    assert fed_calendar.nudge_due() == 1
    boxes.be(B)
    fed_calendar.tick()
    assert [e["title"] for e in _copies(cs.load(), copy["id"])] == ["New one"]
    assert fed_calendar.pull_due() == 0  # read a moment ago, not asked again


def test_unpairing_ends_the_shares_and_the_copies_on_both_boxes(boxes):
    _share(boxes, _own())
    copy = _take(boxes)
    boxes.be(A)
    fed_pairing.unpair(B, "sam")
    assert fed_calendar.shares_for(cs.load(), SAM) == []
    boxes.be(B)
    assert cs.calendar(cs.load(), copy["id"]) is None


def test_nothing_runs_while_the_switch_is_off(boxes):
    _share(boxes, _own())
    boxes.be(B)
    peer_link.set_switch(False)
    fed_calendar.tick()
    assert fed_calendar.pull_due() == 0 and fed_calendar.theirs(cs.load()) == []
    with pytest.raises(LinkError):
        boxes.be(A)
        peer_link.set_switch(False)
        fed_calendar.share(SAM, _own(), B, "x", "full", "read")


def test_the_boxes_switch_alone_shares_no_calendar(boxes, monkeypatch):
    """Manage several boxes (ADR 0030) keeps the link answering; calendars follow Friends' Kiboto alone."""
    cal = _own()
    sid = _share(boxes, cal)["id"]
    peer_link.set_switch(False)
    monkeypatch.setattr(peer_link, "boxes_enabled", lambda: True)
    assert peer_link.enabled() and not peer_link.friends_enabled()
    assert fed_calendar._op_list(B, {}, {}) == {"shares": []}
    assert fed_calendar._op_pull(B, {"share": sid}, {}) == {"gone": True}
    assert fed_calendar._op_write(B, {"share": sid, "do": "add", "fields": {}}, {}) == {"refused": "gone"}
    assert fed_calendar.status(cs.load(), SAM)["on"] is False


# --- phones ----------------------------------------------------------------------------------------------
ICS = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//t//EN\r\nBEGIN:VEVENT\r\nUID:phone-1@example\r\n"
    "DTSTAMP:20261201T000000Z\r\nDTSTART:20261209T120000\r\nDTEND:20261209T130000\r\nSUMMARY:{title}\r\n"
    "END:VEVENT\r\nEND:VCALENDAR\r\n"
)


def test_a_phone_writes_into_a_friends_calendar_through_the_sharing_box(boxes):
    cal = _own()
    _share(boxes, cal)
    copy = _take(boxes)
    put = fed_calendar.phone_change
    body = ICS.format(title="From the phone").encode()
    assert put(DEN, copy["id"], "phone-1", "PUT", body, {"if-none-match": "*"}, "UTC") == 201
    (mine,) = _copies(cs.load(), copy["id"])
    assert mine["id"] == "phone-1" and mine["uid"] == "phone-1@example" and mine["title"] == "From the phone"
    assert [e["title"] for e in _store_on(boxes, A)["events"]] == ["From the phone"]
    assert put(DEN, copy["id"], "phone-1", "PUT", body, {"if-none-match": "*"}, "UTC") == 412
    assert put(DEN, copy["id"], "phone-1", "PUT", body, {"if-match": '"old"'}, "UTC") == 412
    assert put(DEN, copy["id"], "phone-1", "PUT", ICS.format(title="Changed").encode(), {}, "UTC") == 204
    assert [e["title"] for e in _store_on(boxes, A)["events"]] == ["Changed"]
    assert put(KIT, copy["id"], "phone-1", "DELETE", b"", {}, "UTC") in (403, 404)
    assert put(DEN, copy["id"], "phone-1", "DELETE", b"", {}, "UTC") == 204
    assert _store_on(boxes, A)["events"] == []
    assert put(DEN, copy["id"], "phone-1", "DELETE", b"", {}, "UTC") == 404
    assert put(DEN, copy["id"], "bad name!", "PUT", body, {}, "UTC") == 403
    assert put(DEN, copy["id"], "x", "PUT", b"not a calendar", {}, "UTC") == 403


def test_a_phone_cannot_move_events_in_or_out_or_write_a_read_only_one(boxes):
    cal = _own()
    _share(boxes, cal, level="read")
    copy = _take(boxes)
    boxes.be(B)
    mine = _own(DEN)
    _event(mine, id="local-1")
    body = ICS.format(title="x").encode()
    assert fed_calendar.phone_change(DEN, copy["id"], "local-1", "PUT", body, {}, "UTC") == 403
    assert fed_calendar.phone_change(DEN, copy["id"], "new-1", "PUT", body, {}, "UTC") == 403
    assert fed_calendar.phone_change(DEN, mine, "new-1", "PUT", body, {}, "UTC") == 403


# --- the routes: Calendar's Settings, the window and phones ------------------------------------------------
def _account(client, role="share_user"):
    import secrets

    from backend.users_db import create_user

    name = f"fed{secrets.token_hex(3)}"
    user = create_user(name, name, "GoodPass123!", role_id=role)
    r = client.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"})
    assert r.status_code == 200, r.text
    return user, {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture
def routes(client, auth_headers, tmp_path, monkeypatch):
    """Two boxes paired; sam on the sharing box shares My calendar full, read and write; on the friend's
    box an administrator gives it to den and kit. Ends on the friend's box."""
    from backend.services import web_push

    monkeypatch.setattr(web_push, "notify", lambda *a, **k: {})
    boxes = Boxes(tmp_path, monkeypatch, people=False)
    boxes.pair()
    sam, sam_h = _account(client)
    den, den_h = _account(client)
    kit, kit_h = _account(client, "kid")
    week = "/api/calendar/overview?start=2026-12-07&end=2026-12-13"
    mine = next(c for c in client.get(week, headers=sam_h).json()["calendars"] if c.get("main"))
    seen = client.get("/api/calendar/friends", headers=sam_h).json()
    assert seen["on"] and seen["friends"] == [{"id": B, "name": "cellar", "sharing": True}]
    assert mine["id"] in [c["id"] for c in seen["shareable"]] and seen.get("incoming") is None
    body = {"calendar": mine["id"], "peer": B, "name": "Sam", "detail": "busy", "level": "read"}
    r = client.post("/api/calendar/friends/shares", json=body, headers=sam_h)
    assert r.status_code == 200, r.text
    sid = r.json()["share"]["id"]
    r = client.patch(f"/api/calendar/friends/shares/{sid}", json={"detail": "full", "level": "write"}, headers=sam_h)
    assert r.status_code == 200 and r.json()["share"]["level"] == "write"
    assert client.post("/api/calendar/friends/shares", json=body, headers=kit_h).status_code == 404
    assert client.patch(f"/api/calendar/friends/shares/{sid}", json={}, headers=den_h).status_code == 404
    client.post("/api/calendar/events", json={"title": "Lunch", "date": "2026-12-08"}, headers=sam_h)
    boxes.be(B)
    assert client.post("/api/calendar/friends/sync", headers=auth_headers).json()["changed"] >= 1
    (cal,) = client.get("/api/calendar/friends", headers=auth_headers).json()["incoming"]
    people = {"members": [den["id"], kit["id"]], "level": "write"}
    r = client.patch(f"/api/calendar/friends/incoming/{cal['id']}", json=people, headers=auth_headers)
    assert r.status_code == 200 and r.json()["calendar"]["level"] == "write"
    assert client.patch(f"/api/calendar/friends/incoming/{cal['id']}", json=people, headers=den_h).status_code == 403
    return {"boxes": boxes, "cal": cal, "sid": sid, "sam": sam_h, "den": den_h, "kit": kit_h, "week": week}


def test_the_calendar_window_shows_and_changes_a_friends_calendar(client, routes):
    den, cal, week = routes["den"], routes["cal"], routes["week"]
    seen = client.get(week, headers=den).json()
    friend = next(c for c in seen["calendars"] if c["id"] == cal["id"])
    assert friend["kind"] == "friend" and friend["box"] == "attic" and friend["can_change"] is True
    assert [e["title"] for e in seen["events"] if e["calendar"] == cal["id"]] == ["Lunch"]
    new = {"calendar": cal["id"], "title": "BBQ", "date": "2026-12-09", "time": "12:00"}
    r = client.post("/api/calendar/events", json=new, headers=den)
    assert r.status_code == 200, r.text
    ev = r.json()["event"]
    assert ev["title"] == "BBQ" and ev["calendar"] == cal["id"]
    r = client.post("/api/calendar/events", json={**new, "invitees": ["x"]}, headers=den)
    assert r.status_code == 422 and r.json()["error"] == "fedcal_no_people"
    url = f"/api/calendar/events/{ev['id']}"
    r = client.patch(url, json={"title": "Barbecue", "version": ev["version"]}, headers=den)
    assert r.status_code == 200 and r.json()["event"]["title"] == "Barbecue"
    assert client.patch(url, json={"notify_me": True}, headers=den).status_code == 200  # nothing to send
    r = client.patch(url, json={"calendar": "0" * 16}, headers=den)
    assert r.status_code == 422 and r.json()["error"] == "fedcal_events_only"
    r = client.post("/api/calendar/tasks", json={"calendar": cal["id"], "title": "Buy coal"}, headers=den)
    assert r.status_code == 422 and r.json()["error"] == "fedcal_events_only"
    r = client.post("/api/calendar/events", json=new, headers=routes["kit"])
    assert r.status_code == 403  # kids look only
    assert client.delete(url, headers=den).json()["deleted"] == "all"
    routes["boxes"].be(A)
    week_a = client.get(week, headers=routes["sam"]).json()
    assert [e["title"] for e in week_a["events"]] == ["Lunch"]
    assert client.delete(f"/api/calendar/friends/shares/{routes['sid']}", headers=routes["sam"]).status_code == 200


def test_an_event_made_by_a_friend_says_who_made_it(client, routes):
    r = client.post(
        "/api/calendar/events",
        json={"calendar": routes["cal"]["id"], "title": "BBQ", "date": "2026-12-09"},
        headers=routes["den"],
    )
    assert r.status_code == 200, r.text
    routes["boxes"].be(A)
    seen = client.get(routes["week"], headers=routes["sam"]).json()
    made = next(e for e in seen["events"] if e["title"] == "BBQ")
    assert made["by"].endswith(" on cellar")


def test_a_friends_box_that_is_away_is_said(client, routes):
    routes["boxes"].away.add(A)
    r = client.post(
        "/api/calendar/events",
        json={"calendar": routes["cal"]["id"], "title": "BBQ", "date": "2026-12-09"},
        headers=routes["den"],
    )
    assert r.status_code == 503 and r.json()["error"] == "fedcal_away"


def test_a_phone_sees_a_friends_calendar_by_its_box_and_busy_in_its_words(client, auth_headers, routes, monkeypatch):
    from backend import rate_limit
    from backend.services import firewall, ssrf_guard
    from tests.test_caldav1_server import _basic, _discover, _hrefs, _password, _phone_client, _phones_on, _prop

    monkeypatch.setattr(firewall, "home", lambda *_a, **_kw: (("192.0.2.0/24",), ()))
    monkeypatch.setattr(ssrf_guard, "container_networks", lambda: [])
    rate_limit.reset()
    boxes, cal = routes["boxes"], routes["cal"]
    boxes.be(A)
    r = client.patch(f"/api/calendar/friends/shares/{routes['sid']}", json={"detail": "busy"}, headers=routes["sam"])
    assert r.status_code == 200
    boxes.be(B)
    fed_calendar.pull(A)
    _phones_on(client, auth_headers)
    me = client.get("/api/auth/me", headers=routes["den"]).json()
    auth = _basic(me["username"], _password(client, routes["den"]))
    phone = _phone_client()
    _p, home, tree = _discover(phone, auth)
    names = {_prop(tree, h, "d:displayname").text: h for h in _hrefs(tree) if h != home}
    href = names["Sam (attic)"]
    (ev,) = _copies(cs.load(), cal["id"])
    got = phone.get(f"{href}{ev['id']}.ics", headers=auth)
    assert got.status_code == 200 and "SUMMARY:Busy" in got.text and "Lunch" not in got.text
    put = phone.put(
        f"{href}new-1.ics", content=ICS.format(title="x").encode(), headers={**auth, "Content-Type": "text/calendar"}
    )
    assert put.status_code == 403  # busy only: to look at


def test_the_scheduler_looks_once_a_minute_while_it_is_on(monkeypatch):
    from backend.services import scheduler

    ran = []
    monkeypatch.setattr(scheduler, "_FRIENDS_CALENDARS", {"at": 0.0})
    monkeypatch.setattr(scheduler, "on_its_own", lambda name, fn, *a: fn(*a))
    monkeypatch.setattr(fed_calendar, "tick", ran.append)
    monkeypatch.setattr(peer_link, "friends_enabled", lambda: True)
    scheduler._maybe_friends_calendars(100.0)
    scheduler._maybe_friends_calendars(120.0)
    assert ran == [100.0]

    def broken(_now):
        raise OSError("disk")

    monkeypatch.setattr(fed_calendar, "tick", broken)
    scheduler._maybe_friends_calendars(200.0)  # said in the log, never raised
    monkeypatch.setattr(fed_calendar, "tick", ran.append)
    monkeypatch.setattr(peer_link, "friends_enabled", lambda: False)
    scheduler._maybe_friends_calendars(300.0)
    assert ran == [100.0]
