"""Friends' Kiboto F6 (ADR 0028): shared folders, live, to a friend's box.

Two boxes live in one test, as in test_fed8_calendars: each request to the other box runs that box's
code on its own files. Proven here: nothing is shared while Friends' Kiboto is off or the box is not
allowed Sharing; the private, encrypted, system and Kiboto's own folders are never shared; the friend's
box gets one cloud folder per share that nobody may open until its admin picks people, with the lower
of both levels; a change from the friend's box is refused on a share to read, never follows a link or
leaves the folder, and anything it deletes or replaces goes to the Recycle Bin named after the friend's
person ("den at cellar"); unpairing or blocking ends it at once; the TLS inside the WebSocket trusts the
certificate the box key signed and nothing else; the ticket's secret is never in an answer, the log or
the records."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import pathlib
import re
import shutil
import tempfile

import httpx
import pytest

import backend.config as config
from backend.services import (
    cloud_folders,
    fed_folders,
    fed_folders_dav,
    fed_folders_in,
    fed_folders_pipe,
    fed_folders_relay,
    fed_folders_who,
    fed_pairing,
    peer_link,
    peer_listener,
    recycle_bin,
    remote_guard,
    remote_meta,
    share_activity,
)
from backend.services.fed_folders import Refused
from backend.services.peer_link import LinkError

A, B = "1111111111111111", "eeeeeeeeeeeeeeee"
ADDR = {A: "100.64.0.1", B: "100.64.0.2"}
NAMES = {A: "attic", B: "cellar"}
REAL_START = peer_listener.start  # tests/conftest.py stubs it in every test; the real-port test puts it back


class FakeEngine:
    def __init__(self):
        self.made: dict[str, tuple[str, dict]] = {}
        self.gone: list[str] = []

    def create_remote(self, name, rtype, params, new_only=False):
        assert not (new_only and name in self.made)
        self.made[name] = (rtype, dict(params))
        return {"status": "ok"}

    def delete_remote(self, name):
        self.gone.append(name)
        self.made.pop(name, None)
        return {"status": "ok", "deleted": name}


class Boxes:
    """Two boxes; `be` switches whose files the code reads; requests go to the box at the address."""

    def __init__(self, tmp_path, monkeypatch):
        self.tmp = tmp_path
        self.dirs = {b: tmp_path / b for b in (A, B)}
        self.me = A
        self.away: set[str] = set()
        self.said: list[str] = []
        self.audit: list[tuple[str, str]] = []
        self.engine = FakeEngine()
        for name in ("SETTINGS_FILE", "IDENTITY_FILE", "LINKS_FILE", "PINS_FILE", "BLOCKED_FILE"):
            monkeypatch.setattr(peer_link, name, getattr(peer_link, name))
        monkeypatch.setattr(fed_pairing, "PAIRING_FILE", fed_pairing.PAIRING_FILE)
        monkeypatch.setattr(fed_folders, "SHARES_FILE", fed_folders.SHARES_FILE)
        monkeypatch.setattr(fed_folders_in, "FILE", fed_folders_in.FILE)
        monkeypatch.setattr(peer_link, "ID_SOURCE", [lambda: self.me])
        monkeypatch.setattr(peer_link, "audit", lambda e, d, a: self.audit.append((e, d)))
        monkeypatch.setattr(peer_link, "_post", self.send)
        monkeypatch.setattr(peer_link, "my_name", lambda: NAMES[self.me])
        monkeypatch.setattr(fed_pairing, "my_address", lambda: ADDR[self.me])
        monkeypatch.setattr(fed_folders_in, "_engine", lambda: self.engine)
        monkeypatch.setattr(remote_meta, "meta_file", lambda: str(self.dirs[self.me] / "remotes_meta.json"))
        monkeypatch.setattr(config, "RCLONE_CONFIG_FILE", str(tmp_path / "rclone" / "rclone.conf"))
        monkeypatch.setattr(config, "REMOTES_PATH", str(tmp_path / "remotes"), raising=False)
        self.pool = tmp_path / "pool"
        self.holiday = self.pool / "Holiday"
        self.holiday.mkdir(parents=True)
        (self.holiday / "beach.txt").write_text("sand and sea")
        self.folders = {
            "Holiday": str(self.holiday),
            "appdata": str(self.pool / "appdata"),
            "kiboto-backup": str(self.pool / "kiboto-backup"),
        }
        monkeypatch.setattr(fed_folders, "_known", lambda: dict(self.folders))
        self.outside = tmp_path / "outside"  # a folder beside the share, a link may point at
        self.outside.mkdir()
        (self.outside / "passwd").write_text("not for friends")
        self.bin = tmp_path / "bin"
        monkeypatch.setattr(recycle_bin, "bin_for", lambda path: str(self.bin))
        sealed = peer_link.seal

        def seal(key, sender, receiver, seq, epoch, message, reply_to=""):
            self.said.append(json.dumps(message))
            return sealed(key, sender, receiver, seq, epoch, message, reply_to)

        monkeypatch.setattr(peer_link, "seal", seal)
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
        fed_folders.SHARES_FILE = str(d / "federation" / "folders.json")
        fed_folders_in.FILE = str(d / "federation" / "folders_in.json")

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
def run_dir(monkeypatch):
    short = tempfile.mkdtemp(prefix="kbf6-", dir="/tmp")  # a unix socket's path is at most ~100 bytes
    monkeypatch.setattr(fed_folders_pipe, "RUN_DIR", os.path.join(short, "run"))
    yield short
    for name in list(fed_folders_pipe._servers):
        fed_folders_pipe.stop(name)
    shutil.rmtree(short, ignore_errors=True)


@pytest.fixture
def boxes(tmp_path, monkeypatch, run_dir):
    b = Boxes(tmp_path, monkeypatch)
    b.pair()
    return b


# --- sharing ------------------------------------------------------------------------------------------------
def test_nothing_is_shared_while_off_or_without_sharing(tmp_path, monkeypatch, run_dir):
    b = Boxes(tmp_path, monkeypatch)
    with pytest.raises(LinkError) as off:
        fed_folders.share("Holiday", B, "read")
    assert off.value.key == "off"
    b.pair(grants=())
    with pytest.raises(LinkError) as no:
        fed_folders.share("Holiday", B, "read")
    assert no.value.key == "no_sharing"
    assert fed_folders.given(B) == []
    with pytest.raises(LinkError) as bad:
        fed_folders.share("Holiday", "0" * 16, "read")
    assert bad.value.key == "not_found"


def test_private_encrypted_system_and_kibotos_own_folders_are_never_shared(boxes, monkeypatch):
    from backend import encrypted_places, places

    assert [s["name"] for s in fed_folders.shareable()] == ["Holiday"]
    for name, why in (("appdata", "system"), ("kiboto-backup", "system"), ("Nope", "not_a_folder")):
        with pytest.raises(LinkError) as e:
            fed_folders.share(name, B, "read")
        assert e.value.key == f"folder_{why}"
    monkeypatch.setattr(places, "homes_roots", lambda resolve=True: [str(boxes.pool)])
    assert fed_folders.refused_folder("Holiday", str(boxes.holiday)) == "private"
    monkeypatch.setattr(places, "homes_roots", lambda resolve=True: [])
    monkeypatch.setattr(encrypted_places, "roots", lambda: [str(boxes.holiday / "vault")])
    assert fed_folders.refused_folder("Holiday", str(boxes.holiday)) == "encrypted"
    assert fed_folders.refused_folder("x", "relative/path") == "not_a_folder"


def test_share_change_and_stop_are_audited_and_told(boxes):
    made = fed_folders.share("Holiday", B, "write", "sam")
    assert made["box"] == "cellar" and made["level"] == "write" and made["allowed"] and not made["gone"]
    again = fed_folders.share("Holiday", B, "read", "sam")
    assert again["id"] == made["id"] and len(fed_folders.shares()) == 1
    assert fed_folders.change(made["id"], "write", "sam")["level"] == "write"
    assert ("federation.folder_shared", "Holiday with cellar: write") in boxes.audit
    assert fed_folders.tell_due() == 1  # the friend's box is told at the next look
    fed_folders.stop(made["id"], "sam")
    assert ("federation.folder_unshared", "Holiday with cellar") in boxes.audit
    assert fed_folders.shares() == []
    for fn in (lambda: fed_folders.stop(made["id"]), lambda: fed_folders.change(made["id"], "read")):
        with pytest.raises(LinkError):
            fn()
    with pytest.raises(LinkError):
        fed_folders.share("Holiday", B, "everything")


def test_at_most_max_shares(boxes, monkeypatch):
    monkeypatch.setattr(fed_folders, "MAX_SHARES", 1)
    boxes.folders["Other"] = str(boxes.pool / "Other")
    fed_folders.share("Holiday", B, "read")
    with pytest.raises(LinkError) as e:
        fed_folders.share("Other", B, "read")
    assert e.value.key == "too_many"


# --- the friend's box ------------------------------------------------------------------------------------------
def _friend_folder(boxes, level="write"):
    sid = fed_folders.share("Holiday", B, level, "sam")["id"]
    boxes.be(B)
    assert fed_folders_in.pull(A) == 1
    return sid


def test_the_friends_box_gets_a_cloud_folder_nobody_may_open_yet(boxes):
    sid = _friend_folder(boxes)
    [f] = fed_folders_in.folders()
    assert f["id"] == sid and f["box"] == "attic" and f["level"] == "write"
    rtype, params = boxes.engine.made[f["remote"]]
    assert rtype == "webdav" and params["url"] == f"http://kiboto-friend/{sid}/"
    assert params["unix_socket"].endswith("relay.sock")
    assert fed_folders_in.password_ok(f, params["pass"]) and not fed_folders_in.password_ok(f, "nope")
    assert params["pass"] not in json.dumps(fed_folders_in.folders())  # kept as a hash only
    entry = remote_meta.record(f["remote"])
    assert entry["access"]["default"] == "none" and entry["auto_mount"] is False and entry["read_only"] is False
    assert remote_meta.friend_of(entry)["box"] == "attic"
    [shown] = fed_folders_in.shown()
    assert shown["name"] == "Holiday" and shown["people"] == 0 and not shown["everyone"] and "pass" not in shown
    assert fed_folders_in.pull(A) == 0  # nothing changed


def test_both_boxes_lower_level_kids_read_guests_only_when_named(boxes):
    _friend_folder(boxes, "read")
    [f] = fed_folders_in.folders()
    entry = remote_meta.record(f["remote"])
    entry["access"] = {"users": {"jo": "write", "gus": "read"}, "groups": {}, "default": "write"}
    lvl = remote_meta.friend_level
    assert lvl(entry, "write", "jo", "adult") == "read"  # the friend's box gives reading only
    entry["friend"]["level"] = "write"
    assert lvl(entry, "write", "jo", "adult") == "write"
    assert lvl(entry, "write", "kit", "kid") == "read"
    assert lvl(entry, "write", "gus", "guest") == "read"
    assert lvl(entry, "read", "gil", "guest") == "none"  # a guest not named
    assert lvl(entry, "none", "jo", "adult") == "none"
    assert lvl({"access": {}}, "write", "jo", "adult") == "write"  # not a friend's folder


def test_a_changed_level_or_name_follows_and_a_stopped_share_goes(boxes):
    sid = _friend_folder(boxes, "write")
    [f] = fed_folders_in.folders()
    boxes.be(A)
    fed_folders.change(sid, "read")
    boxes.be(B)
    fed_folders_in.want(A)
    assert fed_folders_in.pull_due() == 1
    assert remote_meta.record(f["remote"])["read_only"] is True
    assert fed_folders_in.folders()[0]["level"] == "read"
    boxes.be(A)
    fed_folders.stop(sid)
    boxes.be(B)
    assert fed_folders_in.pull(A) == 1
    assert fed_folders_in.folders() == [] and boxes.engine.gone == [f["remote"]]
    assert remote_meta.record(f["remote"]) == {}


def test_a_folder_deleted_here_is_made_again(boxes):
    _friend_folder(boxes)
    [f] = fed_folders_in.folders()
    remote_meta.forget_remote(f["remote"])
    boxes.engine.made.clear()
    assert fed_folders_in.pull(A) == 1
    [again] = fed_folders_in.folders()
    assert remote_meta.friend_of(remote_meta.record(again["remote"])) is not None


def test_a_box_away_keeps_its_folders_and_one_no_longer_allowed_loses_them(boxes):
    _friend_folder(boxes)
    boxes.away.add(A)
    assert fed_folders_in.pull(A) == 0
    assert fed_folders_in.folders()[0]["away_since"]
    boxes.away.clear()
    boxes.be(A)
    fed_pairing.set_trust(B, [])  # Sharing taken back
    boxes.be(B)
    assert fed_folders_in.pull(A) == 1
    assert fed_folders_in.folders() == []


def test_unpair_and_block_end_it_at_once_on_both_boxes(boxes):
    sid = _friend_folder(boxes)
    [f] = fed_folders_in.folders()
    boxes.be(A)
    t = fed_folders.op_open(B, {"share": sid})
    assert fed_folders.ticket(t["ticket"]) is not None
    fed_folders.forget(B)  # as fed_pairing.unpair and block call it
    assert fed_folders.shares() == [] and fed_folders.ticket(t["ticket"]) is None
    assert fed_folders.by_secret(t["secret"]) is None
    boxes.be(B)
    fed_folders_in.forget(A)
    assert fed_folders_in.folders() == [] and f["remote"] in boxes.engine.gone
    assert fed_folders.forget in fed_pairing.ON_UNPAIR and fed_folders_in.forget in fed_pairing.ON_UNPAIR


def test_tick_tells_and_reads(boxes):
    sid = fed_folders.share("Holiday", B, "read")["id"]
    fed_folders_in.tick()  # A tells B; B was nudged
    boxes.be(B)
    assert A in fed_folders_in._wanted
    fed_folders_in.tick()
    assert [f["id"] for f in fed_folders_in.folders()] == [sid]


def test_the_cloud_folder_shows_its_name_and_box_and_bin(boxes):
    _friend_folder(boxes)
    [f] = fed_folders_in.folders()
    out = cloud_folders.entry("", f["remote"], "webdav", "webdav", "write", set())
    assert out["kind"] == "friend" and out["label"] == "Holiday (attic)" and out["given"] == "write"
    info = remote_guard.describe(remote_guard.mount_root("", f["remote"]))
    assert info["bin"] == "provider" and info["provider"] == "attic"


def test_mounting_a_friends_folder_starts_the_relay_and_reads_only_when_given(boxes, monkeypatch):
    from backend.services import remote_mounts

    _friend_folder(boxes, "read")
    [f] = fed_folders_in.folders()
    started, mounted = [], []
    monkeypatch.setattr(fed_folders_relay, "ensure", lambda: started.append(1) or "")

    class Eng:
        def mount_remote(self, name, path, cache, read_only=False):
            mounted.append((name, read_only))
            return {"status": "ok"}

    monkeypatch.setattr(remote_mounts, "engine_for", lambda owner: Eng())
    remote_mounts._mount("", f["remote"])
    assert started == [1] and mounted == [(f["remote"], True)]


# --- who changed it ----------------------------------------------------------------------------------------------
def test_the_person_who_writes_is_noted_for_the_relay(boxes, monkeypatch):
    _friend_folder(boxes)
    [f] = fed_folders_in.folders()
    root = remote_guard.mount_root("", f["remote"])
    assert fed_folders_who.note(f"{root}/sub/a.txt", "jo", now=100.0)
    assert fed_folders_who.person(f["remote"], "sub/a.txt", now=101.0) == "jo"
    assert fed_folders_who.person(f["remote"], "sub/a.txt/x", now=101.0) == "jo"
    assert fed_folders_who.person(f["remote"], "sub/a.txt", now=100.0 + fed_folders_who.KEEP_SECS) == ""
    assert not fed_folders_who.note("/elsewhere/a.txt", "jo")
    assert not fed_folders_who.note(f"{remote_guard.mount_root('', 'not-a-friend')}/a", "jo")
    assert not fed_folders_who.note("relative", "jo") and not fed_folders_who.note(f"{root}/a", "")
    monkeypatch.setattr(fed_folders_who, "MAX_NOTES", 1)
    fed_folders_who.note(f"{root}/b", "al", now=200.0)
    assert fed_folders_who.person(f["remote"], "b", now=200.0) == "al"
    fed_folders_who.forget()
    assert fed_folders_who.person(f["remote"], "b", now=200.0) == ""


def test_path_access_notes_a_write_only_once_allowed(boxes, monkeypatch):
    from fastapi import HTTPException

    from backend.services import path_access

    noted = []
    monkeypatch.setattr(fed_folders_who, "note", lambda path, person: noted.append((path, person)))

    def decide(path, _principal, _write, _allow_list):
        if path.startswith("/refused"):
            raise HTTPException(status_code=403, detail="no")

    monkeypatch.setattr(path_access, "_check_user_path_access", decide)

    class P:
        username = "jo"
        role_id = "user"
        scopes: list[str] = []

    with pytest.raises(HTTPException):  # refused: nobody is noted as the writer
        path_access.check_user_path_access("/refused/x", P(), write=True)
    path_access.check_user_path_access("/ok/y", P())  # a read: never noted
    path_access.check_user_path_access("/ok/x", P(), write=True)
    assert noted == [("/ok/x", "jo")]


# --- the folder server ----------------------------------------------------------------------------------------
@pytest.fixture
def dav(boxes, monkeypatch):
    sid = fed_folders.share("Holiday", B, "write", "sam")["id"]
    t = fed_folders.op_open(B, {"share": sid})
    noted, seen = [], []
    monkeypatch.setattr(fed_folders_dav, "_note", lambda *a, **k: noted.append((a, k)))

    class Guard:
        frozen = False

        def observe(self, kind, path, user="", ip="", new_path=""):
            seen.append((kind, user))
            return True

    guard = Guard()
    monkeypatch.setattr("backend.services.ransomware_guard.get_guard", lambda: guard)

    def call(method, path="", headers=None, content=None, secret=None):
        async def go():
            transport = httpx.ASGITransport(app=fed_folders_dav.app())
            async with httpx.AsyncClient(transport=transport, base_url="https://kiboto-fed") as c:
                h = {"Authorization": f"Bearer {secret or t['secret']}", "X-Kiboto-Person": "den", **(headers or {})}
                return await c.request(method, f"/{sid}/{path}", headers=h, content=content)

        return asyncio.run(go())

    call.sid, call.noted, call.seen, call.guard, call.ticket = sid, noted, seen, guard, t
    return call


def test_dav_lists_reads_and_ranges(dav, boxes):
    r = dav("PROPFIND", headers={"Depth": "1"})
    assert r.status_code == 207 and "beach.txt" in r.text and f"/{dav.sid}/" in r.text
    os.symlink(boxes.outside, boxes.holiday / "outside")
    (boxes.holiday / ".RecycleBin").mkdir()
    r = dav("PROPFIND", headers={"Depth": "1"})
    assert "outside" not in r.text and "RecycleBin" not in r.text
    assert dav("PROPFIND", headers={"Depth": "infinity"}).status_code == 403
    assert dav("PROPFIND", "beach.txt", headers={"Depth": "0"}).status_code == 207
    assert dav("GET", "beach.txt").text == "sand and sea"
    r = dav("GET", "beach.txt", headers={"Range": "bytes=5-7"})
    assert r.status_code == 206 and r.text == "and" and r.headers["content-range"] == "bytes 5-7/12"
    assert dav("GET", "beach.txt", headers={"Range": "bytes=-3"}).text == "sea"
    assert dav("GET", "beach.txt", headers={"Range": "bytes=99-"}).status_code == 416
    assert dav("HEAD", "beach.txt").headers["content-length"] == "12"
    assert dav("GET", "").status_code == 405
    assert dav("OPTIONS").status_code == 200
    assert dav("LOCK", "beach.txt").status_code == 501
    assert dav.noted[0][0][:2] == ("read", str(boxes.holiday / "beach.txt"))


def test_dav_never_follows_a_link_or_leaves_the_folder(dav, boxes):
    os.symlink(boxes.outside, boxes.holiday / "outside")
    for path in ("outside/passwd", ".RecycleBin/x", ".kiboto-friend-x", "a%5Cb"):
        assert dav("GET", path).status_code == 404, path
    assert dav("GET", "../pool").status_code == 401  # another share's words: not this ticket's
    for rest in ("..", "a/../../x", "./x", "a\x00b"):
        with pytest.raises(Refused):
            fed_folders_dav.local(str(boxes.holiday), rest.replace("\\x00", "\x00"))
    with pytest.raises(Refused):
        fed_folders_dav.local(str(boxes.holiday / "outside"), "")
    assert dav("PUT", "outside/new.txt", content=b"x").status_code == 404
    assert not (boxes.outside / "new.txt").exists()


def test_dav_writes_go_to_the_bin_with_the_friends_person(dav, boxes):
    assert dav("PUT", "notes.txt", content=b"one").status_code == 201
    assert dav("PUT", "notes.txt", content=b"two").status_code == 204
    assert (boxes.holiday / "notes.txt").read_text() == "two"
    kept = list((boxes.bin / "files").iterdir())
    assert [p.read_text() for p in kept] == ["one"]  # the version a save replaced
    info = next((boxes.bin / "info").iterdir()).read_text()
    assert "den at cellar" in info
    assert dav("MKCOL", "trip").status_code == 201
    assert dav("MKCOL", "trip").status_code == 405
    assert dav("MKCOL", "no/such/place").status_code == 409
    dest = f"https://kiboto-fed/{dav.sid}/trip/notes.txt"
    assert dav("MOVE", "notes.txt", headers={"Destination": dest}).status_code == 201
    assert (boxes.holiday / "trip" / "notes.txt").exists()
    assert dav("MOVE", "trip", headers={"Destination": f"https://x/{dav.sid}/trip/inner"}).status_code == 403
    assert dav("MOVE", "beach.txt", headers={"Destination": "https://x/other/beach.txt"}).status_code == 403
    assert dav("DELETE", "trip").status_code == 204
    assert not (boxes.holiday / "trip").exists()
    assert dav("DELETE", "").status_code == 403  # never the shared folder itself
    assert dav("DELETE", "gone.txt").status_code == 404
    who = {a[2] for a, _k in dav.noted}
    assert who == {"den at cellar"}
    assert ("delete", fed_folders_dav.guard_actor(B)) in dav.seen  # the guard counts the box, not the name
    assert fed_folders.shares()[0]["last"]["who"] == "den at cellar"


def test_dav_move_over_keeps_the_old_one(dav, boxes):
    (boxes.holiday / "a.txt").write_text("a")
    (boxes.holiday / "b.txt").write_text("b")
    dest = f"https://kiboto-fed/{dav.sid}/b.txt"
    assert dav("MOVE", "a.txt", headers={"Destination": dest, "Overwrite": "F"}).status_code == 412
    assert dav("MOVE", "a.txt", headers={"Destination": dest}).status_code == 204
    assert (boxes.holiday / "b.txt").read_text() == "a"
    assert [p.read_text() for p in (boxes.bin / "files").iterdir()] == ["b"]


def test_dav_refuses_writes_on_a_share_to_read_and_while_writes_are_held(dav, boxes):
    dav.guard.frozen = True
    r = dav("PUT", "x.txt", content=b"x")
    assert r.status_code == 423 and r.headers["x-kiboto-refused"] == "held"
    dav.guard.frozen = False
    fed_folders.change(dav.sid, "read")
    t = fed_folders.op_open(B, {"share": dav.sid})  # the read only change dropped the old tickets
    assert dav("PUT", "x.txt", content=b"x").status_code == 401
    r = dav("PUT", "x.txt", content=b"x", secret=t["secret"])
    assert r.status_code == 403 and r.headers["x-kiboto-refused"] == "read_only"
    assert dav("GET", "beach.txt", secret=t["secret"]).status_code == 200
    assert not (boxes.holiday / "x.txt").exists()


def test_dav_checks_every_request_again(dav, boxes, monkeypatch):
    from backend import encrypted_places

    assert dav("GET", "beach.txt", secret="wrong").status_code == 401
    monkeypatch.setattr(encrypted_places, "inside_encrypted", lambda path, resolve=True: True)
    assert dav("GET", "beach.txt").status_code == 403
    monkeypatch.setattr(encrypted_places, "inside_encrypted", lambda path, resolve=True: False)
    fed_pairing.set_trust(B, [])  # Sharing taken back: refused from the next request
    r = dav("GET", "beach.txt")
    assert r.status_code == 403 and r.headers["x-kiboto-refused"] == "not_shared"
    with pytest.raises(Refused):
        fed_folders_dav.allowed(B, "0" * 16)


def test_dav_a_share_whose_folder_went_is_gone(dav, boxes):
    boxes.folders["Holiday"] = str(boxes.pool / "Moved")
    assert dav("GET", "beach.txt").status_code == 403
    assert fed_folders.shares()[0]["gone"] is True


def test_dav_odd_requests(dav, boxes, monkeypatch):
    assert dav("PROPFIND", "nothing", headers={"Depth": "0"}).status_code == 404
    assert dav("MKCOL", "x", content=b"body").status_code == 415
    (boxes.holiday / "dir").mkdir()
    assert dav("PUT", "dir", content=b"x").status_code == 405
    assert dav("PUT", "y.txt", content=b"x", headers={"Content-Length": "zz"}).status_code in (400, 422)
    assert dav("MOVE", "beach.txt").status_code == 403  # no destination: not inside the share
    assert dav("MOVE", "nothing", headers={"Destination": f"https://k/{dav.sid}/n2"}).status_code == 404
    r = dav("HEAD", "beach.txt", headers={"Range": "bytes=0-1"})
    assert r.status_code == 206 and r.headers["content-length"] == "2"
    assert dav("GET", "beach.txt", headers={"Range": "bytes=x"}).status_code == 200
    monkeypatch.setattr(shutil, "disk_usage", lambda p: type("U", (), {"free": 10})())
    assert dav("PUT", "big.txt", content=b"x" * 100).status_code == 507
    assert not list(boxes.holiday.glob(".kiboto-friend-*"))
    monkeypatch.setattr(recycle_bin, "bin_for", lambda path: None)
    assert dav("DELETE", "beach.txt").status_code == 403  # never deleted for good
    assert (boxes.holiday / "beach.txt").exists()
    monkeypatch.setattr(fed_folders_dav, "_make_folder", lambda p, r: (_ for _ in ()).throw(OSError(28, "full")))
    assert dav("MKCOL", "z").status_code == 507
    peer_link.set_switch(False)
    assert dav("GET", "beach.txt").status_code == 403


def test_who_names_the_friends_person_and_box(boxes):
    assert fed_folders_dav.who(B, "den") == "den at cellar"
    assert fed_folders_dav.who(B, "de\x00n\n") == "den at cellar"
    assert fed_folders_dav.who(B, "") == "someone at cellar"  # never a bare name that could be an account here
    assert fed_folders_dav.who("0" * 16, "") == "someone at a friend's box"


def test_share_activity_keeps_the_name_as_shown(monkeypatch):
    rule = {"on": True, "path": "/pool/Holiday", "ignore": [], "reads": False}
    monkeypatch.setattr(share_activity, "on_for_path", lambda path: ("Holiday", rule))
    monkeypatch.setattr(share_activity, "_queue", type(share_activity._queue)(maxlen=4))
    assert share_activity.note("webdav", "mkdir", "/pool/Holiday/x", "Den at Cellar", who="Den at Cellar")
    assert share_activity._queue[-1]["username"] == "Den at Cellar"


# --- the whole way: relay, WebSocket, pinned TLS, folder server ------------------------------------------------
def _through(boxes, run_dir, monkeypatch, sid, cert=None):
    """A request from the friend's mount to the sharing box, all in this process: the relay (as rclone
    reaches it), its bridge, a WebSocket to the listener's route, TLS to the folder server."""
    from starlette.applications import Starlette
    from websockets.asyncio.client import unix_connect

    listener = fed_folders_pipe.serve("lst", Starlette(routes=fed_folders_dav.routes(lambda host: True)))
    said = fed_folders.op_open(B, {"share": sid})
    mine = peer_link.box_public()
    good = fed_folders.checked_cert(mine, said["cert"], said["sig"])
    assert (
        good and not fed_folders.checked_cert(mine, said["cert"], "bad") and not fed_folders.checked_cert("", "x", "")
    )
    kept = {"ticket": said["ticket"], "secret": said["secret"], "peer": A, "until": said["until"]}
    kept.update(cert=cert or good, sha=str(hash(cert or good)))
    monkeypatch.setattr(
        fed_folders_relay, "_ticket", lambda folder, now=None: fed_folders_relay._tickets.setdefault(sid, kept)
    )
    folder = {"id": sid, "peer": A, "remote": "Holiday-attic", "pass": fed_folders_in.hashlib.sha256(b"pw").hexdigest()}
    monkeypatch.setattr(fed_folders_in, "by_share", lambda s: folder if s == sid else None)

    async def connect(k):
        return await unix_connect(listener, uri=f"ws://kiboto{fed_folders.FOLD_PATH.format(ticket=k['ticket'])}")

    monkeypatch.setattr(fed_folders_relay, "_connect", connect)
    fed_folders_who.forget()
    monkeypatch.setattr(fed_folders_who, "person", lambda remote, rel, now=None: "jo")
    monkeypatch.setattr(fed_folders_relay, "person_name", lambda u: "Jo")

    def call(method, path, content=None, password="pw", headers=None):
        async def go():
            for c in list(fed_folders_relay._clients.values()):
                await c[1].aclose()
            fed_folders_relay._clients.clear()
            fed_folders_relay._bridges.clear()
            transport = httpx.ASGITransport(app=fed_folders_relay.app())
            async with httpx.AsyncClient(
                transport=transport, base_url="http://kiboto-friend", auth=("kiboto", password)
            ) as c:
                r = await c.request(method, f"/{sid}/{path}", content=content, headers=headers or {})
                await r.aread()
            for s in fed_folders_relay._bridges.values():
                s.close()
            return r

        return asyncio.run(go())

    return call, said


