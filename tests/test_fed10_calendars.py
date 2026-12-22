"""Friends' Kiboto fed-10 (ADR 0028, after F8): the rest of friends' calendars.

Two boxes in one test, as in test_fed8_calendars: the sharing box (A, "attic") and the friend's box (B,
"cellar"). Proven here: the friend's box's people answer an event that invites their box, and the sharing
box keeps each answer with the person and the box (refused on a read-only or busy-only share and on an
event that does not invite that box); tasks and day notes travel with full details only and change only
where both boxes allow it, stale changes refused and deletes kept 30 days; an event moves between a box's
own calendars and into or out of a friend's calendar as "made there, then deleted here", never undoing a
newer change and taking the new one back when the delete is refused."""

import json

import pytest

from backend.services import calendar_store as cs
from backend.services import fed_calendar, peer_link
from backend.services.calendar_store import CalendarError, Who
from tests.test_fed8_calendars import (
    ICS,
    A,
    B,
    Boxes,
    _account,
    _copies,
    _event,
    _family,
    _own,
    _share,
    _store_on,
    _take,
)

SAM = Who("u-sam", "adult")  # on the sharing box
DEN = Who("u-den", "adult")  # on the friend's box
KIT = Who("u-kit", "kid")
TODO = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//t//EN\r\nBEGIN:VTODO\r\nUID:todo-1@example\r\n"
    "DTSTAMP:20261201T000000Z\r\nSUMMARY:{title}\r\nDUE;VALUE=DATE:20261210\r\nEND:VTODO\r\nEND:VCALENDAR\r\n"
)


@pytest.fixture
def boxes(tmp_path, monkeypatch):
    b = Boxes(tmp_path, monkeypatch)
    b.pair()
    return b


def _invite_box(boxes, cal_id, **kw):
    """An event on A's calendar that invites B's people to answer; ends on A."""
    boxes.be(A)
    return _event(cal_id, boxes=[B], **kw)


def _task(cal_id, **kw):
    item = {"id": cs.new_id(), "calendar": cal_id, "title": "Buy coal", "due": "", "notes": "", "done": False}
    item.update({"done_at": 0, "by": "u-sam", "created_at": 1.0, "updated_at": 1.0, **kw})
    cs.transact(lambda s: s.setdefault("tasks", []).append(item))
    return item


def _note(cal_id, **kw):
    item = {"id": cs.new_id(), "calendar": cal_id, "date": "2026-12-09", "text": "Bring the green book"}
    item.update({"by": "u-sam", "created_at": 1.0, "updated_at": 1.0, **kw})
    cs.transact(lambda s: s.setdefault("day_notes", []).append(item))
    return item


def _on(boxes, box, key):
    return _store_on(boxes, box).get(key, [])


# --- answering an invitation from the friend's box ------------------------------------------------------------
def test_the_friends_people_answer_an_event_that_invites_their_box(boxes):
    cal = _own()
    _invite_box(boxes, cal, title="Garden party", invitees=[{"user": "u-ada", "answer": "yes"}])
    _share(boxes, cal)
    copy = _take(boxes)
    (mine,) = _copies(cs.load(), copy["id"])
    assert mine["ask"] is True and mine["answers"] == []
    assert "u-ada" not in json.dumps(mine)  # people at home never leave the sharing box
    assert fed_calendar.asked_view(mine, DEN) == {"invited": {"answer": "", "by": ""}, "box_answers": []}
    version = cs.version_of(_on(boxes, A, "events")[0])
    fed_calendar.answer(DEN, mine["id"], "yes", "den")
    (kept,) = _on(boxes, A, "events")
    (said,) = kept["box_answers"]
    assert (said["peer"], said["person"], said["answer"]) == (B, "den", "yes")
    assert said["pid"] == fed_calendar.pid_of(DEN.uid) and DEN.uid not in json.dumps(kept)
    assert cs.version_of(kept) == version  # an answer is no change: a friend's edit made before still counts
    (mine,) = _copies(cs.load(), copy["id"])
    assert fed_calendar.asked_view(mine, DEN)["invited"]["answer"] == "yes"
    assert fed_calendar.asked_view(mine, Who("u-other", "adult"))["invited"]["answer"] == ""
    fed_calendar.answer(DEN, mine["id"], "maybe", "den")  # a new answer replaces theirs
    assert [a["answer"] for a in _on(boxes, A, "events")[0]["box_answers"]] == ["maybe"]
    boxes.be(A)
    (view,) = fed_calendar.box_view(cs.load()["events"][0])
    assert view == {"id": B, "name": "cellar", "answers": [{"person": "den", "answer": "maybe"}]}


