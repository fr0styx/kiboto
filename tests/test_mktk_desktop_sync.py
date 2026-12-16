"""mkt-k: Sync with your computer on the catalog's Syncthing app. Kiboto reads Syncthing's API key from
its config.xml inside the container (Docker's archive API), keeps it sealed, lists each person's
computers and folders with their state, and adds a person's computer with folders they may change
(their own home, never another person's). Syncthing is a fake at the HTTP boundary
(httpx.MockTransport) that checks the key; Docker is a fake too. Nothing real is ever reached."""

from __future__ import annotations

import io
import json
import tarfile
import types

import httpx
import pytest

from backend.services import desktop_sync

KEY = "abcDEF0123456789abcDEF0123456789"
NAS = "-".join(["NASNASN"] * 8)
LAPTOP = "-".join(["LAPTOP2"] * 8)
DESK = "-".join(["DESKTOP"] * 8)


class FakeSyncthing:
    """Syncthing's REST API, as far as Kiboto uses it."""

    def __init__(self):
        self.devices = [{"deviceID": NAS, "name": "nas"}]
        self.folders: list[dict] = []
        self.connected: dict[str, bool] = {}
        self.db: dict[str, dict] = {}
        self.completion: dict[str, float] = {}
        self.calls: list[tuple[str, str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("X-API-Key") != KEY:
            return httpx.Response(403, text="CSRF Error")
        path, method = request.url.path, request.method
        self.calls.append((method, path))
        body = json.loads(request.content) if request.content else None
        if path == "/rest/system/status":
            return httpx.Response(200, json={"myID": NAS})
        if path == "/rest/config/devices":
            return httpx.Response(200, json=self.devices)
        if path.startswith("/rest/config/devices/"):
            did = path.rsplit("/", 1)[1]
            self.devices = [d for d in self.devices if d["deviceID"] != did]
            if method == "PUT":
                self.devices.append(body)
            return httpx.Response(200)
        if path == "/rest/config/folders":
            return httpx.Response(200, json=self.folders)
        if path.startswith("/rest/config/folders/"):
            fid = path.rsplit("/", 1)[1]
            found = next((f for f in self.folders if f["id"] == fid), None)
            if method == "PUT":
                self.folders.append({**body, "devices": [{"deviceID": NAS}, *body["devices"]]})
            else:
                assert method == "PATCH" and found
                found.update(body)
            return httpx.Response(200)
        if path == "/rest/system/connections":
            return httpx.Response(200, json={"connections": {d: {"connected": v} for d, v in self.connected.items()}})
        if path == "/rest/db/status":
            return httpx.Response(200, json=self.db.get(request.url.params["folder"], {"state": "idle"}))
        if path == "/rest/db/completion":
            return httpx.Response(200, json={"completion": self.completion.get(request.url.params["device"], 100)})
        return httpx.Response(404)


def _tar(text: str) -> bytes:
    raw = text.encode()
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        info = tarfile.TarInfo("config.xml")
        info.size = len(raw)
        tar.addfile(info, io.BytesIO(raw))
    return out.getvalue()


def _who(name: str, admin: bool = False):
    return types.SimpleNamespace(
        username=name,
        role_id="admin" if admin else "share_user",
        scopes=["*"] if admin else ["shares:read", "files:write"],
    )


@pytest.fixture
def st(monkeypatch, tmp_path):
    """A fake Syncthing in a container Docker lists: Family and the homes folder read-write, Media read only."""
    from backend import config, docker_client, places
    from backend.services import app_networks, path_access

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "data").mkdir()
    homes, family, media = tmp_path / "homes", tmp_path / "Family", tmp_path / "Media"
    for d in (homes / "samds", homes / "alex", family, media):
        d.mkdir(parents=True)
    box = {
        "Id": "st1",
        "Image": "lscr.io/linuxserver/syncthing:latest",
        "State": "running",
        "Ports": [{"PrivatePort": 8384, "PublicPort": 8384, "Type": "tcp"}],
        "NetworkSettings": {"Networks": {"bridge": {"IPAddress": "172.17.0.5"}}},
        "Mounts": [
            {"Type": "bind", "Source": str(tmp_path / "appdata"), "Destination": "/config", "RW": True},
            {"Type": "bind", "Source": str(homes), "Destination": "/homes", "RW": True},
            {"Type": "bind", "Source": str(family), "Destination": "/data1", "RW": True},
            {"Type": "bind", "Source": str(media), "Destination": "/shares/Media", "RW": False},
        ],
    }
    state = {"fake": FakeSyncthing(), "listed": [{"Id": "x", "Image": "nginx", "State": "running"}, box]}
    state["config"] = f"<configuration><gui><apikey>{KEY}</apikey></gui></configuration>"
    state["archive_paths"] = []

    def docker(method, path, body=None, **_kw):
        assert (method, path) == ("GET", "/containers/json?all=1")
        return 200, state["listed"]

    def raw(method, path, body=None, **_kw):
        state["archive_paths"].append(path)
        if path.endswith("path=/config/config.xml") and state["config"] is not None:
            return 200, _tar(state["config"])
        return 404, b"{}"

    # what each person may change: Sam his home and Family, Alex her home, the admin everything
    may = {"samds": {str(homes / "samds"), str(family)}, "alex": {str(homes / "alex")}}

    def checker(principal, write=False):
        assert write
        if principal.username == "admin":
            return lambda path: True
        return lambda path: path in may.get(principal.username, set())

    monkeypatch.setattr(docker_client, "docker_request", docker)
    monkeypatch.setattr(docker_client, "raw_request", raw)
    monkeypatch.setattr(app_networks, "_me", lambda: None)
    monkeypatch.setattr(places, "homes_roots", lambda resolve=True: [str(homes)])
    monkeypatch.setattr(path_access, "indexed_path_checker", checker)
    monkeypatch.setattr(desktop_sync, "TRANSPORT", httpx.MockTransport(lambda r: state["fake"].handler(r)))
    state.update(homes=homes, family=family, media=media, may=may)
    return state


def test_a_device_id_is_written_as_syncthing_writes_it():
    assert desktop_sync.device_id(LAPTOP.lower().replace("-", " ")) == LAPTOP
    assert desktop_sync.device_id(LAPTOP.replace("-", "")) == LAPTOP
    for bad in ("", "LAPTOP", LAPTOP[:-1], LAPTOP.replace("2", "1")):
        with pytest.raises(ValueError, match="not a Syncthing ID"):
            desktop_sync.device_id(bad)


def test_the_key_is_read_from_syncthings_config():
    assert desktop_sync.key_from_config(f"<gui>\n  <apikey> {KEY} </apikey>\n</gui>") == KEY
    assert desktop_sync.key_from_config("<gui><apikey></apikey></gui>") == ""
    assert desktop_sync.key_from_config("<apikey>a'b\"<x></apikey>") == ""


def test_before_connecting_syncthing_is_not_asked(st):
    out = desktop_sync.status(_who("admin", admin=True))
    assert out["installed"] and out["running"] and not out["connected"] and out["admin"]
    assert out["web_port"] == 8384 and st["fake"].calls == []


def test_connect_reads_the_key_through_the_container_and_keeps_it_sealed(st, tmp_path):
    desktop_sync.connect("admin")
    assert st["archive_paths"] == ["/containers/st1/archive?path=/config/config.xml"]
    kept = (tmp_path / "data" / "desktop_sync.json").read_text()
    assert KEY not in kept and desktop_sync._key() == KEY
    out = desktop_sync.status(_who("admin", admin=True))
    assert out["connected"] and out["device_id"] == NAS and out["problem"] == ""
    assert KEY not in json.dumps(out)


def test_a_syncthing_without_a_key_yet_is_said(st):
    st["config"] = "<configuration><gui></gui></configuration>"
    with pytest.raises(desktop_sync.SyncError, match="no API key yet"):
        desktop_sync.connect("admin")
    st["config"] = None
    with pytest.raises(desktop_sync.SyncError, match="no API key yet"):
        desktop_sync.connect("admin")
    assert len(st["archive_paths"]) == 2 * len(desktop_sync.CONFIGS)  # every place it may keep it


def test_a_key_syncthing_no_longer_takes_asks_to_connect_again(st):
    desktop_sync.connect("admin")
    desktop_sync._update({"key": desktop_sync.secret_box.seal("old-key-0000")})
    out = desktop_sync.status(_who("samds"))
    assert not out["connected"] and "Connect again" in out["problem"]


def test_each_person_is_offered_only_folders_they_may_change(st):
    c = desktop_sync.find_server()
    sam = desktop_sync.offered(c, _who("samds"))
    assert [(f["path"], f["inside"]) for f in sam] == [
        (str(st["family"]), "/data1"),
        (str(st["homes"] / "samds"), "/homes/samds"),
    ]
    alex = desktop_sync.offered(c, _who("alex"))
    assert [f["inside"] for f in alex] == ["/homes/alex"]  # never Sam's home, nor the homes folder itself
    admin = desktop_sync.offered(c, _who("admin", admin=True))
    assert "/config" not in [f["inside"] for f in admin]  # Syncthing's own settings
    assert "/shares/Media" not in [f["inside"] for f in admin]  # read only to Syncthing
    assert "/homes" not in [f["inside"] for f in admin]


def test_a_person_adds_a_computer_with_their_folders(st):
    desktop_sync.connect("admin")
    sam = _who("samds")
    desktop_sync.add_computer(sam, LAPTOP.lower(), "  Sam's   laptop ", [str(st["homes"] / "samds")])
    fake = st["fake"]
    assert {"deviceID": LAPTOP, "name": "Sam's laptop"} in fake.devices
    (folder,) = fake.folders
    assert folder["path"] == "/homes/samds" and folder["type"] == "sendreceive"
    assert [d["deviceID"] for d in folder["devices"]] == [NAS, LAPTOP]
    # a second computer of the same folder is added to it, not given a second folder
    desktop_sync.add_computer(sam, DESK, "Desk", [str(st["homes"] / "samds"), str(st["family"])])
    assert len(fake.folders) == 2
    assert [d["deviceID"] for d in fake.folders[0]["devices"]] == [NAS, LAPTOP, DESK]
    assert ("PATCH", f"/rest/config/folders/{folder['id']}") in fake.calls
    kept = desktop_sync._computers()
    assert kept[LAPTOP]["owner"] == "samds" and kept[DESK]["name"] == "Desk"


def test_what_a_person_may_not_add_is_refused_before_syncthing_changes(st):
    desktop_sync.connect("admin")
    fake = st["fake"]
    with pytest.raises(ValueError, match="folders listed"):
        desktop_sync.add_computer(_who("alex"), LAPTOP, "x", [str(st["homes"] / "samds")])
    with pytest.raises(ValueError, match="folders listed"):
        desktop_sync.add_computer(_who("samds"), LAPTOP, "x", [str(st["media"])])
    with pytest.raises(ValueError, match="folders listed"):
        desktop_sync.add_computer(_who("samds"), LAPTOP, "x", [])
    with pytest.raises(ValueError, match="own ID"):
        desktop_sync.add_computer(_who("samds"), NAS, "x", [str(st["family"])])
    assert not any(m in ("PUT", "PATCH") for m, _ in fake.calls)
    desktop_sync.add_computer(_who("samds"), LAPTOP, "Laptop", [str(st["family"])])
    with pytest.raises(PermissionError):
        desktop_sync.add_computer(_who("alex"), LAPTOP, "Mine", [str(st["homes"] / "alex")])
    # an administrator may change it (never with another person's home); it stays Sam's
    with pytest.raises(ValueError, match="folders listed"):
        desktop_sync.add_computer(_who("admin", admin=True), LAPTOP, "Laptop", [str(st["homes"] / "alex")])
    desktop_sync.add_computer(_who("admin", admin=True), LAPTOP, "Laptop", [str(st["family"])])
    assert desktop_sync._computers()[LAPTOP]["owner"] == "samds"


def test_computers_and_folders_show_their_state_and_only_to_their_person(st):
    desktop_sync.connect("admin")
    desktop_sync.add_computer(_who("samds"), LAPTOP, "Laptop", [str(st["homes"] / "samds")])
    desktop_sync.add_computer(_who("samds"), DESK, "Desk", [str(st["family"])])
    desktop_sync.add_computer(_who("alex"), "-".join(["ALEXPC2"] * 8), "Alex PC", [str(st["homes"] / "alex")])
    fake = st["fake"]
    fake.devices.append({"deviceID": "-".join(["OTHERPC"] * 8), "name": "Added in Syncthing"})
    home_id = fake.folders[0]["id"]
    fake.connected = {LAPTOP: True, DESK: True}
    fake.completion = {DESK: 42.0}
    out = desktop_sync.status(_who("samds"))
    rows = {c["name"]: c for c in out["computers"]}
    assert set(rows) == {"Desk", "Laptop"}  # never Alex's, nor one nobody added here
    assert rows["Laptop"]["state"] == "up_to_date" and rows["Laptop"]["folders"] == ["samds"]
    assert rows["Desk"]["state"] == "syncing" and rows["Desk"]["folders"] == ["Family"]
    states = {f["label"]: f["state"] for f in out["folders"]}
    assert states == {"Family": "up_to_date", "samds": "up_to_date"}

    fake.db[home_id] = {"state": "idle", "pullErrors": 2}
    fake.connected = {}
    out = desktop_sync.status(_who("samds"))
    rows = {c["name"]: c["state"] for c in out["computers"]}
    assert rows == {"Laptop": "error", "Desk": "offline"}
    assert {f["label"]: f["state"] for f in out["folders"]}["samds"] == "error"
    fake.db[home_id] = {"state": "syncing", "needTotalItems": 3}
    assert {f["label"]: f["state"] for f in desktop_sync.status(_who("samds"))["folders"]}["samds"] == "syncing"
    alex = desktop_sync.status(_who("alex"))
    assert [c["name"] for c in alex["computers"]] == ["Alex PC"]
    assert [(f["label"], f["state"]) for f in alex["folders"]] == [("alex", "up_to_date")]
    admin = desktop_sync.status(_who("admin", admin=True))
    assert {c["name"] for c in admin["computers"]} == {"Alex PC", "Desk", "Laptop", "Added in Syncthing"}


def test_a_folder_no_computer_has_yet_says_so(st):
    desktop_sync.connect("admin")
    out = desktop_sync.status(_who("alex"))
    assert out["folders"] == [{"path": str(st["homes"] / "alex"), "label": "alex", "state": "not_shared"}]


def test_a_computer_is_removed_by_its_person_or_an_administrator(st):
    desktop_sync.connect("admin")
    desktop_sync.add_computer(_who("samds"), LAPTOP, "Laptop", [str(st["family"])])
    desktop_sync.add_computer(_who("samds"), DESK, "Desk", [str(st["family"])])
    with pytest.raises(PermissionError):
        desktop_sync.remove_computer(_who("alex"), LAPTOP)
    desktop_sync.remove_computer(_who("samds"), LAPTOP)
    desktop_sync.remove_computer(_who("admin", admin=True), DESK)
    assert [d["deviceID"] for d in st["fake"].devices] == [NAS]
    assert desktop_sync._computers() == {}


def test_without_syncthing_or_docker_the_page_says_why(st, monkeypatch):
    from backend import docker_client

    st["listed"] = []
    assert desktop_sync.status(_who("samds"))["installed"] is False
    st["listed"] = [{"Id": "st1", "Image": "syncthing/syncthing:1", "State": "exited"}]
    out = desktop_sync.status(_who("samds"))
    assert out["installed"] and not out["running"]
    with pytest.raises(desktop_sync.SyncError, match="not running"):
        desktop_sync.connect("admin")
    monkeypatch.setattr(docker_client, "docker_request", lambda *a, **k: (500, {}))
    assert "Docker does not answer" in desktop_sync.status(_who("samds"))["problem"]

    def down(*_a, **_k):
        raise RuntimeError("no socket")

    monkeypatch.setattr(docker_client, "docker_request", down)
    assert "Docker does not answer" in desktop_sync.status(_who("samds"))["problem"]


def test_a_syncthing_that_does_not_answer_is_said_not_shown_as_nothing(st, monkeypatch):
    desktop_sync.connect("admin")

    def broken(_request):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(desktop_sync, "TRANSPORT", httpx.MockTransport(broken))
    out = desktop_sync.status(_who("samds"))
    assert out["connected"] and "does not answer" in out["problem"]
    monkeypatch.setattr(desktop_sync, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(500)))
    assert "answered 500" in desktop_sync.status(_who("samds"))["problem"]
    monkeypatch.setattr(desktop_sync, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(200, text="<")))
    assert "could not be read" in desktop_sync.status(_who("samds"))["problem"]


