"""The second VM trial of a whole-box restore on Kiboto OS:

1. the off-site restore took today's snapshot under the copy's data key, which could not open this
   machine's AI databases ("file is not a database"), and left the half-made snapshot behind;
2. after it, Kiboto stopped at every start on the search index encrypted with the key replaced;
3. "Settings restore not applied" was made before the event list was read at start, and lost;
4. a restore put another machine's door audit log in place of root's, which the door then removed;
5. the web process made Samba's private folder at its first start, as its own;
6. two restores at once staged into the same folder.
"""

import io
import json
import os
import sqlite3
import zipfile
from contextlib import contextmanager

import pytest

from backend import config, machine_key, runtime, state
from backend.services import backup_engine, box_restore, data_snapshot, pool_copy, restore_permit
from backend.services import offsite_backup as ob

RECOVERY = "ABCD-EFGH-JKLM-NPQR-STUV-WXYZ"  # gitleaks:allow (a made-up recovery key)
DATA_KEY = "d" * 64


@pytest.fixture
def data(tmp_path, monkeypatch):
    folder = tmp_path / "data"
    folder.mkdir()
    for module in (backup_engine, box_restore, pool_copy):
        monkeypatch.setattr(module, "DATA_DIR", str(folder))
    monkeypatch.setattr(config, "DATA_DIR", str(folder))
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    return folder


# --- 1. today's snapshot first, under this machine's key; nothing half made is left ------------------
@pytest.fixture
def offsite(data, monkeypatch, tmp_path):
    folder = "/var/lib/kiboto/backups/offsite-settings/r1"
    seen = {"order": [], "keyed": [], "adopt": []}

    def run_restic(repo, args, timeout=0):
        target = os.path.join(args[args.index("--target") + 1], folder.lstrip("/"))
        os.makedirs(target)
        with open(os.path.join(target, ob.SETTINGS_FILE), "wb") as f:
            f.write(b"KIBAK the settings")
        if seen.get("box") is not None:
            with open(os.path.join(target, "data-key.recovery"), "w", encoding="utf-8") as f:
                json.dump(seen["box"], f)
        return ""

    @contextmanager
    def keyed(text):
        seen["keyed"].append(text)
        try:
            yield
        finally:
            seen["keyed"].pop()

    def snapshot(data_dir, label="", extra=None, **_kw):
        seen["order"].append(("snapshot", list(seen["keyed"])))
        return "/snap/pre-restore"

    def restore_archive(f, passphrase="", snapshot=True, staged=False, replace=False):
        seen["order"].append(("staged", list(seen["keyed"]), snapshot))
        return {"restored": 4, "staged": True}

    from backend import db_crypto
    from backend.services import box_restore_apps

    monkeypatch.setattr(ob, "get_repo", lambda rid: {"id": rid, "location": "/mnt/usb/r"})
    monkeypatch.setattr(ob, "settings_copies", lambda rid: [{"id": "abcd1234", "time": 5.0, "paths": [folder]}])
    monkeypatch.setattr(ob, "run_restic", run_restic)
    monkeypatch.setattr(ob, "recovery_key", lambda rid: "repo-passphrase")
    monkeypatch.setattr(machine_key, "active", lambda: True)
    monkeypatch.setattr(machine_key, "_stretched", lambda key, salt: (key.encode() + salt + b"0" * 32)[:32])
    monkeypatch.setattr(
        machine_key, "adopt", lambda key, wrapped, do=None, user_id="", password="": seen["adopt"].append(key)
    )
    monkeypatch.setattr(db_crypto, "key_for_this_thread", keyed)
    monkeypatch.setattr(data_snapshot, "take_snapshot", snapshot)
    monkeypatch.setattr(backup_engine, "restore_backup_archive", restore_archive)
    monkeypatch.setattr(box_restore_apps, "begin", lambda *a: None)
    monkeypatch.setattr(box_restore, "restart_to_apply", lambda: {"restarting": False})
    seen["box"] = machine_key.wrap(DATA_KEY, RECOVERY)
    return seen


def test_todays_snapshot_is_taken_under_this_machines_key_before_the_copy_is_staged(offsite):
    box_restore.restore_settings("r1", recovery_key=RECOVERY, user_id="u1")
    assert offsite["order"] == [("snapshot", []), ("staged", [DATA_KEY], False)]


def test_a_snapshot_that_fails_stages_nothing(offsite, monkeypatch):
    def fails(*a, **_kw):
        raise sqlite3.DatabaseError("file is not a database")

    monkeypatch.setattr(data_snapshot, "take_snapshot", fails)
    with pytest.raises(ValueError, match="Could not save the current data before restoring"):
        box_restore.restore_settings("r1", recovery_key=RECOVERY)
    assert offsite["order"] == [] and offsite["adopt"] == []


