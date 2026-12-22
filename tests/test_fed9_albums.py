"""Friends' Kiboto F9 (ADR 0028): albums shared between friends' boxes, to view or to view and add.

Two boxes live in one test, as in test_fed8_calendars: each request to the other box runs that box's
code on its own files (its link, its shares, its albums). Proven here: a friend's box never gets more
than this box's trust and the share allow; nothing of a photo but its pixels leaves the sharing box
(no EXIF, GPS, XMP, path or name in anything that crossed the link); photos it adds are checked as
pictures (a decompression bomb refused before decoding), land only in their own folder, held by
descriptor (a link swapped in leads nowhere), within the share's room, through the ransomware guard;
it takes out only what it added, into the Recycle Bin."""

import asyncio
import base64
import hashlib
import io
import json
import os
import struct
import threading
import types
import zlib

import pytest
from PIL import Image

from backend.api import fed_albums as api
from backend.errors import ApiError
from backend.services import (
    fed_albums,
    fed_albums_add,
    fed_albums_in,
    fed_pairing,
    path_access,
    peer_link,
    photo_albums,
    photo_index,
    photo_screen,
    shared_folders,
)
from backend.services.fed_albums import Refused
from backend.services.peer_link import LinkError

A, B = "1111111111111111", "eeeeeeeeeeeeeeee"
ADDR = {A: "100.64.0.1", B: "100.64.0.2"}
NAMES = {A: "attic", B: "cellar"}
WRITE_SCOPES = {"shares:read", "shares:user_write", "files:write"}
SECRETS = (b"SecretCamMake", b"SecretXmpPlace", b"Exif", b"beach.jpg", b"holiday")


class Who:
    def __init__(self, username, role="adult", scopes=WRITE_SCOPES, admin=False):
        self.username, self.role_id = username, role
        self.scopes = set(scopes) | ({"system:config"} if admin else set())

    def has_scope(self, scope):
        return scope in self.scopes


SAM = Who("sam")  # makes the album on A
ADA = Who("ada", "admin", admin=True)  # administrator of B
DEN = Who("den")  # on B
KIT = Who("kit", "kid", {"shares:read"})
GUS = Who("gus", "guest", {"shares:read"})
PEOPLE = ["sam", "ada", "den", "kit", "gus"]


def jpeg(colour=(200, 30, 30), size=(64, 48)):
    """A photo with a camera, a place and XMP words in it."""
    img = Image.new("RGB", size, colour)
    exif = Image.Exif()
    exif[0x010F] = "SecretCamMake"
    gps = exif.get_ifd(0x8825)
    gps[1], gps[2] = "N", (52.0, 31.0, 7.0)
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif, xmp=b"<x:xmpmeta>SecretXmpPlace</x:xmpmeta>")
    return buf.getvalue()


def png_bomb(w=40000, h=40000):
    """A PNG whose header says 1.6 billion pixels, with almost no data: refused before decoding."""

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"\0" * 64)) + chunk(b"IEND", b"")


class Guard:
    def __init__(self):
        self.frozen = False
        self.seen = []

    def observe(self, kind, path, user="", ip="", new_path=""):
        self.seen.append((kind, path, user))
        return False


