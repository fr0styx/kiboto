"""Updates of Kiboto OS: a security chip in its own lock-out is met before Kiboto is stopped, and a power
cut while a version is unpacked, or while a failed one is removed, costs no version to go back to."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend import db_crypto, door, fsutil, machine_key
from backend.api import system
from backend.errors import ApiError
from backend.services import data_snapshot, self_updater
from backend.services import native_update as nu
from tests.test_machine_key import box as key_box  # noqa: F401 (key_box: a fixture)
from tests.test_native_update import IMAGE, Docker, Runs

CHATS = "ai_conversations.db"
needs_cipher = pytest.mark.skipif(not db_crypto.HAVE_SQLCIPHER, reason="needs SQLCipher")


# --- 1. the security chip does not open the data key ----------------------------------------------
@pytest.fixture
def chip(key_box, tmp_path, monkeypatch):  # noqa: F811
    """A machine that runs `a`, went there from `z`, and has an encrypted chat database; its chip can lock."""
    data, prefix = tmp_path / "data", tmp_path / "opt"
    data.mkdir()
    machine_key.ensure()
    conn = db_crypto.connect(str(data / CHATS))
    conn.execute("CREATE TABLE chats (words TEXT)")
    conn.commit()
    conn.close()
    assert db_crypto.is_encrypted(str(data / CHATS))
    for name in "za":
        venv = prefix / "releases" / name / "venv" / "bin"
        venv.mkdir(parents=True)
        (venv / "python").write_text("")
        nu.point_at(str(prefix / "releases" / name), str(prefix))
    ran, results = [], []
    monkeypatch.setattr(self_updater, "write_update_result", lambda d, r, why="", **k: results.append((r, why)))
    monkeypatch.setattr(nu, "_room_for_an_update", lambda *_a: None)
    monkeypatch.setattr(nu, "_older_all_the_same", lambda rel: True)  # the typed yes: test_backname2_console
    monkeypatch.setattr(nu, "_keep_a_copy", lambda *_a: None)
    monkeypatch.setattr(door, "wait_open", lambda timeout: True)

    def run(cmd, timeout=60, cwd=None, env=None):
        ran.append(" ".join(cmd[:2]))
        return 0, ""

    def lock(on=True):
        key_box.locked_out = on
        machine_key._cache.clear()
        machine_key._refused_until[0] = 0.0

    return SimpleNamespace(data=str(data), prefix=str(prefix), run=run, ran=ran, results=results, lock=lock)


def _snapshot_of(chip, release):
    at = os.path.join(data_snapshot.snapshot_root(chip.data), "20261201-000000-before-update")
    os.makedirs(at)
    with open(os.path.join(at, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump({"kind": "update", "from_release": release, "created_at": 1.0, "files": []}, f)
    return os.path.basename(at)


def _update(chip):
    return nu._start_here("img", "9.9.9", chip.data, 8082, chip.prefix, chip.run)


@needs_cipher
def test_an_update_is_refused_before_anything_is_made_or_stopped(chip, monkeypatch):
    made = []
    monkeypatch.setattr(nu, "prepare", lambda *a, **k: made.append(a) or "rel")
    chip.lock()
    with pytest.raises(nu.UpdateFailed) as said:
        _update(chip)
    assert str(said.value) == machine_key.CHIP_WAITS  # that sentence and nothing else
    assert made == [] and chip.results == [] and not {"systemctl stop", "systemd-run --unit"} & set(chip.ran)
    chip.lock(False)  # it opened again by itself: nothing is left in the way
    _update(chip)
    assert len(made) == 1 and "systemd-run --unit" in chip.ran


@needs_cipher
def test_going_back_is_refused_the_same_way(chip, capsys):
    snapshot = _snapshot_of(chip, "z")
    chip.lock()
    with pytest.raises(nu.UpdateFailed) as said:
        nu._start_back_here(snapshot, chip.data, 8082, chip.prefix, chip.run)
    assert str(said.value) == machine_key.CHIP_WAITS
    assert nu.back_latest(chip.data, chip.prefix, chip.run) == 1  # `kiboto revert` at the console
    assert capsys.readouterr().out == f"Going back could not start: {machine_key.CHIP_WAITS}\n"
    assert not {"systemctl stop", "systemd-run --unit"} & set(chip.ran)
    chip.lock(False)
    nu._start_back_here(snapshot, chip.data, 8082, chip.prefix, chip.run)
    assert "systemd-run --unit" in chip.ran


@needs_cipher
def test_the_console_goes_back_with_the_root_service_down(chip, monkeypatch):
    """What `kiboto revert` is for: an update broke the root service, and the cuts tried since locked the
    chip. The copy is the web user's work, which then takes the encrypted chats as they are."""
    snapshot, real = _snapshot_of(chip, "z"), os.stat
    web = SimpleNamespace(st_uid=4242, st_gid=4242)
    monkeypatch.setattr(nu.os, "stat", lambda p, *a, **k: web if p == chip.data else real(p, *a, **k))
    monkeypatch.setattr(door, "wait_open", lambda timeout: False)
    chip.lock()
    assert nu.back_latest(chip.data, chip.prefix, chip.run) == 0 and "systemd-run --unit" in chip.ran
    with monkeypatch.context() as m:  # as the web user: the key's folder is closed to it
        m.setattr(machine_key, "_wanted_here", lambda: False)
        copy = data_snapshot.take_snapshot(chip.data, protect=snapshot)
    with open(os.path.join(copy, CHATS), "rb") as a, open(os.path.join(chip.data, CHATS), "rb") as b:
        assert a.read() == b.read()
    monkeypatch.setattr(door, "inside", lambda: True)  # the root service itself always asks
    with pytest.raises(nu.UpdateFailed):
        nu.data_key_first(chip.data)
    monkeypatch.setattr(door, "inside", lambda: False)
    web.st_uid = 0  # root's folder: root takes the copy itself, and needs the key
    with pytest.raises(nu.UpdateFailed):
        nu.data_key_first(chip.data)