def test_a_sealed_key_that_cannot_be_opened_reads_as_none(st):
    desktop_sync._update({"key": "enc2:broken"})
    assert desktop_sync._key() == ""
    desktop_sync.disconnect("admin")
    assert desktop_sync._settings()["key"] == ""


def test_syncthing_may_see_the_homes_folder_and_synced_folders_on_shares():
    from backend.services.app_catalog import share_folder_choices
    from backend.services.catalog_templates import CURATED_APP_CATALOG

    entry = next(e for e in CURATED_APP_CATALOG if e["id"] == "syncthing")
    assert [c["key"] for c in share_folder_choices(entry)] == ["data", "homes"]


def test_the_routes(client, auth_headers, st, monkeypatch):
    r = client.get("/api/desktop-sync", headers=auth_headers)
    assert r.status_code == 200 and r.json()["connected"] is False
    r = client.post("/api/desktop-sync/connect", headers=auth_headers)
    assert r.status_code == 200 and r.json()["connected"] is True and KEY not in r.text
    made = client.post(
        "/api/users",
        headers=auth_headers,
        json={"username": "samds", "display_name": "Sam", "password": "P@ssword123!", "role_id": "share_user"},
    )
    assert made.status_code == 200, made.text
    tok = client.post("/api/auth/login", json={"username": "samds", "password": "P@ssword123!"}).json()["token"]
    sam = {"Authorization": f"Bearer {tok}"}
    assert client.post("/api/desktop-sync/connect", headers=sam).status_code == 403
    assert client.post("/api/desktop-sync/disconnect", headers=sam).status_code == 403
    r = client.get("/api/desktop-sync", headers=sam)
    assert r.status_code == 200 and r.json()["admin"] is False
    body = {"device_id": LAPTOP, "name": "Laptop", "folders": [str(st["family"])]}
    r = client.post("/api/desktop-sync/computers", headers=sam, json=body)
    assert r.status_code == 200, r.text
    assert [c["name"] for c in r.json()["computers"]] == ["Laptop"]
    r = client.post("/api/desktop-sync/computers", headers=sam, json={**body, "folders": [str(st["media"])]})
    assert r.status_code == 400
    r = client.post("/api/desktop-sync/computers", headers=sam, json={**body, "device_id": "x" * 60})
    assert r.status_code == 400 and "Syncthing ID" in r.text
    r = client.delete(f"/api/desktop-sync/computers/{LAPTOP}", headers=sam)
    assert r.status_code == 200 and r.json()["computers"] == []
    r = client.delete(f"/api/desktop-sync/computers/{DESK}", headers=sam)
    assert r.status_code == 403
    st["listed"] = []
    r = client.post("/api/desktop-sync/connect", headers=auth_headers)
    assert r.status_code == 409 and "not running" in r.text
    r = client.post("/api/desktop-sync/disconnect", headers=auth_headers)
    assert r.status_code == 200 and desktop_sync._key() == ""


