"""SFTP and WebDAV forget what rclone kept of a sign-in once the person's sign-in changes. rclone
keeps a sign-in for minutes, keyed on the name: tried on Kiboto OS, after a password change SFTP
still took the old password and refused the new one."""

import asyncio
import json
import logging
import os
import subprocess
import sys
import threading
import types

import pytest

from backend import users_db
from backend.errors import SaidError
from backend.services import file_sign_ins, login_lockout, sftp_engine, webdav_engine


class Server:
    def __init__(self, on=True, fails=None):
        self.on, self.fails, self.restarted = on, fails, 0

    def forget_sign_ins(self):
        if self.fails:
            raise self.fails
        self.restarted += int(self.on)
        return self.on


def test_the_servers_that_are_on_start_again_and_a_refusal_is_only_noted(monkeypatch):
    sftp, dav = Server(), Server()
    monkeypatch.setattr(sftp_engine, "get_sftp_engine", lambda: sftp)
    monkeypatch.setattr(webdav_engine, "get_webdav_engine", lambda: dav)
    assert file_sign_ins.again() == ["sftp", "webdav"] and sftp.restarted == dav.restarted == 1
    monkeypatch.setattr(sftp_engine, "get_sftp_engine", lambda: Server(on=False))
    monkeypatch.setattr(webdav_engine, "get_webdav_engine", lambda: Server(fails=OSError("busy")))
    assert file_sign_ins.again() == []
    monkeypatch.setattr(sftp_engine, "get_sftp_engine", lambda: Server(fails=SaidError("not here", "not_on_kiboto_os")))
    assert file_sign_ins.again() == []

    ran = []
    monkeypatch.setattr(file_sign_ins, "again", lambda: ran.append(1))
    monkeypatch.setattr(file_sign_ins, "SETTLE_SECS", 0)
    file_sign_ins.forget("kim")
    for thread in threading.enumerate():
        if thread.name == "FileSignInsForget":
            thread.join(5)
    assert ran == [1]


def test_a_restart_that_fails_any_way_is_logged_and_never_raised(monkeypatch, caplog):
    timeout = subprocess.TimeoutExpired(["systemctl"], 30)
    monkeypatch.setattr(sftp_engine, "get_sftp_engine", lambda: Server(fails=timeout))
    monkeypatch.setattr(webdav_engine, "get_webdav_engine", lambda: Server(on=False))
    with caplog.at_level(logging.WARNING, logger=file_sign_ins.__name__):
        assert file_sign_ins.again() == []
    assert "sftp was not started again" in caplog.text


class Clock:
    """file_sign_ins' clock and timers, moved on by hand: a timer runs once the clock reaches it,
    unless it was cancelled first."""

    def __init__(self):
        self.now = 1000.0
        self.timers = []

    def timer(self, secs, fn, args=()):
        clock = self

        class T:
            name, daemon, cancelled = "", False, False

            def start(self):
                self.due = clock.now + secs
                clock.timers.append(self)

            def cancel(self):
                self.cancelled = True

            def fire(self):
                fn(*args)

        return T()

    def to(self, when):
        """Moves the clock on to `when`, running every timer that comes due on the way."""
        while True:
            due = [t for t in self.timers if not t.cancelled and t.due <= when]
            if not due:
                break
            first = min(due, key=lambda t: t.due)
            self.timers.remove(first)
            self.now = first.due
            first.fire()
        self.now = when


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(file_sign_ins, "_timer", clock.timer)
    monkeypatch.setattr(file_sign_ins, "_clock", lambda: clock.now)
    ran = []
    monkeypatch.setattr(file_sign_ins, "again", lambda: ran.append(clock.now))
    clock.ran = ran
    return clock


def test_twenty_changes_over_three_seconds_are_one_restart_and_a_later_change_one_more(clock):
    """VM trial 13: a 3-second burst of 20 account changes started SFTP again 3 times."""
    start = clock.now
    for n in range(20):
        clock.to(start + n * 0.15)
        file_sign_ins.forget(f"p{n}")
    assert clock.ran == []
    clock.to(start + 10)
    assert clock.ran == [pytest.approx(start + 19 * 0.15 + file_sign_ins.SETTLE_SECS)]
    file_sign_ins.forget("p0")  # after the restart: one more
    clock.to(start + 20)
    assert len(clock.ran) == 2