@needs_cipher
def test_a_root_service_that_stops_while_it_is_asked_is_a_reason_too(chip, monkeypatch, page):
    def lost(*_a, **_k):
        raise door.DoorLost("the root service did not finish answering")

    monkeypatch.setattr(machine_key, "active", lambda: True)
    monkeypatch.setattr(door, "via", lost)
    machine_key._cache.clear()
    with pytest.raises(nu.UpdateFailed, match="did not finish answering"):
        nu.data_key_first(chip.data)
    monkeypatch.setattr(system.config, "DATA_DIR", chip.data)
    with pytest.raises(HTTPException) as e:
        _ask("update")
    assert e.value.status_code == 502 and "did not finish answering" in e.value.detail and page == []


@needs_cipher
def test_a_copy_that_needs_no_key_never_waits_for_the_chip(chip):
    chats = os.path.join(chip.data, CHATS)
    chip.lock()
    os.remove(chats)
    nu.data_key_first(chip.data)  # no chats yet
    sqlite3.connect(chats).executescript("CREATE TABLE chats (words TEXT)")
    nu.data_key_first(chip.data)  # not encrypted yet
    assert data_snapshot.take_snapshot(chip.data)  # and the copy does without it, as said
    os.truncate(chats, 0)  # an empty one is opened with the key
    with pytest.raises(nu.UpdateFailed):
        nu.data_key_first(chip.data)
    with pytest.raises(db_crypto.DataKeyError):
        data_snapshot.take_snapshot(chip.data)


@needs_cipher
def test_the_copys_own_process_says_that_sentence_alone(chip, capsys):
    chip.lock()
    assert data_snapshot.main(["data_snapshot", "take", chip.data, "before-update", "{}"]) == 1
    assert capsys.readouterr().err == machine_key.CHIP_WAITS + "\n"
    assert os.listdir(data_snapshot.snapshot_root(chip.data)) == []  # nor a half copy