def test_the_whole_way_through_pinned_tls(boxes, run_dir, monkeypatch, caplog):
    sid = fed_folders.share("Holiday", B, "write", "sam")["id"]
    noted = []
    monkeypatch.setattr(fed_folders_dav, "_note", lambda *a, **k: noted.append(a[2]))
    call, said = _through(boxes, run_dir, monkeypatch, sid)
    r = call("GET", "beach.txt")
    assert r.text == "sand and sea", (r.status_code, r.headers)
    assert call("PUT", "from-den.txt", content=b"hello").status_code == 201
    assert (boxes.holiday / "from-den.txt").read_text() == "hello"
    assert noted[-1] == "Jo at cellar"
    assert call("GET", "beach.txt", password="wrong").status_code == 401
    fed_folders_relay._tickets[sid]["secret"] = "not-the-secret"  # the friend's box restarted: asked again
    assert call("GET", "beach.txt").status_code == 401
    assert said["secret"] not in json.dumps(fed_folders.shares()) + caplog.text + json.dumps(fed_folders._tickets)
    assert said["secret"] not in pathlib.Path(fed_folders.SHARES_FILE).read_text()


def _rclone_takes(r, start: int, end: int, size: int) -> bool:
    """rclone's own check of a range it asked for (lib/rest CheckContentRange, v1.76.1), with `size` the
    file's size as rclone last listed it: a refused range is asked again for about 40 s, then the read
    fails with Input/output error."""
    if r.status_code != 206:
        return False
    found = r.headers.get("content-range")
    if not found:
        return True  # rclone does not check a range it is not told
    m = re.match(r"^bytes (\d+)-(\d+)/(\d+|\*)$", found)
    if not m:
        return False
    first, last, total = int(m.group(1)), int(m.group(2)), m.group(3)
    if total != "*" and int(total) != size:
        return False  # "does not match expected size"
    want_end = size - 1 if end >= size else end
    return first == start and last == want_end and int(r.headers["content-length"]) == last - first + 1


