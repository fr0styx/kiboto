"""Activity, part B: the file activity log's protocol and device, private folders never recorded
(the File Explorer's own entries too), and WebDAV changes per shared folder."""

import base64
import os
import sqlite3
import time

import httpx
import pytest
from starlette.testclient import TestClient

from backend import auth, db, places
from backend.db_schema import ensure_columns
from backend.services import file_activity, share_activity, webdav_activity, webdav_engine, webdav_front

KIM = type("P", (), {"username": "kim", "is_api_token": False})()
BOT = type("P", (), {"username": "kim", "is_api_token": True})()
CLIENT = ("192.0.2.40", 50000)


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    db.init_db()
    with db.db_session() as conn:
        conn.execute("DELETE FROM file_activity")
    file_activity._last_prune[0] = 0.0
    monkeypatch.setattr(file_activity, "_PRIVATE", type(file_activity._PRIVATE)())
    monkeypatch.setattr(share_activity, "_file", lambda: str(tmp_path / "share_activity.json"))
    share_activity._reset_for_tests()
    webdav_activity._reset_for_tests()
    yield
    share_activity._reset_for_tests()
    webdav_activity._reset_for_tests()


def homes() -> str:
    return os.path.normpath(places.homes_root())


def share_dir(name="docs") -> str:
    return os.path.join(os.path.dirname(homes()), name)


# --- the log itself ------------------------------------------------------------------------------


def test_explorer_entries_say_their_way_in_and_device():
    ip = auth.CLIENT_IP_CTX.set("192.0.2.5")
    ua = auth.CLIENT_UA_CTX.set("Mozilla/5.0 (Windows NT 10.0) AppleWebKit Chrome/131.0 Safari/537.36")
    try:
        assert file_activity.record("mkdir", f"{share_dir()}/new", KIM)
        assert file_activity.record("upload", f"{share_dir()}/a.pdf", BOT)
    finally:
        auth.CLIENT_IP_CTX.reset(ip)
        auth.CLIENT_UA_CTX.reset(ua)
    rows = file_activity.search()
    assert [(r["protocol"], r["device"], r["ip"]) for r in rows] == [
        ("api", "Chrome on Windows", "192.0.2.5"),
        ("explorer", "Chrome on Windows", "192.0.2.5"),
    ]
    assert [r["path"] for r in file_activity.search(protocol="explorer")] == [f"{share_dir()}/new"]
    with pytest.raises(ValueError):
        file_activity.search(protocol="carrier-pigeon")


def test_entries_from_before_read_as_the_explorer_or_the_api():
    with db.db_session() as conn:
        conn.execute(
            "INSERT INTO file_activity (ts, username, action, path, via) VALUES (?, 'kim', 'delete', '/a', '')",
            (time.time(),),
        )
        conn.execute(
            "INSERT INTO file_activity (ts, username, action, path, via) VALUES (?, 'kim', 'delete', '/b', 'api token')",
            (time.time(),),
        )
    rows = {r["path"]: r for r in file_activity.search()}
    assert rows["/a"]["protocol"] == "explorer" and rows["/b"]["protocol"] == "api"
    assert rows["/a"]["items"] is None and rows["/a"]["device"] == ""
    assert [r["path"] for r in file_activity.search(protocol="api")] == ["/b"]


def test_an_older_table_gets_the_new_columns_and_keeps_its_rows(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "old.db"))
    conn.execute(
        "CREATE TABLE file_activity (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, username TEXT NOT NULL"
        " DEFAULT '', ip TEXT NOT NULL DEFAULT '', action TEXT NOT NULL, path TEXT NOT NULL, target TEXT NOT NULL"
        " DEFAULT '', detail TEXT NOT NULL DEFAULT '', via TEXT NOT NULL DEFAULT '')"
    )
    conn.execute("INSERT INTO file_activity (ts, action, path) VALUES (1, 'delete', '/kept')")
    added = ensure_columns(conn, "history.db")
    assert {"file_activity.protocol", "file_activity.device", "file_activity.items"} <= set(added)
    assert conn.execute("SELECT path, protocol, device, items FROM file_activity").fetchall() == [
        ("/kept", "", "", None)
    ]