@pytest.mark.parametrize(
    "error",
    [db_crypto.DataKeyError("the key"), RuntimeError("unsaved changes"), sqlite3.DatabaseError("malformed")],
    ids=["key", "wal", "damaged"],
)
def test_a_helper_whose_copy_fails_starts_kiboto_again_and_says_why(chip_free, monkeypatch, error):
    m = chip_free

    def fails(*_a, **_k):
        raise error

    monkeypatch.setattr(data_snapshot, "take_snapshot", fails)
    assert nu.apply(m.new, m.data, 8082, "img", m.prefix, m.run) == "not_applied"
    assert m.ran == ["systemctl stop", "systemctl start"]
    assert m.results == [("not_applied", f"could not snapshot the data folder: {error}")]
    assert not os.path.exists(os.path.join(m.prefix, nu.SWITCHING)) and not os.path.exists(m.new)


@pytest.fixture
def chip_free(tmp_path, monkeypatch):
    prefix, data = tmp_path / "opt", tmp_path / "data"
    data.mkdir()
    for name in "ab":
        (prefix / "releases" / name / "venv").mkdir(parents=True)
    nu.point_at(str(prefix / "releases" / "a"), str(prefix))
    ran, results = [], []
    monkeypatch.setattr(self_updater, "write_update_result", lambda d, r, why="", **k: results.append((r, why)))

    def run(cmd, timeout=60, cwd=None, env=None):
        ran.append(" ".join(cmd[:2]))
        return 0, ""

    new = str(prefix / "releases" / "b")
    return SimpleNamespace(prefix=str(prefix), data=str(data), new=new, run=run, ran=ran, results=results)