def test_a_file_changed_there_reads_at_once_here(boxes, run_dir, monkeypatch):
    """rclone keeps a folder's listing a few seconds; a file changed on the sharing box meanwhile must
    read at once with the size rclone knows, never hang (trials4 D3)."""
    sid = fed_folders.share("Holiday", B, "read", "sam")["id"]
    call, _said = _through(boxes, run_dir, monkeypatch, sid)
    beach = boxes.holiday / "beach.txt"
    listed = beach.stat().st_size  # what rclone was told: "sand and sea"
    r = call("GET", "beach.txt", headers={"Range": f"bytes=0-{listed - 1}"})
    assert _rclone_takes(r, 0, listed - 1, listed) and r.text == "sand and sea"
    with beach.open("a") as f:
        f.write(" and sun\n")  # changed there after rclone listed it
    r = call("GET", "beach.txt", headers={"Range": f"bytes=0-{listed - 1}"})
    assert _rclone_takes(r, 0, listed - 1, listed), r.headers  # was: bytes 0-11/21, refused for 40 s
    assert r.text == "sand and sea" and r.headers["content-range"] == f"bytes 0-{listed - 1}/*"
    r = call("GET", "beach.txt", headers={"Range": "bytes=4-7"})
    assert _rclone_takes(r, 4, 7, listed) and r.text == " and"
    beach.write_text("sand")  # shrank: fewer bytes than asked, said at once (a short read), not after 40 s
    r = call("GET", "beach.txt", headers={"Range": f"bytes=0-{listed - 1}"})
    assert r.status_code == 206 and r.text == "sand" and "content-range" not in r.headers
    r = call("GET", "beach.txt")  # no range: as before
    assert r.status_code == 200 and r.text == "sand" and "content-range" not in r.headers


