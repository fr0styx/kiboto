"""FEAT-13's encrypted folders, folded into "Encrypted shared folder": opening one with its recovery
key and changing its password (the door's crypt.mount_key and crypt.passwd, secrets on stdin only),
its key files hidden and kept from deletion over SMB and in Files, and a folder browsed in Kiboto
only by the people on its list, administrators included."""

import json
import os
import subprocess
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend import config, door, encrypted_places, fsutil
from backend.auth import AuthenticatedPrincipal
from backend.services import encrypted_folders as ef
from backend.services import encrypted_index as ei
from backend.services import host_door

KEY = "-".join(["0123abcd"] * 8)
PASSWORD = "correct horse battery staple"
NEW = "a brand new long password"


class FakeGocryptfs:
    """Answers like gocryptfs: -init, a mount with the password or (-masterkey=stdin) any key, and
    -passwd. Remembers every command line and what went in on stdin."""

    def __init__(self):
        self.mounted: set[str] = set()
        self.calls: list[tuple[list[str], str]] = []

    def run(self, args, stdin):
        self.calls.append((list(args), stdin))
        if "-init" in args:
            with open(os.path.join(args[-1], "gocryptfs.conf"), "w") as fh:
                fh.write(stdin)
            return 0, f"Your master key is:\n\n    {KEY}\n"
        if "-passwd" in args:
            conf = os.path.join(args[-1], "gocryptfs.conf")
            old, new = stdin.split("\n")
            with open(conf) as fh:
                if "-masterkey=stdin" not in args and fh.read() != old:
                    return 12, "Password incorrect."
            with open(conf, "w") as fh:
                fh.write(new)
            return 0, ""
        cipher, plain = args[-2], args[-1]
        if "-masterkey=stdin" not in args:
            with open(os.path.join(cipher, "gocryptfs.conf")) as fh:
                if fh.read() != stdin:
                    return 12, "Password incorrect."
        self.mounted.add(plain)
        return 0, ""

    def fusermount(self, cmd, **kw):
        self.mounted.discard(cmd[-1])
        return subprocess.CompletedProcess(cmd, 0, "", "")


@pytest.fixture
def box(tmp_path, monkeypatch):
    family = tmp_path / "Family"
    family.mkdir()
    monkeypatch.setattr(ei, "SETTINGS_FILE", str(tmp_path / "encrypted_folders.json"))
    monkeypatch.setattr(ei, "ROOT", str(tmp_path / "encrypted"))
    fake = FakeGocryptfs()
    monkeypatch.setattr(ef, "_run", fake.run)
    monkeypatch.setattr(ef, "_mounted", lambda: set(fake.mounted))
    monkeypatch.setattr("backend.proc.run_bounded", fake.fusermount)
    # gocryptfs takes any key: only reading the files tells; here the right key is KEY
    monkeypatch.setattr(ef, "_key_opens", lambda cipher, key: key == KEY)
    monkeypatch.setattr(ef, "_wrong", {})
    from backend.hardware import pal_storage

    shares = [SimpleNamespace(name="Family", mountpoint=str(family))]
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: SimpleNamespace(list_shares=lambda: shares))
    fake.family = family
    ef.create("Family", "Taxes", PASSWORD, owner="sam")
    ef.lock("Taxes")
    return fake


# --- opening with the recovery key, and a new password -------------------------------------------


def test_the_recovery_key_opens_a_folder_whose_password_is_forgotten(box):
    typed = KEY.upper().replace("-", " ")  # as written down
    assert ef.unlock_with_key("Taxes", typed) == {"name": "Taxes", "unlocked": True}
    args, stdin = box.calls[-1]
    assert "-masterkey=stdin" in args and stdin == KEY  # _run adds the line end
    assert not any(KEY in a or KEY.replace("-", "") in a for a, _ in box.calls for a in a)
    assert ef.is_unlocked("Taxes") or ef.plain_path("Taxes") in box.mounted


def test_a_wrong_recovery_key_counts_toward_the_guess_limit(box, monkeypatch):
    wrong = "-".join(["ffffffff"] * 8)
    for _ in range(ef.GUESS_LIMIT):
        with pytest.raises(ef.EncryptedFolderError, match="wrong"):
            ef.unlock_with_key("Taxes", wrong)
    with pytest.raises(ef.EncryptedFolderError, match="Too many"):
        ef.unlock_with_key("Taxes", KEY)
    for bad in ("", "0123", "x" * 64):
        with pytest.raises(ValueError):
            ef.unlock_with_key("Taxes", bad)
    with pytest.raises(KeyError):
        ef.unlock_with_key("Nope", KEY)