def test_a_snapshot_that_fails_half_way_leaves_no_folder(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "identity.json").write_text("{}")
    (data / "ai_conversations.db").write_text("encrypted with another key")

    def unreadable(src, dst):
        raise sqlite3.DatabaseError("file is not a database")

    monkeypatch.setattr(data_snapshot, "_copy_db", unreadable)
    root = tmp_path / "snaps"
    with pytest.raises(sqlite3.DatabaseError):
        data_snapshot.take_snapshot(str(data), label="pre-restore", root=str(root))
    assert os.listdir(root) == []


# --- 2. the index under the replaced key is dropped, and never stops the start ----------------------
def test_the_data_key_taken_marks_the_index_to_be_dropped_at_the_next_start(offsite, data):
    (data / (pool_copy.ADOPT_FLAG + pool_copy.STARTED)).write_text("an earlier restore's")
    box_restore.restore_settings("r1", recovery_key=RECOVERY, user_id="u1")
    assert (data / pool_copy.ADOPT_FLAG).exists() and not (data / (pool_copy.ADOPT_FLAG + pool_copy.STARTED)).exists()
    (data / "rag_index.db").write_text("under the old key")
    assert pool_copy.drop_index_after_restore(str(data)) is True and not (data / "rag_index.db").exists()


def test_settings_without_a_data_key_leave_the_index_alone(offsite, data):
    offsite["box"] = None
    box_restore.restore_settings("r1")
    assert not (data / pool_copy.ADOPT_FLAG).exists()


def test_a_search_index_that_cannot_be_opened_is_built_again_instead_of_stopping_the_start(tmp_path):
    from backend import db_schema

    (tmp_path / "rag_index.db").write_bytes(b"\x9a" * 4096)  # what a key that is gone looks like
    (tmp_path / "rag_index.db-wal").write_bytes(b"x")
    db_schema.stamp_versions(str(tmp_path))
    left = sorted(os.listdir(tmp_path))
    assert "rag_index.db" not in left and "rag_index.db-wal" not in left
    assert any(n.startswith("rag_index.db.unreadable-") for n in left)


# --- 3. an entry made before the list is read at start is kept --------------------------------------
def test_an_entry_made_before_the_event_list_is_read_is_kept_and_stored(monkeypatch):
    from backend import event_store

    state.clear_events()
    state.add_event("info", "Before the restart", "an old entry")
    stored = event_store.last_id()
    # the next start: the list in memory is new, and the restore that failed is said before it is read
    monkeypatch.setattr(state.Z_STATE, "event_log", [])
    monkeypatch.setattr(state, "_event_next_id", 1)
    real_soon = state._persist_events_soon
    monkeypatch.setattr(state, "_persist_events_soon", lambda wait=0: None)
    state.add_event("error", "Settings restore not applied", "samba/x could not be put in place")
    monkeypatch.setattr(state, "_persist_events_soon", real_soon)
    state._load_events()
    state.flush_events()
    titles = {e["title"]: e["id"] for e in state.events_snapshot()}
    assert set(titles) == {"Before the restart", "Settings restore not applied"}
    assert titles["Settings restore not applied"] > stored
    assert {e["title"] for e in event_store.newest(10)} == set(titles)
    state.clear_events()


# --- 4. this machine's logs are never in a backup and never put back -----------------------------------
@pytest.mark.parametrize(
    "rel,wanted",
    [
        ("door-audit.log", False),
        ("door-audit.log.1", False),
        ("docker-proxy-audit.log", False),
        (os.path.join("logs", "kiboto.log"), False),
        (os.path.join("logs", "kiboto.log.2"), False),
        ("identity.json", True),
        (os.path.join("apps", "notes", "logs", "settings.json"), True),
    ],
)
def test_logs_are_left_out_of_a_settings_backup(rel, wanted):
    assert backup_engine._wanted(rel, 100) is wanted


def test_a_backup_from_before_puts_no_log_back(data, monkeypatch):
    from backend import state as st

    monkeypatch.setattr(st, "add_event", lambda *a, **_kw: None)
    (data / "door-audit.log").write_text("root's own lines\n")
    staged = data / backup_engine.STAGED_RESTORE_DIR
    (staged / "logs").mkdir(parents=True)
    for rel, text in {
        "door-audit.log": "the other machine's\n",
        "logs/kiboto.log": "theirs",
        "identity.json": "{}",
    }.items():
        (staged / rel).write_text(text)
    (staged / backup_engine.STAGED_MANIFEST).write_text(
        json.dumps(["door-audit.log", "logs/kiboto.log", "identity.json"])
    )
    assert backup_engine.apply_staged_restore(str(data)) == ["identity.json"]
    assert (data / "door-audit.log").read_text() == "root's own lines\n" and not (data / "logs").exists()


