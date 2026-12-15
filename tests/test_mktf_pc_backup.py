"""mkt-f: PC backup on the catalog's UrBackup app. Backup › Computers lists the computers UrBackup knows,
read from its own API with a read-only account Kiboto makes and keeps sealed; a fresh UrBackup's open page
is closed by the person's administrator account first; late or failed computers raise the usual Backup
notice. UrBackup is a fake at the HTTP boundary (httpx.MockTransport) that checks passwords the way
UrBackup does (md5, PBKDF2-SHA256, md5 with the session's random); nothing real is ever reached."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from urllib.parse import parse_qs

import httpx
import pytest

from backend.services import pc_backup

NOW = 1_800_000_000.0
DAY = 86400
ROUNDS = 10  # UrBackup uses 10000; the check is the same


def _md5(text: str) -> str:
    return hashlib.md5(text.encode(), usedforsecurity=False).hexdigest()


class FakeUrBackup:
    """UrBackup's /x?a=<action> API, as far as Kiboto uses it."""

    def __init__(self, users=None, clients=None):
        self.users: dict[str, dict] = {}
        self.sessions: dict[str, dict] = {}
        self.clients = clients if clients is not None else []
        self.calls: list[tuple[str, dict]] = []
        self.next = 1
        for name, (password, rights) in (users or {}).items():
            self._add(name, password_md5=_md5("s0" + password), salt="s0", rights=rights)

    def _add(self, name, password_md5, salt, rights):
        stored = hashlib.pbkdf2_hmac("sha256", bytes.fromhex(password_md5), salt.encode(), ROUNDS).hex()
        self.users[name] = {"id": str(len(self.users) + 1), "salt": salt, "hash": stored, "rights": rights}

    def _ses(self, user=None):
        ses = f"ses{self.next}"
        self.next += 1
        self.sessions[ses] = {"user": user, "admin": user is None and not self.users}
        return ses

    def _rights(self, ses):
        s = self.sessions.get(ses) or {}
        if s.get("admin"):
            return "all"
        if s.get("ok"):
            rights = parse_qs(self.users[s["user"]]["rights"])
            domains = dict(zip(rights.get("0_domain", []), rights.get("0_right", []), strict=True))
            return "all" if domains.get("all") == "all" else domains
        return None

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/x"
        action = request.url.params["a"]
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        self.calls.append((action, form))
        return httpx.Response(200, json=getattr(self, "do_" + action)(form))

    def do_login(self, form):
        if "username" not in form:
            if self.users:
                return {"success": False}
            return {"success": True, "session": self._ses()}
        s = self.sessions.get(form.get("ses", ""))
        user = self.users.get(form["username"])
        if not s or not user or "rnd" not in s:
            return {"error": 2}
        if form.get("password") != _md5(s["rnd"] + user["hash"]):
            return {"error": 2}
        s.update(ok=True, user=form["username"])
        return {"success": True}

    def do_salt(self, form):
        out = {}
        ses = form.get("ses") or self._ses(form["username"])
        if not form.get("ses"):
            out["ses"] = ses
        user = self.users.get(form["username"])
        if not user:
            return {**out, "error": 0}
        self.sessions[ses]["rnd"] = rnd = f"rnd{self.next}"
        return {**out, "salt": user["salt"], "pbkdf2_rounds": ROUNDS, "rnd": rnd}

    def do_settings(self, form):
        if self._rights(form.get("ses", "")) != "all":
            return {}
        sa = form["sa"]
        if sa == "useradd":
            if form["name"] in self.users:
                return {"alread_exists": True}
            self._add(form["name"], form["pwmd5"], form["salt"], form["rights"])
            return {"add_ok": True}
        if sa == "listusers":
            return {"users": [{"name": n, "id": u["id"]} for n, u in self.users.items()]}
        user = next(u for u in self.users.values() if u["id"] == str(form["userid"]))
        if sa == "changepw":
            stored = hashlib.pbkdf2_hmac("sha256", bytes.fromhex(form["pwmd5"]), form["salt"].encode(), ROUNDS)
            user.update(salt=form["salt"], hash=stored.hex())
            return {"change_ok": True}
        user["rights"] = form["rights"]
        return {"update_right": True}

    def do_status(self, form):
        rights = self._rights(form.get("ses", ""))
        if rights is None:
            return {"error": 1}
        if rights != "all" and rights.get("status") != "all":
            return {"status": []}
        return {"status": self.clients}