def test_the_password_changes_with_the_old_one_or_the_recovery_key(box):
    assert ef.change_password("Taxes", PASSWORD, NEW)["changed"]
    args, stdin = box.calls[-1]
    assert "-passwd" in args and "-masterkey=stdin" not in args and stdin == f"{PASSWORD}\n{NEW}"
    assert ef.unlock("Taxes", NEW)["unlocked"]
    ef.lock("Taxes")
    with pytest.raises(ef.EncryptedFolderError, match="wrong"):
        ef.change_password("Taxes", PASSWORD, "yet another long password")
    assert ef.change_password("Taxes", KEY, PASSWORD, with_key=True)["changed"]
    args, stdin = box.calls[-1]
    assert args[:3] == ["-q", "-passwd", "-masterkey=stdin"] and stdin == f"{KEY}\n{PASSWORD}"
    for args, _stdin in box.calls:
        assert not any(secret in a for secret in (PASSWORD, NEW, KEY) for a in args)


def test_a_new_password_is_checked_and_a_wrong_key_changes_nothing(box):
    with pytest.raises(ValueError, match="12"):
        ef.change_password("Taxes", PASSWORD, "short")
    before = len(box.calls)
    with pytest.raises(ef.EncryptedFolderError, match="recovery key is wrong"):
        ef.change_password("Taxes", "-".join(["ffffffff"] * 8), NEW, with_key=True)
    assert len(box.calls) == before  # gocryptfs was never asked: it would have taken the wrong key
    with pytest.raises(ValueError):
        ef.change_password("Taxes", "not a key", NEW, with_key=True)


def test_a_kept_password_for_the_start_follows_the_change(box):
    from backend import secret_box

    ef.set_unlock_at_start("Taxes", PASSWORD)
    ef.change_password("Taxes", PASSWORD, NEW)
    with open(ei.SETTINGS_FILE) as fh:
        kept = json.load(fh)["folders"]["Taxes"]["password"]
    assert secret_box.unseal(kept) == NEW


# --- checking a recovery key by reading -------------------------------------------------------------


def test_a_key_is_checked_by_reading_names_and_a_file(tmp_path, monkeypatch):
    cipher = tmp_path / "cipher"
    cipher.mkdir()
    (cipher / "gocryptfs.conf").write_text("{}")
    (cipher / "gocryptfs.diriv").write_bytes(b"x")
    with pytest.raises(ef.EncryptedFolderError, match="no files yet"):
        ef._key_opens(str(cipher), KEY)
    (cipher / "AbCdEf==").write_bytes(b"x")
    seen = []

    def run(args, stdin):
        seen.append((args, stdin))
        if stdin == KEY:  # the right key: names come out
            with open(os.path.join(args[-1], "return.pdf"), "w") as fh:
                fh.write("pdf")
        return 0, ""

    monkeypatch.setattr(ef, "_run", run)
    monkeypatch.setattr(ef, "_unmount_here", lambda path: [os.remove(os.path.join(path, n)) for n in os.listdir(path)])
    assert ef._key_opens(str(cipher), KEY) is True
    assert ef._key_opens(str(cipher), "-".join(["ffffffff"] * 8)) is False
    assert all("-ro" in a and "-masterkey=stdin" in a and KEY not in " ".join(a) for a, _ in seen)
    monkeypatch.setattr(ef, "_run", lambda args, stdin: (1, "bad"))
    assert ef._key_opens(str(cipher), KEY) is False


def test_reading_tells_a_wrong_key_by_a_file_it_cannot_read(tmp_path, monkeypatch):
    (tmp_path / "a.txt").write_text("x")
    assert ef._reads(str(tmp_path)) is True
    real_open = open

    def refused(path, *a, **k):
        if str(path).endswith("a.txt"):
            raise OSError(5, "Input/output error")
        return real_open(path, *a, **k)

    monkeypatch.setattr("builtins.open", refused)
    assert ef._reads(str(tmp_path)) is False
    assert ef._reads(str(tmp_path / "missing")) is False
    (tmp_path / "empty").mkdir()
    assert ef._reads(str(tmp_path / "empty")) is False