def test_a_burst_that_never_pauses_still_restarts_within_the_cap(clock):
    start = clock.now
    for n in range(16):  # a change every half second for eight seconds
        clock.to(start + n * 0.5)
        file_sign_ins.forget(f"p{n}")
    clock.to(start + 30)
    assert clock.ran[0] == pytest.approx(start + file_sign_ins.MAX_WAIT_SECS)
    assert len(clock.ran) == 2  # the changes after the first restart: one more


def test_a_timer_that_fired_as_another_change_came_leaves_the_restart_to_the_new_one(clock):
    file_sign_ins.forget("kim")
    first = clock.timers[0]
    file_sign_ins.forget("kim")  # came while the first one's run waited for the lock
    first.fire()
    assert clock.ran == []
    clock.to(clock.now + 5)
    assert len(clock.ran) == 1


def test_with_sftp_and_webdav_off_nothing_starts(monkeypatch):
    off = sftp_engine.SFTPEngine()
    monkeypatch.setattr(off, "get_config", lambda: {"enabled": False})
    monkeypatch.setattr(off, "_stop", lambda: pytest.fail("stopped"))
    monkeypatch.setattr(off, "_start", lambda: pytest.fail("started"))
    monkeypatch.setattr(sftp_engine, "get_sftp_engine", lambda: off)
    monkeypatch.setattr(webdav_engine, "get_webdav_engine", lambda: Server(on=False))
    assert file_sign_ins.again() == []


@pytest.mark.parametrize("which", ["sftp", "webdav"])
def test_forgetting_starts_only_a_server_that_is_on_and_keeps_its_setting(monkeypatch, which):
    """The restart that forgets sign-ins once raced with "turn SFTP off" and switched it back on."""
    engine = sftp_engine.SFTPEngine() if which == "sftp" else webdav_engine.WebdavEngine()
    state = {"enabled": True, "running": True}
    did = []
    if which == "sftp":
        monkeypatch.setattr(engine, "get_config", lambda: {"enabled": state["enabled"]})
        monkeypatch.setattr(engine, "get_status", lambda: type("S", (), {"running": state["running"]})())
    else:
        monkeypatch.setattr(engine, "load_config", lambda: {"enabled": state["enabled"]})
        monkeypatch.setattr(engine, "is_running", lambda: state["running"])
    monkeypatch.setattr(engine, "_stop", lambda: did.append("stop"))
    monkeypatch.setattr(engine, "_start", lambda: did.append("start"))
    assert engine.forget_sign_ins() is True and did == ["stop", "start"]
    state["enabled"] = False
    assert engine.forget_sign_ins() is False
    state.update(enabled=True, running=False)
    assert engine.forget_sign_ins() is False and did == ["stop", "start"]
    engine.stop()
    engine.start()
    assert did == ["stop", "start", "stop", "start"]


def test_removing_an_sftp_account_forgets_its_sign_in(monkeypatch, tmp_path):
    from fastapi import HTTPException

    from backend.api import sftp as sftp_api

    engine = sftp_engine.SFTPEngine()
    monkeypatch.setattr(sftp_engine, "SFTP_USERS_FILE", str(tmp_path / "users.json"))
    monkeypatch.setattr(engine, "list_users", lambda mask_passwords=True: [{"username": "cam"}, {"username": "dee"}])
    monkeypatch.setattr(sftp_api, "get_sftp_engine", lambda: engine)
    forgot = []
    monkeypatch.setattr(file_sign_ins, "forget", lambda name="", **_kw: forgot.append(name))
    assert asyncio.run(sftp_api.delete_sftp_user("cam")) == {"status": "ok", "deleted": True}
    assert forgot == ["cam"]
    with pytest.raises(HTTPException):
        asyncio.run(sftp_api.delete_sftp_user("nobody"))
    assert forgot == ["cam"]


@pytest.fixture
def heard(monkeypatch):
    said = []
    monkeypatch.setattr(users_db, "_SIGN_IN_HOOKS", [])
    users_db.on_sign_in_change(said.append)
    users_db.on_sign_in_change(said.append)  # once only
    return said