def test_private_folders_are_never_written_by_the_explorer():
    home = f"{homes()}/kim"
    assert file_activity.record("upload", f"{home}/diary.txt", KIM) is False
    assert file_activity.record("rename", f"{home}/a.txt", KIM, target=f"{home}/b.txt") is False
    assert file_activity.search() == []
    # their own Recent list still has them, from memory
    mine = file_activity.for_user("kim")
    assert [r["action"] for r in mine] == ["rename", "upload"] and mine[0]["protocol"] == "explorer"
    file_activity.forget_user("kim", "erased-x")
    assert file_activity.for_user("kim") == []


def test_a_move_between_a_share_and_a_private_folder_keeps_only_the_shared_side():
    assert file_activity.record("move", f"{share_dir()}/plan.pdf", KIM, target=f"{homes()}/kim/Docs")
    assert file_activity.record("move", f"{homes()}/kim/old/x.pdf", KIM, target=share_dir())
    rows = file_activity.search()
    assert rows[0]["path"] == f"{homes()}/kim/…" and rows[0]["target"] == share_dir()
    assert rows[1]["path"] == f"{share_dir()}/plan.pdf" and rows[1]["target"] == f"{homes()}/kim/…"
    assert all("x.pdf" not in r["path"] and "Docs" not in r["target"] for r in rows)


def test_rows_are_written_in_one_go_and_private_ones_left_out():
    rows = [
        {"ts": 1e9 + 10, "username": "ann", "action": "write", "path": f"{share_dir()}/a", "protocol": "smb"},
        {"ts": 1e9 + 11, "username": "ann", "action": "write", "path": f"{homes()}/ann/b", "protocol": "smb"},
        {"ts": 1e9 + 12, "username": "ann", "action": "delete_permanent", "path": f"{share_dir()}/old", "items": 7},
    ]
    with db.db_session() as conn:
        conn.execute("DELETE FROM file_activity")
    file_activity._last_prune[0] = time.time()  # nothing pruned: the times are made up
    assert file_activity.add_rows(rows) == 2
    with db.db_read_session() as conn:
        got = conn.execute("SELECT path, protocol, items FROM file_activity ORDER BY id").fetchall()
    assert got == [(f"{share_dir()}/a", "smb", None), (f"{share_dir()}/old", "", 7)]
    assert file_activity.add_rows([]) == 0


def test_a_database_error_never_fails_a_batch(monkeypatch):
    monkeypatch.setattr(db, "db_session", lambda: (_ for _ in ()).throw(sqlite3.OperationalError("disk I/O error")))
    assert file_activity.add_rows([{"ts": 1.0, "action": "write", "path": "/x"}]) == 0


# --- what a shared folder records ---------------------------------------------------------------


def turn_on(name="docs", reads=False, ignore=()):
    return share_activity.put(name, share_dir(name), True, reads, list(ignore))


def queued():
    return list(share_activity._queue)


def test_nothing_is_recorded_while_the_switch_is_off():
    assert not share_activity.any_on()
    assert share_activity.note("smb", "write", f"{share_dir()}/a.txt", "ann", share="docs") is False
    share_activity.put("docs", share_dir(), False, True, [])
    assert share_activity.note("webdav", "mkdir", f"{share_dir()}/new", "ann") is False
    assert queued() == [] and share_activity.flush() == 0
    assert share_activity.get("docs")["reads"] is False  # reads only with recording on


def test_changes_are_queued_and_written_with_way_in_and_device():
    turn_on()
    assert share_activity.on_names() == ["docs"]
    assert share_activity.note("smb", "mkdir", f"{share_dir()}/new", "Ann", "192.0.2.7", share="docs", device="LAPTOP")
    assert share_activity.note("webdav", "rename", f"{share_dir()}/a", "bob", target=f"{share_dir()}/b")
    assert share_activity.note("webdav", "write", f"{share_dir('photos')}/x.jpg", "bob") is False  # not recorded
    assert share_activity.flush() == 2
    rows = file_activity.search()
    assert [(r["username"], r["protocol"], r["device"], r["action"]) for r in rows] == [
        ("bob", "webdav", "", "rename"),
        ("ann", "smb", "LAPTOP", "mkdir"),
    ]


def test_people_left_out_are_not_recorded():
    turn_on(ignore=["Backup-Bot", " "])
    assert share_activity.get("docs")["ignore"] == ["backup-bot"]
    assert share_activity.note("smb", "write", f"{share_dir()}/a", "backup-bot", share="docs") is False
    assert share_activity.note("smb", "write", f"{share_dir()}/a", "ann", share="docs") is True


