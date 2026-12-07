""" "Make permanent" of an older copy: the copy's accounts database is changed in root's own folder and
put back as a new file, never through links left in the copy's data folder (OS10-DOOR-2); root's own
password checks, second steps and file-server passwords follow today's (OS10-OS-1); passkeys and
tokens removed since stay removed, and the second step is today's (OS10-OS-2)."""

import os
import sqlite3
from pathlib import Path

import pytest

from backend.services import admin_second_steps, admin_verifiers, boot_carry, samba_host


def _db(path: Path, users: dict, passkeys=(), tokens=(), wal: bool = False) -> sqlite3.Connection | None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    if wal:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute(
        "CREATE TABLE users (id TEXT PRIMARY KEY, username TEXT, password_hash TEXT, role_id TEXT, "
        "status TEXT DEFAULT 'active', must_change_password INTEGER DEFAULT 0, mfa_enabled INTEGER DEFAULT 0, "
        "mfa_secret TEXT DEFAULT '', mfa_recovery_codes_json TEXT DEFAULT '[]')"
    )
    conn.execute("CREATE TABLE sessions (session_id_hash TEXT PRIMARY KEY, user_id TEXT)")
    conn.execute("CREATE TABLE passkeys (id TEXT PRIMARY KEY, user_id TEXT)")
    conn.execute("CREATE TABLE api_tokens (token_id TEXT PRIMARY KEY, user_id TEXT)")
    for uid, (name, pw, mfa) in users.items():
        conn.execute(
            "INSERT INTO users (id, username, password_hash, role_id, mfa_enabled, mfa_secret) VALUES (?, ?, ?, 'admin', ?, ?)",
            (uid, name, pw, 1 if mfa else 0, mfa),
        )
    conn.executemany("INSERT INTO passkeys VALUES (?, 'u1')", [(p,) for p in passkeys])
    conn.executemany("INSERT INTO api_tokens VALUES (?, 'u1')", [(t,) for t in tokens])
    conn.execute("INSERT INTO sessions VALUES ('s1', 'u1')")
    conn.commit()
    if wal:
        return conn  # left open, so its rows stay in the WAL
    conn.close()
    return None


@pytest.fixture
def two(tmp_path, monkeypatch):
    etc = tmp_path / "etc-kiboto"
    monkeypatch.setattr(admin_verifiers, "PATH", str(etc / "admin-verifiers.json"))
    monkeypatch.setattr(admin_verifiers, "SEEDED", str(etc / "admin-verifiers.seeded"))
    monkeypatch.setattr(admin_second_steps, "PATH", str(etc / "second-steps.json"))
    monkeypatch.setattr(admin_second_steps, "SEEDED", str(etc / "second-steps.seeded"))
    monkeypatch.setattr(samba_host, "PRIVATE_DIR", str(tmp_path / "samba-private"))
    data = tmp_path / "data"
    copy = tmp_path / "copy"
    _db(data / "users.db", {"u1": ("sam", "hash-new", "TODAYSECRET"), "u2": ("pat", "p", "")}, ["pk-kept"], ["tk-kept"])
    _db(
        Path(boot_carry.inside(str(copy), str(data / "users.db"))),
        {"u1": ("sam", "hash-leaked", ""), "u3": ("old", "o", "")},
        ["pk-kept", "pk-lost-phone"],
        ["tk-kept", "tk-revoked"],
    )
    return tmp_path, data, copy


def _copy_db(copy: Path, data: Path) -> Path:
    return Path(boot_carry.inside(str(copy), str(data / "users.db")))


def test_a_link_left_in_the_copys_data_folder_is_refused_and_not_written(two):
    tmp, data, copy = two
    canary = tmp / "canary"
    canary.write_bytes(b"root's file")
    for suffix in ("-shm", "-wal"):
        link = Path(str(_copy_db(copy, data)) + suffix)
        link.symlink_to(canary)
        with pytest.raises(boot_carry.NotPlain):
            boot_carry.carry_forward(str(copy), str(data), keys_dir=str(tmp / "no-keys"))
        assert canary.read_bytes() == b"root's file"
        link.unlink()
    # the copy's database itself a link: refused too
    real = _copy_db(copy, data)
    real.rename(tmp / "moved.db")
    real.symlink_to(canary)
    with pytest.raises(boot_carry.NotPlain):
        boot_carry.carry_forward(str(copy), str(data), keys_dir=str(tmp / "no-keys"))
    assert canary.read_bytes() == b"root's file"


def test_a_link_in_todays_data_folder_is_refused(two):
    tmp, data, copy = two
    os.mkfifo(str(data / "users.db-wal"))  # would hang a plain open
    with pytest.raises(boot_carry.NotPlain):
        boot_carry.carry_forward(str(copy), str(data), keys_dir=str(tmp / "no-keys"))
    assert boot_carry.preview(str(copy), str(data), keys_dir=str(tmp / "no-keys"))["accounts"] is None


def test_the_copys_database_is_put_back_whole_with_its_owner_and_mode(two):
    tmp, data, copy = two
    db = _copy_db(copy, data)
    db.unlink()
    held = _db(
        db, {"u1": ("sam", "hash-leaked", ""), "u3": ("old", "o", "")}, ["pk-lost-phone"], ["tk-revoked"], wal=True
    )
    assert held is not None
    os.chmod(db, 0o640)
    assert Path(str(db) + "-wal").stat().st_size > 0  # that day's rows still in its WAL
    before = db.stat()
    res = boot_carry.carry_forward(str(copy), str(data), keys_dir=str(tmp / "no-keys"))
    held.close()
    assert res == {"keys": [], "passwords": ["sam"]}
    after = db.stat()
    assert after.st_ino != before.st_ino and oct(after.st_mode & 0o777) == "0o640" and after.st_uid == before.st_uid
    conn = sqlite3.connect(db)
    assert dict(conn.execute("SELECT username, password_hash FROM users").fetchall()) == {
        "sam": "hash-new",
        "old": "o",
    }
    assert conn.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0
    conn.close()
    assert not [n for n in os.listdir(db.parent) if ".carry-" in n]  # no half-written file left


def test_passkeys_and_tokens_removed_since_stay_removed_and_the_second_step_is_todays(two):
    tmp, data, copy = two
    boot_carry.carry_forward(str(copy), str(data), keys_dir=str(tmp / "no-keys"))
    conn = sqlite3.connect(_copy_db(copy, data))
    assert [r[0] for r in conn.execute("SELECT id FROM passkeys")] == ["pk-kept"]
    assert [r[0] for r in conn.execute("SELECT token_id FROM api_tokens")] == ["tk-kept"]
    mfa = dict(conn.execute("SELECT username, mfa_secret FROM users").fetchall())
    assert mfa == {"sam": "TODAYSECRET", "old": ""}  # an account only the copy has keeps its own
    conn.close()