def test_a_listing_rclone_asks_with_a_body_is_answered_at_once(boxes, run_dir, monkeypatch):
    """rclone asks for a folder's listing with a PROPFIND body; only a PUT's body goes on, so the relay must
    not say there is one (it was refused as "Too little data for declared Content-Length", the ticket
    dropped and asked again, and the listing answered 502)."""
    sid = fed_folders.share("Holiday", B, "read", "sam")["id"]
    call, _said = _through(boxes, run_dir, monkeypatch, sid)
    asked = []
    real = fed_folders_relay.drop
    monkeypatch.setattr(fed_folders_relay, "drop", lambda s: asked.append(s) or real(s))
    body = b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:getcontentlength/></d:prop></d:propfind>'
    r = call("PROPFIND", "", content=body, headers={"Depth": "1", "Content-Type": "application/xml"})
    assert r.status_code == 207 and "beach.txt" in r.text, r.headers
    assert asked == []


def test_the_relay_leaves_other_answers_as_they_are():
    rd = fed_folders_relay._range_down
    assert rd("bytes=0-9", 200, {"Content-Length": "10"}) == {"Content-Length": "10"}
    assert rd("", 206, {"Content-Range": "bytes 0-9/20"}) == {"Content-Range": "bytes 0-9/*"}
    assert rd("bytes=0-9", 206, {"content-range": "bytes 0-4/5"}) == {}
    assert rd("bytes=0-9", 206, {"content-range": "nonsense"}) == {"content-range": "nonsense"}
    assert rd("bytes=0-9", 416, {"content-range": "bytes */5"}) == {"content-range": "bytes */5"}