def test_answers_are_refused_on_read_only_busy_only_or_uninvited_events(boxes):
    cal = _own()
    _invite_box(boxes, cal)
    _event(cal, title="Not asking")
    _share(boxes, cal, level="read")
    copy = _take(boxes, ours="write")
    asked = next(e for e in _copies(cs.load(), copy["id"]) if e.get("ask"))
    with pytest.raises(CalendarError) as e:
        fed_calendar.answer(DEN, asked["id"], "yes", "den")
    assert e.value.code == "calendar_look_only"  # read only: the lower level wins
    boxes.be(A)
    sid = fed_calendar.shares_for(cs.load(), SAM)[0]["id"]
    fed_calendar.change_share(SAM, sid, "full", "write")
    boxes.be(B)
    fed_calendar.pull(A)
    plain = next(e for e in _copies(cs.load(), copy["id"]) if not e.get("ask"))
    with pytest.raises(CalendarError) as e:
        fed_calendar.answer(DEN, plain["id"], "yes", "den")
    assert e.value.code == "calendar_not_invited"
    with pytest.raises(CalendarError) as e:
        fed_calendar.answer(KIT, asked["id"], "yes", "kit")
    assert e.value.status in (403, 404)  # kids look only
    with pytest.raises(CalendarError):
        fed_calendar.answer(DEN, asked["id"], "perhaps", "den")
    # a forged answer to an event that does not invite the box, sent straight over the link
    boxes.be(B)
    said = peer_link.call(
        A,
        "cal.write",
        {
            "share": copy["share"],
            "do": "answer",
            "event": plain["remote"],
            "answer": "yes",
            "pid": "a" * 16,
            "person": "x",
        },
    )
    assert said == {"refused": "not_invited"}
    boxes.be(A)
    fed_calendar.change_share(SAM, sid, "busy", "read")
    boxes.be(B)
    fed_calendar.pull(A)
    busy = _copies(cs.load(), copy["id"])
    assert busy and not any(e.get("ask") or e.get("answers") for e in busy)  # busy only: nothing to answer
    said = peer_link.call(
        A,
        "cal.write",
        {
            "share": copy["share"],
            "do": "answer",
            "event": asked["remote"],
            "answer": "yes",
            "pid": "a" * 16,
            "person": "x",
        },
    )
    assert said == {"refused": "read_only"}


def test_an_event_invites_only_boxes_its_calendar_is_shared_with_to_change(boxes):
    cal, fam = _own(), _family()
    _share(boxes, cal, level="read")
    boxes.be(A)
    assert fed_calendar.boxes_for(cal) == []
    with pytest.raises(CalendarError) as e:
        fed_calendar.checked_boxes(cal, [B])
    assert e.value.code == "fedcal_bad_box"
    _share(boxes, fam, level="write", who=Who("u-ada", "admin", True))
    boxes.be(A)
    assert fed_calendar.boxes_for(fam) == [{"id": B, "name": "cellar"}]
    assert fed_calendar.checked_boxes(fam, [B, B]) == [B]
    assert fed_calendar.kept_boxes({"calendar": cal, "boxes": [B]}) == []
    assert fed_calendar.kept_boxes({"calendar": fam, "boxes": [B]}) == [B]
    with pytest.raises(CalendarError):
        fed_calendar.checked_boxes(fam, ["f" * 16])


def test_the_answers_sent_back_are_checked():
    raw = {"id": "e1", "date": "2026-12-07", "ask": True}
    raw["answers"] = [
        {"pid": "a" * 16, "person": "den\x07", "answer": "yes"},
        {"pid": "../x", "person": "x", "answer": "yes"},
        {"pid": "b" * 16, "person": "x", "answer": "always"},
        "nonsense",
    ]
    ev = fed_calendar.clean_event(raw, busy=False)
    assert ev is not None and ev["answers"] == [{"pid": "a" * 16, "person": "den", "answer": "yes"}]
    assert "ask" not in (fed_calendar.clean_event(raw, busy=True) or {})


