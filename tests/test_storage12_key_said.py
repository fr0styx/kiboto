"""STORAGE-12 (c): at start, a stored key that does not open its pool is said plainly: in the boot
unit's lines, in Kiboto's log and activity, and as a notification, once per start of the machine."""

import json
import os

import pytest

from backend.hardware.pal import pool_encryption, pool_luks
from backend.services import pools_at_boot, shared_keys


def _stored(monkeypatch, tmp_path):
    keys = tmp_path / "keys"
    keys.mkdir()
    (keys / "tank.cred").write_text("sealed")
    monkeypatch.setattr(pool_encryption, "KEY_DIR", str(keys))
    monkeypatch.setattr(pool_encryption, "unseal_key", lambda pool_id, do=None: "OLDD-OLDD-OLDD-OLDD-OLDD-OLDD")
    monkeypatch.setattr(pool_encryption, "_luks_row", lambda pool_id: None)


def test_a_zfs_pool_whose_stored_key_is_old_says_so(monkeypatch, tmp_path):
    _stored(monkeypatch, tmp_path)

    def do(cmd, feed=None, **_kw):
        if cmd[:2] == ["zfs", "get"]:
            return 0, "aes-256-gcm\nunavailable", ""
        if cmd[:2] == ["zfs", "load-key"]:
            return 255, "", "Key load error: Incorrect key provided for 'tank'."
        return 0, "", ""

    assert pool_encryption.unlock_at_boot("tank", do=do) == pool_encryption.STORED_KEY_REFUSED
    assert "recovery key" in pool_encryption.STORED_KEY_REFUSED


def test_a_luks_pool_whose_stored_key_is_old_says_so(monkeypatch, tmp_path):
    _stored(monkeypatch, tmp_path)
    row = {"name": "tank", "luks": True, "fs_type": "btrfs", "mountpoint": str(tmp_path / "m")}
    monkeypatch.setattr(pool_encryption, "_luks_row", lambda pool_id: row)
    monkeypatch.setattr(pool_luks, "is_open", lambda r: False)

    def refuse(r, key, do):
        raise ValueError("That recovery key did not unlock this pool.")

    monkeypatch.setattr(pool_luks, "open_all", refuse)
    assert pool_encryption.unlock_at_boot("tank", do=lambda *a, **kw: (0, "", "")) == pool_encryption.STORED_KEY_REFUSED


def test_other_failures_keep_their_own_words(monkeypatch, tmp_path):
    _stored(monkeypatch, tmp_path)

    def do(cmd, feed=None, **_kw):
        if cmd[:2] == ["zfs", "get"]:
            return 0, "aes-256-gcm\nunavailable", ""
        return 1, "", "pool I/O is currently suspended"

    said = pool_encryption.unlock_at_boot("tank", do=do)
    assert "suspended" in said and said != pool_encryption.STORED_KEY_REFUSED
    assert issubclass(pool_encryption.KeyRefused, ValueError)  # every caller that caught ValueError still does


# --- the boot unit's lines and its note ---------------------------------------------------------
def test_the_boot_unit_notes_only_the_refused_keys(monkeypatch, tmp_path):
    monkeypatch.setattr("backend.config.DATA_DIR", str(tmp_path))
    pools_at_boot._note_refused(
        {"tank": pool_encryption.STORED_KEY_REFUSED, "ok": "", "off": pool_encryption.AUTO_UNLOCK_OFF}
    )
    note = json.loads((tmp_path / "storage" / shared_keys.REFUSED_NOTE).read_text())
    assert note["refused"] == {"tank": pool_encryption.STORED_KEY_REFUSED} and note["at"] > 0
    pools_at_boot._note_refused({"tank": ""})  # the next start opened it: the note says nothing more
    assert json.loads((tmp_path / "storage" / shared_keys.REFUSED_NOTE).read_text())["refused"] == {}


def test_nothing_is_written_when_nothing_was_refused_and_no_note_is_there(tmp_path):
    shared_keys.note_refused(str(tmp_path), {}, 1.0)
    assert not (tmp_path / "storage").exists()


# --- the note reaches the web process, which runs as its own user -------------------------------
WEB_IDS = (4242, 4343)  # made-up ids of the web process's user (no lookup of a real account)


