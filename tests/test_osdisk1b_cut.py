"""osdisk-1b: a removal cut off half way (a power cut) never costs a version to go back to, a log that was
turned over meanwhile stays, the result is for Kiboto alone, and who has to wait is told what is true."""

from __future__ import annotations

import logging
import os
import stat
import time

import pytest

from backend.services import help_checks, machine_screen, package_work, web_user
from backend.services import native_update as nu
from backend.services import system_disk_clean as sdc
from tests.test_osdisk1_clean import EXT4, _run, machine  # noqa: F401 (machine: a fixture)

DAY = 86400
KEPT = ["3", "4", "5"]
FILES = ["VERSION", "backend/a", "backend/b"]
ENV_FILES = [".ready", "bin/python", "lib/m"]


class Cut(BaseException):
    """The power goes: nothing after it runs."""


@pytest.fixture
def box(machine):  # noqa: F811
    """Five versions, a day apart, each with its Python environment; 5 runs and 4 ran before it."""
    p = machine / "opt"
    for i, n in enumerate("12345"):
        rel, venv = p / "releases" / n, p / "venvs" / f"k{n}"
        for at, names in ((rel, FILES), (venv, ENV_FILES)):
            for name in names:
                (at / name).parent.mkdir(parents=True, exist_ok=True)
                (at / name).write_text("x")
        os.symlink(venv, rel / "venv")
        os.utime(rel, (time.time() - (10 - i) * DAY,) * 2)
    os.symlink(p / "releases" / "5", p / "current")
    (p / "previous").write_text(f"{p}/releases/4\n")
    return p


def _clean(p):
    sdc.clean(EXT4, _run, str(p), str(p.parent / "data"), time.time())


CALLERS = [pytest.param(_clean, id="clean-up"), pytest.param(lambda p: nu.prune(str(p)), id="after an update")]


def _inside(folder):
    return sorted(os.path.relpath(os.path.join(top, n), folder) for top, _d, names in os.walk(folder) for n in names)


def _cut_after(monkeypatch, steps, work):
    """Runs `work` until that many files or folders were deleted. Whether it was cut off."""
    done = 0

    def counted(real):
        def delete(*a, **k):
            nonlocal done
            if done >= steps:
                raise Cut
            done += 1
            return real(*a, **k)

        return delete

    with monkeypatch.context() as m:
        m.setattr(os, "unlink", counted(os.unlink))
        m.setattr(os, "rmdir", counted(os.rmdir))
        try:
            work()
        except Cut:
            return True
    return False


def _all_whole(p):
    for n in os.listdir(p / "releases"):
        assert nu._release_named(n, str(p)) and _inside(p / "releases" / n) == FILES, n
        assert os.path.exists(p / "releases" / n / "venv" / ".ready"), n
    for n in os.listdir(p / "venvs"):  # one with .ready counts as finished: the next update would use it
        assert _inside(p / "venvs" / n) == ENV_FILES, n


@pytest.mark.parametrize("remove", CALLERS)
@pytest.mark.parametrize("steps", range(1, 24))  # 2 versions and 2 environments of 6 steps each: every place
def test_a_cut_leaves_no_half_version_and_the_same_three_stay(box, monkeypatch, remove, steps):
    assert _cut_after(monkeypatch, steps, lambda: remove(box))
    _all_whole(box)
    assert set(KEPT) <= set(os.listdir(box / "releases"))
    remove(box)
    _all_whole(box)
    assert sorted(os.listdir(box / "releases")) == KEPT
    assert sorted(os.listdir(box / "venvs")) == [f"k{n}" for n in KEPT]
    assert _inside(box / "downloads") == []


@pytest.mark.parametrize("steps", range(1, 5))
def test_a_cut_in_a_version_never_used_costs_no_good_one(box, monkeypatch, steps):
    """Its mark may be the first file that goes: without it the rest looked like the newest version."""
    new = box / "releases" / "6"
    for name in (nu.UNFINISHED, "VERSION", "backend"):
        new.mkdir(exist_ok=True)
        (new / name).write_text("x")
    m = {"kind": "update", "to": str(new)}
    assert _cut_after(monkeypatch, steps - 1, lambda: nu._drop_never_used(m, str(box)))
    assert not new.exists()
    nu.prune(str(box))
    assert sorted(os.listdir(box / "releases")) == KEPT