def test_reads_only_when_ticked_and_once_a_minute_per_file_and_person():
    turn_on()
    path = f"{share_dir()}/film.mkv"
    assert share_activity.note("smb", "read", path, "ann", share="docs", ts=1000.0) is False
    turn_on(reads=True)
    assert share_activity.note("smb", "read", path, "ann", share="docs", ts=1000.0)
    assert share_activity.note("smb", "read", path, "ann", share="docs", ts=1030.0) is False
    assert share_activity.note("smb", "read", path, "bob", share="docs", ts=1030.0)  # someone else
    assert share_activity.note("smb", "read", f"{share_dir()}/other.mkv", "ann", share="docs", ts=1030.0)
    assert share_activity.note("smb", "read", path, "ann", share="docs", ts=1061.0)  # a minute later
    assert len(queued()) == 4


def test_saves_are_one_entry_a_minute_and_part_of_a_new_file():
    turn_on()
    path = f"{share_dir()}/big.iso"
    assert share_activity.note("smb", "create", path, "ann", share="docs", ts=1000.0)
    for t in (1000.5, 1001.0, 1059.0):
        assert share_activity.note("smb", "write", path, "ann", share="docs", ts=t) is False
    assert share_activity.note("smb", "permissions", path, "ann", share="docs", ts=1002.0) is False
    assert share_activity.note("smb", "write", path, "ann", share="docs", ts=1070.0)
    assert share_activity.note("smb", "delete", path, "ann", share="docs", ts=1071.0)  # never held back
    assert [r["action"] for r in queued()] == ["create", "write", "delete"]


def test_what_systems_make_by_themselves_is_left_out_and_a_temp_save_is_a_save():
    turn_on()
    d = share_dir()
    for name in (".DS_Store", "._photo.jpg", "Thumbs.db", "~$report.docx", "~WRL0001.tmp", ".RecycleBin/files/x"):
        assert share_activity.note("smb", "write", f"{d}/{name}", "ann", share="docs") is False
    # Word: the old file aside to a temporary name, the new one in its place
    assert (
        share_activity.note("smb", "rename", f"{d}/report.docx", "ann", share="docs", target=f"{d}/~WRL0001.tmp")
        is False
    )
    assert share_activity.note("smb", "rename", f"{d}/~WRD0000.tmp", "ann", share="docs", target=f"{d}/report.docx")
    assert [(r["action"], r["path"], r["target"]) for r in queued()] == [("write", f"{d}/report.docx", "")]
    assert share_activity.noise("") is True


def test_private_folders_are_never_recorded_whatever_is_on():
    share_activity.put("pool", os.path.dirname(homes()), True, True, [])  # a share that holds them
    assert share_activity.note("webdav", "write", f"{homes()}/ann/diary.txt", "ann") is False
    assert share_activity.note("webdav", "read", f"{homes()}/ann/diary.txt", "ann") is False
    assert share_activity.private(homes()) and share_activity.private(f"{homes()}/ann")
    assert not share_activity.private(os.path.dirname(homes()))
    assert share_activity.note("webdav", "write", f"{share_dir()}/a.txt", "ann")  # beside them: recorded


def test_the_innermost_recorded_folder_counts():
    share_activity.put("pool", os.path.dirname(homes()), True, False, ["ann"])
    turn_on("docs")
    assert share_activity.on_for_path(f"{share_dir()}/x")[0] == "docs"
    assert share_activity.note("webdav", "write", f"{share_dir()}/x", "ann")  # docs does not leave ann out
    assert share_activity.on_for_path("/elsewhere/x") is None


def test_a_full_queue_drops_the_oldest_and_says_so(monkeypatch, caplog):
    turn_on()
    monkeypatch.setattr(share_activity, "_queue", type(share_activity._queue)(maxlen=2))
    for i in range(3):
        share_activity.note("smb", "mkdir", f"{share_dir()}/d{i}", "ann", share="docs")
    with caplog.at_level("WARNING"):
        assert share_activity.flush() == 2
    assert "1 file changes were not recorded" in caplog.text
    assert [r["path"] for r in file_activity.search()] == [f"{share_dir()}/d2", f"{share_dir()}/d1"]