def test_a_damaged_config_or_docker_going_away_is_said(st, monkeypatch):
    from backend import docker_client

    monkeypatch.setattr(docker_client, "raw_request", lambda *a, **k: (200, b"not a tar"))
    with pytest.raises(desktop_sync.SyncError, match="no API key yet"):
        desktop_sync.connect("admin")

    def gone(*_a, **_k):
        raise docker_client.DockerUnavailable(503, "no socket", "/x")

    monkeypatch.setattr(docker_client, "raw_request", gone)
    with pytest.raises(desktop_sync.SyncError, match="settings can't be read"):
        desktop_sync.connect("admin")


def test_an_odd_completion_reads_as_syncing_and_a_failed_log_stops_nothing(monkeypatch):
    from backend import users_db

    assert desktop_sync._device_state(True, {"completion": "x"}, []) == "syncing"
    assert desktop_sync._device_state(True, None, ["up_to_date"]) == "syncing"
    assert desktop_sync._folder_state(None) == "error"

    def broken(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(users_db, "log_security_event", broken)
    desktop_sync._audit("desktop_sync.connect", "admin", {})  # no error


# --- mkt-r: a person who can no longer change a folder stops syncing it ------------------------------

OTHER = "-".join(["OTHERPC"] * 8)


@pytest.fixture
def people(st, monkeypatch):
    """Sam's computers: the laptop with his home and Family, the desk with Family; a computer added in
    Syncthing's own page also has Family. Sam is an active account; the security log is recorded."""
    from backend import users_db

    accounts = {"samds": {"id": "u-samds", "username": "samds", "role_id": "share_user", "status": "active"}}
    logged: list[tuple] = []
    monkeypatch.setattr(users_db, "get_user_by_username", lambda name, db_path=None: accounts.get(name))
    monkeypatch.setattr(users_db, "log_security_event", lambda event, status, **kw: logged.append((event, kw)))
    monkeypatch.setattr(desktop_sync, "_LAST", {"at": 0.0})
    desktop_sync.connect("admin")
    sam = _who("samds")
    desktop_sync.add_computer(sam, LAPTOP, "Laptop", [str(st["homes"] / "samds"), str(st["family"])])
    desktop_sync.add_computer(sam, DESK, "Desk", [str(st["family"])])
    fake = st["fake"]
    family = next(f for f in fake.folders if f["path"] == "/data1")
    family["devices"].append({"deviceID": OTHER})
    fake.devices.append({"deviceID": OTHER, "name": "Added in Syncthing"})
    fake.calls.clear()
    st.update(accounts=accounts, logged=logged)
    return st


def _devices(st, inside):
    folder = next(f for f in st["fake"].folders if f["path"] == inside)
    return [d["deviceID"] for d in folder["devices"]]


def test_rights_kept_leave_every_computer_as_it_is(people):
    assert desktop_sync.follow_rights() == 0
    assert _devices(people, "/data1") == [NAS, LAPTOP, DESK, OTHER]
    assert _devices(people, "/homes/samds") == [NAS, LAPTOP]
    assert not [m for m, _p in people["fake"].calls if m in ("PATCH", "PUT", "DELETE")]
    assert not [e for e, _kw in people["logged"] if e == "desktop_sync.folder_unshared"]


def test_a_folder_the_person_may_no_longer_change_leaves_their_computers_only(people):
    people["may"]["samds"].discard(str(people["family"]))
    assert desktop_sync.follow_rights() == 2
    # Sam's computers leave Family; the one added in Syncthing's page stays; his home goes on syncing
    assert _devices(people, "/data1") == [NAS, OTHER]
    assert _devices(people, "/homes/samds") == [NAS, LAPTOP]
    # the computers stay in Syncthing (their files stay on them): no computer or folder was deleted
    assert {LAPTOP, DESK, OTHER} <= {d["deviceID"] for d in people["fake"].devices}
    assert not [m for m, _p in people["fake"].calls if m in ("DELETE", "PUT")]
    lines = [kw for e, kw in people["logged"] if e == "desktop_sync.folder_unshared"]
    assert sorted(kw["details"]["computer"] for kw in lines) == ["Desk", "Laptop"]
    assert {(kw["actor_username"], kw["details"]["folder"]) for kw in lines} == {("samds", "Family")}
    assert desktop_sync.follow_rights() == 0  # done once


def test_a_person_turned_off_or_removed_stops_syncing_everything(people):
    people["accounts"]["samds"]["status"] = "disabled"
    assert desktop_sync.follow_rights() == 3
    assert _devices(people, "/data1") == [NAS, OTHER]
    assert _devices(people, "/homes/samds") == [NAS]
    people["accounts"].clear()
    assert desktop_sync.follow_rights() == 0


def test_an_administrators_own_computer_and_folders_outside_syncthings_mounts_are_left(people):
    people["accounts"]["admin"] = {"id": "u-adm", "username": "admin", "role_id": "admin", "status": "active"}
    people["accounts"]["admin"]["scopes"] = ["*"]
    desktop_sync.add_computer(_who("admin", admin=True), "-".join(["ADMINPC"] * 8), "Admin", [str(people["family"])])
    people["fake"].folders.append({"id": "x", "path": "/elsewhere", "devices": [{"deviceID": LAPTOP}]})
    people["may"]["samds"].clear()
    assert desktop_sync.follow_rights() == 3  # Sam's two in Family, his laptop in his home
    assert _devices(people, "/data1") == [NAS, OTHER, "-".join(["ADMINPC"] * 8)]
    assert _devices(people, "/elsewhere") == [LAPTOP]  # not a folder Kiboto gave: whose it is is unknown


def test_nothing_is_asked_without_a_connection_or_a_persons_computer(st, monkeypatch):
    monkeypatch.setattr(desktop_sync, "_LAST", {"at": 0.0})
    assert desktop_sync.follow_rights() == 0  # no computers kept
    desktop_sync._keep_computer(LAPTOP, "samds", "Laptop")
    assert desktop_sync.follow_rights() == 0  # not connected
    assert st["fake"].calls == []
    assert desktop_sync.due(desktop_sync.EVERY_S * 2) is False


def test_the_round_comes_every_hour_and_waits_when_syncthing_is_away(people, monkeypatch, caplog):
    import logging

    from backend.services import scheduler

    ran = []
    monkeypatch.setattr(scheduler, "on_its_own", lambda name, fn, *a: ran.append((name, fn)))
    scheduler._run_desktop_sync_rights(desktop_sync.EVERY_S * 2)
    scheduler._run_desktop_sync_rights(desktop_sync.EVERY_S * 2 + 60)  # not again within the hour
    assert ran == [("Desktop sync rights", desktop_sync.tick)]
    people["may"]["samds"].discard(str(people["family"]))
    desktop_sync.tick()
    assert _devices(people, "/data1") == [NAS, OTHER]
    people["listed"] = []
    with caplog.at_level(logging.INFO):
        desktop_sync.tick()  # Syncthing gone: said, never raised
    assert "waits for the next round" in caplog.text

    def broken(now):
        raise OSError("data folder")

    monkeypatch.setattr(desktop_sync, "due", broken)
    with caplog.at_level(logging.WARNING):
        scheduler._run_desktop_sync_rights(3.0)
    assert "Desktop sync rights failed" in caplog.text


def test_a_change_to_rights_starts_one_round_soon(monkeypatch, tmp_path, caplog):
    import logging

    from backend import config
    from backend.services import people_groups, rights_watch, share_access

    made = []

    class Timer:
        def __init__(self, secs, fn):
            self.secs, self.fn, self.cancelled = secs, fn, False
            made.append(self)

        def start(self):
            pass

        def cancel(self):
            self.cancelled = True

    calls = []

    def follow():
        calls.append(1)

    monkeypatch.setattr(rights_watch.threading, "Timer", Timer)
    rights_watch.changed()
    assert made == []  # nobody follows yet
    rights_watch.on_change(follow)
    rights_watch.on_change(follow)  # registering twice is once
    assert [follow] == rights_watch._HOOKS
    rights_watch.changed()
    assert made == []  # never under tests
    monkeypatch.setattr(rights_watch, "test_mode", lambda: False)
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    share_access.grant("mktrsam", {"Family": "read"})
    people_groups.save_group("mktrgroup", ["mktrsam"], {"mktrsam"})
    rights_watch.status_changed({"username": "mktrsam"}, False)
    assert len(made) == 3 and [t.cancelled for t in made] == [True, True, False]
    assert made[-1].secs == rights_watch.SETTLE_S

    def broken():
        raise RuntimeError("Syncthing away")

    rights_watch.on_change(broken)
    with caplog.at_level(logging.WARNING):
        made[-1].fn()
    assert calls == [1] and "did not follow a change" in caplog.text


def test_startup_follows_people_their_status_and_the_lists(monkeypatch):
    from backend import main, users_db
    from backend.services import rights_watch

    monkeypatch.setattr(users_db, "_PEOPLE_HOOKS", [])
    monkeypatch.setattr(users_db, "_STATUS_HOOKS", [])
    main._rights_followed()
    assert [rights_watch.changed] == users_db._PEOPLE_HOOKS
    assert [rights_watch.status_changed] == users_db._STATUS_HOOKS
    assert [desktop_sync.tick] == rights_watch._HOOKS
