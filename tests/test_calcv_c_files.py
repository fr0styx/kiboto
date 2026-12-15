"""Files on Calendar events (calcv-c): an event keeps where a file is in Kiboto, never a copy and never
a share link; a person who may open the file sees its folders and opens it (their rights asked again
on the server), one who may not sees its name only; a file moved or deleted says so; a file on a
sleeping drive is not looked at; at most 10 files. Phones get links to Kiboto that ask to sign in
(names only for files the phone's person may not open), and the lines under the notes never come
back as notes when the phone sends the event. Invitation e-mails, .ics exports and a person's data
export carry no file's place."""

import os
import secrets

import pytest

from backend import config, rate_limit
from backend.auth import AuthenticatedPrincipal
from backend.services import calendar_files, firewall, ical, ical_items, share_access, ssrf_guard
from backend.services import calendar_store as cs
from backend.users_db import create_user
from tests.test_caldav1_server import _basic, _discover, _hrefs, _password, _phone_client, _phones_on, _prop


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    from backend.services import web_push

    monkeypatch.setattr(web_push, "notify", lambda *a, **k: {})
    monkeypatch.setattr(firewall, "home", lambda *_a, **_kw: (("192.0.2.0/24",), ()))
    monkeypatch.setattr(ssrf_guard, "container_networks", lambda: [])
    rate_limit.reset()
    yield
    rate_limit.reset()