def test_root_hands_the_note_to_the_data_folders_owner(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(shared_keys, "_euid", lambda: 0)
    monkeypatch.setattr(shared_keys, "_data_owner", lambda data_dir: WEB_IDS if data_dir == str(tmp_path) else None)
    monkeypatch.setattr(shared_keys.os, "chown", lambda path, uid, gid, **kw: calls.append((path, uid, gid, kw)))
    shared_keys.note_refused(str(tmp_path), {"tank": pool_encryption.STORED_KEY_REFUSED}, 5.0)
    folder = str(tmp_path / "storage")
    note = str(tmp_path / "storage" / shared_keys.REFUSED_NOTE)
    mine = [c for c in calls if c[0] in (folder, note)]
    assert mine == [(p, *WEB_IDS, {"follow_symlinks": False}) for p in (folder, note)]
    assert (tmp_path / "storage" / shared_keys.REFUSED_NOTE).stat().st_mode & 0o777 == 0o600  # owner only


def test_the_web_user_reads_the_note_root_wrote(monkeypatch, tmp_path):
    """Root at boot writes it; the test process stands for the web user and owns the data folder."""
    me = (os.getuid(), os.getgid())
    monkeypatch.setattr(shared_keys, "_euid", lambda: 0)
    monkeypatch.setattr(shared_keys, "_data_owner", lambda data_dir: me)
    monkeypatch.setattr("backend.state.add_event", lambda *a, **kw: None)
    monkeypatch.setattr("backend.services.notifications.send_notification", lambda *a, **kw: None)
    shared_keys.note_refused(str(tmp_path), {"tank": pool_encryption.STORED_KEY_REFUSED}, 6.0)
    st = (tmp_path / "storage" / shared_keys.REFUSED_NOTE).stat()
    assert (st.st_uid, st.st_gid) == me and st.st_mode & 0o777 == 0o600
    assert shared_keys.report_refused(str(tmp_path)) == ["tank"]


def test_the_note_stays_put_unless_root_writes_it_for_another_owner(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(shared_keys.os, "chown", lambda *a, **kw: calls.append(a))
    monkeypatch.setattr(shared_keys, "_euid", lambda: 1000)  # the web process itself: nothing to hand over
    monkeypatch.setattr(shared_keys, "_data_owner", lambda data_dir: WEB_IDS)
    shared_keys.note_refused(str(tmp_path), {"tank": "x"}, 7.0)
    monkeypatch.setattr(shared_keys, "_euid", lambda: 0)
    monkeypatch.setattr(shared_keys, "_data_owner", lambda data_dir: None)  # root's data folder: root reads it
    shared_keys.note_refused(str(tmp_path), {"tank": "x"}, 8.0)
    assert [c for c in calls if str(c[0]).startswith(str(tmp_path))] == []


def test_the_data_folders_owner(tmp_path):
    st = os.stat(tmp_path)
    assert shared_keys._data_owner(str(tmp_path)) == (None if st.st_uid == 0 else (st.st_uid, st.st_gid))
    assert shared_keys._data_owner(str(tmp_path / "missing")) is None


def test_a_note_that_cannot_be_handed_over_is_logged(monkeypatch, tmp_path, caplog):
    def refused(*a, **kw):
        raise PermissionError("not allowed")

    monkeypatch.setattr(shared_keys, "_euid", lambda: 0)
    monkeypatch.setattr(shared_keys, "_data_owner", lambda data_dir: WEB_IDS)
    monkeypatch.setattr(shared_keys.os, "chown", refused)
    shared_keys.note_refused(str(tmp_path), {"tank": "x"}, 9.0)
    assert "could not be given to the data folder's owner" in caplog.text


# --- Kiboto says it ---------------------------------------------------------------------------
def test_kiboto_says_it_once_per_start_of_the_machine(monkeypatch, tmp_path):
    events, sent = [], []
    monkeypatch.setattr("backend.state.add_event", lambda *a, **kw: events.append(a))
    monkeypatch.setattr("backend.services.notifications.send_notification", lambda *a, **kw: sent.append(kw))
    shared_keys.note_refused(str(tmp_path), {"tank": pool_encryption.STORED_KEY_REFUSED}, 1700000000.5)
    assert shared_keys.report_refused(str(tmp_path)) == ["tank"]
    assert events[0][0] == "error" and "pool tank" in events[0][2] and "recovery key" in events[0][2]
    assert events[0][3]["title_key"] == "ev.pool_not_opened.title" and events[0][3]["params"] == {"pool": "tank"}
    assert sent[0]["dedup_key"] == "stored-key-tank-1700000000.5"
    assert shared_keys.report_refused(str(tmp_path)) == []  # Kiboto started again, the machine did not
    shared_keys.note_refused(str(tmp_path), {"tank": pool_encryption.STORED_KEY_REFUSED}, 1700090000.0)
    assert shared_keys.report_refused(str(tmp_path)) == ["tank"]


def test_a_failing_notification_never_stops_the_start(monkeypatch, tmp_path):
    monkeypatch.setattr("backend.state.add_event", lambda *a, **kw: None)

    def broken(*a, **kw):
        raise RuntimeError("the mail server is away")

    monkeypatch.setattr("backend.services.notifications.send_notification", broken)
    shared_keys.note_refused(str(tmp_path), {"tank": "x"}, 2.0)
    assert shared_keys.report_refused(str(tmp_path)) == ["tank"]


def test_nothing_to_say_without_a_note(tmp_path):
    assert shared_keys.report_refused(str(tmp_path)) == []
    shared_keys.note_refused(str(tmp_path), {}, 3.0)
    assert shared_keys.report_refused(str(tmp_path)) == []


@pytest.fixture(autouse=True)
def _no_boot_id(monkeypatch):
    """The tests above tell starts apart by the note's time; the machine's boot id is stubbed out."""
    monkeypatch.setattr(shared_keys, "_boot_id", lambda: "")


def test_kiboto_restarted_alone_in_the_same_boot_says_it_once(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr("backend.services.notifications.send_notification", lambda *a, **kw: sent.append(kw))
    monkeypatch.setattr(shared_keys, "_boot_id", lambda: "boot-1")
    shared_keys.note_refused(str(tmp_path), {"tank": pool_encryption.STORED_KEY_REFUSED}, 10.0)
    assert shared_keys.report_refused(str(tmp_path)) == ["tank"]
    # Kiboto alone restarts: the boot step runs again and notes the same refusal with a new time
    shared_keys.note_refused(str(tmp_path), {"tank": pool_encryption.STORED_KEY_REFUSED}, 40.0)
    assert shared_keys.report_refused(str(tmp_path)) == []
    assert len(sent) == 1
    # the next start of the machine says it again
    monkeypatch.setattr(shared_keys, "_boot_id", lambda: "boot-2")
    shared_keys.note_refused(str(tmp_path), {"tank": pool_encryption.STORED_KEY_REFUSED}, 90.0)
    assert shared_keys.report_refused(str(tmp_path)) == ["tank"]
    assert len(sent) == 2
