"""One SQLite library per database file. SQLCipher's module and the standard one don't see each
other's locks inside one process, so a SQLCipher connection that closed last deleted the WAL of
history.db under the app's own connections: every history read was "disk I/O error" until a restart."""

import os
import sqlite3

from backend import db_crypto


def test_only_the_ai_databases_go_through_sqlcipher(tmp_path):
    assert db_crypto.driver(str(tmp_path / "history.db")) is sqlite3
    assert db_crypto.driver(str(tmp_path / "users.db")) is sqlite3
    for name in db_crypto.ENCRYPTED_NAMES:
        assert db_crypto.driver(str(tmp_path / name)) is db_crypto.sqlite3


def test_a_migration_keeps_the_wal_the_app_writes_to(tmp_path):
    path = str(tmp_path / "history.db")
    app = sqlite3.connect(path)
    app.execute("PRAGMA journal_mode=WAL")
    app.execute("CREATE TABLE metrics (x)")
    app.execute("INSERT INTO metrics VALUES (1)")
    app.commit()
    other = db_crypto.connect(path, timeout=5.0)  # as db_schema.migrate opens it at start-up
    other.execute("PRAGMA user_version").fetchone()
    other.close()
    assert os.path.exists(path + "-wal") and os.path.exists(path + "-shm")
    app.execute("INSERT INTO metrics VALUES (2)")
    app.commit()
    app.close()
    check = sqlite3.connect(path)
    assert check.execute("SELECT count(*) FROM metrics").fetchone()[0] == 2  # nothing written to a deleted WAL


def test_a_copy_of_a_plain_database_still_works(tmp_path):
    src, dst = str(tmp_path / "history.db"), str(tmp_path / "copy.db")
    conn = sqlite3.connect(src)
    conn.execute("CREATE TABLE t (x)")
    conn.execute("INSERT INTO t VALUES (7)")
    conn.commit()
    conn.close()
    db_crypto.copy(src, dst)
    assert sqlite3.connect(dst).execute("SELECT x FROM t").fetchone() == (7,)