# --- tasks and day notes in a shared calendar -------------------------------------------------------------------
def test_tasks_and_notes_travel_with_full_details_only(boxes):
    cal = _own()
    _task(cal, title="Buy coal", notes="two bags", due="2026-12-10")
    _task(cal, title="Old one", done=True, done_at=5.0)
    _note(cal)
    _share(boxes, cal, detail="busy")
    copy = _take(boxes)
    store = cs.load()
    assert not [t for t in store.get("tasks", []) if t["calendar"] == copy["id"]]
    assert not [n for n in store.get("day_notes", []) if n["calendar"] == copy["id"]]
    assert not [s for s in ("Buy coal", "Bring the green") for m in boxes.said if s in m]
    boxes.be(A)
    sid = fed_calendar.shares_for(cs.load(), SAM)[0]["id"]
    fed_calendar.change_share(SAM, sid, "full", "read")
    boxes.be(B)
    fed_calendar.pull(A)
    store = cs.load()
    tasks = sorted((t["title"], t["due"], t["done"]) for t in store["tasks"] if t["calendar"] == copy["id"])
    assert tasks == [("Buy coal", "2026-12-10", False), ("Old one", "", True)]
    (note,) = [n for n in store["day_notes"] if n["calendar"] == copy["id"]]
    assert note["text"] == "Bring the green book" and note["by"] == "" and "u-sam" not in json.dumps(note)
    with pytest.raises(CalendarError) as e:  # to look at only: no change
        fed_calendar.add_item(DEN, "task", copy["id"], {"title": "x"}, "den")
    assert e.value.code == "calendar_look_only"
    fed_calendar.forget(A)
    store = cs.load()
    assert not [i for k in ("tasks", "day_notes") for i in store.get(k, []) if i["calendar"] == copy["id"]]


def test_a_friend_adds_ticks_and_deletes_tasks_and_notes_on_the_sharing_box(boxes):
    cal = _own()
    _share(boxes, cal)
    copy = _take(boxes)
    made = fed_calendar.add_item(DEN, "task", copy["id"], {"title": "Buy coal", "due": "2026-12-10"}, "den")
    assert made is not None and made["title"] == "Buy coal" and made["calendar"] == copy["id"]
    (there,) = _on(boxes, A, "tasks")
    assert there["by"] == f"fed:{B}" and there["by_friend"] == "den on cellar" and there["due"] == "2026-12-10"
    ticked = fed_calendar.change_item(DEN, "task", made["id"], {"done": True}, "den")
    assert ticked is not None and ticked["done"] is True
    assert _on(boxes, A, "tasks")[0]["done"] is True and _on(boxes, A, "tasks")[0]["done_at"] > 0
    note = fed_calendar.add_item(DEN, "note", copy["id"], {"date": "2026-12-09", "text": "Gate code 4"}, "den")
    assert note is not None and note["text"] == "Gate code 4"
    fed_calendar.change_item(DEN, "note", note["id"], {"text": "Gate code 5"}, "den")
    assert _on(boxes, A, "day_notes")[0]["text"] == "Gate code 5"
    fed_calendar.delete_item(DEN, "task", made["id"], "den")
    fed_calendar.delete_item(DEN, "note", note["id"], "den")
    assert _on(boxes, A, "tasks") == [] and _on(boxes, A, "day_notes") == []
    kept = _on(boxes, A, "deleted")
    assert sorted(d["kind"] for d in kept) == ["note", "task"] and {d["by"] for d in kept} == {f"fed:{B}"}
    with pytest.raises(CalendarError):
        fed_calendar.change_item(KIT, "task", made["id"], {"done": True}, "kit")
    with pytest.raises(CalendarError):
        fed_calendar.add_item(DEN, "task", copy["id"], {"title": ""}, "den")
    with pytest.raises(CalendarError):
        fed_calendar.add_item(DEN, "note", copy["id"], {"date": "soon", "text": "x"}, "den")


def test_a_stale_change_to_a_friends_task_is_refused(boxes):
    cal = _own()
    task = _task(cal)
    _share(boxes, cal)
    copy = _take(boxes)
    (mine,) = [t for t in cs.load()["tasks"] if t["calendar"] == copy["id"]]
    boxes.be(A)
    cs.transact(lambda s: next(t for t in s["tasks"] if t["id"] == task["id"]).update(title="Changed", updated_at=9.0))
    boxes.be(B)
    with pytest.raises(CalendarError) as e:
        fed_calendar.change_item(DEN, "task", mine["id"], {"done": True}, "den")
    assert e.value.code == "calendar_changed" and e.value.status == 409
    assert _on(boxes, A, "tasks")[0]["done"] is False