# --- 5. the web process never makes Samba's private folder ----------------------------------------------
@pytest.mark.parametrize("without_root", [True, False])
def test_samba_s_private_folder_is_made_only_by_root(tmp_path, monkeypatch, without_root):
    from backend.services import samba_engine, samba_host

    samba = tmp_path / "samba"
    monkeypatch.setattr(samba_engine, "SAMBA_DIR", str(samba))
    monkeypatch.setattr(samba_engine.SambaEngine, "_load_shares", lambda self: None)
    monkeypatch.setattr(samba_engine.SambaEngine, "_ensure_default_conf", lambda self: None)
    monkeypatch.setattr(samba_engine.SambaEngine, "can_run_sidecar", lambda self: (True, ""))
    monkeypatch.setattr(samba_host, "active", lambda: False)
    monkeypatch.setattr(runtime, "without_root", lambda: without_root)
    samba_engine.SambaEngine()
    private = samba / "private"
    assert private.is_dir() is (not without_root)
    if not without_root:
        assert oct(private.stat().st_mode & 0o777) == "0o700"


# --- 6. one settings restore at a time ------------------------------------------------------------------
def _archive() -> io.BytesIO:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("identity.json", json.dumps({"server_name": "Attic"}))
    buf.seek(0)
    return buf


def test_a_second_restore_while_one_is_checked_or_waits_is_refused(data):
    release = backup_engine.claim_restore()
    with pytest.raises(backup_engine.RestoreBusy):
        backup_engine.claim_restore()
    release()
    backup_engine.restore_backup_archive(_archive(), snapshot=False, staged=True)
    with pytest.raises(backup_engine.RestoreBusy):  # one waits for the next start
        backup_engine.claim_restore()
    with pytest.raises(backup_engine.RestoreBusy):  # and the staging itself never writes into it
        backup_engine.restore_backup_archive(_archive(), snapshot=False, staged=True)
    staged = data / backup_engine.STAGED_RESTORE_DIR
    assert json.loads((staged / backup_engine.STAGED_MANIFEST).read_text()) == ["identity.json"]
    backup_engine.restore_backup_archive(_archive(), snapshot=False, staged=True, replace=True)  # a takeover's copy
    backup_engine.discard_staged_restore(str(data))
    backup_engine.claim_restore()()


def test_a_staging_that_fails_leaves_nothing_half_staged(data, monkeypatch):
    def full(path, value, **_kw):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(backup_engine, "atomic_write_json", full)
    with pytest.raises(OSError):
        backup_engine.restore_backup_archive(_archive(), snapshot=False, staged=True)
    assert not (data / backup_engine.STAGED_RESTORE_DIR).exists()


def test_the_routes_answer_409_and_leave_the_first_restores_permit(data, monkeypatch, client, auth_headers):
    from backend.api import backup as backup_api

    dropped = []
    monkeypatch.setattr(restore_permit, "drop", lambda: dropped.append(1))
    monkeypatch.setattr(restore_permit, "asked", lambda *a: pytest.fail("asked for a password"))
    monkeypatch.setattr(box_restore, "restore_settings", lambda *a, **_kw: pytest.fail("staged twice"))
    monkeypatch.setattr(backup_api, "_safe_restore_archive", lambda *a, **_kw: pytest.fail("staged twice"))
    release = backup_engine.claim_restore()  # the first restore is being checked
    try:
        r = client.post("/api/offsite/repos/r1/restore-settings", json={"snapshot": "latest"}, headers=auth_headers)
        assert r.status_code == 409 and r.json()["error"] == "restore_busy"
        up = client.post("/api/system/restore", content=b"zip", headers=auth_headers)
        assert up.status_code == 409 and up.json()["error"] == "restore_busy"
    finally:
        release()
    (data / backup_engine.STAGED_RESTORE_DIR).mkdir()  # one waits for the next start
    up = client.post("/api/system/restore", content=b"zip", headers=auth_headers)
    assert up.status_code == 409 and up.json()["error"] == "restore_busy" and dropped == []


# --- this machine's marks and set-aside indexes stay out of backups and restores -----------------------
SET_ASIDE = [
    "rag_index.db.unreadable-1796000000",
    "rag_index.db.unreadable-1796000000-wal",
    "rag_index.db.unreadable-1796000000-shm",
    "rag_index.db.newer-v9-1796000000",
    pool_copy.ADOPT_FLAG,
    pool_copy.ADOPT_FLAG + pool_copy.STARTED,
]


@pytest.mark.parametrize("name", SET_ASIDE)
def test_restore_marks_and_set_aside_indexes_are_left_out_of_a_backup(name):
    assert backup_engine._wanted(name, 100) is False
    assert backup_engine._wanted("rag_settings.json", 100) is True  # what only looks alike stays in


def test_a_backup_from_before_puts_no_mark_or_set_aside_index_back(data, monkeypatch):
    from backend import state as st

    monkeypatch.setattr(st, "add_event", lambda *a, **_kw: None)
    staged = data / backup_engine.STAGED_RESTORE_DIR
    staged.mkdir()
    for name in [*SET_ASIDE, "identity.json"]:
        (staged / name).write_text("theirs")
    (staged / backup_engine.STAGED_MANIFEST).write_text(json.dumps([*SET_ASIDE, "identity.json"]))
    assert backup_engine.apply_staged_restore(str(data)) == ["identity.json"]
    assert sorted(os.listdir(data)) == ["identity.json"]