def test_the_tidy_key(monkeypatch):
    assert ef.tidy_key(KEY.upper()) == KEY
    assert ef.tidy_key(KEY.replace("-", "")) == KEY
    assert ef.tidy_key(" ".join(KEY.split("-"))) == KEY
    assert ef.tidy_key(KEY[:-1]) == "" and ef.tidy_key("") == ""


# --- the door's side ------------------------------------------------------------------------------


@pytest.fixture
def audit(tmp_path, monkeypatch):
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))
    return tmp_path / "door-audit.log"


@pytest.fixture
def store(tmp_path, monkeypatch):
    store = tmp_path / "storage"
    cipher = store / "photos" / ".kiboto-encrypted" / "fam"
    cipher.mkdir(parents=True)
    (cipher / "gocryptfs.conf").write_text("{}")
    monkeypatch.setattr(config, "POOL_PATH", str(store))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [])
    return store


def _key_op(c, p, key=KEY, ro=False):
    return host_door.handle(
        {"op": "crypt.mount_key", "args": {"cipher": c, "plain": p, "master_key": key, "read_only": ro}}, 0
    )


def _passwd_op(c, secret=PASSWORD, new=NEW, with_key=False):
    return host_door.handle(
        {"op": "crypt.passwd", "args": {"cipher": c, "secret": secret, "new_password": new, "with_key": with_key}}, 0
    )


def test_the_door_opens_with_a_key_only_onto_kibotos_place(audit, store, monkeypatch):
    cipher = str(store / "photos" / ".kiboto-encrypted" / "fam")
    mounted = []
    monkeypatch.setattr(
        ef, "_mount_key_here", lambda c, p, k, ro=False, others=False: mounted.append((c, p, k, others))
    )
    root = ef.ei.ROOT
    assert _key_op(cipher, f"{root}/fam", KEY.upper())["ok"]
    assert mounted == [(cipher, f"{root}/fam", KEY, True)]
    link = store / "photos" / "link"
    link.symlink_to(store / "photos" / ".kiboto-encrypted" / "fam")
    for c, p, k in (
        (cipher, "/etc/fam", KEY),
        (cipher, f"{root}/a/b", KEY),
        (cipher, f"{root}/../etc", KEY),
        ("/etc", f"{root}/fam", KEY),
        (str(store / "photos"), f"{root}/fam", KEY),
        (str(link), f"{root}/fam", KEY),
        (cipher, f"{root}/fam", "not a key"),
    ):
        assert _key_op(c, p, k)["ok"] is False, (c, p, k)
    assert len(mounted) == 1
    lines = [json.loads(x) for x in audit.read_text().splitlines()]
    assert [x["op"] for x in lines] == ["crypt.mount_key"] * 8
    assert KEY not in audit.read_text() and KEY.replace("-", "") not in audit.read_text()

    monkeypatch.setattr(
        ef, "_mount_key_here", lambda *a, **k: (_ for _ in ()).throw(ef.EncryptedFolderError(ef.WRONG_KEY))
    )
    reply = _key_op(cipher, f"{root}/fam")
    assert reply["ok"] is False and reply["kind"] == "runtime" and "wrong" in reply["error"]


def test_the_door_changes_a_password_only_for_an_encrypted_folder(audit, store, monkeypatch):
    cipher = str(store / "photos" / ".kiboto-encrypted" / "fam")
    done = []
    monkeypatch.setattr(ef, "_passwd_here", lambda c, s, n, k: done.append((c, s, n, k)))
    assert _passwd_op(cipher)["ok"] and _passwd_op(cipher, KEY.upper(), with_key=True)["ok"]
    assert done == [(cipher, PASSWORD, NEW, False), (cipher, KEY, NEW, True)]
    for c, s, n, k in (
        ("/etc", PASSWORD, NEW, False),
        (str(store / "photos"), PASSWORD, NEW, False),
        (cipher, PASSWORD, "short", False),
        (cipher, "not a key", NEW, True),
    ):
        assert _passwd_op(c, s, n, k)["ok"] is False, (c, s, n, k)
    assert len(done) == 2
    assert all(s not in audit.read_text() for s in (PASSWORD, NEW, KEY))
    # exact arguments: nothing more, nothing less, the right kinds
    assert host_door.handle({"op": "crypt.passwd", "args": {"cipher": cipher, "secret": PASSWORD}}, 0)["ok"] is False
    bad = {"cipher": cipher, "secret": PASSWORD, "new_password": NEW, "with_key": "yes"}
    assert host_door.handle({"op": "crypt.passwd", "args": bad}, 0)["ok"] is False