def test_a_friends_folder_keeps_its_listing_a_few_seconds_only(tmp_path):
    from backend.services import rclone_engine

    assert rclone_engine.FRIEND_HOST == fed_folders_in.HOST
    conf = tmp_path / "rclone.conf"
    conf.write_text(
        "[Holiday-attic]\ntype = webdav\nurl = http://kiboto-friend/abc/\nunix_socket = /run/x/relay.sock\n\n"
        "[cloud]\ntype = webdav\nurl = http://kiboto-friend/abc/\n\n[s3]\ntype = s3\n"
    )
    eng = rclone_engine.RcloneEngine.__new__(rclone_engine.RcloneEngine)
    eng.config_file = str(conf)
    assert eng._friend_folder("Holiday-attic") and not eng._friend_folder("cloud")
    assert not eng._friend_folder("s3") and not eng._friend_folder("missing")
    eng.config_file = str(tmp_path / "none.conf")
    assert not eng._friend_folder("Holiday-attic")


def test_another_certificate_is_never_trusted(boxes, run_dir, monkeypatch):
    sid = fed_folders.share("Holiday", B, "write", "sam")["id"]
    other = fed_folders._make_tls()["cert"]  # a certificate the box key never signed for this server
    call, _said = _through(boxes, run_dir, monkeypatch, sid, cert=other)
    r = call("GET", "beach.txt")
    assert r.status_code == 502 and r.headers["x-kiboto-refused"] == "away"