@pytest.fixture
def tree(tmp_path, monkeypatch):
    """A pool with a shared folder everyone opens (media), one only Den opens (private) and the
    people's own folders; Sam and Alex are people at home."""
    sam, alex = f"sam{secrets.token_hex(3)}", f"alex{secrets.token_hex(3)}"
    root = tmp_path.resolve() / "user"
    for d in ("media/Football", "private", f"homes/{sam}/Plans", f"homes/{alex}"):
        (root / d).mkdir(parents=True)
    (root / "media" / "Football" / "Training plan.pdf").write_text("plan")
    (root / "homes" / sam / "Plans" / "Dentist.pdf").write_text("mine")
    (root / "private" / "Secret.txt").write_text("den")
    monkeypatch.setattr(config, "POOL_PATH", str(root))
    monkeypatch.setattr("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)])
    monkeypatch.setattr(
        share_access,
        "known_shares",
        lambda: [
            {"name": "media", "path": str(root / "media"), "samba": None},
            {
                "name": "private",
                "path": str(root / "private"),
                "samba": {"valid": {"den"}, "read": set(), "write": set(), "read_only": False},
            },
        ],
    )
    share_access.save_config({"shares": {"media": {"default": "read"}}})
    share_access.invalidate()
    return root, sam, alex


def _login(client, name, role="share_user"):
    user = create_user(name, name, "GoodPass123!", role_id=role)
    r = client.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"})
    assert r.status_code == 200, r.text
    return user, {"Authorization": f"Bearer {r.json()['token']}"}


def _family(client, h):
    cals = client.get("/api/calendar/overview?start=2026-12-07&end=2026-12-13", headers=h).json()["calendars"]
    return next(c for c in cals if c.get("family"))["id"]


def _add(client, h, files, **kw):
    body = {"title": "Football training", "date": "2026-12-07", "time": "18:00", "end_time": "19:30", **kw}
    return client.post("/api/calendar/events", json={**body, "files": files}, headers=h)


def _files(client, h, ev_id):
    r = client.get(f"/api/calendar/events/{ev_id}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()["event"]["files"]


def _stored(ev_id):
    return next(e for e in cs.load()["events"] if e["id"] == ev_id).get("files") or []


def test_attaching_keeps_where_the_file_is_and_shows_its_folders(client, tree):
    root, sam, _alex = tree
    _u, h = _login(client, sam)
    plan = root / "media" / "Football" / "Training plan.pdf"
    before = sorted(os.listdir(root / "media" / "Football"))
    r = _add(client, h, [{"path": str(plan)}, {"path": str(plan)}], calendar=_family(client, h))
    assert r.status_code == 200, r.text
    ev_id = r.json()["event"]["id"]

    kept = _stored(ev_id)
    assert len(kept) == 1 and kept[0]["path"] == str(plan) and kept[0]["name"] == "Training plan.pdf"
    assert calendar_files.ID_RE.match(kept[0]["id"])
    assert sorted(os.listdir(root / "media" / "Football")) == before  # a reference: nothing copied
    (seen,) = _files(client, h, ev_id)
    assert seen == {
        "id": kept[0]["id"],
        "name": "Training plan.pdf",
        "folders": ["media", "Football"],
        "mine": False,
        "can_open": True,
        "state": "ok",
    }
    opened = client.get(f"/api/calendar/files/{kept[0]['id']}", headers=h)
    assert opened.status_code == 200, opened.text
    assert (opened.json()["path"], opened.json()["name"]) == (str(plan), "Training plan.pdf")

    # one's own folder is "My files" and the folders below it
    mine = _add(client, h, [{"path": str(root / "homes" / sam / "Plans" / "Dentist.pdf")}]).json()["event"]
    assert _files(client, h, mine["id"])[0]["folders"] == ["Plans"]
    assert _files(client, h, mine["id"])[0]["mine"] is True


def test_someone_who_cant_open_it_sees_its_name_only_and_it_stays_when_they_save(client, tree):
    root, sam, alex = tree
    _u, sam_h = _login(client, sam)
    _u, alex_h = _login(client, alex)
    family = _family(client, sam_h)
    own = root / "homes" / sam / "Plans" / "Dentist.pdf"
    ev_id = _add(client, sam_h, [{"path": str(own)}], calendar=family).json()["event"]["id"]
    fid = _stored(ev_id)[0]["id"]

    assert _files(client, alex_h, ev_id) == [{"id": fid, "name": "Dentist.pdf", "can_open": False}]
    r = client.get(f"/api/calendar/files/{fid}", headers=alex_h)
    assert r.status_code == 403 and r.json()["error"] == "calendar_file_no_access"
    assert "Plans" not in r.text and sam not in r.text

    # Alex changes the title: the editor sends the file back by id and it stays
    r = client.patch(
        f"/api/calendar/events/{ev_id}", json={"title": "Dentist, later", "files": [{"id": fid}]}, headers=alex_h
    )
    assert r.status_code == 200, r.text
    assert [f["id"] for f in _stored(ev_id)] == [fid]
    # Alex can't attach Sam's file, nor a made-up one
    r = client.patch(f"/api/calendar/events/{ev_id}", json={"files": [{"id": fid}, {"path": str(own)}]}, headers=alex_h)
    assert r.status_code == 403 and r.json()["error"] == "calendar_file_no_access"
    r = client.patch(f"/api/calendar/events/{ev_id}", json={"files": [{"id": "0" * 16}]}, headers=alex_h)
    assert r.status_code == 422 and r.json()["error"] == "calendar_bad_file"
    assert [f["id"] for f in _stored(ev_id)] == [fid]

    # someone who doesn't see the event learns nothing of its files
    _u, den_h = _login(client, f"den{secrets.token_hex(3)}")
    own_ev = _add(client, sam_h, [{"path": str(own)}]).json()["event"]["id"]
    r = client.get(f"/api/calendar/files/{_stored(own_ev)[0]['id']}", headers=den_h)
    assert r.status_code == 404


def test_a_moved_or_deleted_file_says_so(client, tree):
    root, sam, _alex = tree
    _u, h = _login(client, sam)
    plan = root / "media" / "Football" / "Training plan.pdf"
    ev_id = _add(client, h, [{"path": str(plan)}]).json()["event"]["id"]
    fid = _stored(ev_id)[0]["id"]
    plan.rename(plan.with_name("Plan 2027.pdf"))
    assert _files(client, h, ev_id)[0]["state"] == "gone"
    r = client.get(f"/api/calendar/files/{fid}", headers=h)
    assert r.status_code == 404 and r.json()["error"] == "calendar_file_gone"
    # it can still be taken off the event
    assert client.patch(f"/api/calendar/events/{ev_id}", json={"files": []}, headers=h).status_code == 200
    assert _stored(ev_id) == []


def test_what_cant_be_attached_is_refused(client, tree, monkeypatch):
    root, sam, _alex = tree
    _u, h = _login(client, sam)
    for path, code, status in (
        (str(root / "media" / "Football"), "calendar_bad_file", 422),  # a folder
        (str(root / "media" / "nothing.pdf"), "calendar_bad_file", 422),
        ("media/Football/Training plan.pdf", "calendar_bad_file", 422),  # not a place in Files
        (str(root / "private" / "Secret.txt"), "calendar_file_no_access", 403),
        ("/etc/passwd", "calendar_file_no_access", 403),
    ):
        r = _add(client, h, [{"path": path}])
        assert (r.status_code, r.json().get("error")) == (status, code), path
    from backend import fsutil

    monkeypatch.setattr(fsutil, "protected_dirs", lambda: [str(root / "media")])
    r = _add(client, h, [{"path": str(root / "media" / "Football" / "Training plan.pdf")}])
    assert r.status_code == 422 and r.json()["error"] == "calendar_bad_file"


def test_at_most_ten_files(client, tree):
    root, sam, _alex = tree
    _u, h = _login(client, sam)
    paths = []
    for i in range(11):
        p = root / "media" / f"Sheet {i}.pdf"
        p.write_text("x")
        paths.append({"path": str(p)})
    r = _add(client, h, paths)
    assert r.status_code == 422 and r.json()["error"] == "calendar_too_many_files"
    ev_id = _add(client, h, paths[:10]).json()["event"]["id"]
    kept = [{"id": f["id"]} for f in _stored(ev_id)]
    assert len(kept) == 10
    r = client.patch(f"/api/calendar/events/{ev_id}", json={"files": [*kept, paths[10]]}, headers=h)
    assert r.status_code == 422 and r.json()["error"] == "calendar_too_many_files"


@pytest.mark.real_confirmations
def test_a_file_on_a_sleeping_drive_is_not_looked_at_and_asks_before_waking(client, tree, monkeypatch):
    root, sam, _alex = tree
    _u, h = _login(client, sam)
    plan = root / "media" / "Football" / "Training plan.pdf"
    ev_id = _add(client, h, [{"path": str(plan)}]).json()["event"]["id"]
    from backend.api.files import browse

    monkeypatch.setattr(browse, "asleep_by_words", lambda _p: True)
    looked = []
    real_isfile = os.path.isfile
    monkeypatch.setattr(os.path, "isfile", lambda p: looked.append(p) or real_isfile(p))
    assert _files(client, h, ev_id)[0]["state"] == "asleep"
    assert str(plan) not in looked
    fid = _stored(ev_id)[0]["id"]
    r = client.get(f"/api/calendar/files/{fid}", headers=h)
    assert r.status_code == 428 and r.json()["action"] == "folder.wake"
    assert str(plan) not in looked
    target = str(plan.parent)
    tok = client.post("/api/confirmations", headers=h, json={"action": "folder.wake", "target": target})
    assert tok.status_code == 200, tok.text
    r = client.get(f"/api/calendar/files/{fid}", headers={**h, "X-Confirm-Token": tok.json()["token"]})
    assert r.status_code == 200 and r.json()["name"] == "Training plan.pdf"


def test_kids_and_guests_without_files_see_names_only():
    kid = AuthenticatedPrincipal({"user_id": "u_kid", "username": "kid", "role_id": "kid", "scopes": ["calendar:read"]})
    files = [{"id": "a" * 16, "path": "/mnt/user/media/x.pdf", "name": "x.pdf"}]
    assert calendar_files.view(files, kid) == [{"id": "a" * 16, "name": "x.pdf", "can_open": False}]
    with pytest.raises(cs.CalendarError) as e:
        calendar_files.new_entry("/mnt/user/media/x.pdf", kid)
    assert e.value.status == 403


# --- phones ----------------------------------------------------------------------------------------


def _phone_event(client, phone, auth, ev_id):
    _p, _home, tree = _discover(phone, auth)
    for href in _hrefs(tree):
        if _prop(tree, href, "d:displayname") is not None and href.endswith("/"):
            got = phone.get(f"{href}{ev_id}.ics", headers=auth)
            if got.status_code == 200:
                return f"{href}{ev_id}.ics", got
    raise AssertionError("the phone does not see the event")


def test_phones_get_sign_in_links_for_files_they_may_open_and_names_for_the_others(client, auth_headers, tree):
    root, sam, alex = tree
    _phones_on(client, auth_headers)
    _u, sam_h = _login(client, sam)
    _u, alex_h = _login(client, alex)
    family = _family(client, sam_h)
    shared = root / "media" / "Football" / "Training plan.pdf"
    own = root / "homes" / sam / "Plans" / "Dentist.pdf"
    ev_id = _add(
        client, sam_h, [{"path": str(shared)}, {"path": str(own)}], calendar=family, notes="Bring water"
    ).json()["event"]["id"]
    ids = [f["id"] for f in _stored(ev_id)]
    phone = _phone_client()

    sam_auth = _basic(sam, _password(client, sam_h))
    href, got = _phone_event(client, phone, sam_auth, ev_id)
    assert len(ical.parse(got.text).subs("VEVENT")[0].all("ATTACH")) == 2
    text = got.text.replace("\r\n ", "")
    assert f"https://testserver/#/calendar/f{ids[0]}" in text and f"https://testserver/#/calendar/f{ids[1]}" in text
    assert "FILENAME=Training plan.pdf" in text or 'FILENAME="Training plan.pdf"' in text
    assert "Files on Kiboto:" in text and str(root) not in text
    assert "token" not in text.lower()

    alex_auth = _basic(alex, _password(client, alex_h))
    _href, seen = _phone_event(client, phone, alex_auth, ev_id)
    text = seen.text.replace("\r\n ", "")
    assert f"#/calendar/f{ids[0]}" in text and f"#/calendar/f{ids[1]}" not in text
    assert "Dentist.pdf" in text and "Plans" not in text

    # the phone sends the event back as it read it: the notes stay the notes, the files stay
    r = phone.put(
        href,
        content=got.content,
        headers={**sam_auth, "Content-Type": "text/calendar; charset=utf-8", "If-Match": got.headers["etag"]},
    )
    assert r.status_code in (201, 204), r.text
    ev = next(e for e in cs.load()["events"] if e["id"] == ev_id)
    assert ev["notes"] == "Bring water" and [f["id"] for f in ev["files"]] == ids


def test_the_lines_under_the_notes_come_off_only_when_they_are_kiboto_s():
    before = {"files": [{"id": "a" * 16, "name": "Plan.pdf", "path": "/x/Plan.pdf"}]}
    lines = calendar_files.phone_lines(before["files"], lambda _p: True, "https://nas.example/")
    assert lines == [("Plan.pdf", f"https://nas.example/#/calendar/f{'a' * 16}")]
    text = calendar_files.with_lines("Bring water", lines, calendar_files.HEADER_EN)
    assert calendar_files.without_lines(text, before) == "Bring water"
    named = calendar_files.with_lines("", [("Plan.pdf", "")], calendar_files.HEADER_EN)
    assert calendar_files.without_lines(named, before) == ""
    written = "Bring water\n\nFiles on Kiboto:\nask the coach"
    assert calendar_files.without_lines(written, before) == written  # the person wrote there
    assert calendar_files.without_lines(text, {}) == text


def test_invitations_exports_and_data_exports_carry_no_file_place(tree):
    root, sam, _alex = tree
    ev = {
        "id": "e1",
        "uid": "e1",
        "title": "Football",
        "date": "2026-12-07",
        "time": "18:00",
        "end_date": "2026-12-07",
        "end_time": "19:00",
        "notes": "Bring water",
        "files": [{"id": "b" * 16, "path": str(root / "media" / "x.pdf"), "name": "x.pdf", "by": "u_other"}],
    }
    mail = ical_items.itip_text(ev, "REQUEST", {"organizer": ("Sam", "mailto:sam@example.com"), "attendees": []})
    assert "calendar/f" not in mail and "x.pdf" not in mail and str(root) not in mail
    export = ical_items.export_store([ev], [])
    assert "calendar/f" not in export and str(root) not in export
    plain = ical_items.object_text(ev, "event")
    assert "ATTACH" not in plain and "x.pdf" not in plain

    from backend.services import user_data

    store = {"calendars": [{"id": "c1", "kind": "personal", "owner": "u_me"}], "events": [{**ev, "calendar": "c1"}]}
    mine = {**ev["files"][0], "id": "c" * 16, "by": "u_me"}
    store["events"][0]["files"] = [*ev["files"], mine]
    import unittest.mock as um

    with um.patch.object(cs, "load", return_value=store):
        out = user_data._calendar({"id": "u_me", "username": "me"})
    assert out["events"][0]["files"] == [{"id": "b" * 16, "name": "x.pdf"}, mine]