def test_once_kiboto_is_not_root_the_door_does_both(monkeypatch):
    calls = []
    monkeypatch.setattr(ef.os, "geteuid", lambda: 999)
    monkeypatch.setattr(door, "available", lambda sock=door.SOCK: True)
    monkeypatch.setattr(door, "call", lambda op, **a: calls.append((op, sorted(a))) or True)
    ef._mount_key("/c", "/mnt/encrypted/fam", KEY)
    ef._passwd("/c", PASSWORD, NEW, False)
    assert calls == [
        ("crypt.mount_key", ["cipher", "master_key", "plain", "read_only"]),
        ("crypt.passwd", ["cipher", "new_password", "secret", "with_key"]),
    ]

    def refused(op, **a):
        raise door.DoorError("That recovery key is wrong.", "runtime")

    monkeypatch.setattr(door, "call", refused)
    for fn, args in ((ef._mount_key, ("/c", "/p", KEY)), (ef._passwd, ("/c", KEY, NEW, True))):
        with pytest.raises(ef.EncryptedFolderError, match="wrong"):
            fn(*args)


def test_here_the_key_is_checked_before_it_is_used(tmp_path, monkeypatch):
    runs = []
    monkeypatch.setattr(ef, "_run", lambda args, stdin: runs.append(args) or (0, ""))
    monkeypatch.setattr(ef, "_key_opens", lambda c, k: False)
    with pytest.raises(ef.EncryptedFolderError, match="wrong"):
        ef._mount_key_here("/c", str(tmp_path / "p"), KEY)
    with pytest.raises(ef.EncryptedFolderError, match="wrong"):
        ef._passwd_here("/c", KEY, NEW, True)
    assert runs == []
    monkeypatch.setattr(ef, "_key_opens", lambda c, k: True)
    monkeypatch.setattr(ef, "_run", lambda args, stdin: runs.append(args) or (1, "no"))
    with pytest.raises(ef.EncryptedFolderError, match="couldn't be opened"):
        ef._mount_key_here("/c", str(tmp_path / "p"), KEY, read_only=True, others=True)
    assert runs[-1] == ["-q", "-masterkey=stdin", "-ro", "-allow_other", "/c", str(tmp_path / "p")]
    with pytest.raises(ef.EncryptedFolderError, match="couldn't be changed"):
        ef._passwd_here("/c", PASSWORD, NEW, False)


# --- the API -------------------------------------------------------------------------------------


def _security(event):
    from backend.users_db import users_db_session

    with users_db_session(None, readonly=True) as conn:
        rows = conn.execute("SELECT * FROM security_audit_log WHERE event_type = ?", ("encrypted." + event,))
        return [dict(r) for r in rows.fetchall()]


def test_the_api_opens_with_the_key_and_changes_the_password(client, auth_headers, box):
    base = "/api/encrypted-folders/Taxes"
    before = {e: len(_security(e)) for e in ("recovery_open", "password_changed", "people_changed")}
    wrong = client.post(f"{base}/unlock-with-key", headers=auth_headers, json={"recovery_key": "f" * 64})
    assert wrong.status_code == 403 and wrong.json()["error"] == "wrong_password"
    ok = client.post(f"{base}/unlock-with-key", headers=auth_headers, json={"recovery_key": KEY})
    assert ok.status_code == 200 and ok.json()["unlocked"] is True
    assert len(_security("recovery_open")) == before["recovery_open"] + 1
    short = client.put(f"{base}/password", headers=auth_headers, json={"secret": PASSWORD, "new_password": "x"})
    assert short.status_code == 400
    changed = client.put(f"{base}/password", headers=auth_headers, json={"secret": PASSWORD, "new_password": NEW})
    assert changed.status_code == 200
    by_key = client.put(
        f"{base}/password", headers=auth_headers, json={"secret": KEY, "new_password": PASSWORD, "with_key": True}
    )
    assert by_key.status_code == 200
    logged = _security("password_changed")
    assert len(logged) == before["password_changed"] + 2 and all(
        PASSWORD not in json.dumps(r) and KEY not in json.dumps(r) for r in logged
    )
    gone = client.post("/api/encrypted-folders/Nope/unlock-with-key", headers=auth_headers, json={"recovery_key": KEY})
    assert gone.status_code == 404
    people = client.put(f"{base}/people", headers=auth_headers, json={"people": ["admin"]})
    assert people.status_code == 200 and len(_security("people_changed")) == before["people_changed"] + 1