def test_a_new_password_a_second_step_and_removal_are_heard(tmp_path, heard, monkeypatch):
    db = str(tmp_path / "users.db")
    users_db.init_users_db(db)
    user = users_db.create_user("kim", "Kim", "a-Long-unique-pw-91", role_id="share_user", db_path=db)
    # only now: a database made outside test mode writes the first sign-in password into the shared
    # data folder, and later tests could no longer sign in as admin with the test password
    monkeypatch.setattr(users_db, "test_mode", lambda: False)
    assert users_db.update_user_password(user["id"], "another-Long-pw-27", db_path=db)
    assert heard == ["kim"]
    assert users_db.enable_user_mfa(user["id"], "JBSWY3DPEHPK3PXP", [], db_path=db)
    assert heard == ["kim", "kim"]
    monkeypatch.setattr(users_db, "refresh_access", lambda: None, raising=False)
    import backend.services.samba_engine as samba

    monkeypatch.setattr(samba, "refresh_access", lambda: None)
    assert users_db.delete_user(user["id"], db_path=db)
    assert heard == ["kim", "kim", "kim"]


def test_a_person_turned_off_is_heard_and_a_hook_that_fails_is_only_noted(heard, monkeypatch):
    monkeypatch.setattr(users_db, "get_user_by_id", lambda uid, db_path=None: {"username": "ana"})
    monkeypatch.setattr(users_db, "test_mode", lambda: False)
    import backend.services.samba_engine as samba

    monkeypatch.setattr(samba.get_samba_engine(), "set_account_enabled", lambda name, active: None)

    def broken(name):
        raise RuntimeError("no")

    users_db.on_sign_in_change(broken)
    users_db._network_follows_status("u1", False)
    assert heard == ["ana"]


def test_the_default_admin_turned_off_and_a_new_role_are_heard(tmp_path, heard, monkeypatch):
    db = str(tmp_path / "users.db")
    users_db.init_users_db(db)
    users_db.create_user("sam", "Sam", "a-Long-unique-pw-91", role_id="superadmin", db_path=db)
    kim = users_db.create_user("kim", "Kim", "a-Long-unique-pw-92", role_id="superadmin", db_path=db)
    monkeypatch.setattr(users_db, "test_mode", lambda: False)
    monkeypatch.setattr(users_db, "_STATUS_HOOKS", [])
    monkeypatch.setattr(users_db, "_PEOPLE_HOOKS", [])
    assert users_db.disable_admin_user("sam", db_path=db)["disabled"] is True
    assert heard == ["sam"]
    assert users_db.update_user_profile(kim["id"], role_id="share_user", db_path=db)
    assert heard == ["sam", "kim"]
    assert users_db.update_user_profile(kim["id"], role_id="share_user", display_name="Kim B", db_path=db)
    assert heard == ["sam", "kim"]  # the same role: nothing to forget


@pytest.fixture
def locks(monkeypatch, tmp_path):
    monkeypatch.setattr(login_lockout, "_path", lambda: str(tmp_path / "auth_lockout.json"))
    monkeypatch.setattr("backend.settings.test_mode", lambda: False)
    said = []
    login_lockout.on_lock(said.append)
    login_lockout.on_lock(said.append)  # once only
    return said


def test_a_name_newly_locked_at_webdav_and_sftp_is_heard_once(locks):
    for _ in range(login_lockout.ACCOUNT_FREE_ATTEMPTS - 1):
        login_lockout.door_failure("Sam", True)
    assert locks == []
    login_lockout.door_failure("Sam", True)
    assert locks == ["sam"] and login_lockout.door_wait("sam") > 0
    login_lockout.door_failure("Sam", True)  # still locked: no new lock
    assert locks == ["sam"]
    for _ in range(login_lockout.FREE_ATTEMPTS):
        login_lockout.door_failure("cam", False)  # an SFTP-only name
        login_lockout.register_failure("192.0.2.7")  # an address: SFTP does not read it
    assert locks == ["sam", "cam"]