def test_a_broken_settings_file_records_nothing(tmp_path):
    (tmp_path / "share_activity.json").write_text("[1, 2]")
    share_activity._reset_for_tests()
    assert share_activity.get("docs") == {"on": False, "reads": False, "ignore": [], "path": ""}
    assert not share_activity.any_on()


# --- WebDAV --------------------------------------------------------------------------------------


@pytest.fixture
def people(monkeypatch, tmp_path):
    accounts = {
        "admin": {"role_id": "superadmin"},
        "ann": {"role_id": "share_user", "home_directory": ""},
    }
    monkeypatch.setattr("backend.users_db.get_user_by_username", lambda name, **k: accounts.get(name))
    monkeypatch.setattr(webdav_activity.config, "DATA_DIR", str(tmp_path))
    os.makedirs(tmp_path / "sftp", exist_ok=True)
    (tmp_path / "sftp" / "users.json").write_text(
        '[{"username": "cam", "shares": ["docs"]}, {"username": "dee", "shares": ["docs", "photos"]},'
        ' {"username": "eve", "shares": []}, {"username": "off", "enabled": false, "shares": ["docs"]}]'
    )
    return accounts


def test_webdav_paths_land_where_the_auth_proxy_puts_each_account(people):
    pool = webdav_activity.config.POOL_PATH
    assert webdav_activity.served("admin", "docs/a.txt") == os.path.join(pool, "docs", "a.txt")
    assert webdav_activity.served("ann", "a.txt") == os.path.join(pool, "homes", "ann", "a.txt")
    assert webdav_activity.served("cam", "/x/y.txt") == os.path.join(pool, "docs", "x", "y.txt")
    assert webdav_activity.served("dee", "photos/p.jpg") == os.path.join(pool, "photos", "p.jpg")
    assert webdav_activity.served("dee", "music/m.mp3") == ""  # not one of its folders
    assert webdav_activity.served("eve", "e.txt") == os.path.join(places.homes_root(), "eve", "e.txt")
    assert webdav_activity.served("nobody", "a") == "" and webdav_activity.served("admin", "../etc") == ""
    assert webdav_activity.served("off", "a") == ""  # a switched-off account is looked up in the users


def test_webdav_changes_become_entries(people):
    turn_on()
    pool = webdav_activity.config.POOL_PATH
    d = os.path.join(pool, "docs")
    share_activity.put("docs", d, True, True, [])
    ua = "Cyberduck/9.1 (Mac OS X/15.1)"
    assert webdav_activity.changed("PUT", "admin", "192.0.2.8", "docs/new.txt", status=201, agent=ua)
    assert webdav_activity.changed("PUT", "admin", "192.0.2.8", "docs/old.txt", status=204, agent=ua)
    assert webdav_activity.changed("MKCOL", "admin", "192.0.2.8", "docs/Folder", status=201)
    assert webdav_activity.changed("MOVE", "admin", "192.0.2.8", "docs/a.txt", "docs/b.txt", status=201)
    assert webdav_activity.changed("MOVE", "admin", "192.0.2.8", "docs/c.txt", "docs/Folder/c.txt", status=201)
    assert webdav_activity.changed("COPY", "admin", "192.0.2.8", "docs/c.txt", "docs/Folder/d.txt", status=201)
    assert webdav_activity.changed("GET", "admin", "192.0.2.8", "docs/film.mkv", status=200)
    info = {"folder": True, "items": 12, "complete": True}
    assert webdav_activity.changed("DELETE", "admin", "192.0.2.8", "docs/Old", status=204, info=info)
    assert webdav_activity.changed("PROPPATCH", "admin", "192.0.2.8", "docs/x") is False
    assert webdav_activity.changed("MOVE", "admin", "192.0.2.8", "docs/x", "../escape") is False
    assert webdav_activity.changed("PUT", "", "192.0.2.8", "docs/x") is False
    got = [(r["action"], r["path"], r["target"], r["detail"], r["items"]) for r in queued()]
    assert got == [
        ("create", f"{d}/new.txt", "", "", None),
        ("write", f"{d}/old.txt", "", "", None),
        ("mkdir", f"{d}/Folder", "", "", None),
        ("rename", f"{d}/a.txt", f"{d}/b.txt", "", None),
        ("move", f"{d}/c.txt", f"{d}/Folder", "", None),
        ("copy", f"{d}/c.txt", f"{d}/Folder", "new name: d.txt", None),
        ("read", f"{d}/film.mkv", "", "", None),
        ("delete_permanent", f"{d}/Old", "", "the folder and the 12 things in it", 12),
    ]
    assert queued()[0]["device"] == "Cyberduck" and queued()[0]["protocol"] == "webdav"