def test_a_ticket_that_ran_out_or_is_unknown_is_refused_at_the_door(boxes, run_dir):
    from starlette.applications import Starlette
    from websockets.asyncio.client import unix_connect
    from websockets.exceptions import ConnectionClosed, InvalidStatus

    listener = fed_folders_pipe.serve("lst", Starlette(routes=fed_folders_dav.routes(lambda host: True)))
    closed = fed_folders_pipe.serve("lst2", Starlette(routes=fed_folders_dav.routes(lambda host: False)))
    sid = fed_folders.share("Holiday", B, "write")["id"]
    t = fed_folders.op_open(B, {"share": sid})

    async def go(sock, ticket):
        try:
            async with unix_connect(sock, uri=f"ws://k/fed/v1/fold/{ticket}") as ws:
                await ws.recv()
        except (InvalidStatus, ConnectionClosed) as e:
            return type(e).__name__
        return "open"

    assert asyncio.run(go(listener, "x" * 30)) in ("InvalidStatus", "ConnectionClosedError")
    assert asyncio.run(go(closed, t["ticket"])) in ("InvalidStatus", "ConnectionClosedError")
    assert fed_folders.ticket(t["ticket"], now=t["until"] + 1) is None


def test_close_ends_carried_connections(boxes):
    async def go():
        held = []
        server = await asyncio.start_server(lambda r, w: held.append(w), "127.0.0.1", 0)
        got: asyncio.Queue = asyncio.Queue()
        r, w = await asyncio.open_connection(*server.sockets[0].getsockname()[:2])
        task = asyncio.ensure_future(
            fed_folders_pipe.carry(got.get, lambda b: asyncio.sleep(0), r, w, peer=B, share="s1", idle=60)
        )
        await asyncio.sleep(0.05)
        assert fed_folders_pipe.open_count(peer=B) == 1
        assert fed_folders_pipe.close(share="s1") == 1
        await asyncio.wait_for(task, 2)
        assert fed_folders_pipe.open_count() == 0
        assert fed_folders_pipe.close() == 0
        server.close()

    asyncio.run(go())


# --- the relay on the friend's box -----------------------------------------------------------------------------
def test_the_relay_asks_for_a_ticket_and_checks_the_certificate(boxes, monkeypatch):
    sid = _friend_folder(boxes)  # on B now
    [f] = fed_folders_in.folders()
    kept = fed_folders_relay._ticket(f, now=1000.0)
    assert kept["peer"] == A and kept["cert"].startswith("-----BEGIN CERTIFICATE")
    assert fed_folders_relay._ticket(f, now=1000.0) is kept  # kept until shortly before it runs out
    fed_folders_relay.drop(sid)
    real = peer_link.call
    monkeypatch.setattr(peer_link, "call", lambda p, op, a: {**real(p, op, a), "sig": "forged"})
    with pytest.raises(LinkError) as forged:
        fed_folders_relay._ticket(f)
    assert forged.value.key == "bad_link"
    monkeypatch.setattr(peer_link, "call", lambda p, op, a: {"gone": True})
    with pytest.raises(LinkError) as gone:
        fed_folders_relay._ticket(f)
    assert gone.value.key == "gone"
    with pytest.raises(LinkError):
        fed_folders_relay._ticket({**f, "peer": "0" * 16})


def test_the_relay_s_small_parts(boxes, monkeypatch):
    import base64

    from backend.services import fed_tunnel

    basic = "Basic " + base64.b64encode(b"kiboto:pw").decode()
    assert fed_folders_relay._password(basic) == "pw"
    assert fed_folders_relay._password("Bearer x") == "" and fed_folders_relay._password("Basic !!!") == ""
    rec = {"url": "http://100.64.0.1:8095"}
    assert fed_folders_relay._ws_url(rec, "T") == "ws://100.64.0.1:8095/fed/v1/fold/T"
    with pytest.raises(LinkError):
        fed_folders_relay._ws_url({"url": "file:///x"}, "T")
    assert fed_folders_relay._proxy(rec) is None
    monkeypatch.setattr(fed_tunnel, "proxy", lambda short: f"http://127.0.0.1:1/{short}")
    assert fed_folders_relay._proxy({"transport": "headscale", "fed_tunnel": "ab"}) == "http://127.0.0.1:1/ab"
    assert fed_folders_relay._destination("", "s") == ("", "")
    assert fed_folders_relay._destination("http://kiboto-friend/s/a%20b.txt", "s") == (
        "https://kiboto-fed/s/a%20b.txt",
        "a b.txt",
    )
    with pytest.raises(ValueError):
        fed_folders_relay._destination("http://kiboto-friend/other/a", "s")
    monkeypatch.setattr("backend.users_db.get_user_by_username", lambda u: {"display_name": "Jo Doe"})
    assert fed_folders_relay.person_name("jo") == "Jo Doe" and fed_folders_relay.person_name("") == ""
    monkeypatch.setattr(fed_folders_who, "person", lambda remote, rel, now=None: "jo" if rel == "b" else "")
    folder = {"remote": "r"}
    assert fed_folders_relay._person(folder, "GET", "b", "") == ""
    assert fed_folders_relay._person(folder, "MOVE", "a", "b") == "Jo Doe"


def test_the_relay_refuses_without_its_password_or_when_away(boxes, run_dir, monkeypatch):
    sid = _friend_folder(boxes)
    [f] = fed_folders_in.folders()
    password = boxes.engine.made[f["remote"]][1]["pass"]
    sock = fed_folders_relay.ensure()
    assert fed_folders_relay.ensure() == sock  # one relay

    def call(method, path, password, headers=None):
        async def go():
            transport = httpx.AsyncHTTPTransport(uds=sock)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://kiboto-friend", auth=("kiboto", password)
            ) as c:
                return await c.request(method, f"/{sid}/{path}", headers=headers or {})

        return asyncio.run(go())

    assert call("GET", "beach.txt", "wrong").status_code == 401
    r = call("MOVE", "a", password, {"Destination": "http://kiboto-friend/other/a"})
    assert r.status_code == 403
    boxes.away.add(A)
    r = call("GET", "beach.txt", password)
    assert r.status_code == 502 and r.headers["x-kiboto-refused"] == "unreachable"
    boxes.away.clear()
    monkeypatch.setattr(peer_link, "call", lambda p, op, a: {"gone": True})
    assert call("GET", "beach.txt", password).status_code == 404
    peer_link.set_switch(False)
    assert call("GET", "beach.txt", password).status_code == 503


def test_a_persons_own_account_never_goes_through_a_socket_here():
    from backend.services import rclone_engine

    with pytest.raises(ValueError):
        rclone_engine.check_away_from_here({"url": "http://kiboto-friend/x/", "unix_socket": "/run/relay.sock"})


def test_the_scheduler_looks_once_a_minute_while_on(boxes, monkeypatch):
    from backend.services import scheduler

    ran = []
    monkeypatch.setattr(scheduler, "_FRIENDS_FOLDERS", {"at": 0.0})
    monkeypatch.setattr(scheduler, "on_its_own", lambda name, fn, *a: ran.append(name) or fn(*a))
    monkeypatch.setattr(fed_folders_in, "tick", lambda now=None: ran.append("tick"))
    scheduler._maybe_friends_folders(1000.0)
    scheduler._maybe_friends_folders(1010.0)  # within the minute: not again
    assert ran == ["friends' folders", "tick"]
    monkeypatch.setattr(fed_folders_in, "tick", lambda now=None: (_ for _ in ()).throw(OSError("x")))
    scheduler._run_friends_folders(2000.0)  # a failure is logged, never raised
    peer_link.set_switch(False)
    scheduler._maybe_friends_folders(3000.0)
    assert ran == ["friends' folders", "tick"]