def _pc(cid, name, file_age=None, image_age=None, **kw):
    """A row of UrBackup's status list; ages in days before NOW (None: never)."""
    row = {
        "id": cid,
        "name": name,
        "lastbackup": int(NOW - file_age * DAY) if file_age is not None else 0,
        "lastbackup_image": int(NOW - image_age * DAY) if image_age is not None else 0,
        "file_ok": file_age is not None,
        "image_ok": image_age is not None,
        "online": True,
        "os_simple": "windows",
        "os_version_string": "Windows 11",
        "delete_pending": "0",
    }
    row.update(kw)
    return row


def _box(state="running", ports=True):
    return {
        "Id": "u1",
        "Names": ["/urbackup"],
        "Image": "uroni/urbackup-server:latest",
        "State": state,
        "HostConfig": {"NetworkMode": "bridge"},
        "NetworkSettings": {"Networks": {"bridge": {"IPAddress": "192.0.2.20", "Gateway": "192.0.2.1"}}},
        "Ports": [
            {"PrivatePort": 55414, "PublicPort": 55414, "Type": "tcp"},
            {"PrivatePort": 55415, "PublicPort": 55415, "Type": "tcp"},
        ]
        if ports
        else [],
    }


@pytest.fixture
def urb(monkeypatch, tmp_path):
    """A fake UrBackup in a container Docker lists; Kiboto runs on the machine itself."""
    from backend import config, docker_client

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    fake = FakeUrBackup()
    listed = [{"Id": "x1", "Image": "nginx:latest", "State": "running"}, _box()]
    state = {"fake": fake, "listed": listed}

    def docker(method, path, body=None, **_kw):
        assert (method, path) == ("GET", "/containers/json?all=1")
        return 200, state["listed"]

    monkeypatch.setattr(docker_client, "docker_request", docker)
    monkeypatch.setattr(pc_backup, "TRANSPORT", httpx.MockTransport(lambda r: state["fake"].handler(r)))
    monkeypatch.setattr(pc_backup, "_me", lambda: None)
    monkeypatch.setattr(pc_backup, "_nas_address", lambda: "192.0.2.10")
    monkeypatch.setattr(pc_backup, "_suggested_share", lambda: "Backup")
    return state


# --- what a computer's state is ---------------------------------------------------------------------


def test_each_computer_gets_one_of_four_states():
    assert pc_backup.verdict(_pc(1, "a", 0.2, 2), NOW, 3) == "ok"
    assert pc_backup.verdict(_pc(1, "a", None, None), NOW, 3) == "never"
    assert pc_backup.verdict(_pc(1, "a", 4, 5), NOW, 3) == "late"
    assert pc_backup.verdict(_pc(1, "a", 4, 5), NOW, 7) == "ok"  # the late days are the household's
    # on, and UrBackup's own check says its file backups are not good: failing
    assert pc_backup.verdict(_pc(1, "a", 1, 2, file_ok=False), NOW, 3) == "failed"
    # off (a laptop away): not failing, only late once the days have passed
    assert pc_backup.verdict(_pc(1, "a", 1, 2, file_ok=False, online=False), NOW, 3) == "ok"
    # image backups off or not possible (a Mac): only the file backups count
    assert pc_backup.verdict(_pc(1, "a", 1, None, image_not_supported=True), NOW, 3) == "ok"
    assert pc_backup.verdict(_pc(1, "a", None, 1, file_disabled=True), NOW, 3) == "ok"
    assert pc_backup.verdict(_pc(1, "a", 1, 9, image_ok=False, image_disabled=True), NOW, 3) == "ok"
    assert pc_backup.verdict(_pc(1, "a", 1, 1, image_ok=False), NOW, 3) == "failed"


def test_the_list_leaves_out_computers_being_removed_and_ones_not_taken_in():
    rows = [
        _pc(2, "Sam's laptop", 1, 3, os_simple="osx", os_version_string="macOS 15"),
        _pc("-", "unknown", 1, 1),
        _pc(3, "old", 1, 1, delete_pending="1"),
        "damaged",
        _pc(1, "Alex desktop", None, None, os_simple="", lastbackup="x"),
    ]
    pcs = pc_backup.computers_of(rows, NOW, 3)
    assert [p["name"] for p in pcs] == ["Alex desktop", "Sam's laptop"]
    assert pcs[0] == {
        "id": 1,
        "name": "Alex desktop",
        "os": "",
        "os_version": "Windows 11",
        "last_file": 0,
        "last_image": 0,
        "online": True,
        "issues": 0,
        "status": "never",
    }
    assert pcs[1]["os"] == "mac" and pcs[1]["last_file"] == int(NOW - DAY) and pcs[1]["status"] == "ok"