def test_folder_details():
    assert webdav_activity._folder_detail(None) == ("", None)
    assert webdav_activity._folder_detail({"folder": False}) == ("", None)
    assert webdav_activity._folder_detail({"folder": True, "items": 0}) == ("an empty folder", 0)
    assert webdav_activity._folder_detail({"folder": True, "items": 9, "complete": False})[0] == (
        "the folder and more than 9 things in it"
    )


def test_a_deleted_folder_is_counted_first_within_limits(people, tmp_path, monkeypatch):
    root = tmp_path / "pool"
    (root / "docs" / "Old" / "sub").mkdir(parents=True)
    for i in range(3):
        (root / "docs" / "Old" / f"f{i}").write_text("x")
    (root / "docs" / "Old" / "sub" / "g").write_text("x")
    monkeypatch.setattr(webdav_activity.config, "POOL_PATH", str(root))
    share_activity.put("docs", str(root / "docs"), True, False, [])
    assert webdav_activity.before("DELETE", "admin", "docs/Old") == {"folder": True, "items": 5, "complete": True}
    assert webdav_activity.before("DELETE", "admin", "docs/Old/f0") == {"folder": False}
    assert webdav_activity.before("PUT", "admin", "docs/Old") is None
    assert webdav_activity.before("DELETE", "admin", "elsewhere/x") is None
    assert webdav_activity.count_inside(str(root / "docs" / "Old"), limit=2) == (2, False)


def test_nothing_is_counted_or_queued_while_nothing_is_on(people):
    assert webdav_activity.before("DELETE", "admin", "docs/Old") is None
    assert webdav_activity.changed("PUT", "admin", "192.0.2.8", "docs/new.txt", status=201) is False


@pytest.fixture
def rclone(monkeypatch):
    def answer(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            return httpx.Response(201)
        if request.method == "DELETE":
            return httpx.Response(404)
        return httpx.Response(207, content=b"<multistatus/>")

    monkeypatch.setattr(webdav_front, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(answer)))


def test_the_webdav_front_records_what_succeeded(rclone, monkeypatch):
    seen, asked = [], []
    monkeypatch.setattr(webdav_activity, "changed", lambda **k: seen.append(k))
    monkeypatch.setattr(webdav_activity, "before", lambda *a: asked.append(a) or {"folder": True, "items": 1})
    monkeypatch.setattr("backend.services.ip_block.is_blocked", lambda ip: False)
    client = TestClient(webdav_front.front_app(18084, webdav_engine.gate()), client=CLIENT)
    basic = {"authorization": "Basic " + base64.b64encode(b"ann:pw").decode(), "user-agent": "Cyberduck/9"}
    assert client.put("/docs/a.txt", content=b"hi", headers=basic).status_code == 201
    assert client.request("DELETE", "/docs/gone", headers=basic).status_code == 404  # failed: not recorded
    assert client.request("PROPFIND", "/docs/", headers=basic).status_code == 207  # not a change
    assert [(k["method"], k["user"], k["ip"], k["path"], k["status"], k["agent"]) for k in seen] == [
        ("PUT", "ann", CLIENT[0], "docs/a.txt", 201, "Cyberduck/9")
    ]
    assert asked == [("DELETE", "ann", "docs/gone")]


def test_a_failing_activity_log_never_fails_the_request(rclone, monkeypatch):
    def broken(**k):
        raise RuntimeError("database gone")

    gate = webdav_front.Gate(
        client_ip=lambda r: CLIENT[0], blocked=lambda ip: False, failed=lambda ip: None, observe=lambda *a, **k: None
    )
    gate.changed = broken
    gate.before = lambda *a: (_ for _ in ()).throw(RuntimeError("disk gone"))
    client = TestClient(webdav_front.front_app(18084, gate), client=CLIENT)
    assert client.put("/docs/a.txt", content=b"hi").status_code == 201
    assert client.request("DELETE", "/docs/a.txt").status_code == 404