class Boxes:
    """Two boxes; `be` switches whose files the code reads; requests go to the box at the address."""

    def __init__(self, tmp_path, monkeypatch):
        self.tmp = tmp_path
        self.dirs = {b: tmp_path / b for b in (A, B)}
        self.me = A
        self.away: set[str] = set()
        self.said: list[str] = []
        self.binned: list[tuple[str, str]] = []
        self.audit: list[tuple[str, str]] = []
        self.guard = Guard()
        self.share_root = tmp_path / "pool" / "Photos"
        (self.share_root / "Holiday").mkdir(parents=True)
        self.home_b = tmp_path / "poolb" / "Pictures"
        self.home_b.mkdir(parents=True)
        for name in ("SETTINGS_FILE", "IDENTITY_FILE", "LINKS_FILE", "PINS_FILE", "BLOCKED_FILE"):
            monkeypatch.setattr(peer_link, name, getattr(peer_link, name))
        monkeypatch.setattr(fed_pairing, "PAIRING_FILE", fed_pairing.PAIRING_FILE)
        for mod, name in (
            (fed_albums, "SHARES_FILE"),
            (fed_albums_add, "PARTS_DIR"),
            (fed_albums_in, "IN_FILE"),
            (fed_albums_in, "THUMBS_DIR"),
        ):
            monkeypatch.setattr(mod, name, getattr(mod, name))
        monkeypatch.setattr(photo_albums, "_file", lambda: str(self.dirs[self.me] / "photo_albums.json"))
        monkeypatch.setattr(peer_link, "ID_SOURCE", [lambda: self.me])
        monkeypatch.setattr(peer_link, "audit", lambda e, d, a: self.audit.append((e, d)))
        monkeypatch.setattr(peer_link, "_post", self.send)
        monkeypatch.setattr(fed_albums_in, "_spawn", lambda fn, *a: fn(*a))  # an add runs here, to its end
        monkeypatch.setattr(peer_link, "my_name", lambda: NAMES[self.me])
        monkeypatch.setattr(fed_pairing, "my_address", lambda: ADDR[self.me])
        sealed = peer_link.seal

        def seal(key, sender, receiver, seq, epoch, message, reply_to=""):
            self.said.append(json.dumps(message))
            return sealed(key, sender, receiver, seq, epoch, message, reply_to)

        monkeypatch.setattr(peer_link, "seal", seal)
        for mod, name, empty in (
            (fed_albums, "_told", {"gen": None}),
            (fed_albums, "_to_tell", set()),
            (fed_albums_in, "wanted", set()),
            (fed_albums_in, "_pulled", {}),
            (fed_albums_in, "_size", {"at": 0.0, "bytes": 0}),
            (fed_albums_add, "_uploads", {}),
        ):
            monkeypatch.setattr(mod, name, empty)
        users = {u.username: u for u in (SAM, ADA, DEN, KIT, GUS)}
        monkeypatch.setattr(photo_albums, "link_creator", lambda name: users.get(name))
        roots = (str(tmp_path / "pool"), str(tmp_path / "poolb"))
        readable = lambda _p: lambda path: str(path).startswith(roots)  # noqa: E731
        monkeypatch.setattr(photo_index, "readable", readable)
        monkeypatch.setattr(path_access, "indexed_path_checker", lambda p, write=False: readable(p))
        monkeypatch.setattr(path_access, "ALLOWED_BROWSE_ROOTS", list(roots))
        monkeypatch.setattr(path_access, "check_user_path_access", lambda *a, **k: None)
        monkeypatch.setattr(path_access, "refuse_system_folder", lambda p: None)
        monkeypatch.setattr(shared_folders, "in_a_shared_folder", lambda p: str(p).startswith(roots))
        monkeypatch.setattr(photo_index, "thumb_of", lambda path: jpeg((10, 120, 10)) if os.path.exists(path) else None)
        monkeypatch.setattr(photo_screen, "cache_dir", lambda: str(tmp_path / "cache"))
        from backend.services import ransomware_guard, recycle_bin

        monkeypatch.setattr(ransomware_guard, "get_guard", lambda: self.guard)
        monkeypatch.setattr(recycle_bin, "move_to_bin", self.to_bin)
        from backend import users_db

        monkeypatch.setattr(users_db, "list_users", lambda: [{"username": u, "status": "active"} for u in PEOPLE])
        peer_link._last.clear()
        from backend import rate_limit

        rate_limit.reset()
        self.be(A)

    def to_bin(self, path, original=None, by="", **_kw):
        self.binned.append((path, by))
        os.makedirs(self.tmp / "bin", exist_ok=True)
        os.rename(path, self.tmp / "bin" / f"{len(self.binned)}-{os.path.basename(path)}")
        return "bin-id"

    def be(self, who):
        self.me = who
        d = self.dirs[who]
        peer_link.SETTINGS_FILE = str(d / "federation.json")
        peer_link.IDENTITY_FILE = str(d / "federation" / "identity.json")
        peer_link.LINKS_FILE = str(d / "federation" / "links.json")
        peer_link.PINS_FILE = str(d / "federation" / "pins.json")
        peer_link.BLOCKED_FILE = str(d / "federation" / "blocked.json")
        fed_pairing.PAIRING_FILE = str(d / "federation" / "pairing.json")
        fed_albums.SHARES_FILE = str(d / "federation" / "albums.json")
        fed_albums_add.PARTS_DIR = str(d / "federation" / "album_parts")
        fed_albums_in.IN_FILE = str(d / "federation" / "albums_in.json")
        fed_albums_in.THUMBS_DIR = str(d / "federation" / "album_thumbs")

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

    def crossed(self):
        """Every picture that crossed the link, decoded, and every message as text."""
        pics = []
        for text in self.said:
            msg = json.loads(text)
            if isinstance(msg, dict):
                for v in (msg.get("thumbs") or {}).values():
                    pics.append(base64.b64decode(v))
                if isinstance(msg.get("data"), str) and msg.get("mime"):
                    pics.append(base64.b64decode(msg["data"]))
        return pics


