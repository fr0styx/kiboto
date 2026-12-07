"""`kiboto reset-admin` ends the administrator's sessions and tokens in the running service too (found
in a trial: it said they had ended, yet a session from before still worked). The reset runs as a
process of its own, so the service's sessions held in memory were never dropped; it now tells the
service through a file in the data folder."""

import io
import os

from backend import reset_admin
from tests.test_e4_reset_admin import own_db  # noqa: F401 (the fixture)


def _admin(db):
    return next(u for u in db.list_users() if u.get("role_id") in reset_admin.ADMIN_ROLES)


def _ended_in_database_by_another_process(db, user_id):
    """What the reset did in its own process: the rows gone, this process's memory untouched."""
    with db.users_db_session() as conn:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM api_tokens WHERE user_id = ?", (user_id,))


def test_a_session_held_in_memory_ends_once_another_process_says_so(own_db, monkeypatch):  # noqa: F811
    admin = _admin(own_db)
    monkeypatch.setattr(own_db, "_SESSION_CACHE", {})
    monkeypatch.setattr(own_db, "_TOKEN_CACHE", {})
    session = own_db.create_user_session(admin["id"], admin["username"])
    token, _ = own_db.create_scoped_api_token(admin["id"], "backup script", ["*"])
    assert own_db.validate_user_session(session) and own_db.validate_scoped_api_token(token)
    _ended_in_database_by_another_process(own_db, admin["id"])
    assert own_db.validate_user_session(session)  # still in memory: nothing said yet
    own_db.note_sessions_ended()
    assert own_db.validate_user_session(session) is None
    assert own_db.validate_scoped_api_token(token) is None


def test_the_console_reset_says_so(own_db, monkeypatch):  # noqa: F811
    said = []
    monkeypatch.setattr(own_db, "note_sessions_ended", lambda: said.append(True))
    code = reset_admin.run([], out=io.StringIO(), err=io.StringIO(), euid=os.getuid())
    assert code == 0 and said == [True]


def test_the_note_is_a_file_in_the_data_folder(own_db):  # noqa: F811
    from backend import config

    own_db.note_sessions_ended()
    assert os.path.isfile(os.path.join(config.DATA_DIR, own_db.ENDED_ELSEWHERE))