def test_a_forged_item_write_touches_only_the_shared_calendar_and_its_words(boxes):
    cal, other = _own(), _family()
    secret = _task(other, title="Family secret")
    _share(boxes, cal)
    copy = _take(boxes)
    send = lambda args: peer_link.call(A, "cal.write", {"share": copy["share"], **args})  # noqa: E731
    boxes.be(B)
    assert send({"kind": "task", "do": "delete", "item": secret["id"], "version": "1.0"}) == {"refused": "gone"}
    assert send({"kind": "task", "do": "add", "fields": {"title": "x", "by": "u-ada"}})["refused"] == "bad"
    assert (
        send({"kind": "note", "do": "add", "fields": {"date": "2026-12-09", "text": "x", "calendar": "y"}})["refused"]
        == "bad"
    )
    assert send({"kind": "contact", "do": "add", "fields": {}}) == {"refused": "bad"}
    assert send({"kind": "task", "do": "add", "fields": {"title": "x", "done": "yes"}})["refused"] == "bad"
    assert [t["title"] for t in _on(boxes, A, "tasks")] == ["Family secret"]


@pytest.mark.parametrize(
    "raw",
    [
        None,
        {"id": "../x", "title": "x"},
        {"id": "t1", "title": ""},
        {"id": "t1", "title": "x", "due": "tomorrow"},
        {"id": "t1", "title": "x" * 300},
        {"id": "t1", "title": "x", "notes": 5},
    ],
)
def test_the_tasks_the_other_box_sends_are_checked(raw):
    assert fed_calendar.clean_task(raw) is None


def test_odd_task_and_note_values_are_kept_safe():
    task = fed_calendar.clean_task({"id": "t1", "title": "x", "done": True, "done_at": float("nan")})
    assert task is not None and task["done"] is True and task["done_at"] == 0
    assert fed_calendar.clean_task({"id": "t1", "title": "x", "done": "yes", "done_at": 5})["done"] is False
    assert fed_calendar.clean_note({"id": "n1", "date": "2026-12-09", "text": ""}) is None
    assert fed_calendar.clean_note({"id": "n1", "date": "soon", "text": "x"}) is None


def test_a_phone_makes_and_ticks_a_task_in_a_friends_calendar(boxes):
    cal = _own()
    _share(boxes, cal)
    copy = _take(boxes)
    put = fed_calendar.phone_change
    assert (
        put(DEN, copy["id"], "todo-1", "PUT", TODO.format(title="Coal").encode(), {"if-none-match": "*"}, "UTC") == 201
    )
    (mine,) = [t for t in cs.load()["tasks"] if t["calendar"] == copy["id"]]
    assert mine["id"] == "todo-1" and mine["uid"] == "todo-1@example" and mine["due"] == "2026-12-10"
    assert [t["title"] for t in _on(boxes, A, "tasks")] == ["Coal"]
    done = TODO.format(title="Coal").replace("END:VTODO", "STATUS:COMPLETED\r\nEND:VTODO").encode()
    assert put(DEN, copy["id"], "todo-1", "PUT", done, {}, "UTC") == 204
    assert _on(boxes, A, "tasks")[0]["done"] is True
    assert put(DEN, copy["id"], "todo-1", "PUT", ICS.format(title="x").encode(), {}, "UTC") == 403  # not a task now
    assert put(DEN, copy["id"], "todo-1", "DELETE", b"", {}, "UTC") == 204
    assert _on(boxes, A, "tasks") == []


# --- moving an event between calendars --------------------------------------------------------------------------
def test_an_event_moves_from_a_box_into_a_friends_calendar(boxes):
    cal = _own()
    _share(boxes, cal)
    copy = _take(boxes)
    boxes.be(B)
    mine = _own(DEN)
    ev = _event(mine, by="u-den", title="Dinner", location="Our place", reminders=[30], rrule="FREQ=WEEKLY")
    moved = fed_calendar.move_event(DEN, ev["id"], copy["id"], cs.version_of(ev), "den")
    assert moved is not None and moved["calendar"] == copy["id"] and moved["title"] == "Dinner"
    (there,) = _on(boxes, A, "events")
    assert (there["title"], there["location"], there["rrule"]) == ("Dinner", "Our place", "FREQ=WEEKLY")
    assert there["reminders"] == [] and there["by_friend"] == "den on cellar"
    store = cs.load()
    assert [e["id"] for e in store["events"] if e["calendar"] == mine] == []
    assert [d["id"] for d in store["deleted"]] == [ev["id"]]  # kept 30 days in Recently deleted