@pytest.fixture
def boxes(tmp_path, monkeypatch):
    b = Boxes(tmp_path, monkeypatch)
    b.pair()
    return b


def _album(boxes, n=2):
    """Sam's album on A with n photos he added (each with EXIF, GPS and XMP)."""
    boxes.be(A)
    made = photo_albums.create(SAM, "Our holiday", [], [])
    paths = []
    for i in range(n):
        p = boxes.share_root / "Holiday" / f"beach{i}.jpg"
        p.write_bytes(jpeg((20 * i, 90, 160)))
        paths.append(str(p))
    photo_albums.add(made["id"], SAM, paths)
    return made["id"]


def _share(boxes, album, level="add", room="medium"):
    boxes.be(A)
    folder = str(boxes.share_root / "Holiday") if level == "add" else ""
    return fed_albums.share(SAM, album, B, level, folder, room, "sam")


def _take(boxes, members=("den",), ours="add", everyone=False):
    """B reads what A shares and its administrator picks the people; B's album."""
    boxes.be(B)
    fed_albums_in.pull(A)
    (alb,) = [a for a in fed_albums_in._read() if a["peer"] == A]
    fed_albums_in.set_people(alb["id"], list(members), everyone, ours)
    return alb["id"]


def _picture(path, data):
    path.write_bytes(data)
    return str(path)


# --- sharing --------------------------------------------------------------------------------------------
def test_only_the_maker_shares_and_only_with_a_box_allowed_sharing(boxes):
    album = _album(boxes)
    with pytest.raises(Refused) as e:
        fed_albums.share(ADA, album, B, "view")  # an administrator is not the maker
    assert e.value.code == "album_not_yours"
    with pytest.raises(LinkError) as le:
        fed_albums.share(SAM, album, "2" * 16, "view")
    assert le.value.key == "not_found"
    fed_pairing.set_trust(B, [])
    with pytest.raises(LinkError) as le:
        fed_albums.share(SAM, album, B, "view")
    assert le.value.key == "no_sharing"
    fed_pairing.set_trust(B, ["sharing"])
    with pytest.raises(Refused):
        fed_albums.share(SAM, album, B, "everything")
    peer_link.set_switch(False)
    with pytest.raises(LinkError) as le:
        fed_albums.share(SAM, album, B, "view")
    assert le.value.key == "off"


def test_kids_share_nothing(boxes, monkeypatch):
    boxes.be(A)
    kid_album = photo_albums.create(KIT, "Kit's", [], [])
    monkeypatch.setattr(photo_albums, "link_creator", lambda name: KIT)
    with pytest.raises(Refused) as e:
        fed_albums.share(KIT, kid_album["id"], B, "view")
    assert e.value.code == "album_link_role"
    assert fed_albums.shares_of(kid_album["id"], KIT)["can_share"] is False
    assert fed_albums.can_share_any(KIT) is False


def test_the_add_folder_is_a_real_shared_folder_the_maker_may_change(boxes, tmp_path):
    album = _album(boxes)
    for bad in ("relative/x", str(tmp_path / "elsewhere"), str(boxes.share_root / "Holiday" / ".." / "Holiday")):
        with pytest.raises(Refused) as e:
            fed_albums.share(SAM, album, B, "add", bad)
        assert e.value.code == "fedalb_folder"
    link = boxes.share_root / "Linked"
    link.symlink_to(boxes.share_root / "Holiday")
    with pytest.raises(Refused):
        fed_albums.share(SAM, album, B, "add", str(link))
    shared = fed_albums.share(SAM, album, B, "view", str(link))  # view keeps no folder
    assert shared["folder"] == "" and "salt" not in shared