def test_only_administrators_may_use_the_key_or_change_the_password(client, box, monkeypatch):
    monkeypatch.setattr(
        "backend.auth.get_current_session",
        lambda tok: {"user_id": "u_sam", "username": "sam", "role_id": "share_user", "scopes": ["shares:user_write"]},
    )
    headers = {"Authorization": "Bearer x"}
    base = "/api/encrypted-folders/Taxes"
    assert client.post(f"{base}/unlock-with-key", headers=headers, json={"recovery_key": KEY}).status_code == 403
    r = client.put(f"{base}/password", headers=headers, json={"secret": PASSWORD, "new_password": NEW})
    assert r.status_code == 403


# --- the key folder: hidden over SMB, kept in Files -------------------------------------------------


def test_samba_hides_the_key_folder_and_never_deletes_it(tmp_path, monkeypatch):
    from backend.services import samba_engine
    from backend.services.samba_engine import SambaShareConfig

    pool = tmp_path / "pool"
    (pool / "media").mkdir(parents=True)
    monkeypatch.setattr(config, "POOL_PATH", str(pool))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(pool)])
    monkeypatch.setattr(samba_engine, "SAMBA_CONF_FILE", str(tmp_path / "smb.conf"))
    engine = samba_engine.SambaEngine.__new__(samba_engine.SambaEngine)
    engine._shares = {"media": SambaShareConfig(name="media", path=str(pool / "media"))}
    section = engine.generate_and_save_conf().split("[media]", 1)[1]
    assert "veto files = /.kiboto-encrypted/" in section and "delete veto files = no" in section
    assert samba_engine.shares_veto_names(str(pool / "media"))[-len(fsutil.ENCRYPTED_HIDDEN_NAMES) :] == list(
        fsutil.ENCRYPTED_HIDDEN_NAMES
    )


def test_files_never_deletes_or_renames_the_key_folder(client, monkeypatch, tmp_path):
    from backend.api.files import operations

    share = os.path.join(config.POOL_PATH, "sf_fenc1")
    keys = os.path.join(share, fsutil.ENCRYPTED_HIDDEN, "Taxes")
    os.makedirs(keys, exist_ok=True)
    with open(os.path.join(keys, "gocryptfs.conf"), "w") as fh:
        fh.write("{}")
    monkeypatch.setattr(operations, "check_user_path_access", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        "backend.auth.get_current_session",
        lambda tok: {"user_id": "u_sam", "username": "sam", "role_id": "share_user", "scopes": ["shares:user_write"]},
    )
    headers = {"Authorization": "Bearer x"}
    try:
        hidden = os.path.join(share, fsutil.ENCRYPTED_HIDDEN)
        for path in (hidden, keys, os.path.join(keys, "gocryptfs.conf"), share):
            r = client.post("/api/fs/delete", json={"path": path}, headers=headers)
            assert r.status_code in (400, 403, 404), (path, r.text)
            r = client.post("/api/fs/rename", json={"path": path, "new_name": "x"}, headers=headers)
            assert r.status_code in (400, 403, 404), (path, r.text)
        r = client.post("/api/fs/delete", json={"path": share}, headers=headers)
        assert "holds the files of encrypted folders" in r.text
        assert os.path.isfile(os.path.join(keys, "gocryptfs.conf"))
    finally:
        import shutil

        shutil.rmtree(share, ignore_errors=True)


def test_rclone_serves_never_show_the_open_folders():
    flags = fsutil.protected_rclone_excludes(os.path.dirname(fsutil.ENCRYPTED_ROOT))
    name = os.path.basename(fsutil.ENCRYPTED_ROOT)
    assert f"/{name}/**" in flags and f"/{name}" in flags
    assert "**/.kiboto-encrypted/**" in flags