# --- the routes ------------------------------------------------------------------------------------------------
def _account(client, role="share_user"):
    import secrets

    from backend.users_db import create_user

    name = f"fed{secrets.token_hex(3)}"
    create_user(name, name, "GoodPass123!", role_id=role)
    r = client.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_routes_share_change_stop_and_sync(client, auth_headers, boxes, caplog):
    url = "/api/federation/folders"
    st = client.get(url, headers=auth_headers).json()
    assert st["on"] and [f["name"] for f in st["friends"]] == ["cellar"] and st["friends"][0]["sharing"]
    assert [s["name"] for s in st["shareable"]] == ["Holiday"]
    r = client.post(f"{url}/shares", json={"folder": "Holiday", "peer": B, "level": "write"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    sid = r.json()["share"]["id"]
    bad = client.post(f"{url}/shares", json={"folder": "appdata", "peer": B}, headers=auth_headers)
    assert bad.status_code == 422 and bad.json()["error"] == "fed_folder_system", bad.json()
    r = client.patch(f"{url}/shares/{sid}", json={"level": "read"}, headers=auth_headers)
    assert r.json()["share"]["level"] == "read"
    adult = _account(client)
    assert client.get(url, headers=adult).status_code in (200, 403)  # as Away from home's other cards
    assert client.post(f"{url}/shares", json={"folder": "Holiday", "peer": B}, headers=adult).status_code == 403
    boxes.be(B)
    assert client.post(f"{url}/sync", headers=auth_headers).json()["changed"] == 1
    [inc] = client.get(url, headers=auth_headers).json()["incoming"]
    assert inc["name"] == "Holiday" and inc["box"] == "attic" and inc["level"] == "read"
    boxes.be(A)
    assert client.delete(f"{url}/shares/{sid}", headers=auth_headers).json() == {"status": "ok"}
    assert client.delete(f"{url}/shares/{sid}", headers=auth_headers).status_code == 404
    peer_link.set_switch(False)
    assert client.get(url, headers=auth_headers).json() == {
        "on": False,
        "friends": [],
        "shareable": [],
        "shares": [],
        "incoming": [],
        "syncs": [],
    }


# --- found in the security review --------------------------------------------------------------------------------
def test_dav_never_reaches_a_pools_snapshots(dav, boxes):
    old = boxes.holiday / ".zfs" / "snapshot" / "before"
    old.mkdir(parents=True)
    (old / "deleted-before-sharing.txt").write_text("old")
    (boxes.holiday / ".snapshots").mkdir()
    (boxes.holiday / ".SNAPSHOT").mkdir()
    listed = dav("PROPFIND", headers={"Depth": "1"}).text
    assert ".zfs" not in listed and ".snapshots" not in listed and ".SNAPSHOT" not in listed
    for path in (".zfs/snapshot/before/deleted-before-sharing.txt", ".ZFS/snapshot", ".snapshots", ".SNAPSHOT"):
        assert dav("GET", path).status_code == 404, path
        assert dav("PROPFIND", path, headers={"Depth": "0"}).status_code == 404, path
    assert dav("MKCOL", ".zfs/snapshot/new").status_code == 404
    assert dav("DELETE", ".zfs/snapshot/before").status_code == 404
    assert dav("PUT", ".snapshots/x", content=b"x").status_code == 404
    dest = f"https://kiboto-fed/{dav.sid}/.zfs/x.txt"
    assert dav("MOVE", "beach.txt", headers={"Destination": dest}).status_code in (403, 404)
    assert (old / "deleted-before-sharing.txt").read_text() == "old" and (boxes.holiday / "beach.txt").exists()


def test_the_ransomware_guard_counts_the_friends_box_whatever_name_it_sends(dav, boxes):
    for n in range(5):
        assert dav("PUT", f"f{n}.txt", content=b"x", headers={"X-Kiboto-Person": f"person-{n}"}).status_code == 201
        assert dav("DELETE", f"f{n}.txt", headers={"X-Kiboto-Person": f"other-{n}"}).status_code == 204
    assert {user for _kind, user in dav.seen} == {f"friend-box:{B}"}
    assert {a[2] for a, _k in dav.noted} >= {"person-0 at cellar", "other-4 at cellar"}  # shown, never counted


def test_a_friends_change_is_always_marked_and_never_left_out_by_this_boxs_list(monkeypatch):
    rule = {"on": True, "path": "/pool/Holiday", "ignore": ["sam", "someone at cellar", "cellar"], "reads": False}
    monkeypatch.setattr(share_activity, "on_for_path", lambda path: ("Holiday", rule))
    monkeypatch.setattr(share_activity, "_queue", type(share_activity._queue)(maxlen=8))
    monkeypatch.setattr(share_activity, "_seen", {})
    assert not share_activity.note("smb", "mkdir", "/pool/Holiday/a", "sam")  # this box's person left out
    for name in ("sam", "cellar", "someone at cellar"):  # a friend's box naming itself like one: still recorded
        assert share_activity.note("webdav", "mkdir", f"/pool/Holiday/{name}", name, who=name, friend=True), name
    assert [r["username"] for r in share_activity._queue] == ["sam", "cellar", "someone at cellar"]
    assert share_activity.note("webdav", "write", "/pool/Holiday/w", "sam", who="sam at cellar", friend=True)
    assert share_activity.note("smb", "write", "/pool/Holiday/w", "jo")  # its own throttle: not the friend's
    shown = fed_folders_dav.who("0" * 16, "")
    assert shown.startswith("someone at ")


def test_a_save_without_a_length_stops_before_the_disk_fills(dav, boxes, monkeypatch):
    free = iter([2 * 1024 * 1024, 2 * 1024 * 1024] + [512 * 1024] * 50)
    monkeypatch.setattr(fed_folders_dav, "KEEP_FREE", 1000)
    monkeypatch.setattr(shutil, "disk_usage", lambda p: type("U", (), {"free": next(free)})())

    async def body():
        for _ in range(12):
            yield b"x" * (256 * 1024)

    r = dav("PUT", "stream.bin", content=body())
    assert r.status_code == 507 and r.headers["x-kiboto-refused"] == "full"
    assert not (boxes.holiday / "stream.bin").exists()
    assert not list(boxes.holiday.glob(".kiboto-friend-*"))  # the part written so far is removed

    monkeypatch.setattr(shutil, "disk_usage", lambda p: type("U", (), {"free": 10**12})())
    assert dav("PUT", "stream.bin", content=body()).status_code == 201
    assert (boxes.holiday / "stream.bin").stat().st_size == 12 * 256 * 1024


def test_tickets_are_capped_per_box_and_one_box_never_pushes_out_anothers(boxes, monkeypatch):
    monkeypatch.setattr(fed_folders, "MAX_TICKETS", 3)
    other = "2222222222222222"
    theirs = fed_folders.open_ticket(other, "s1", now=1000.0)
    mine = [fed_folders.open_ticket(B, "s1", now=1000.0 + n) for n in range(5)]
    assert fed_folders.ticket(theirs["ticket"], now=1001.0) is not None  # the other box's ticket stays
    kept = [t for t in mine if fed_folders.ticket(t["ticket"], now=1001.0)]
    assert kept == mine[-3:]  # this box's own oldest went first
    assert sum(1 for t in fed_folders._tickets.values() if t["peer"] == B) == 3


def test_fold_sockets_are_capped_per_box_and_in_all():
    p = fed_folders_pipe
    assert all(p.reserve("a") for _ in range(p.MAX_PER_BOX))
    assert not p.reserve("a")  # one box: at most MAX_PER_BOX at once
    for n in range(p.MAX_ALL // p.MAX_PER_BOX - 1):
        assert all(p.reserve(f"b{n}") for _ in range(p.MAX_PER_BOX))
    assert not p.reserve("late")  # all boxes together: at most MAX_ALL
    p.release("a")
    assert p.reserve("late") and not p.reserve("late")
    for _ in range(p.MAX_PER_BOX):
        p.release("a")
    assert "a" not in p._held


def test_the_inner_server_closes_a_connection_whose_headers_trickle(run_dir, monkeypatch):
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route

    monkeypatch.setattr(fed_folders_pipe, "HEAD_SECS", 0.4)
    app = Starlette(routes=[Route("/", lambda r: PlainTextResponse("ok"))])
    sock = fed_folders_pipe.serve("slow", app)

    async def go():
        reader, writer = await asyncio.open_unix_connection(sock)
        writer.write(b"GET / HTTP/1.1\r\nHost: k\r\n\r\n")  # one whole request is answered
        await writer.drain()
        answer = b""
        while b"ok" not in answer:  # the whole answer, however it arrives
            answer += await asyncio.wait_for(reader.read(200), 5)
        assert b" 200 " in answer

        async def trickle():  # then a byte now and then, never a whole request
            with contextlib.suppress(ConnectionError, OSError):
                while True:
                    writer.write(b"G")
                    await writer.drain()
                    await asyncio.sleep(0.1)

        dribble = asyncio.create_task(trickle())
        started = asyncio.get_running_loop().time()
        try:  # the server ends the connection: the read sees its end, or the broken pipe the
            # trickling writer met first (asyncio hands that to the reader as the way it ended)
            try:
                rest = await asyncio.wait_for(reader.read(), 10)
            except ConnectionError:
                rest = b""
        finally:
            dribble.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await dribble
        closed_after = asyncio.get_running_loop().time() - started
        writer.close()
        return rest == b"" or not rest.startswith(b"HTTP/1.1 200"), closed_after

    closed, after = asyncio.run(go())
    assert closed and after < 5.0  # closed after the 0.4 s header limit, not left open for the 15 s idle one


def test_calls_keep_their_room_while_friends_folders_are_full(boxes, monkeypatch):
    import socket

    from websockets.asyncio.client import connect
    from websockets.exceptions import InvalidStatus

    monkeypatch.setattr(peer_listener, "start", REAL_START)
    monkeypatch.setattr(peer_listener, "CALLS_ROOM", 2)
    monkeypatch.setattr(fed_folders_pipe, "MAX_PER_BOX", 2)
    monkeypatch.setattr(fed_folders_pipe, "MAX_ALL", 4)
    monkeypatch.setattr(peer_listener, "from_tailnet", lambda host: True)
    sid = fed_folders.share("Holiday", B, "write", "sam")["id"]
    tickets = [fed_folders.open_ticket(B, sid)["ticket"], fed_folders.open_ticket("2222222222222222", sid)["ticket"]]
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    assert peer_listener.start(port) is True

    async def go():
        held, refused = [], 0
        for tid in tickets + tickets + tickets:  # three each: the third of each box is refused
            try:
                held.append(await connect(f"ws://127.0.0.1:{port}/fed/v1/fold/{tid}", open_timeout=5))
            except InvalidStatus:
                refused += 1
        async with httpx.AsyncClient(timeout=5) as c:
            calls = [await c.post(f"http://127.0.0.1:{port}/fed/v1/call", content=b"{}") for _ in range(2)]
        for ws in held:
            await ws.close()
        return len(held), refused, [r.status_code for r in calls]

    try:
        held, refused, calls = asyncio.run(go())
    finally:
        peer_listener.stop()
    assert held == 4 and refused == 2
    assert 503 not in calls  # the listener still answers calls with every folder socket in use


def test_the_relay_opens_no_more_than_a_box_lets_it_and_the_rest_wait(monkeypatch):
    monkeypatch.setattr(fed_folders_pipe, "MAX_PER_BOX", 2)
    fed_folders_relay._tickets["s1"] = {"peer": B, "ticket": "t"}
    opened, ends = [], asyncio.Event

    class FakeWs:
        def __init__(self):
            self.done = ends()

        async def recv(self, decode=False):
            await self.done.wait()
            from websockets.exceptions import ConnectionClosedOK

            raise ConnectionClosedOK(None, None)

        async def send(self, data):
            return None

        async def close(self):
            self.done.set()

    async def connect(kept):
        ws = FakeWs()
        opened.append(ws)
        return ws

    monkeypatch.setattr(fed_folders_relay, "_connect", connect)

    async def go():
        held = []  # the other ends stay open: each bridge carries until its WebSocket ends
        server = await asyncio.start_server(lambda r, w: held.append(w), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        jobs = []
        for _ in range(3):
            r, w = await asyncio.open_connection("127.0.0.1", port)
            jobs.append(asyncio.ensure_future(fed_folders_relay._bridge("s1", r, w)))
        await asyncio.sleep(0.1)
        at_most = len(opened)  # two open, the third waits for room
        opened[0].done.set()
        await asyncio.sleep(0.1)
        after = len(opened)
        for ws in opened:
            ws.done.set()
        await asyncio.wait_for(asyncio.gather(*jobs), 3)
        server.close()
        return at_most, after

    assert asyncio.run(go()) == (2, 3)


# --- F7: a sync keeping a friend's folder in step -----------------------------------------------------------------
def test_dav_keeps_the_time_a_sync_sends(dav, boxes):
    r = dav("PUT", "timed.txt", headers={"X-OC-Mtime": "1700000000"}, content=b"kept")
    assert r.status_code == 201 and r.headers["x-oc-mtime"] == "accepted"
    assert int(os.stat(boxes.holiday / "timed.txt").st_mtime) == 1700000000
    r = dav("PUT", "untimed.txt", headers={"X-OC-Mtime": "soon"}, content=b"x")
    assert r.status_code == 201 and "x-oc-mtime" not in r.headers
    assert fed_folders_dav.file_time("-5") is None and fed_folders_dav.file_time("123456789012") is None


def test_the_relay_refuses_a_stopped_sync_and_passes_file_times(boxes, run_dir, monkeypatch):
    sid = _friend_folder(boxes)
    [f] = fed_folders_in.folders()
    password = boxes.engine.made[f["remote"]][1]["pass"]
    sock = fed_folders_relay.ensure()

    def call(headers):
        async def go():
            transport = httpx.AsyncHTTPTransport(uds=sock)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://kiboto-friend", auth=("kiboto", password)
            ) as c:
                return await c.request("PUT", f"/{sid}/t.txt", headers=headers, content=b"x")

        return asyncio.run(go())

    fed_folders_in.halt(f"friend-{sid}")
    r = call({"X-Kiboto-Sync": f"friend-{sid}"})
    assert r.status_code == 409 and r.headers["x-kiboto-refused"] == "sync_stopped"
    monkeypatch.setattr(fed_folders_relay, "_ticket", lambda folder: (_ for _ in ()).throw(LinkError("away", "x")))
    r = call({"X-Kiboto-Sync": "friend-another", "X-OC-Mtime": "1700000000"})
    assert r.status_code == 502  # not stopped: on its way (the friend's box is away here)
    assert "x-oc-mtime" in fed_folders_relay.PASS_UP and "x-oc-mtime" in fed_folders_relay.PASS_DOWN
    assert "x-kiboto-sync" not in fed_folders_relay.PASS_UP  # never passed on to the friend's box