def test_an_event_moves_out_of_a_friends_calendar_into_ones_own(boxes):
    cal = _own()
    _event(cal, title="Lunch")
    _share(boxes, cal)
    copy = _take(boxes)
    (theirs,) = _copies(cs.load(), copy["id"])
    mine = _own(DEN)
    moved = fed_calendar.move_event(DEN, theirs["id"], mine, cs.version_of(theirs), "den")
    assert moved is not None and moved["calendar"] == mine and moved["title"] == "Lunch" and moved["by"] == DEN.uid
    assert _on(boxes, A, "events") == []
    assert [d["by"] for d in _on(boxes, A, "deleted")] == [f"fed:{B}"]
    assert _copies(cs.load(), copy["id"]) == []


def test_a_refused_move_takes_the_new_event_back(boxes):
    cal = _own()
    kept = _event(cal, title="Lunch")
    _share(boxes, cal)
    copy = _take(boxes)
    (theirs,) = _copies(cs.load(), copy["id"])
    boxes.be(A)
    cs.transact(lambda s: next(e for e in s["events"] if e["id"] == kept["id"]).update(title="Brunch", updated_at=7.0))
    boxes.be(B)
    mine = _own(DEN)
    with pytest.raises(CalendarError) as e:
        fed_calendar.move_event(DEN, theirs["id"], mine, None, "den")
    assert e.value.code == "calendar_changed"
    assert [e["title"] for e in cs.load()["events"] if e["calendar"] == mine] == []  # taken back here
    assert [e["title"] for e in _on(boxes, A, "events")] == ["Brunch"]  # the newer change stays
    ev = _event(mine, by="u-den", title="Tea")
    boxes.away.add(A)
    with pytest.raises(CalendarError) as e:
        fed_calendar.move_event(DEN, ev["id"], copy["id"], None, "den")
    assert e.value.code == "fedcal_away"
    assert [x["title"] for x in cs.load()["events"] if x["calendar"] == mine] == ["Tea"]


def test_a_move_out_of_ones_own_calendar_takes_the_friends_one_back_when_refused(boxes, monkeypatch):
    cal = _own()
    _share(boxes, cal)
    copy = _take(boxes)
    boxes.be(B)
    mine = _own(DEN)
    ev = _event(mine, by="u-den", title="Tea")

    def changed_meanwhile(store, event_id, version, who):
        raise CalendarError(409, "changed", "calendar_changed")

    monkeypatch.setattr(fed_calendar, "_delete_here", changed_meanwhile)
    with pytest.raises(CalendarError):
        fed_calendar.move_event(DEN, ev["id"], copy["id"], cs.version_of(ev), "den")
    assert _on(boxes, A, "events") == []  # made there, then taken back (into its Recently deleted)
    assert [x["title"] for x in cs.load()["events"] if x["calendar"] == mine] == ["Tea"]


def test_a_move_is_refused_where_either_side_only_looks_or_people_are_invited(boxes):
    cal = _own()
    _event(cal, title="Lunch")
    _share(boxes, cal, level="read")
    copy = _take(boxes)
    (theirs,) = _copies(cs.load(), copy["id"])
    mine = _own(DEN)
    with pytest.raises(CalendarError) as e:
        fed_calendar.move_event(DEN, theirs["id"], mine, None, "den")
    assert e.value.code == "calendar_look_only"
    ev = _event(mine, by="u-den", title="Tea")
    with pytest.raises(CalendarError) as e:
        fed_calendar.move_event(DEN, ev["id"], copy["id"], None, "den")
    assert e.value.code == "calendar_look_only"
    boxes.be(A)
    sid = fed_calendar.shares_for(cs.load(), SAM)[0]["id"]
    fed_calendar.change_share(SAM, sid, "full", "write")
    boxes.be(B)
    fed_calendar.pull(A)
    people = _event(mine, by="u-den", title="Party", invitees=[{"user": "u-kit", "answer": ""}])
    with pytest.raises(CalendarError) as e:
        fed_calendar.move_event(DEN, people["id"], copy["id"], None, "den")
    assert e.value.code == "fedcal_move_people"
    with pytest.raises(CalendarError) as e:
        fed_calendar.move_event(DEN, ev["id"], copy["id"], "0.5", "den")
    assert e.value.code == "calendar_changed"
    assert fed_calendar.move_event(DEN, ev["id"], mine, None, "den")["id"] == ev["id"]  # where it is already
    assert fed_calendar.moves_across(cs.load(), ev, copy["id"]) and not fed_calendar.moves_across(cs.load(), ev, mine)