def test_a_damaged_database_is_one_sentence_too(tmp_path):
    """The process of its own, as the helper starts it: no traceback in what is recorded."""
    data = tmp_path / "data"
    data.mkdir()
    (data / "users.db").write_bytes(b"not a database at all" * 400)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    done = subprocess.run(
        [sys.executable, "-m", "backend.services.data_snapshot", "take", str(data), "before-update", "{}"],
        cwd=root,
        env={**os.environ, "DATA_DIR": str(data), "TESTING": "1"},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 1 and "Traceback" not in done.stderr
    assert done.stderr.strip().splitlines()[-1] == "file is not a database"


def test_root_reads_only_the_start_of_a_plain_file(tmp_path):
    """The data folder is the web user's: never through a link, never waiting on a pipe."""
    real = tmp_path / "real"
    real.write_bytes(b"0123456789" * 1000)
    os.symlink(real, tmp_path / "link")
    os.mkfifo(tmp_path / "pipe")
    assert fsutil.first_bytes(str(real), 4) == b"0123"
    for other in ("link", "pipe", "gone", "."):
        assert fsutil.first_bytes(str(tmp_path / other), 4) is None


# --- what the page is told --------------------------------------------------------------------------
@pytest.fixture
def page(monkeypatch):
    from backend import passwords, users_db
    from backend.services import boot_environments, container_mutator

    done = []
    monkeypatch.setattr(boot_environments, "running_from_copy", lambda: False)
    monkeypatch.setattr(system.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(door, "wait_open", lambda timeout: True)
    monkeypatch.setattr(system, "machines_first", lambda *a, **k: done.append("machines"))
    monkeypatch.setattr(container_mutator, "pull_container_image", lambda *a, **k: done.append("download"))
    monkeypatch.setattr(system, "_update_target", _target)
    monkeypatch.setattr(users_db, "get_user_by_id", lambda uid: {"id": uid, "password_hash": "h"})
    monkeypatch.setattr(passwords, "verify_password", lambda pw, h: True)
    kept = [{"id": "s1", "version": "2.1.6", "image_available": True}]
    monkeypatch.setattr(system, "_previous_versions", lambda: kept)
    return done


async def _target(*_a):
    return "ghcr.io/fr0styx/kiboto:9.9.9"


def _ask(what):
    principal = type("P", (), {"user_id": "u1"})()
    if what == "update":
        req = system.ApplySystemUpdateRequest(anyway=True)
        return asyncio.run(system.post_apply_system_update(req, principal))
    req = system.RevertSystemUpdateRequest(snapshot_id="s1", current_password="pw", anyway=True)
    return asyncio.run(system.post_revert_system_update(req, principal))


SAID = [(machine_key.CHIP_WAITS, "srv.data_key_waits"), (machine_key.LOCKED, "srv.data_key_locked")]


@pytest.mark.parametrize("what", ["update", "back"])
@pytest.mark.parametrize("why, key", SAID)
def test_the_page_says_it_before_a_download_or_a_machine_is_shut_down(page, monkeypatch, what, why, key):
    def closed(_data):
        raise db_crypto.DataKeyError(why)

    monkeypatch.setattr(data_snapshot, "ask_for_key", closed)
    with pytest.raises(ApiError) as e:
        _ask(what)
    assert (e.value.status_code, e.value.error, e.value.detail) == (503, "data_key", why)
    assert e.value.text["msg_key"] == key and page == []
    monkeypatch.setattr(system.runtime, "managed_host", lambda: False)
    system._data_key_first()  # in a container the updater's own helper copies the data, and needs no key


def test_the_root_services_refusal_is_said_the_same_and_never_means_try_the_image(page, monkeypatch):
    from backend.services import native_bundle

    def refused(*_a, **_k):
        raise nu.UpdateFailed(machine_key.CHIP_WAITS)

    monkeypatch.setattr(nu, "start", refused)
    monkeypatch.setattr(nu, "start_back", refused)
    monkeypatch.setattr(native_bundle, "fits_this_machine", lambda: True)
    found = native_bundle.Published("v9.9.9", "kiboto-v9.9.9-native-amd64.tar.zst", "0" * 64)
    monkeypatch.setattr(native_bundle, "published", lambda _version: found)
    monkeypatch.setattr(system, "_release_to_install", lambda *_a: _version())
    for what in ("update", "back"):
        with pytest.raises(ApiError) as e:
            _ask(what)
        assert e.value.status_code == 503 and e.value.text["msg_key"] == "srv.data_key_waits"
    assert "download" not in page


async def _version():
    return "9.9.9"


# --- 2 and 3. a power cut while a version is unpacked or a failed one removed -----------------------
class Cut(BaseException):
    """The power goes: nothing after it runs."""


GOOD = ["1", "2", "3"]


@pytest.fixture
def opt(tmp_path):
    """Three versions, a day apart: 3 runs, 2 ran before it, 1 is the oldest one kept."""
    p = tmp_path / "opt"
    for i, name in enumerate(GOOD):
        rel, venv = p / "releases" / name, p / "venvs" / f"k{name}"
        rel.mkdir(parents=True)
        venv.mkdir(parents=True)
        (venv / ".ready").write_text("x")
        os.symlink(venv, rel / "venv")
        os.utime(rel, (1000 + i, 1000 + i))
    os.symlink(p / "releases" / "3", p / "current")
    (p / "previous").write_text(f"{p}/releases/2\n")
    return p


def _versions(p):
    return sorted(os.listdir(p / "releases"))


def _only_good_ones_count(p, data):
    """Nothing the cut left is offered to go back to, and it goes instead of a good version."""
    left = [n for n in _versions(p) if n not in GOOD]
    gone = [os.path.basename(r) for r in nu.releases_to_prune(str(p))]
    assert gone == left and set(GOOD) <= set(_versions(p))
    os.makedirs(data, exist_ok=True)
    assert not {v["tag"] for v in nu.versions_to_go_back_to(str(data), str(p))} & set(left)
    nu.prune(str(p))
    assert _versions(p) == GOOD


def _cut_at(monkeypatch, step, places, work):
    """Runs `work`, and cuts it off at the `step`th call of one of `places`. Whether it got that far."""
    calls = 0

    def counted(real):
        def call(*a, **k):
            nonlocal calls
            calls += 1
            if calls >= step:
                raise Cut
            return real(*a, **k)

        return call

    with monkeypatch.context() as m:
        for owner, name in places:
            m.setattr(owner, name, counted(getattr(owner, name)))
        try:
            work()
        except Cut:
            return True
        except nu.UpdateFailed:
            pass
    return False


def test_a_half_version_a_copy_names_is_not_offered(opt, tmp_path):
    data = tmp_path / "data"
    for n, name in enumerate("12"):
        at = os.path.join(data_snapshot.snapshot_root(str(data)), f"2026120{n + 1}-000000-before-update")
        os.makedirs(at)
        with open(os.path.join(at, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump({"kind": "update", "from_release": name, "created_at": 1.0, "files": []}, f)
    os.unlink(opt / "releases" / "1" / "venv")  # cut off while it was removed
    offered = {v["tag"]: v["image_available"] for v in nu.versions_to_go_back_to(str(data), str(opt))}
    assert offered == {"2": True, "1": False}
    ran = []
    with pytest.raises(nu.UpdateFailed, match="not available"):  # asked for by its copy all the same
        nu._start_back_here("20261201-000000-before-update", str(data), 8082, str(opt), lambda c, **k: ran.append(c))
    assert ran == []


def test_an_older_version_with_a_wrong_password_leaves_nothing(opt, monkeypatch):
    def wrong(*_a, **_k):
        raise nu.release_floor.WrongPassword("The password is not right.")

    monkeypatch.setattr(nu.release_floor, "allowed", wrong)
    monkeypatch.setattr(nu.release_floor, "below_floor", lambda found: False)
    monkeypatch.setattr(nu.release_floor, "running", lambda: (99, 0, 0))
    Docker(monkeypatch)
    before = sorted(_versions(opt))
    with pytest.raises(nu.release_floor.WrongPassword):
        nu.prepare("img", "9.9.9", str(opt), Runs(), older_ok=nu.release_floor.AdminWord("u1", "nope"))
    assert sorted(_versions(opt)) == before


@pytest.mark.parametrize("step", range(1, 13))
def test_a_cut_while_a_version_is_made_ready_costs_no_good_one(opt, tmp_path, monkeypatch, step):
    """12 places: before and after each of the image's files, at the environment, the check and its name."""
    from backend.services import docker_client

    Docker(monkeypatch)
    places = [(tarfile.TarFile, "makefile"), (docker_client, "raw_request"), (os, "symlink"), (os, "rename")]
    run = Runs()
    assert _cut_at(monkeypatch, step, places, lambda: nu.prepare("img", "9.9.9", str(opt), run))
    assert len(_versions(opt)) == 4  # the half one is there
    _only_good_ones_count(opt, tmp_path / "data")


def test_a_half_version_left_by_an_earlier_kiboto_goes_too(opt, tmp_path):
    (opt / "releases" / "2.1.6-20261228" / "backend").mkdir(parents=True)  # unpacked half way, no mark
    _only_good_ones_count(opt, tmp_path / "data")


def test_the_running_and_the_previous_version_stay_whatever_they_lack(opt):
    for name in ("2", "3"):
        os.unlink(opt / "releases" / name / "venv")
    nu.prune(str(opt), keep=1)
    assert _versions(opt) == ["2", "3"]


class _InOrder:
    """os.scandir with the names in order: the mark (.not-switched-to) goes long before the venv link."""

    def __init__(self, real, at):
        with real(at) as found:
            self.found = sorted(found, key=lambda e: e.name)

    def __enter__(self):
        return iter(self.found)

    def __exit__(self, *_a):
        return None


@pytest.mark.parametrize("step", range(1, 9))
def test_a_cut_while_a_failed_version_is_removed_costs_no_good_one(opt, tmp_path, monkeypatch, step):
    Docker(monkeypatch)
    run, scandir = Runs(), os.scandir
    run.fail = "import backend.runtime"  # it does not load here: fully unpacked, with its environment

    def fail():
        with monkeypatch.context() as m:
            m.setattr(shutil.os, "scandir", lambda at=".": _InOrder(scandir, at))
            nu.prepare("img", "9.9.9", str(opt), run)

    assert _cut_at(monkeypatch, step, [(os, "unlink"), (os, "rmdir")], fail)
    _only_good_ones_count(opt, tmp_path / "data")


def test_a_failed_version_frees_its_room_on_a_full_disk(opt, monkeypatch):
    Docker(monkeypatch, parts={k: v for k, v in IMAGE.items() if k != "static"})

    def full(*_a, **_k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(nu.os, "rename", full)
    with pytest.raises(nu.UpdateFailed, match="has no static"):
        nu.prepare("img", "9.9.9", str(opt), Runs())
    assert _versions(opt) == GOOD