# --- decision 4: only the people on the list browse it, administrators too ------------------------


@pytest.fixture
def listed(tmp_path, monkeypatch):
    """Taxes open below the encrypted root, its list naming only sam; and a shared folder encrypted as
    a whole whose list names only kim."""
    base = os.path.realpath(tmp_path)
    root = os.path.join(base, "encrypted")
    monkeypatch.setattr(fsutil, "ENCRYPTED_ROOT", root)
    monkeypatch.setattr(ei, "ROOT", root)
    monkeypatch.setattr(ei, "SETTINGS_FILE", os.path.join(base, "encrypted_folders.json"))
    monkeypatch.setattr(encrypted_places, "PLACES_FILE", os.path.join(base, "places.json"))
    fsutil.atomic_write_json(ei.SETTINGS_FILE, {"folders": {"Taxes": {"share": "Family", "people": ["sam"]}}})
    secret = os.path.join(base, "pool", "Secret")
    os.makedirs(os.path.join(root, "Taxes"))
    os.makedirs(secret)
    encrypted_places.register(secret, "zfs", "secret-1", ["kim"])
    return {"taxes": os.path.join(root, "Taxes"), "secret": secret}


def _admin(name):
    return AuthenticatedPrincipal({"username": name, "role_id": "superadmin", "scopes": ["*"]})


def test_an_administrator_not_on_the_list_does_not_browse_it(listed):
    from backend.services.path_access import check_user_path_access

    for path, owner in ((listed["taxes"], "sam"), (listed["secret"], "kim")):
        inside = os.path.join(path, "2021", "return.pdf")
        with pytest.raises(HTTPException) as e:
            check_user_path_access(inside, _admin("admin"))
        assert e.value.status_code == 403
        with pytest.raises(HTTPException):
            check_user_path_access(path, _admin("admin"), allow_list=True)
        check_user_path_access(inside, _admin(owner.upper()))  # on the list, any case
    check_user_path_access(os.path.dirname(listed["taxes"]), _admin("admin"), allow_list=True)  # the names


def test_a_folder_without_a_list_is_browsed_as_its_share_is(listed):
    from backend.services import encrypted_access

    fsutil.atomic_write_json(ei.SETTINGS_FILE, {"folders": {"Taxes": {"share": "Family"}}})
    encrypted_places.set_people(listed["secret"], None)
    assert encrypted_access.may_browse("admin", os.path.join(listed["taxes"], "a"))
    assert encrypted_access.may_browse("admin", os.path.join(listed["secret"], "a"), resolve=False)
    assert encrypted_access.may_browse("anyone", "/mnt/user/Family/a.txt")
    encrypted_access.refuse_unlisted(_admin("admin"), "")  # nothing asked, nothing refused


def test_a_place_registered_under_another_name_keeps_its_list(listed, tmp_path):
    from backend.services import encrypted_access

    link = os.path.join(os.path.realpath(tmp_path), "alias")
    os.symlink(listed["secret"], link)
    encrypted_places.unregister(listed["secret"])
    encrypted_places.register(link, "zfs", "secret-1", ["kim"])
    assert not encrypted_access.may_browse("admin", os.path.join(listed["secret"], "a"))
    assert encrypted_access.may_browse("kim", os.path.join(listed["secret"], "a"))


def test_the_webdav_page_shows_an_administrator_nothing_inside_either(client, listed, monkeypatch):
    from backend.api import webdav

    pool = os.path.dirname(listed["secret"])
    with open(os.path.join(listed["secret"], "plan.txt"), "w") as fh:
        fh.write("x")
    monkeypatch.setattr(
        webdav,
        "get_webdav_engine",
        lambda: SimpleNamespace(load_config=lambda: {"enabled": True, "root_path": pool}),
    )
    monkeypatch.setattr(webdav, "_is_webdav_client", lambda request: False)
    who = {"username": "admin", "is_admin": True, "home_directory": ""}
    monkeypatch.setattr(webdav, "_get_webdav_portal_user", lambda request, cfg: who)
    assert client.get("/webdav/Secret/plan.txt").status_code == 404
    assert client.get("/webdav/Secret").status_code == 404
    who["username"] = "kim"
    assert client.get("/webdav/Secret/plan.txt").status_code == 200