# --- the routes --------------------------------------------------------------------------------------------------
@pytest.fixture
def routes(client, auth_headers, tmp_path, monkeypatch):
    """Two boxes paired; sam on the sharing box shares My calendar full, read and write; on the friend's box
    an administrator gives it to den (to change). Ends on the friend's box."""
    from backend.services import web_push

    monkeypatch.setattr(web_push, "notify", lambda *a, **k: {})
    boxes = Boxes(tmp_path, monkeypatch, people=False)
    boxes.pair()
    sam, sam_h = _account(client)
    den, den_h = _account(client)
    week = "/api/calendar/overview?start=2026-12-07&end=2026-12-13"
    mine = next(c for c in client.get(week, headers=sam_h).json()["calendars"] if c.get("main"))
    body = {"calendar": mine["id"], "peer": B, "name": "Sam", "detail": "full", "level": "write"}
    assert client.post("/api/calendar/friends/shares", json=body, headers=sam_h).status_code == 200
    boxes.be(B)
    client.post("/api/calendar/friends/sync", headers=auth_headers)
    (cal,) = client.get("/api/calendar/friends", headers=auth_headers).json()["incoming"]
    people = {"members": [den["id"]], "level": "write"}
    assert (
        client.patch(f"/api/calendar/friends/incoming/{cal['id']}", json=people, headers=auth_headers).status_code
        == 200
    )
    return {"boxes": boxes, "cal": cal, "mine": mine, "sam": sam_h, "den": den_h, "week": week}


def test_the_window_invites_a_box_and_its_people_answer(client, routes):
    boxes, sam, den, week = routes["boxes"], routes["sam"], routes["den"], routes["week"]
    boxes.be(A)
    seen = client.get(week, headers=sam).json()
    mine = next(c for c in seen["calendars"] if c["id"] == routes["mine"]["id"])
    assert mine["boxes"] == [{"id": B, "name": "cellar"}]
    new = {"title": "Garden party", "date": "2026-12-12", "time": "15:00", "boxes": [B]}
    r = client.post("/api/calendar/events", json=new, headers=sam)
    assert r.status_code == 200, r.text
    ev = r.json()["event"]
    assert ev["boxes"] == [{"id": B, "name": "cellar", "answers": []}]
    bad = client.post("/api/calendar/events", json={**new, "boxes": ["f" * 16]}, headers=sam)
    assert bad.status_code == 422 and bad.json()["error"] == "fedcal_bad_box"
    boxes.be(B)
    client.post("/api/calendar/friends/sync", headers=routes["den"])
    fed_calendar.pull(A)
    theirs = next(e for e in client.get(week, headers=den).json()["events"] if e["title"] == "Garden party")
    assert theirs["invited"] == {"answer": "", "by": ""} and theirs["box_answers"] == []
    r = client.post(f"/api/calendar/events/{theirs['id']}/answer", json={"answer": "yes"}, headers=den)
    assert r.status_code == 200, r.text
    assert r.json()["event"]["invited"]["answer"] == "yes"
    boxes.be(A)
    r = client.get(f"/api/calendar/events/{ev['id']}", headers=sam)
    (row,) = r.json()["event"]["boxes"]
    assert row["name"] == "cellar" and row["answers"][0]["answer"] == "yes"
    r = client.patch(f"/api/calendar/events/{ev['id']}", json={"boxes": []}, headers=sam)
    assert r.status_code == 200 and "boxes" not in r.json()["event"]


