"""Editing together in Editor (later-editor): the room's text operations, the room and its WebSocket."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import types
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.api import editor, editor_live
from backend.auth import AuthenticatedPrincipal
from backend.services import editor_rooms as rooms


@pytest.fixture(autouse=True)
def _no_rooms():
    yield
    rooms.reset_for_tests()  # stop the watchers of rooms a test left open (conftest gives each test its own ROOMS)


def _principal(*scopes: str, username: str = "sam") -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        {"user_id": f"u-{username}", "username": username, "role_id": "admin", "scopes": list(scopes)}
    )


# --- operations -------------------------------------------------------------------------------------


def _random_op(rng: random.Random, size: int) -> rooms.Op:
    op: rooms.Op = []
    left = size
    while left > 0:
        n = rng.randint(1, max(1, min(left, 5)))
        kind = rng.random()
        if kind < 0.4:
            rooms._push(op, n)
        elif kind < 0.7:
            rooms._push(op, -n)
        else:
            rooms._push(op, rng.choice(["a", "bc", "é", "😀", "\n"]))
            continue
        left -= n
    if rng.random() < 0.3:
        rooms._push(op, rng.choice(["z", "xy"]))
    return op


def test_two_edits_made_at_once_end_in_the_same_text():
    rng = random.Random(7)
    for _ in range(400):
        text = "".join(rng.choice("ab\n😀") for _ in range(rng.randint(0, 12)))
        doc = rooms.to_bytes(text)
        size = len(doc) // 2
        a, b = _random_op(rng, size), _random_op(rng, size)
        a2, b2 = rooms.transform(a, b)
        assert rooms.apply(rooms.apply(doc, a), b2) == rooms.apply(rooms.apply(doc, b), a2)


def test_both_inserting_at_one_place_puts_the_first_ones_text_first():
    doc = rooms.to_bytes("ab")
    a2, b2 = rooms.transform([1, "X", 1], [1, "Y", 1])
    assert rooms.to_text(rooms.apply(rooms.apply(doc, [1, "X", 1]), b2)) == "aXYb"
    assert rooms.to_text(rooms.apply(rooms.apply(doc, [1, "Y", 1]), a2)) == "aXYb"


def test_positions_count_utf16_units_like_the_browser():
    assert rooms.units("a😀") == 3
    doc = rooms.to_bytes("😀b")
    assert rooms.to_text(rooms.apply(doc, [2, "!", 1])) == "😀!b"
    assert rooms.lengths([2, "😀", -1]) == (3, 4)


def test_steps_join_and_an_insert_goes_before_a_delete():
    op: rooms.Op = []
    for step in (2, 3, -1, "a", "b", -2, 0, ""):
        rooms._push(op, step)
    assert op == [5, "ab", -3]
    assert rooms.parse([1, 1, "x"]) == [2, "x"]


@pytest.mark.parametrize(
    "raw", ["x", [True], [1.5], [None], [rooms.MAX_UNITS + 1], list(range(1, rooms.MAX_STEPS + 2))]
)
def test_a_badly_made_operation_is_refused(raw):
    with pytest.raises(rooms.OpError):
        rooms.parse(raw)


def test_an_operation_must_cover_the_text():
    with pytest.raises(rooms.OpError):
        rooms.apply(rooms.to_bytes("abc"), [2])
    with pytest.raises(rooms.OpError):
        rooms.apply(rooms.to_bytes("abc"), [4])
    with pytest.raises(rooms.OpError):
        rooms.transform([3], [2])


def test_a_cursor_moves_with_the_text_around_it():
    assert rooms.move_index([2, "xyz", 3], 4) == 7
    assert rooms.move_index([2, "xyz", 3], 2) == 5  # typed at the cursor: it is pushed on
    assert rooms.move_index([1, -3, 1], 3) == 1
    assert rooms.move_index([5, "end"], 2) == 2
    assert rooms.clamp_sel([3, 99], 10) == (3, 10)
    assert rooms.clamp_sel("no", 10) == (0, 0) and rooms.clamp_sel([True, 1], 10) == (0, 0)


# --- the room ---------------------------------------------------------------------------------------


def _room(text: str = "hello") -> rooms.Room:
    return rooms.Room(path="/share/a.txt", doc=rooms.to_bytes(text), etag="e1", eol="lf", encoding="utf-8", sig=(1, 5))


def test_edits_from_two_people_at_once_both_survive():
    room = _room("hello")
    sam = room.add("c1", "ck-sam-0001", "u1", "sam")
    alex = room.add("c2", "ck-alex-001", "u2", "alex")
    assert (sam.colour, alex.colour) == (0, 1)
    op, rev = room.edit(sam, 0, ["Hi ", 5], 1, [3, 3])
    assert (op, rev) == (["Hi ", 5], 1)
    op2, rev2 = room.edit(alex, 0, [5, "!"], 1, [6, 6])  # made before alex saw sam's edit
    assert op2 == [8, "!"] and rev2 == 2
    assert room.text() == "Hi hello!"
    assert alex.sel == (9, 9) and sam.sel == (3, 3)
    assert room.edit(sam, 1, ["Hi ", 5], 1, None) is None  # the same edit again: applied once only
    assert room.text() == "Hi hello!"


def test_an_edit_against_an_unknown_or_wrong_revision_is_refused():
    room = _room("abc")
    sam = room.add("c1", "ck-sam-0001", "u1", "sam")
    with pytest.raises(rooms.OpError):
        room.edit(sam, 5, [3, "x"], 1, None)
    with pytest.raises(rooms.OpError):
        room.edit(sam, 0, [2, "x"], 1, None)
    with pytest.raises(rooms.OpError):
        room.edit(sam, 0, [3, "x"], "1", None)
    with pytest.raises(rooms.OpError):
        room.select(sam, -1, [0, 0])


def test_a_long_edit_is_refused(monkeypatch):
    monkeypatch.setattr(rooms, "MAX_UNITS", 4)
    room = _room("abc")
    sam = room.add("c1", "ck-sam-0001", "u1", "sam")
    with pytest.raises(rooms.OpError):
        room.edit(sam, 0, [3, "xy"], 1, None)


def test_a_returning_browser_gets_what_it_missed_and_its_own_edits_as_acks(monkeypatch):
    room = _room("ab")
    sam = room.add("c1", "ck-sam-0001", "u1", "sam")
    alex = room.add("c2", "ck-alex-001", "u2", "alex")
    room.edit(sam, 0, [2, "s"], 1, None)
    room.edit(alex, 1, ["a", 3], 1, None)
    assert room.replay(sam, 0) == [{"t": "ack", "rev": 1}, {"t": "op", "rev": 2, "op": ["a", 3]}]
    assert room.replay(sam, 3) is None
    monkeypatch.setattr(rooms, "MAX_HISTORY", 1)
    room.edit(alex, 2, [4, "!"], 2, None)
    assert room.first_rev == 2 and room.replay(sam, 0) is None


def test_selections_follow_edits_made_meanwhile():
    room = _room("abcdef")
    sam = room.add("c1", "ck-sam-0001", "u1", "sam")
    alex = room.add("c2", "ck-alex-001", "u2", "alex")
    room.edit(alex, 0, ["XY", 6], 1, [2, 2])
    room.select(sam, 0, [1, 4])  # chosen before sam saw alex's edit
    assert sam.sel == (3, 6)
    room.edit(alex, 1, [8, "!"], 2, [9, 9])
    assert sam.sel == (3, 6)


def test_a_room_takes_at_most_twelve_people_and_reuses_colours():
    room = _room()
    for i in range(rooms.MAX_PEOPLE):
        room.add(f"c{i}", f"ck-{i:08d}", f"u{i}", f"p{i}")
    with pytest.raises(rooms.OpError):
        room.add("cx", "ck-xxxxxxxx", "ux", "px")
    room.people.pop("c3")
    assert room.add("cy", "ck-yyyyyyyy", "uy", "py").colour == 3


def test_reset_and_saved_mark_the_text():
    room = _room("one")
    sam = room.add("c1", "ck-sam-0001", "u1", "sam")
    room.edit(sam, 0, [3, "!"], 1, None)
    hello = room.hello(sam)
    assert hello["doc"] == "one!" and hello["saved"] == "one" and hello["me"] == "c1"
    room.mark_saved(room.doc, room.rev, "e2", (2, 4), "crlf", "utf-8")
    assert room.hello(sam)["saved"] is None and room.eol == "crlf"
    room.reset(rooms.to_bytes("two"), "e3", "lf", "cp1252", (3, 3))
    assert room.text() == "two" and room.rev == 2 and room.history == [] and sam.sel == (0, 0)


def test_rooms_open_once_and_close_with_the_last_person(monkeypatch):
    made = []
    room = rooms.open_room("/share/a.txt", lambda: made.append(1) or _room())
    assert rooms.open_room("/share/a.txt", lambda: made.append(2) or _room()) is room and made == [1]
    sam = room.add("c1", "ck-sam-0001", "u1", "sam")
    alex = room.add("c2", "ck-alex-001", "u2", "alex")
    assert rooms.leave(room, sam) is False and rooms.room_for("/share/a.txt") is room
    assert rooms.leave(room, alex) is True and rooms.room_for("/share/a.txt") is None
    monkeypatch.setattr(rooms, "MAX_ROOMS", 0)
    with pytest.raises(rooms.OpError):
        rooms.open_room("/share/b.txt", _room)


def test_someone_who_cannot_keep_up_is_reported():
    async def go():
        room = _room()
        sam = room.add("c1", "ck-sam-0001", "u1", "sam")
        alex = room.add("c2", "ck-alex-001", "u2", "alex")
        alex.out = asyncio.Queue(1)
        assert room.send({"t": "x"}) == []
        assert room.send({"t": "y"}) == [alex]
        assert sam.out.qsize() == 2

    asyncio.run(go())


# --- the socket -------------------------------------------------------------------------------------


@pytest.fixture
def live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = tmp_path / "share"
    root.mkdir()
    monkeypatch.setattr(editor, "ALLOWED_BROWSE_ROOTS", [str(root)])
    monkeypatch.setattr("backend.api.files.common.ALLOWED_BROWSE_ROOTS", [str(root)])
    monkeypatch.setattr(editor, "check_user_path_access", lambda path, p, write=False: True)
    monkeypatch.setattr(editor, "refuse_private_inside", lambda path, p: None)
    monkeypatch.setattr(editor, "refuse_encrypted_mount", lambda path: None)
    monkeypatch.setattr(editor, "refuse_system_folder", lambda path: None)
    monkeypatch.setattr(editor.remote_guard, "require_reachable", lambda path: None)
    monkeypatch.setattr(editor, "_observe_write", lambda *a, **kw: None)
    monkeypatch.setattr(editor, "record_activity", lambda *a, **kw: None)
    monkeypatch.setattr(editor, "changed", lambda dirs, p: list(dirs))
    monkeypatch.setattr(editor.owned, "like_before", lambda target, before: None)
    monkeypatch.setattr(editor_live, "WATCH_S", 0.05)
    who = {"p": _principal("shares:user_write")}

    async def principal(ws):
        return who["p"]

    monkeypatch.setattr(editor_live, "_principal", principal)
    app = FastAPI()
    app.include_router(editor_live.router, prefix="/api")
    target = root / "list.txt"
    target.write_bytes(b"milk\r\neggs\r\n")
    return types.SimpleNamespace(client=TestClient(app), target=target, who=who)


def _until(ws, kind: str, limit: int = 20) -> dict:
    for _ in range(limit):
        msg = ws.receive_json()
        if msg["t"] == kind:
            return msg
    raise AssertionError(f"no {kind}")


def test_two_people_edit_one_file_and_one_save_writes_it(live):
    url = "/api/fs/editor/live/ws"
    with live.client.websocket_connect(url) as sam, live.client.websocket_connect(url) as alex:
        sam.send_json({"t": "join", "path": str(live.target), "ck": "ck-sam-0001"})
        hello = sam.receive_json()
        assert hello["t"] == "hello" and hello["doc"] == "milk\neggs\n" and hello["eol"] == "crlf"
        alex.send_json({"t": "join", "path": str(live.target), "ck": "ck-alex-001"})
        assert alex.receive_json()["room"] == hello["room"]
        assert len(_until(sam, "people")["people"]) == 2
        # Sam's change is accepted first; Alex's is still based on rev 0, so the
        # server has to merge it. Sending both at once made the order a race.
        sam.send_json({"t": "op", "rev": 0, "op": [10, "bread\n"], "seq": 1, "sel": [16, 16]})
        assert _until(sam, "ack")["rev"] == 1
        alex.send_json({"t": "op", "rev": 0, "op": ["tea\n", 10], "seq": 1, "sel": [4, 4]})
        theirs = _until(sam, "op")
        assert theirs == {"t": "op", "rev": 2, "op": ["tea\n", 16], "cid": theirs["cid"], "sel": [4, 4]}
        assert _until(alex, "op")["op"] == [10, "bread\n"]
        assert _until(alex, "ack")["rev"] == 2
        alex.send_json({"t": "sel", "rev": 2, "sel": [0, 3]})
        assert _until(sam, "sel")["sel"] == [0, 3]
        sam.send_json({"t": "save"})
        saved = _until(sam, "saved")
        assert saved["rev"] == 2 and _until(alex, "saved")["etag"] == saved["etag"]
        assert live.target.read_bytes() == b"tea\r\nmilk\r\neggs\r\nbread\r\n"


def test_a_change_made_on_disk_is_announced_and_reload_starts_everyone_over(live):
    with live.client.websocket_connect("/api/fs/editor/live/ws") as sam:
        sam.send_json({"t": "join", "path": str(live.target), "ck": "ck-sam-0001"})
        assert sam.receive_json()["t"] == "hello"
        live.target.write_bytes(b"changed elsewhere\n")
        assert _until(sam, "disk") == {"t": "disk"}
        sam.send_json({"t": "save"})
        err = _until(sam, "err")
        assert err["code"] == "editor_conflict"
        sam.send_json({"t": "reload"})
        reset = _until(sam, "reset")
        assert reset["doc"] == "changed elsewhere\n" and reset["eol"] == "lf" and reset["disk"] is False


def test_a_touched_file_is_not_a_change(live):
    import os

    with live.client.websocket_connect("/api/fs/editor/live/ws") as sam:
        sam.send_json({"t": "join", "path": str(live.target), "ck": "ck-sam-0001"})
        hello = sam.receive_json()
        os.utime(live.target, ns=(1, 1))
        room = rooms.room_for(str(live.target.resolve()))
        for _ in range(100):
            if room.sig[0] == 1:
                break
            asyncio.run(asyncio.sleep(0.02))
        assert room.sig[0] == 1 and room.disk_changed is False and room.etag == hello["etag"]


def test_force_save_overwrites_and_a_save_error_reaches_only_the_saver(live, monkeypatch):
    with live.client.websocket_connect("/api/fs/editor/live/ws") as sam:
        sam.send_json({"t": "join", "path": str(live.target), "ck": "ck-sam-0001"})
        sam.receive_json()
        live.target.write_bytes(b"other\n")
        sam.send_json({"t": "save", "force": True, "eol": "lf", "encoding": "utf-8"})
        assert _until(sam, "saved")["eol"] == "lf"
        assert live.target.read_bytes() == b"milk\neggs\n"
        sam.send_json({"t": "save", "eol": "lf", "encoding": "nonsense"})
        assert _until(sam, "saved")["encoding"] == "utf-8"
        monkeypatch.setattr(
            editor, "_save_sync", lambda req, p: (_ for _ in ()).throw(HTTPException(507, "Not enough free space"))
        )
        sam.send_json({"t": "save"})
        assert _until(sam, "err") == {"t": "err", "code": "save_failed", "msg": "Not enough free space"}


def test_a_returning_tab_resumes_where_it_was(live):
    url = "/api/fs/editor/live/ws"
    with live.client.websocket_connect(url) as alex:
        alex.send_json({"t": "join", "path": str(live.target), "ck": "ck-alex-001"})
        alex.receive_json()
        with live.client.websocket_connect(url) as sam:
            sam.send_json({"t": "join", "path": str(live.target), "ck": "ck-sam-0001"})
            hello = sam.receive_json()
            sam.send_json({"t": "op", "rev": 0, "op": ["1 ", 10], "seq": 1, "sel": None})
            _until(sam, "ack")
        _until(alex, "op")
        alex.send_json({"t": "op", "rev": 1, "op": [12, "!"], "seq": 1, "sel": None})
        _until(alex, "ack")
        with live.client.websocket_connect(url) as sam:
            sam.send_json(
                {
                    "t": "join",
                    "path": str(live.target),
                    "ck": "ck-sam-0001",
                    "room": hello["room"],
                    "rev": 0,
                    "saved_rev": 0,
                }
            )
            assert sam.receive_json() == {"t": "ack", "rev": 1}
            assert sam.receive_json() == {"t": "op", "rev": 2, "op": [12, "!"]}
            resumed = sam.receive_json()
            assert resumed["t"] == "resumed" and resumed["rev"] == 2 and "saved" not in resumed
            sam.send_json({"t": "op", "rev": 2, "op": [13, "?"], "seq": 1, "sel": None})  # already applied seq
            sam.send_json({"t": "sel", "rev": 2, "sel": [1, 1]})
            assert _until(alex, "sel")["sel"] == [1, 1]
        assert rooms.room_for(str(live.target.resolve())).text() == "1 milk\neggs\n!"


def test_a_save_made_while_away_comes_with_the_resume(live):
    url = "/api/fs/editor/live/ws"
    with live.client.websocket_connect(url) as alex:
        alex.send_json({"t": "join", "path": str(live.target), "ck": "ck-alex-001"})
        hello = alex.receive_json()
        alex.send_json({"t": "op", "rev": 0, "op": [10, "x"], "seq": 1, "sel": None})
        _until(alex, "ack")
        alex.send_json({"t": "save"})
        _until(alex, "saved")
        with live.client.websocket_connect(url) as sam:
            sam.send_json(
                {
                    "t": "join",
                    "path": str(live.target),
                    "ck": "ck-sam-0001",
                    "room": hello["room"],
                    "rev": 0,
                    "saved_rev": 0,
                }
            )
            sam.receive_json()
            resumed = sam.receive_json()
            assert resumed["saved"] == "milk\neggs\nx" and resumed["saved_rev"] == 1


@pytest.mark.parametrize(
    "first, code",
    [
        ({"t": "hi"}, editor_live.CLOSE_BAD),
        ({"t": "join", "path": "x", "ck": "short"}, editor_live.CLOSE_BAD),
        ({"t": "join", "path": "/elsewhere/x.txt", "ck": "ck-sam-0001"}, editor_live.CLOSE_REFUSED),
        ({"t": "join", "path": "MISSING", "ck": "ck-sam-0001"}, editor_live.CLOSE_GONE),
    ],
)
def test_a_bad_join_closes_the_socket(live, first, code):
    if first.get("path") == "MISSING":
        first["path"] = str(live.target.parent / "nothing.txt")
    with live.client.websocket_connect("/api/fs/editor/live/ws") as ws:
        ws.send_json(first)
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == code


def test_someone_who_may_not_change_the_file_does_not_join(live, monkeypatch):
    monkeypatch.setattr(editor, "_can_write", lambda *a: False)
    with live.client.websocket_connect("/api/fs/editor/live/ws") as ws:
        ws.send_json({"t": "join", "path": str(live.target), "ck": "ck-sam-0001"})
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == editor_live.CLOSE_REFUSED and rooms.ROOMS == {}


def test_a_full_room_is_said(live, monkeypatch):
    monkeypatch.setattr(rooms, "MAX_PEOPLE", 0)
    with live.client.websocket_connect("/api/fs/editor/live/ws") as ws:
        ws.send_json({"t": "join", "path": str(live.target), "ck": "ck-sam-0001"})
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == editor_live.CLOSE_FULL


def test_a_bad_edit_closes_only_that_socket_and_logs_no_ticket(live, caplog):
    caplog.set_level(logging.INFO)
    with live.client.websocket_connect("/api/fs/editor/live/ws?ticket=zst_unseen-ticket-q7") as ws:
        ws.send_json({"t": "join", "path": str(live.target), "ck": "ck-sam-0001"})
        ws.receive_json()
        ws.send_text(json.dumps({"t": "op", "rev": 0, "op": [3], "seq": 1}))
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == editor_live.CLOSE_BAD
    assert "unseen-ticket-q7" not in caplog.text and "Live edit refused" in caplog.text
    assert rooms.ROOMS == {}


def test_unknown_messages_and_long_messages_are_refused(live, monkeypatch):
    monkeypatch.setattr(editor_live, "MAX_MESSAGE", 50)
    for msg in ({"t": "dance"}, [1], {"t": "op", "pad": "x" * 60}):
        with live.client.websocket_connect("/api/fs/editor/live/ws") as ws:
            ws.send_json({"t": "join", "path": str(live.target), "ck": "ck-sam-0001"})
            ws.receive_json()
            ws.send_json(msg)
            with pytest.raises(WebSocketDisconnect) as exc:
                ws.receive_json()
        assert exc.value.code == editor_live.CLOSE_BAD


def test_no_principal_is_closed_before_joining(live, monkeypatch):
    async def nobody(ws):
        return None

    async def held(ws):
        return (4403, "password_change_required")

    for fn, code in ((nobody, 1008), (held, 4403)):
        monkeypatch.setattr(editor_live, "_principal", fn)
        with pytest.raises(WebSocketDisconnect) as exc:
            with live.client.websocket_connect("/api/fs/editor/live/ws") as ws:
                ws.receive_text()
        assert exc.value.code == code


def test_the_socket_needs_a_ticket_or_cookie_and_a_write_scope(monkeypatch):
    sessions = {
        "zst_writer-ticket": {
            "user_id": "u1",
            "username": "sam",
            "role_id": "share_user",
            "scopes": ["shares:user_write"],
        },
        "zst_reader-ticket": {"user_id": "u2", "username": "jo", "role_id": "share_user", "scopes": ["shares:read"]},
        "cookie-c1": {"user_id": "u1", "username": "sam", "role_id": "share_user", "scopes": ["shares:user_write"]},
    }
    monkeypatch.setattr(editor_live, "get_current_session", lambda token: sessions.get(token))
    monkeypatch.setattr(editor_live, "validate_websocket_origin", lambda ws, is_cookie_auth=False: True)
    keyed = {"cookie-c1"}
    monkeypatch.setattr(
        editor_live.page_key, "websocket_refused", lambda token, from_cookie: from_cookie and token in keyed
    )

    async def not_held(ws, sess):
        return None

    monkeypatch.setattr(editor_live, "websocket_held_back", not_held)

    def ws(ticket="", cookie=""):
        return types.SimpleNamespace(
            query_params={"ticket": ticket} if ticket else {}, cookies={"kiboto_session": cookie} if cookie else {}
        )

    got = asyncio.run(editor_live._principal(ws("zst_writer-ticket")))
    assert got.username == "sam"
    assert asyncio.run(editor_live._principal(ws("zst_reader-ticket"))) is None
    assert asyncio.run(editor_live._principal(ws("long-lived-sess"))) is None  # never a session token in the URL
    assert asyncio.run(editor_live._principal(ws())) is None
    assert asyncio.run(editor_live._principal(ws(cookie="cookie-c1"))) is None  # keyed pages use a ticket
    keyed.clear()
    assert asyncio.run(editor_live._principal(ws(cookie="cookie-c1"))).user_id == "u1"
    monkeypatch.setattr(editor_live, "validate_websocket_origin", lambda ws, is_cookie_auth=False: False)
    assert asyncio.run(editor_live._principal(ws("zst_writer-ticket"))) is None
    monkeypatch.setattr(editor_live, "get_current_session", lambda token: None)
    monkeypatch.setattr(editor_live, "validate_websocket_origin", lambda ws, is_cookie_auth=False: True)
    assert asyncio.run(editor_live._principal(ws("zst_writer-ticket"))) is None


def test_live_target_and_disk_mark(tmp_path, monkeypatch):
    root = tmp_path / "share"
    root.mkdir()
    f = root / "a.txt"
    f.write_text("x", encoding="utf-8")
    monkeypatch.setattr(editor, "ALLOWED_BROWSE_ROOTS", [str(root)])
    monkeypatch.setattr("backend.api.files.common.ALLOWED_BROWSE_ROOTS", [str(root)])
    monkeypatch.setattr(editor, "check_user_path_access", lambda path, p, write=False: True)
    monkeypatch.setattr(editor, "refuse_private_inside", lambda path, p: None)
    monkeypatch.setattr(editor, "refuse_encrypted_mount", lambda path: None)
    monkeypatch.setattr(editor, "refuse_system_folder", lambda path: None)
    monkeypatch.setattr(editor.remote_guard, "require_reachable", lambda path: None)
    assert editor.live_target(str(f), _principal("shares:user_write")) == str(f.resolve())
    with pytest.raises(HTTPException) as exc:
        editor.live_target(str(f), _principal("shares:read"))
    assert exc.value.status_code == 403
    mark = editor.disk_mark(str(f))
    assert mark is not None and mark[0][1] == 1 and mark[1] == editor._etag_bytes(b"x")
    assert editor.disk_mark(str(root / "gone.txt")) is None


def test_the_same_tab_joining_again_lets_its_old_socket_go(live):
    url = "/api/fs/editor/live/ws"
    with live.client.websocket_connect(url) as old:
        old.send_json({"t": "join", "path": str(live.target), "ck": "ck-sam-0001"})
        old.receive_json()
        with live.client.websocket_connect(url) as new:
            new.send_json({"t": "join", "path": str(live.target), "ck": "ck-sam-0001"})
            assert new.receive_json()["t"] == "hello"
            with pytest.raises(WebSocketDisconnect) as exc:
                old.receive_json()
            assert exc.value.code == editor_live.CLOSE_SLOW
            assert len(rooms.room_for(str(live.target.resolve())).people) == 1


def test_a_reload_that_fails_is_told_to_who_asked(live, monkeypatch):
    with live.client.websocket_connect("/api/fs/editor/live/ws") as sam:
        sam.send_json({"t": "join", "path": str(live.target), "ck": "ck-sam-0001"})
        sam.receive_json()
        monkeypatch.setattr(
            editor, "_read_sync", lambda *a, **kw: (_ for _ in ()).throw(HTTPException(404, "Path does not exist."))
        )
        sam.send_json({"t": "reload"})
        assert _until(sam, "err") == {"t": "err", "code": "load_failed", "msg": "Path does not exist."}


def test_a_second_save_while_one_runs_waits_its_turn():
    async def go():
        room = _room()
        sam = room.add("c1", "ck-sam-0001", "u1", "sam")
        room.saving = True
        await editor_live._save(room, sam, _principal("*"), {"t": "save"})
        assert sam.out.get_nowait() == {"t": "err", "code": "busy"}

    asyncio.run(go())


def test_edits_made_while_saving_are_kept_and_the_saved_text_is_said():
    async def go():
        room = _room("ab")
        sam = room.add("c1", "ck-sam-0001", "u1", "sam")
        written = {}

        def save_for(req, principal):
            written["text"] = req.content
            room.edit(sam, 0, [2, "c"], 1, None)  # typed while the file was being written
            return types.SimpleNamespace(etag="e2", mtime_ns=5, size=2, eol="lf", encoding="utf-8", dirs=[])

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(editor_live, "save_for", save_for)
            await editor_live._save(room, sam, _principal("*"), {"t": "save"})
        saved = sam.out.get_nowait()
        assert written["text"] == "ab" and saved["rev"] == 0 and saved["saved"] == "ab"
        assert room.text() == "abc" and room.hello(sam)["saved"] == "ab" and room.hello(sam)["saved_rev"] == 0

    asyncio.run(go())


def test_the_watch_skips_while_saving_and_after_a_change(monkeypatch, tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("hello", encoding="utf-8")
    calls = []

    async def go():
        room = _room()
        room.path = str(f)
        sam = room.add("c1", "ck-sam-0001", "u1", "sam")
        ticks = iter([lambda: setattr(room, "saving", True), lambda: setattr(room, "saving", False), None, None])

        async def sleep(_s):
            step = next(ticks, "stop")
            if step == "stop":
                raise asyncio.CancelledError
            calls.append(step)
            if step:
                step()

        monkeypatch.setattr(editor_live.asyncio, "sleep", sleep)
        with pytest.raises(asyncio.CancelledError):
            await editor_live._watch(room)
        assert room.disk_changed is True and sam.out.get_nowait() == {"t": "disk"}

    asyncio.run(go())
    assert len(calls) == 4
    assert editor_live._sig(str(tmp_path / "gone")) is None


def test_someone_too_slow_is_let_go_and_the_others_told():
    async def go():
        room = _room()
        sam = room.add("c1", "ck-sam-0001", "u1", "sam")
        alex = room.add("c2", "ck-alex-001", "u2", "alex")
        alex.out = asyncio.Queue(1)
        alex.out.put_nowait({"t": "x"})
        editor_live._drop_slow(room, room.send({"t": "y"}))
        assert alex.dropped and list(room.people) == ["c1"]
        assert sam.out.get_nowait() == {"t": "y"} and sam.out.get_nowait()["t"] == "people"

    asyncio.run(go())


def test_a_room_opened_meanwhile_is_joined_not_replaced(live, monkeypatch):
    other = _room("from the other")
    real_read = editor.read_for

    def read_and_race(path, principal):
        res = real_read(path, principal)
        monkeypatch.setitem(rooms.ROOMS, path, other)
        return res

    monkeypatch.setattr(editor_live, "read_for", read_and_race)
    with live.client.websocket_connect("/api/fs/editor/live/ws") as sam:
        sam.send_json({"t": "join", "path": str(live.target), "ck": "ck-sam-0001"})
        assert sam.receive_json()["doc"] == "from the other"


def test_the_others_see_a_display_name(monkeypatch):
    import backend.users_db as users_db

    monkeypatch.setattr(users_db, "get_user_by_id", lambda uid: {"display_name": "Alex Doe"} if uid == "u1" else None)
    p = _principal("shares:user_write")
    p.user_id = "u1"
    assert editor_live._shown_name(p) == "Alex Doe"
    p.user_id = "u2"
    assert editor_live._shown_name(p) == "sam"

    def broken(uid):
        raise OSError("db away")

    monkeypatch.setattr(users_db, "get_user_by_id", broken)
    assert editor_live._shown_name(p) == "sam"


def test_client_key_is_scoped_by_user_id_in_room_and_websocket(live):
    # Room unit check: same ck for two different users does not collide in seqs or replay
    room = _room("hello")
    sam_p = room.add("c1", "shared-ck-1234", "u-sam", "sam")
    alex_p = room.add("c2", "shared-ck-1234", "u-alex", "alex")
    assert room.edit(sam_p, 0, [5, "1"], 1, None) == ([5, "1"], 1)
    assert room.edit(alex_p, 1, [6, "2"], 1, None) == ([6, "2"], 2)  # seq=1 not dropped by Sam's seq=1
    assert room.replay(sam_p, 0) == [{"t": "ack", "rev": 1}, {"t": "op", "rev": 2, "op": [6, "2"]}]
    assert room.replay(alex_p, 0) == [{"t": "op", "rev": 1, "op": [5, "1"]}, {"t": "ack", "rev": 2}]

    # WebSocket check: Alex joining with Sam's ck must NOT kick Sam
    url = "/api/fs/editor/live/ws"
    live.who["p"] = _principal("shares:user_write", username="sam")
    with live.client.websocket_connect(url) as sam:
        sam.send_json({"t": "join", "path": str(live.target), "ck": "shared-ck-1234"})
        assert sam.receive_json()["t"] == "hello"
        live.who["p"] = _principal("shares:user_write", username="alex")
        with live.client.websocket_connect(url) as alex:
            alex.send_json({"t": "join", "path": str(live.target), "ck": "shared-ck-1234"})
            assert alex.receive_json()["t"] == "hello"
            people = _until(sam, "people")["people"]
            assert len(people) == 2


def test_failed_join_does_not_leak_empty_room_or_watcher(live, monkeypatch):
    monkeypatch.setattr(rooms, "MAX_PEOPLE", 0)
    with live.client.websocket_connect("/api/fs/editor/live/ws") as ws:
        ws.send_json({"t": "join", "path": str(live.target), "ck": "ck-sam-0001"})
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == editor_live.CLOSE_FULL
    assert rooms.ROOMS == {}


def test_editor_live_rechecks_session_on_action_and_periodically(live, monkeypatch):
    active_sessions: dict[str, dict] = {
        "sess-live-1": {
            "user_id": "u-sam",
            "username": "sam",
            "role_id": "share_user",
            "scopes": ["shares:user_write"],
        }
    }
    held_state: dict[str, tuple[int, str] | None] = {"why": None}

    async def real_principal(ws):
        ws.state.recheck_token = "sess-live-1"
        return _principal("shares:user_write", username="sam")

    async def fake_held(ws, sess):
        return held_state["why"]

    monkeypatch.setattr(editor_live, "_principal", real_principal)
    monkeypatch.setattr(editor_live, "get_current_session", lambda tok: active_sessions.get(tok))
    monkeypatch.setattr(editor_live, "websocket_held_back", fake_held)
    monkeypatch.setattr(editor_live, "RECHECK_S", 10.0)

    # 1. Revoked session closes socket immediately on save (file untouched)
    with live.client.websocket_connect("/api/fs/editor/live/ws") as ws:
        ws.send_json({"t": "join", "path": str(live.target), "ck": "ck-sam-0001"})
        assert ws.receive_json()["t"] == "hello"
        ws.send_json({"t": "op", "rev": 0, "op": ["X", 10], "seq": 1, "sel": [1, 1]})
        assert _until(ws, "ack")["rev"] == 1
        active_sessions.clear()
        ws.send_json({"t": "save"})
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 1008
    assert live.target.read_bytes() == b"milk\r\neggs\r\n"

    # 2. Periodic recheck closes idle socket when session becomes locked
    active_sessions["sess-live-1"] = {
        "user_id": "u-sam",
        "username": "sam",
        "role_id": "share_user",
        "scopes": ["shares:user_write"],
    }
    monkeypatch.setattr(editor_live, "RECHECK_S", 0.05)
    with live.client.websocket_connect("/api/fs/editor/live/ws") as ws:
        ws.send_json({"t": "join", "path": str(live.target), "ck": "ck-sam-0001"})
        assert ws.receive_json()["t"] == "hello"
        held_state["why"] = (4423, "session_locked")
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4423


@pytest.mark.asyncio
async def test_reload_rejected_while_saving_and_drops_slow_viewers(live, monkeypatch):
    from backend.auth import AuthenticatedPrincipal

    principal = AuthenticatedPrincipal({"user_id": "u1", "username": "sam", "scopes": ["shares:user_write"]})
    room = rooms.Room(
        path=str(live.target),
        doc=rooms.to_bytes("hello"),
        etag="e1",
        eol="lf",
        encoding="utf-8",
        sig=(1, 5),
    )
    p1 = room.add("c1", "ck-11111111", "u1", "Sam")
    p2 = room.add("c2", "ck-22222222", "u2", "Alex")

    # 1. Reload rejected while saving is active
    room.saving = True
    await editor_live._reload(room, p1, principal)
    assert p1.out.get_nowait() == {"t": "err", "code": "busy"}
    room.saving = False

    # 2. Slow viewer dropped during reload broadcast
    for _ in range(rooms.MAX_QUEUE):
        p2.out.put_nowait({"t": "noop"})
    await editor_live._reload(room, p1, principal)
    assert p2.dropped is True
    assert "c2" not in room.people
    assert p1.out.get_nowait()["t"] == "reset"


@pytest.mark.asyncio
async def test_editor_live_writer_uses_compact_fast_dumps(live):
    sent: list[str] = []

    class FakeWS:
        async def send_text(self, text: str) -> None:
            sent.append(text)

        async def close(self, code: int = 1000, reason: str = "") -> None:
            return None

    room = rooms.Room(
        path=str(live.target),
        doc=rooms.to_bytes("hello"),
        etag="e1",
        eol="lf",
        encoding="utf-8",
        sig=(1, 5),
    )
    person = room.add("c1", "ck-11111111", "u1", "Sam")
    person.out.put_nowait({"t": "ack", "rev": 1, "sel": [0, 5]})
    person.out.put_nowait(None)

    await editor_live._writer(FakeWS(), person)  # type: ignore[arg-type]
    assert sent == ['{"t":"ack","rev":1,"sel":[0,5]}']