def test_a_hook_that_fails_does_not_stop_the_lockout(locks):
    def broken(name):
        raise RuntimeError("no")

    login_lockout.on_lock(broken)
    for _ in range(login_lockout.FREE_ATTEMPTS):
        login_lockout.door_failure("dee", False)
    assert locks == ["dee"] and login_lockout.door_wait("dee") > 0


def test_a_web_sign_in_lockout_is_heard(locks, monkeypatch):
    from backend.api import auth

    monkeypatch.setattr(auth, "_failures", {})
    monkeypatch.setattr(auth, "log_security_event", lambda *a, **_kw: None)
    for _ in range(auth._FREE_ATTEMPTS_ACCOUNT):
        auth._register_failure("account:sam")
    assert locks == ["sam"]


def test_in_test_mode_a_lock_restarts_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(login_lockout, "_path", lambda: str(tmp_path / "auth_lockout.json"))
    login_lockout.on_lock(lambda name: pytest.fail("heard"))
    for _ in range(login_lockout.FREE_ATTEMPTS):
        login_lockout.door_failure("eve", False)


def test_only_a_name_that_signs_in_restarts_the_servers(monkeypatch):
    forgot = []
    monkeypatch.setattr(file_sign_ins, "forget", lambda name="", **_kw: forgot.append(name))
    monkeypatch.setattr(
        users_db, "get_user_by_username", lambda name, **_kw: {"username": "sam"} if name == "sam" else None
    )
    sftp = types.SimpleNamespace(list_users=lambda **_kw: [{"username": "Cam"}])
    monkeypatch.setattr(sftp_engine, "get_sftp_engine", lambda: sftp)
    for name in ("sam", "cam", "made-up"):
        file_sign_ins.locked(name)
    assert forgot == ["sam", "cam"]

    def unreadable(**_kw):
        raise OSError("gone")

    sftp.list_users = unreadable
    file_sign_ins.locked("made-up")  # can't tell: forgotten, the safe side
    assert forgot == ["sam", "cam", "made-up"]


def test_kiboto_listens_for_changed_and_locked_sign_ins(monkeypatch):
    from backend import main

    monkeypatch.setattr(users_db, "_SIGN_IN_HOOKS", [])
    main._sign_ins_followed()
    assert [file_sign_ins.forget] == users_db._SIGN_IN_HOOKS
    assert [file_sign_ins.locked] == login_lockout._LOCK_HOOKS


PROXY = os.path.join(os.path.dirname(os.path.dirname(__file__)), "backend", "services", "rclone_auth_proxy.py")


@pytest.fixture
def kiboto(monkeypatch, tmp_path, clock):
    """The Kiboto process as main starts it, with its lockout store in tmp_path, SFTP's people
    sam (an account) and cam (SFTP only), and the restarts counted by `clock`."""
    monkeypatch.setattr(login_lockout, "_path", lambda: str(tmp_path / "auth_lockout.json"))
    monkeypatch.setattr("backend.settings.test_mode", lambda: False)
    monkeypatch.setattr(
        users_db, "get_user_by_username", lambda name, **_kw: {"username": "sam"} if name == "sam" else None
    )
    monkeypatch.setattr(
        sftp_engine, "get_sftp_engine", lambda: types.SimpleNamespace(list_users=lambda **_kw: [{"username": "cam"}])
    )
    return clock


def _in_the_proxy(fn):
    """Runs fn as rclone's auth proxy would: a process with no lockout hook."""
    hooks = login_lockout._LOCK_HOOKS[:]
    login_lockout._LOCK_HOOKS.clear()
    try:
        fn()
    finally:
        login_lockout._LOCK_HOOKS[:] = hooks


def test_a_lock_counted_in_the_proxy_is_one_restart_in_kiboto(kiboto):
    """VM trial 13: SFTP's wrong passwords lock the name in the auth proxy, where no hook runs, so
    SFTP was not started again and the right password kept working from rclone's cache."""
    login_lockout.on_lock(file_sign_ins.locked)

    def wrong_passwords():
        for _ in range(login_lockout.ACCOUNT_FREE_ATTEMPTS + 3):
            login_lockout.door_failure("Sam", True)
        for _ in range(login_lockout.FREE_ATTEMPTS):
            login_lockout.door_failure("cam", False)
            login_lockout.door_failure("made-up", False)

    _in_the_proxy(wrong_passwords)
    assert kiboto.timers == []  # nothing in Kiboto yet
    assert file_sign_ins.take_locks() == 3  # sam, cam, made-up: each once
    assert file_sign_ins.take_locks() == 0  # taken
    kiboto.to(kiboto.now + 10)
    assert len(kiboto.ran) == 1