@pytest.mark.parametrize("remove", CALLERS)
def test_what_cant_be_moved_aside_stays_whole(box, monkeypatch, remove):
    def full(*_a, **_k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(nu.os, "rename", full)
    remove(box)
    _all_whole(box)
    assert len(os.listdir(box / "releases")) == 5 and len(os.listdir(box / "venvs")) == 5


@pytest.mark.parametrize("remove", CALLERS)
def test_a_version_that_stays_keeps_its_environment(box, monkeypatch, remove):
    real = os.rename

    def no_version(src, dst):
        if "/releases/" in str(src):
            raise OSError(28, "No space left on device")
        real(src, dst)

    monkeypatch.setattr(nu.os, "rename", no_version)
    remove(box)
    _all_whole(box)
    assert len(os.listdir(box / "releases")) == 5


def test_a_download_folder_that_is_a_link_is_not_used(box, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "film.mkv").write_text("someone's own")
    os.symlink(other, box / "downloads")
    _clean(box)
    nu.prune(str(box))
    assert os.listdir(other) == ["film.mkv"] and len(os.listdir(box / "releases")) == 5


def test_a_log_turned_over_since_it_was_listed_stays(machine):  # noqa: F811
    logs, old = machine / "log", time.time() - 40 * DAY
    for n in ("1", "2"):
        (logs / f"dpkg.log.{n}").write_text(f"old {n}")
        os.utime(logs / f"dpkg.log.{n}", (old, old))
    (logs / "dpkg.log").write_text("last month")
    with sdc._logs(EXT4, sdc.Sizes(EXT4), time.time()) as found:
        assert [f.name for f in found] == ["dpkg.log.1", "dpkg.log.2"]
        os.rename(logs / "dpkg.log.1", logs / "dpkg.log.3")
        os.rename(logs / "dpkg.log", logs / "dpkg.log.1")
        assert [f.name for f in sdc._remove(found)] == ["dpkg.log.2"]
    assert (logs / "dpkg.log.1").read_text() == "last month" and (logs / "dpkg.log.3").exists()


# --- the last result ------------------------------------------------------------------------------
def test_the_result_is_for_kibotos_group_alone(machine, monkeypatch):  # noqa: F811
    before = []
    group = os.getgroups()[-1] or 1
    monkeypatch.setattr(web_user, "_web_gid", lambda: group)
    monkeypatch.setattr(sdc.os, "fchown", lambda fd, uid, gid: before.append((uid, gid, os.path.exists(sdc.RESULT))))
    sdc._note({"bytes": 7})
    assert before == [(-1, group, False)]  # on the open file, before it has its name
    assert stat.S_IMODE(os.stat(sdc.RESULT).st_mode) == 0o640 and sdc.last_result() == {"bytes": 7}


def test_without_that_group_it_is_roots_alone_and_the_page_does_without(machine, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setattr(web_user, "_web_gid", lambda: 0)
    with caplog.at_level(logging.WARNING):
        sdc._note({"bytes": 7})
    assert stat.S_IMODE(os.stat(sdc.RESULT).st_mode) == 0o600 and "no group" in caplog.text

    def refused(*_a, **_k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("builtins.open", refused)
    assert sdc.last_result() == {}


# --- what others are told while the lock is held --------------------------------------------------
SAID = "Kiboto is changing its own files. Try again in a few minutes."


def test_who_waits_is_told_what_is_true_of_a_clean_up_too(tmp_path):
    with nu._update_lock(str(tmp_path)):
        with pytest.raises(ValueError, match=SAID) as e:
            package_work.refuse_while_updating(str(tmp_path))
        assert e.value.text == {"msg_key": "srv.kiboto_changing", "params": {}}
        with pytest.raises(nu.UpdateBusy, match=SAID), nu._update_lock(str(tmp_path)):
            pass


@pytest.mark.parametrize("path", ["/api/system/host-set/apply", "/api/system/host-set/debian"])
def test_the_page_says_it_in_the_readers_language(client, auth_headers, monkeypatch, tmp_path, path):
    from backend import machine_key
    from backend.services import boot_environments

    monkeypatch.setattr(machine_key, "active", lambda: True)
    monkeypatch.setattr(boot_environments, "running_from_copy", lambda: False)
    monkeypatch.setattr("backend.api.machine.confirm_or_raise", lambda *a, **k: None)
    monkeypatch.setattr(package_work, "PREFIX", str(tmp_path))
    monkeypatch.setattr("backend.door.via", lambda _op, here, **_a: package_work.refuse_while_updating())
    monkeypatch.setattr("backend.services.host_set.start", package_work.refuse_while_updating)
    monkeypatch.setattr("backend.services.debian_updates.start", package_work.refuse_while_updating)
    with nu._update_lock(str(tmp_path)):
        r = client.post(path, headers=auth_headers, json={})
    assert r.status_code == 409 and r.json()["detail"] == SAID
    assert r.json()["error"] == "conflict" and r.json()["text"]["msg_key"] == "srv.kiboto_changing"


def test_the_machines_own_screen_and_help_say_it_too(monkeypatch):
    from backend.api import system
    from backend.machine_screen import help_pages
    from backend.services import host_power, screen_program

    monkeypatch.setattr(system.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(host_power, "can", lambda _what: {"ok": True})
    monkeypatch.setattr(package_work, "update_at_work", lambda *_a: True)
    power = machine_screen.Power(machines_first=None, reboot=None, in_the_way=system.nothing_in_the_way)
    assert machine_screen.restart(power) == {"ok": False, "why": f"Not now: {SAID}"}
    assert screen_program.without_kiboto() == f"Not now: {SAID}"
    assert help_checks.busy(lambda *_a, **_k: (0, "")) == "update"
    for page in (help_pages.not_now, help_pages.kiboto_row):
        said = str(page(help_pages.Facts(kiboto="stopped", busy="update")))
        assert "Kiboto is changing its own files" in said and "update" not in said.lower()