def test_change_and_stop(boxes):
    album = _album(boxes)
    shared = _share(boxes, album, level="view")
    changed = fed_albums.change(SAM, shared["id"], "add", str(boxes.share_root / "Holiday"), "small", "sam")
    assert changed["level"] == "add" and changed["room"] == "small"
    with pytest.raises(Refused):
        fed_albums.change(DEN, shared["id"], "view", None, None)  # not the maker
    assert fed_albums.shares_of(album, SAM)["shares"][0]["id"] == shared["id"]
    fed_albums.stop(SAM, shared["id"], "sam")
    assert fed_albums.shares_of(album, SAM)["shares"] == []
    assert [e for e, _ in boxes.audit if e.startswith("federation.album_")] == [
        "federation.album_shared",
        "federation.album_changed",
        "federation.album_unshared",
    ]


# --- what the friend's box sees -------------------------------------------------------------------------------
def test_nobody_on_the_friends_box_sees_it_until_people_are_picked(boxes):
    album = _album(boxes)
    _share(boxes, album, level="view")
    boxes.be(B)
    assert fed_albums_in.pull(A) == 1
    (row,) = fed_albums_in.albums_for(ADA)  # the administrator: its name and people, no photos
    assert row["sees"] is False and row["covers"] == [] and row["box"] == "attic"
    assert fed_albums_in.album_for(row["id"], ADA)["items"] == []
    assert fed_albums_in.albums_for(DEN) == []
    with pytest.raises(Refused):
        fed_albums_in.album_for(row["id"], DEN)
    fed_albums_in.set_people(row["id"], ["den", "nobody"], False, "view")
    got = fed_albums_in.album_for(row["id"], DEN)
    assert got["count"] == 2 and got["level"] == "view" and all(i["thumb"] for i in got["items"])
    assert fed_albums_in._read()[0]["members"] == ["den"]


def test_nothing_but_pixels_leaves_the_sharing_box(boxes):
    album = _album(boxes)
    _share(boxes, album, level="view")
    alb = _take(boxes)
    item = fed_albums_in.album_for(alb, DEN)["items"][0]["id"]
    copy = fed_albums_in.photo(alb, item, DEN)
    thumb = fed_albums_in.thumb(alb, item, DEN)
    for pic in [copy, thumb, *boxes.crossed()]:
        assert not [s for s in SECRETS if s in pic]
        with Image.open(io.BytesIO(pic)) as img:
            assert img.format == "WEBP" and not dict(img.getexif()) and "xmp" not in img.info
    text = "\n".join(boxes.said)
    assert str(boxes.share_root) not in text and "beach" not in text and "SecretCam" not in text
    originals = {
        hashlib.sha256((boxes.share_root / "Holiday" / f"beach{i}.jpg").read_bytes()).hexdigest() for i in range(2)
    }
    assert not {hashlib.sha256(p).hexdigest() for p in boxes.crossed()} & originals


def test_the_friend_sees_only_what_a_link_of_the_maker_would_show(boxes):
    album = _album(boxes, n=1)
    other = boxes.share_root / "Holiday" / "jo.jpg"
    other.write_bytes(jpeg())
    photo_albums.update(album, SAM, None, ["den"], None)
    photo_albums.add(album, DEN, [str(other)])  # another invitee's photo: shared with the invitees only
    shared = _share(boxes, album, level="view")
    assert len(fed_albums.shown(fed_albums.find(B, shared["id"]))) == 1


def test_levels_are_the_lower_of_both_and_kids_and_guests_are_held(boxes):
    album = _album(boxes)
    _share(boxes, album, level="add")
    alb = _take(boxes, members=("den", "kit"), ours="add")
    rec = next(a for a in fed_albums_in._read() if a["id"] == alb)
    assert fed_albums_in.level_for(rec, DEN) == "add"
    assert fed_albums_in.level_for(rec, KIT) == "view"  # kids only look
    assert fed_albums_in.level_for(rec, GUS) == ""
    fed_albums_in.set_people(alb, None, True, None)
    rec = next(a for a in fed_albums_in._read() if a["id"] == alb)
    assert fed_albums_in.level_for(rec, GUS) == ""  # everyone at home is not a guest
    fed_albums_in.set_people(alb, ["den", "gus"], None, "view")
    rec = next(a for a in fed_albums_in._read() if a["id"] == alb)
    assert fed_albums_in.level_for(rec, GUS) == "view" and fed_albums_in.level_for(rec, DEN) == "view"
    with pytest.raises(Refused):
        fed_albums_in.set_people(alb, None, None, "everything")