def test_a_made_up_name_locked_in_the_proxy_restarts_nothing(kiboto):
    login_lockout.on_lock(file_sign_ins.locked)
    _in_the_proxy(lambda: [login_lockout.door_failure("nobody", False) for _ in range(login_lockout.FREE_ATTEMPTS)])
    assert file_sign_ins.take_locks() == 1
    kiboto.to(kiboto.now + 10)
    assert kiboto.ran == []


def test_the_real_proxy_process_leaves_its_lock_for_kiboto(kiboto, tmp_path):
    """The auth proxy itself, run as rclone runs it for an SFTP sign-in, outside test mode."""
    db = str(tmp_path / "users.db")
    users_db.init_users_db(db)
    users_db.create_user("sam", "Sam", "a-Long-unique-pw-91", role_id="share_user", db_path=db)
    for _ in range(login_lockout.ACCOUNT_FREE_ATTEMPTS - 1):
        login_lockout.account_failure("sam")  # the rest of sam's one budget, at other doors
    env = {k: v for k, v in os.environ.items() if k != "TESTING" and not k.endswith("_TEST_MODE")}
    env.update(DATA_DIR=str(tmp_path), USERS_DB_PATH=db, POOL_PATH=str(tmp_path / "pool"), WEB_PASSWORD="")
    proc = subprocess.run(
        [sys.executable, PROXY, "sftp"],
        input=json.dumps({"user": "sam", "pass": "wrong-password"}),
        text=True,
        capture_output=True,
        env=env,
        timeout=120,
    )
    assert proc.returncode != 0
    assert login_lockout.door_wait("sam") > 0
    login_lockout.on_lock(file_sign_ins.locked)
    assert file_sign_ins.take_locks() == 1
    kiboto.to(kiboto.now + 10)
    assert len(kiboto.ran) == 1


def test_the_lock_file_stops_growing_and_a_broken_line_is_skipped(kiboto, monkeypatch):
    monkeypatch.setattr(login_lockout, "QUEUE_MAX_BYTES", 200)
    for name in ("sam", "a" * 300, "cam", "dee"):
        login_lockout._queue(name)
    with open(login_lockout._queue_path(), "a", encoding="utf-8") as fh:
        fh.write("{not json\n7\n")
    assert login_lockout.take_locked() == ["sam", "a" * 256]  # the rest came once it was full
    assert login_lockout.take_locked() == []


def test_a_lock_file_that_cannot_be_written_or_read_is_logged(kiboto, monkeypatch, caplog):
    login_lockout._queue("sam")

    def refused(*_a, **_kw):
        raise PermissionError("read-only")

    monkeypatch.setattr(login_lockout, "_held", refused)
    with caplog.at_level(logging.WARNING, logger=login_lockout.__name__):
        login_lockout._queue("cam")
        assert login_lockout.take_locked() == []
    assert "was not passed on to Kiboto" in caplog.text and "could not be read" in caplog.text


def test_kiboto_takes_the_proxys_locks_every_few_seconds(kiboto, monkeypatch, caplog):
    looks = []
    stop = threading.Event()

    def take():
        looks.append(1)
        if len(looks) == 1:
            raise OSError("busy")  # logged, and the next look still comes
        stop.set()
        return 0

    monkeypatch.setattr(file_sign_ins, "take_locks", take)
    monkeypatch.setattr(file_sign_ins, "LOCKS_CHECK_SECS", 0)
    with caplog.at_level(logging.WARNING, logger=file_sign_ins.__name__):
        thread = file_sign_ins.watch_locks(stop)
        assert thread is not None
        thread.join(30)
    assert looks == [1, 1] and "could not be taken" in caplog.text


def test_in_test_mode_kiboto_watches_no_locks(monkeypatch):
    monkeypatch.setattr("backend.settings.test_mode", lambda: True)
    assert file_sign_ins.watch_locks() is None