def test_the_login_hash_is_urbackups():
    salt = {"salt": "abc", "rnd": "r1", "pbkdf2_rounds": 0}
    assert pc_backup.login_hash("pw", salt) == _md5("r1" + _md5("abcpw"))
    salt["pbkdf2_rounds"] = 3
    inner = hashlib.pbkdf2_hmac("sha256", bytes.fromhex(_md5("abcpw")), b"abc", 3).hex()
    assert pc_backup.login_hash("pw", salt) == _md5("r1" + inner)


# --- connecting ------------------------------------------------------------------------------------


def test_a_fresh_urbackup_gets_the_persons_administrator_first_then_kibotos_reader(urb, tmp_path, caplog):
    fake = urb["fake"]
    fake.clients = [_pc(1, "Den's PC", 0.5, 2)]
    before = pc_backup.status(NOW)
    assert before["installed"] and before["running"] and before["open"] and not before["connected"]
    assert (before["web_port"], before["client_port"], before["address"]) == (55414, 55415, "192.0.2.10")

    with caplog.at_level(logging.DEBUG):
        after = pc_backup.connect("admin", "a long password")
    adds = [f for a, f in fake.calls if a == "settings" and f["sa"] == "useradd"]
    assert [f["name"] for f in adds] == ["admin", "kiboto"]  # the page is closed before Kiboto's account
    assert fake.users["admin"]["rights"] == pc_backup.ADMIN
    assert fake.users["kiboto"]["rights"] == pc_backup.READ_ONLY
    assert after["connected"] and [p["name"] for p in after["computers"]] == ["Den's PC"]

    kept = (tmp_path / "pc_backup.json").read_text()
    own = pc_backup._own_password()
    assert len(own) >= 24 and own not in kept and "a long password" not in kept
    assert json.loads(kept)["account"] == "kiboto"
    assert own not in caplog.text and "a long password" not in caplog.text


def test_a_short_password_for_a_new_administrator_is_refused_before_anything_is_made(urb):
    with pytest.raises(ValueError, match="at least 8"):
        pc_backup.connect("admin", "short")
    assert urb["fake"].users == {}
    with pytest.raises(ValueError, match="Kiboto's own"):
        pc_backup.connect("Kiboto", "a long password")
    with pytest.raises(ValueError, match="name and password"):
        pc_backup.connect("  ", "x")


def test_with_accounts_an_administrator_signs_in_once_and_is_not_kept(urb, tmp_path):
    fake = urb["fake"] = FakeUrBackup(users={"sam": ("sams secret", pc_backup.ADMIN)})
    assert pc_backup.status(NOW)["open"] is False
    with pytest.raises(pc_backup.Refused):
        pc_backup.connect("sam", "wrong")
    assert "kiboto" not in fake.users
    pc_backup.connect("sam", "sams secret")
    assert fake.users["kiboto"]["rights"] == pc_backup.READ_ONLY
    assert "sams secret" not in (tmp_path / "pc_backup.json").read_text()


def test_a_reader_account_left_from_before_gets_a_new_password_and_only_read_rights(urb):
    fake = urb["fake"] = FakeUrBackup(
        users={"sam": ("sams secret", pc_backup.ADMIN), "kiboto": ("lost", pc_backup.ADMIN)}
    )
    pc_backup.connect("sam", "sams secret")
    assert fake.users["kiboto"]["rights"] == pc_backup.READ_ONLY
    assert pc_backup.status(NOW)["connected"] is True


def test_a_non_administrator_cannot_make_kibotos_account(urb):
    urb["fake"] = FakeUrBackup(users={"den": ("dens pass", "0_domain=status&0_right=all&idx=0")})
    with pytest.raises(pc_backup.UrBackupError, match="administrator rights"):
        pc_backup.connect("den", "dens pass")
    assert pc_backup._own_password() == ""