def _wait_job(job):
    """The job's end: adds run here to their end (the boxes fixture), so it has ended already."""
    from backend.services.jobs import job_manager

    done = job_manager.finished(job)
    assert done, "the job did not end"
    return done


# --- adding --------------------------------------------------------------------------------------------------------
def _add(boxes, alb, *paths):
    boxes.be(B)
    job = threading.Event()
    from backend.services.jobs import job_manager

    reg = job_manager.register("friend_album_add", "test", owner="den")
    fed_albums_in._run_add(reg.id, next(a for a in fed_albums_in._read() if a["id"] == alb), list(paths), "den", job)
    return job_manager.finished(reg.id)


def test_a_photo_added_lands_in_its_own_folder_recorded_as_the_friends(boxes):
    album = _album(boxes)
    _share(boxes, album, level="add")
    alb = _take(boxes)
    photo = _picture(boxes.home_b / "den.jpg", jpeg((1, 2, 3), (800, 600)))
    done = _add(boxes, alb, photo)
    from backend.api.jobs import JobOut

    JobOut.model_validate(done)
    assert done["status"] == "done" and done["skipped"] == []
    landed = boxes.share_root / "Holiday" / "From cellar's box" / "den.jpg"
    assert landed.read_bytes() == (boxes.home_b / "den.jpg").read_bytes()
    boxes.be(A)
    item = photo_albums.album(album)["items"][-1]
    assert item["path"] == str(landed) and item["added_by"] == f"fed:{B}" and item["by_friend"] == "den on cellar"
    assert ("created", str(landed), f"friend-box:{B}") in boxes.guard.seen
    assert any(e == "federation.album_photo_added" for e, _ in boxes.audit)
    assert os.listdir(fed_albums_add.PARTS_DIR) == []
    boxes.be(B)
    got = fed_albums_in.album_for(alb, DEN)
    mine = [i for i in got["items"] if i["mine"]]
    assert len(mine) == 1 and mine[0]["by"] == "den" and got["room"]["photos"] == 1
    _add(boxes, alb, photo)  # the same name again: a free name, never over the first
    assert (boxes.share_root / "Holiday" / "From cellar's box" / "den (2).jpg").exists()


def test_what_is_not_a_photo_is_refused_and_leaves_nothing(boxes):
    album = _album(boxes)
    _share(boxes, album, level="add")
    alb = _take(boxes)
    fake = _picture(boxes.home_b / "notes.jpg", b"not a picture at all" * 100)
    bomb = _picture(boxes.home_b / "bomb.png", png_bomb())
    done = _add(boxes, alb, fake, bomb)
    assert done["status"] == "error"
    assert [s["path"] for s in done["skipped"]] == [fake, bomb]
    assert all(s["error"] == fed_albums_in.SENT_WORDS["not_photo"] for s in done["skipped"])
    assert not (boxes.share_root / "Holiday" / "From cellar's box").exists() or not os.listdir(
        boxes.share_root / "Holiday" / "From cellar's box"
    )
    boxes.be(A)
    assert os.listdir(fed_albums_add.PARTS_DIR) == []


def test_the_bomb_is_refused_from_its_header(tmp_path, monkeypatch):
    path = _picture(tmp_path / "b.png", png_bomb(12000, 12000))
    with pytest.raises(Refused) as e:
        fed_albums_add.picture_ext(path)
    assert e.value.code == "not_photo"
    assert fed_albums_add.picture_ext(_picture(tmp_path / "ok.jpg", jpeg())) == ".jpg"
    assert fed_albums_add.clean_name("../../x/evil\x00:name.png", ".jpg") == "evil name.jpg"
    assert fed_albums_add.clean_name("", ".png") == "Photo.png"