def test_the_window_adds_tasks_and_notes_to_a_friends_calendar(client, routes):
    boxes, den, cal = routes["boxes"], routes["den"], routes["cal"]
    r = client.post(
        "/api/calendar/tasks", json={"calendar": cal["id"], "title": "Buy coal", "due": "2026-12-10"}, headers=den
    )
    assert r.status_code == 200, r.text
    task = r.json()["task"]
    assert task["title"] == "Buy coal" and task["calendar"] == cal["id"]
    r = client.post("/api/calendar/tasks", json={"calendar": cal["id"], "title": "x", "due": "soon"}, headers=den)
    assert r.status_code == 422
    r = client.patch(f"/api/calendar/tasks/{task['id']}", json={"done": True}, headers=den)
    assert r.status_code == 200 and r.json()["task"]["done"] is True
    r = client.patch(f"/api/calendar/tasks/{task['id']}", json={"calendar": "0" * 16}, headers=den)
    assert r.status_code == 422 and r.json()["error"] == "fedcal_move_task"
    r = client.post(
        "/api/calendar/day-notes", json={"calendar": cal["id"], "date": "2026-12-09", "text": "Gate 4"}, headers=den
    )
    assert r.status_code == 200, r.text
    note = r.json()["note"]
    r = client.patch(f"/api/calendar/day-notes/{note['id']}", json={"text": "Gate 5"}, headers=den)
    assert r.status_code == 200 and r.json()["note"]["text"] == "Gate 5"
    seen = client.get(routes["week"], headers=den).json()
    assert [n.get("box") for n in seen["notes"] if n["id"] == note["id"]] == ["attic"]
    boxes.be(A)
    seen = client.get(routes["week"], headers=routes["sam"]).json()
    assert seen["tasks"][0]["by"].endswith(" on cellar") and seen["notes"][0]["by"].endswith(" on cellar")
    boxes.be(B)
    assert client.delete(f"/api/calendar/tasks/{task['id']}", headers=den).status_code == 200
    assert client.delete(f"/api/calendar/day-notes/{note['id']}", headers=den).status_code == 200
    boxes.be(A)
    assert _on(boxes, A, "tasks") == [] and _on(boxes, A, "day_notes") == []


def test_the_window_moves_an_event_with_move_to_calendar(client, routes):
    boxes, den, cal, week = routes["boxes"], routes["den"], routes["cal"], routes["week"]
    r = client.post("/api/calendar/events", json={"title": "Tea", "date": "2026-12-09", "time": "16:00"}, headers=den)
    ev = r.json()["event"]
    url = f"/api/calendar/events/{ev['id']}"
    r = client.patch(url, json={"calendar": cal["id"]}, headers=den)
    assert r.status_code == 422 and r.json()["error"] == "fedcal_move"  # a move is its own step
    r = client.post(f"{url}/move", json={"calendar": cal["id"], "version": "0.1"}, headers=den)
    assert r.status_code == 409
    r = client.post(f"{url}/move", json={"calendar": cal["id"], "version": ev["version"]}, headers=den)
    assert r.status_code == 200, r.text
    moved = r.json()["event"]
    assert moved["calendar"] == cal["id"] and moved["title"] == "Tea"
    assert [e["title"] for e in _on(boxes, A, "events")] == ["Tea"]
    own = next(c for c in client.get(week, headers=den).json()["calendars"] if c.get("main"))
    r = client.post(f"/api/calendar/events/{moved['id']}/move", json={"calendar": own["id"]}, headers=den)
    assert r.status_code == 200 and r.json()["event"]["calendar"] == own["id"]
    assert _on(boxes, A, "events") == []
    # between one's own calendars: the same event changes calendar
    made = client.post("/api/calendar/calendars", json={"name": "Garden"}, headers=den).json()["calendar"]
    back = r.json()["event"]
    r = client.post(f"/api/calendar/events/{back['id']}/move", json={"calendar": made["id"]}, headers=den)
    assert (
        r.status_code == 200 and r.json()["event"]["id"] == back["id"] and r.json()["event"]["calendar"] == made["id"]
    )
    r = client.post(
        f"/api/calendar/events/{back['id']}/move", json={"calendar": made["id"], "version": "1"}, headers=den
    )
    assert r.status_code == 409
    assert (
        client.post(
            "/api/calendar/events/ffffffffffffffff/move", json={"calendar": made["id"]}, headers=den
        ).status_code
        == 404
    )