def test_connect_needs_a_running_urbackup(urb):
    urb["listed"] = [_box(state="exited")]
    with pytest.raises(pc_backup.UrBackupError, match="not running"):
        pc_backup.connect("admin", "a long password")


# --- the page --------------------------------------------------------------------------------------


def test_without_urbackup_the_page_offers_the_set_up_and_a_share(urb):
    urb["listed"] = [{"Id": "x1", "Image": "nginx:latest", "State": "running"}]
    s = pc_backup.status(NOW)
    assert (s["installed"], s["suggested_share"], s["computers"], s["problem"]) == (False, "Backup", [], "")


def test_a_stopped_urbackup_is_not_asked_anything(urb):
    urb["listed"] = [_box(state="exited")]
    s = pc_backup.status(NOW)
    assert s["installed"] and not s["running"] and urb["fake"].calls == []


def test_docker_or_urbackup_not_answering_is_said_not_shown_as_nothing(urb, monkeypatch):
    from backend import docker_client

    def down(*_a, **_kw):
        raise RuntimeError("Docker socket not reachable")

    monkeypatch.setattr(docker_client, "docker_request", down)
    assert "Docker does not answer" in pc_backup.status(NOW)["problem"]
    monkeypatch.setattr(docker_client, "docker_request", lambda *a, **k: (500, {}))
    assert "Docker does not answer" in pc_backup.status(NOW)["problem"]


def test_a_new_urbackup_after_connecting_asks_to_connect_again(urb):
    pc_backup.connect("admin", "a long password")
    urb["fake"] = FakeUrBackup()  # installed again: no accounts
    s = pc_backup.status(NOW)
    assert not s["connected"] and s["open"] and "Connect again" in s["problem"]


def test_answers_urbackup_gives_that_cannot_be_used(urb, monkeypatch):
    pc_backup.connect("admin", "a long password")
    for response, said in (
        (httpx.Response(503), "answered 503"),
        (httpx.Response(200, content=b"<html>"), "could not be read"),
        (httpx.Response(200, json=[1]), "could not be read"),
    ):
        monkeypatch.setattr(pc_backup, "TRANSPORT", httpx.MockTransport(lambda r, x=response: x))
        s = pc_backup.status(NOW)
        assert s["connected"] and said in s["problem"]

    def refuse(_r):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(pc_backup, "TRANSPORT", httpx.MockTransport(refuse))
    assert "does not answer" in pc_backup.status(NOW)["problem"]


def test_an_ended_session_is_said(urb, monkeypatch):
    s = pc_backup.Session("http://192.0.2.20:55414")
    monkeypatch.setattr(pc_backup, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(200, json={"error": 1})))
    with pytest.raises(pc_backup.UrBackupError, match="ended the session"):
        s.call("status")


def test_an_urbackup_kiboto_cannot_reach_is_said(urb):
    urb["listed"] = [{**_box(ports=False), "NetworkSettings": {"Networks": {}}}]
    assert "can't reach" in pc_backup.status(NOW)["problem"]


def test_a_sealed_password_that_cannot_be_opened_reads_as_none(urb, tmp_path):
    (tmp_path / "pc_backup.json").write_text(json.dumps({"sealed": "enc2:broken"}))
    assert pc_backup._own_password() == ""
    assert pc_backup.overdue(NOW) == []


def test_late_days_are_kept_between_one_and_thirty(urb, tmp_path):
    assert pc_backup.late_days() == 3
    assert pc_backup.set_late_days(7) == 7 and pc_backup.late_days() == 7
    with pytest.raises(ValueError):
        pc_backup.set_late_days(31)
    (tmp_path / "pc_backup.json").write_text(json.dumps({"late_days": "x"}))
    assert pc_backup.late_days() == 3
    (tmp_path / "pc_backup.json").write_text(json.dumps({"late_days": 99}))
    assert pc_backup.late_days() == 30


def test_the_suggested_share_is_one_named_for_backups(monkeypatch):
    from types import SimpleNamespace

    from backend.hardware import pal_storage

    shares = [SimpleNamespace(name="Media"), SimpleNamespace(name="Backups")]
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: SimpleNamespace(list_shares=lambda: shares))
    assert pc_backup._suggested_share() == "Backups"

    def broken():
        raise OSError("no shares")

    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: SimpleNamespace(list_shares=broken))
    assert pc_backup._suggested_share() == ""


# --- the usual Backup notice -----------------------------------------------------------------------