def test_the_room_view_only_and_the_guard_hold_adds_back(boxes, monkeypatch):
    album = _album(boxes)
    shared = _share(boxes, album, level="add", room="small")
    monkeypatch.setitem(fed_albums.ROOMS, "small", (1, 10 * 1024 * 1024))
    alb = _take(boxes)
    one = _picture(boxes.home_b / "one.jpg", jpeg())
    two = _picture(boxes.home_b / "two.jpg", jpeg((5, 5, 5)))
    done = _add(boxes, alb, one, two)
    assert done["status"] == "done" and done["skipped"] == [{"path": two, "error": fed_albums_in.SENT_WORDS["full"]}]
    boxes.guard.frozen = True
    monkeypatch.setitem(fed_albums.ROOMS, "small", (10, 10 * 1024 * 1024))
    assert _add(boxes, alb, two)["skipped"][0]["error"] == fed_albums_in.SENT_WORDS["held"]
    boxes.guard.frozen = False
    boxes.be(A)
    fed_albums.change(SAM, shared["id"], "view", None, None)
    assert _add(boxes, alb, two)["skipped"][0]["error"] == fed_albums_in.SENT_WORDS["read_only"]
    boxes.be(B)
    with pytest.raises(Refused) as e:  # read again: this box now asks nothing it may not do
        fed_albums_in.pull(A)
        fed_albums_in.start_add(alb, [two], DEN)
    assert e.value.code == "fedalb_view_only"


def test_a_link_swapped_in_never_leads_the_photo_elsewhere(boxes, tmp_path):
    album = _album(boxes)
    _share(boxes, album, level="add")
    alb = _take(boxes)
    outside = tmp_path / "outside"
    outside.mkdir()
    sub = boxes.share_root / "Holiday" / "From cellar's box"
    sub.symlink_to(outside)  # the box's own folder made a link after the share
    photo = _picture(boxes.home_b / "den.jpg", jpeg())
    done = _add(boxes, alb, photo)
    assert done["skipped"][0]["error"] == fed_albums_in.SENT_WORDS["folder"] and os.listdir(outside) == []
    sub.unlink()
    holiday = boxes.share_root / "Holiday"
    holiday.rename(boxes.share_root / "Moved")
    holiday.symlink_to(outside)  # the add folder itself swapped for a link
    assert _add(boxes, alb, photo)["skipped"]
    assert os.listdir(outside) == []


def test_pieces_out_of_order_or_from_another_box_are_refused(boxes, monkeypatch):
    now = 2_000_000_000.0  # a frozen clock, later than any file's time here
    monkeypatch.setattr(fed_albums_add, "time", types.SimpleNamespace(time=lambda: now))
    album = _album(boxes)
    shared = _share(boxes, album, level="add")
    boxes.be(A)
    start = fed_albums_add._op_put_start(B, {"share": shared["id"], "name": "x.jpg", "size": 10}, {})
    token = start["upload"]
    assert fed_albums_add._op_put_part(A, {"upload": token, "at": 0, "data": "AAAA"}, {}) == {"refused": "gone"}
    assert fed_albums_add._op_put_part(B, {"upload": token, "at": 5, "data": "AAAA"}, {}) == {"refused": "bad"}
    assert token not in fed_albums_add._uploads  # dropped at once
    assert fed_albums_add._op_put_start(B, {"share": shared["id"], "name": "x", "size": True}, {}) == {
        "refused": "too_big"
    }
    big = fed_albums_add.MAX_BYTES + 1
    assert fed_albums_add._op_put_start(B, {"share": shared["id"], "size": big}, {}) == {"refused": "too_big"}
    start = fed_albums_add._op_put_start(B, {"share": shared["id"], "name": "y.jpg", "size": 3}, {})
    piece = base64.b64encode(b"abc").decode()
    assert fed_albums_add._op_put_part(B, {"upload": start["upload"], "at": 0, "data": piece}, {})["have"] == 3
    assert fed_albums_add._op_put_end(B, {"upload": start["upload"], "sha256": "0" * 64}, {}) == {"refused": "bad"}
    tokens = [fed_albums_add._op_put_start(B, {"share": shared["id"], "size": 1}, {}) for _ in range(5)]
    assert tokens[-1] == {"refused": "busy"}
    assert fed_albums_add.tidy(now + fed_albums_add.UPLOAD_SECS + 1) == 4
    assert os.listdir(fed_albums_add.PARTS_DIR) == []


def test_the_friend_takes_out_only_what_it_added_into_the_bin(boxes):
    album = _album(boxes)
    _share(boxes, album, level="add")
    alb = _take(boxes)
    _add(boxes, alb, _picture(boxes.home_b / "den.jpg", jpeg()))
    boxes.be(B)
    items = fed_albums_in.album_for(alb, DEN)["items"]
    mine = [i["id"] for i in items if i["mine"]]
    theirs = [i["id"] for i in items if not i["mine"]]
    assert fed_albums_in.remove(alb, theirs, DEN) == 0  # never asked: the maker's photos
    assert fed_albums_in.remove(alb, mine, DEN) == 1
    assert boxes.binned == [(str(boxes.share_root / "Holiday" / "From cellar's box" / "den.jpg"), "den on cellar")]
    boxes.be(A)
    assert len(photo_albums.album(album)["items"]) == 2
    assert fed_albums_add._op_remove(B, {"share": "0" * 16, "ids": []}, {}) == {"refused": "gone"}


def test_starting_an_add_checks_the_paths_and_runs_as_a_job(boxes):
    album = _album(boxes)
    _share(boxes, album, level="add")
    alb = _take(boxes)
    with pytest.raises(Refused) as e:
        fed_albums_in.start_add(alb, ["relative.jpg", "/etc/passwd", str(boxes.home_b / "x.txt")], DEN)
    assert e.value.code == "fedalb_none"
    with pytest.raises(Refused):
        fed_albums_in.start_add(alb, [str(boxes.home_b / "x.jpg")], KIT)
    photo = _picture(boxes.home_b / "den.jpg", jpeg())
    from backend.services.jobs import job_manager

    job = fed_albums_in.start_add(alb, [photo], DEN)
    assert _wait_job(job)["status"] == "done"


# --- away, stopped, unpaired ---------------------------------------------------------------------------------------
def test_away_keeps_the_album_and_says_so(boxes):
    album = _album(boxes)
    _share(boxes, album, level="view")
    alb = _take(boxes)
    item = fed_albums_in.album_for(alb, DEN)["items"][0]["id"]
    boxes.away.add(A)
    assert fed_albums_in.pull(A) == 0
    got = fed_albums_in.album_for(alb, DEN)
    assert got["away_since"] and got["count"] == 2
    assert fed_albums_in.thumb(alb, item, DEN)  # browsing needs nothing of the friend's box
    with pytest.raises(Refused) as e:
        fed_albums_in.photo(alb, item, DEN)
    assert e.value.status == 503


def test_stop_sharing_trust_taken_back_and_unpairing_drop_it(boxes):
    album = _album(boxes)
    shared = _share(boxes, album, level="view")
    alb = _take(boxes)
    boxes.be(A)
    fed_albums.stop(SAM, shared["id"])
    assert fed_albums.nudge_due() == 1 and A in fed_albums_in.wanted
    boxes.be(B)
    fed_albums_in.pull_due(float("inf"))
    assert fed_albums_in._read() == [] and not os.path.exists(fed_albums_in._thumb_dir(alb))
    _share(boxes, album, level="view")
    _take(boxes)
    boxes.be(A)
    fed_pairing.set_trust(B, [])
    boxes.be(B)
    fed_albums_in.pull(A)
    assert fed_albums_in._read() == []
    boxes.be(A)
    fed_pairing.set_trust(B, ["sharing"])
    _share(boxes, album, level="view")
    _take(boxes)
    fed_albums_in.forget(A)
    assert fed_albums_in._read() == []
    boxes.be(A)
    fed_albums.forget(B)
    assert fed_albums.shares_of(album, SAM)["shares"] == []


def test_a_change_in_the_album_nudges_the_friends_box(boxes):
    album = _album(boxes)
    _share(boxes, album, level="view")
    boxes.be(A)
    assert fed_albums.nudge_due() == 1
    assert fed_albums.nudge_due() == 0  # nothing changed since
    photo_albums.add(album, SAM, [_picture(boxes.share_root / "Holiday" / "more.jpg", jpeg())])
    assert fed_albums.nudge_due() == 1
    boxes.be(B)
    assert A in fed_albums_in.wanted
    fed_albums_in.tick()
    assert A not in fed_albums_in.wanted and len(fed_albums_in._read()[0]["items"]) == 3