def test_late_and_failing_computers_raise_the_usual_backup_notice(urb, monkeypatch):
    from backend.services import backup_watch, notifications

    urb["fake"].clients = [
        _pc(1, "Den's PC", 0.5, 1),
        _pc(2, "Ana's laptop", 5, 6),
        _pc(3, "Alex desktop", 1, 1, file_ok=False),
        _pc(4, "New PC", None, None),
    ]
    assert pc_backup.overdue(NOW) == []  # not connected: nothing
    pc_backup.connect("admin", "a long password")
    sent = []
    monkeypatch.setattr(notifications, "send_notification", lambda *a, **k: sent.append((a, k)))
    monkeypatch.setattr(backup_watch, "_LAST_CHECK", {"at": 0.0})
    for name in ("get_backup_jobs",):
        monkeypatch.setattr(f"backend.services.backup_engine.{name}", lambda: [])
    monkeypatch.setattr("backend.services.offsite_backup.list_repos", lambda: [])
    monkeypatch.setattr("backend.services.snapshot_service.list_schedules", lambda: [])
    monkeypatch.setattr("backend.services.replication_engine.overdue", lambda now: [])
    monkeypatch.setattr("backend.services.vm_backup_plans.overdue", lambda now: [])
    found = backup_watch.check_and_alert(NOW)
    assert [(b["name"], b["why"]) for b in found] == [
        ("Alex desktop", "its last run failed"),
        ("Ana's laptop", "it hasn't run lately"),
    ]
    day = time.strftime("%Y-%m-%d", time.localtime(NOW))
    keys = sorted(k["dedup_key"] for _a, k in sent)
    assert keys == [f"backup-overdue-pc-2-{day}", f"backup-overdue-pc-3-{day}"]
    assert all(k["event_type"] == "backup" for _a, k in sent)


def test_no_notice_while_urbackup_is_stopped_or_silent(urb, monkeypatch):
    urb["fake"].clients = [_pc(2, "Ana's laptop", 5, 6)]
    pc_backup.connect("admin", "a long password")
    urb["listed"] = [_box(state="exited")]
    assert pc_backup.overdue(NOW) == []
    urb["listed"] = [_box()]
    monkeypatch.setattr(pc_backup, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(502)))
    assert pc_backup.overdue(NOW) == []


# --- the catalog and the routes --------------------------------------------------------------------


def test_urbackups_backups_may_live_on_a_shared_folder():
    from backend.services import app_catalog
    from backend.services.catalog_templates import CURATED_APP_CATALOG

    entry = next(e for e in CURATED_APP_CATALOG if e["id"] == "urbackup")
    assert app_catalog.share_folder_choices(entry) == [{"key": "backups", "label": "PC backups", "target": "/backups"}]


def test_the_routes_are_for_administrators(client, auth_headers, urb):
    r = client.get("/api/backup/computers", headers=auth_headers)
    assert r.status_code == 200 and r.json()["open"] is True
    r = client.post("/api/backup/computers/connect", headers=auth_headers, json={"name": "admin", "password": "short"})
    assert r.status_code == 400 and "at least 8" in r.text
    r = client.post(
        "/api/backup/computers/connect", headers=auth_headers, json={"name": "admin", "password": "a long password"}
    )
    assert r.status_code == 200 and r.json()["connected"] is True
    assert "a long password" not in r.text and pc_backup._own_password() not in r.text
    r = client.put("/api/backup/computers/settings", headers=auth_headers, json={"late_days": 5})
    assert r.status_code == 200 and r.json()["late_days"] == 5
    r = client.put("/api/backup/computers/settings", headers=auth_headers, json={"late_days": 0})
    assert r.status_code == 422
    urb["listed"] = [_box(state="exited")]
    r = client.post(
        "/api/backup/computers/connect", headers=auth_headers, json={"name": "admin", "password": "a long password"}
    )
    assert r.status_code == 409

    made = client.post(
        "/api/users",
        headers=auth_headers,
        json={"username": "den", "display_name": "Den", "password": "P@ssword123!", "role_id": "share_user"},
    )
    assert made.status_code == 200, made.text
    den = client.post("/api/auth/login", json={"username": "den", "password": "P@ssword123!"}).json()["token"]
    r = client.get("/api/backup/computers", headers={"Authorization": f"Bearer {den}"})
    assert r.status_code == 403