def test_what_the_friends_box_sends_is_checked():
    assert fed_albums_in.clean_listed(
        {"shares": [{"id": "x"}, {"id": "a" * 16, "name": "\x00Hi\n", "level": "all"}]}
    ) == [{"id": "a" * 16, "name": "Hi", "level": "view"}]
    snap = fed_albums_in.clean_snapshot(
        {
            "items": [{"id": "b" * 20, "mine": True, "by": "x" * 99}, {"id": "../x"}, {"id": "b" * 20}],
            "room": {"photos": -3},
        }
    )
    assert snap["items"] == [{"id": "b" * 20, "mine": True, "by": "x" * 64}] and snap["room"]["photos"] == 0
    assert fed_albums_in.clean_snapshot({"items": "no"}) is None
    assert fed_albums_in._picture(b"<svg/>", 320) is None
    assert fed_albums_in._check_copy(jpeg()) is None  # only a WebP copy is shown


# --- the routes ------------------------------------------------------------------------------------------------------
def test_the_routes(boxes):
    album = _album(boxes)
    boxes.be(A)
    run = asyncio.run
    assert run(api.photos_friends(principal=SAM)) == {"on": True, "can_share": True}
    body = api.FriendAlbumShareIn(album=album, peer=B, level="add", folder=str(boxes.share_root / "Holiday"))
    sid = run(api.photos_friends_share(body, principal=SAM))["share"]["id"]
    assert run(api.photos_friends_shares(album=album, principal=SAM))["shares"][0]["id"] == sid
    assert (
        run(api.photos_friends_change(api.FriendAlbumSharePatch(room="large"), share_id=sid, principal=SAM))["share"][
            "room"
        ]
        == "large"
    )
    with pytest.raises(ApiError):
        run(api.photos_friends_change(api.FriendAlbumSharePatch(), share_id="0" * 16, principal=SAM))
    boxes.be(B)
    run(api.photos_friends_sync(principal=ADA))
    (row,) = run(api.photos_friends_albums(principal=ADA))["albums"]
    run(
        api.photos_friends_people(
            api.FriendAlbumPeopleIn(members=["den"], level="add"), album_id=row["id"], principal=ADA
        )
    )
    got = run(api.photos_friends_album(album_id=row["id"], principal=DEN))
    item = got["items"][0]["id"]
    assert run(api.photos_friends_thumb(album_id=row["id"], item=item, principal=DEN)).media_type == "image/webp"
    assert run(api.photos_friends_photo(album_id=row["id"], item=item, principal=DEN)).body[:4] == b"RIFF"
    with pytest.raises(ApiError):
        run(api.photos_friends_thumb(album_id=row["id"], item="c" * 20, principal=DEN))
    photo = _picture(boxes.home_b / "r.jpg", jpeg())
    job = run(api.photos_friends_add(api.FriendAlbumPathsIn(paths=[photo]), album_id=row["id"], principal=DEN))["job"]
    _wait_job(job)
    assert run(api.photos_friends_remove(api.FriendAlbumItemsIn(items=[item]), album_id=row["id"], principal=DEN)) == {
        "removed": 0
    }
    boxes.be(A)
    assert run(api.photos_friends_stop(share_id=sid, principal=SAM)) == {"status": "ok"}


def test_the_scheduler_looks_once_a_minute_while_on(boxes, monkeypatch):
    from backend.services import scheduler

    ran = []
    monkeypatch.setattr(scheduler, "_FRIENDS_ALBUMS", {"at": 0.0})
    monkeypatch.setattr(scheduler, "on_its_own", lambda name, fn, *a: ran.append(name) or fn(*a))
    monkeypatch.setattr(fed_albums_in, "tick", lambda now=None: ran.append("tick"))
    scheduler._maybe_friends_albums(1000.0)
    scheduler._maybe_friends_albums(1010.0)  # within the minute: not again
    assert ran == ["friends' albums", "tick"]
    monkeypatch.setattr(fed_albums_in, "tick", lambda now=None: (_ for _ in ()).throw(OSError("x")))
    scheduler._run_friends_albums(2000.0)  # a failure is logged, never raised
    peer_link.set_switch(False)
    scheduler._maybe_friends_albums(3000.0)
    assert ran == ["friends' albums", "tick"]
    assert fed_albums_in.albums_for(ADA) == [] and fed_albums_in.pull_due() == 0
