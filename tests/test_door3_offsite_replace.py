"""feat-offsite-replace (door3-1): an off-site version replaces an app on Kiboto OS.

The root service restores the version into a stage beside the app's folder keeping owners (the
existing offsite.restore), the web process stops the app, and the new root operation
apps.replace_folder swaps the folder's entries for the copy's (kept inside it) and removes the stage.
Here the door is the contract-keeping fake; its swap runs the real replace_here on temporary folders.
No restic, Docker or drive of this machine is reached."""

from __future__ import annotations

import os
import shutil

import pytest

from backend import runtime
from backend.services import app_replace_door, box_restore_swap, host_door, kept_copies, offsite_reader
from backend.services import app_restore_one as aro
from backend.services import offsite_backup as ob
from tests.test_mkt_app_restore_one import APP, _job, home, offsite  # noqa: F401  (fixtures)

STAGE = ".kiboto-app-replace-0123456789ab"


@pytest.fixture
def apps(tmp_path, monkeypatch):
    """An apps' folder (the door's record) with one app in it, and a stage holding a version's copy."""
    root = os.path.realpath(tmp_path / "appdata")
    folder = os.path.join(root, "kuma")
    os.makedirs(os.path.join(folder, "sub"))
    for name, text in (("kuma.db", "live"), ("only-today.txt", "made since"), ("sub/notes.txt", "today")):
        with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
            f.write(text)
    stage = os.path.join(root, STAGE)
    copy = os.path.join(stage, folder.lstrip("/"))
    os.makedirs(os.path.join(copy, "sub"))
    for name, text in (("kuma.db", "from the backup"), ("sub/notes.txt", "backed up"), ("new.txt", "new")):
        with open(os.path.join(copy, name), "w", encoding="utf-8") as f:
            f.write(text)
    from backend.services import apps_place

    monkeypatch.setattr(apps_place, "roots", lambda: [root])
    return {"root": root, "folder": folder, "stage": stage, "copy": copy}


def _text(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


def test_the_door_swaps_in_the_copy_and_keeps_what_was_there(apps):
    out = app_replace_door.replace_here(apps["folder"], apps["stage"], True)
    folder = apps["folder"]
    assert _text(folder, "kuma.db") == "from the backup" and _text(folder, "sub", "notes.txt") == "backed up"
    assert _text(folder, "new.txt") == "new" and _text(folder, "only-today.txt") == "made since"  # not in it: stays
    kept = out["kept"]
    assert os.path.dirname(kept) == folder and os.path.basename(kept).startswith(".kiboto.before-restore-")
    assert sorted(os.listdir(kept)) == ["kuma.db", "sub"] and _text(kept, "kuma.db") == "live"
    assert oct(os.stat(kept).st_mode & 0o777) == "0o700" and out["moved"] == 3
    assert not os.path.exists(apps["stage"])  # the stage is gone, only it
    assert kept_copies._deletable(kept) in ("", "outside_storage")  # named as Storage's kept copies are


def test_without_swap_only_the_stage_goes(apps):
    assert app_replace_door.replace_here(apps["folder"], apps["stage"], False) == {"kept": "", "moved": 0}
    assert not os.path.exists(apps["stage"]) and _text(apps["folder"], "kuma.db") == "live"


def test_nothing_changes_when_the_copy_is_missing_or_reached_through_a_link(apps, tmp_path):
    shutil.rmtree(os.path.join(apps["stage"], apps["folder"].lstrip("/").split("/")[0]))
    with pytest.raises(RuntimeError):
        app_replace_door.replace_here(apps["folder"], apps["stage"], True)
    assert _text(apps["folder"], "kuma.db") == "live" and not os.path.exists(apps["stage"])
    # a folder on the copy's way swapped for a link (to a folder the web process chose) is never followed
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "kuma").mkdir(parents=True)
    (elsewhere / "kuma" / "kuma.db").write_text("planted")
    os.makedirs(apps["stage"])
    parent = os.path.join(apps["stage"], os.path.dirname(apps["folder"]).lstrip("/"))
    os.makedirs(os.path.dirname(parent))
    os.symlink(elsewhere, parent)
    with pytest.raises(RuntimeError):
        app_replace_door.replace_here(apps["folder"], apps["stage"], True)
    assert _text(apps["folder"], "kuma.db") == "live" and (elsewhere / "kuma" / "kuma.db").read_text() == "planted"


def test_a_swap_that_fails_half_way_is_undone(apps, monkeypatch):
    real = os.rename
    seen = []

    def rename(src, dst, *, src_dir_fd=None, dst_dir_fd=None):
        seen.append(src)
        if src == "new.txt" and seen.count("new.txt") == 1:  # an entry only the copy has, put in place
            raise OSError(28, "No space left on device")
        return real(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr(app_replace_door.os, "rename", rename)
    with pytest.raises(OSError):
        app_replace_door.replace_here(apps["folder"], apps["stage"], True)
    left = sorted(os.listdir(apps["folder"]))
    assert left == ["kuma.db", "only-today.txt", "sub"] and _text(apps["folder"], "kuma.db") == "live"


@pytest.mark.parametrize(
    "folder",
    ["{root}/kuma/sub", "{root}/../kuma", "{root}/.hidden", "relative/kuma", "{root}", "/etc/kuma", "{root}/k\0"],
)
def test_the_door_refuses_any_other_folder(apps, folder):
    with pytest.raises((PermissionError, RuntimeError)):
        app_replace_door.replace_here(folder.format(root=apps["root"]), apps["stage"], False)
    assert os.path.exists(apps["stage"])


@pytest.mark.parametrize(
    "stage", ["{root}/.kiboto-app-replace-xyz", "{root}/kuma/" + STAGE, "/tmp/" + STAGE, "{root}/kuma", "{root}"]
)
def test_the_door_refuses_any_other_stage(apps, stage):
    with pytest.raises(PermissionError):
        app_replace_door.replace_here(apps["folder"], stage.format(root=apps["root"]), False)
    assert os.path.exists(apps["folder"]) and os.path.exists(apps["stage"])


def test_kibotos_own_folders_are_never_replaced(apps, monkeypatch):
    from backend import fsutil

    monkeypatch.setattr(fsutil, "protected_dirs", lambda: [apps["folder"]])
    with pytest.raises(PermissionError):
        app_replace_door.replace_here(apps["folder"], apps["stage"], True)
    monkeypatch.setattr(fsutil, "protected_dirs", lambda: [os.path.join(apps["folder"], "sub")])
    out = app_replace_door.replace_here(apps["folder"], apps["stage"], True)
    assert _text(apps["folder"], "sub", "notes.txt") == "today" and "sub" not in os.listdir(out["kept"])


def test_the_operation_takes_exactly_a_folder_a_stage_and_a_switch(apps, monkeypatch):
    monkeypatch.setattr(host_door, "_audit", lambda *a: None)
    args = {"folder": apps["folder"], "stage": apps["stage"], "swap": False}
    assert host_door.handle({"op": "apps.replace_folder", "args": args}, 0)["ok"] is True
    assert not os.path.exists(apps["stage"])
    for bad in ({**args, "swap": "yes"}, {**args, "repo_id": "x"}, {"folder": apps["folder"], "stage": apps["stage"]}):
        assert host_door.handle({"op": "apps.replace_folder", "args": bad}, 0)["ok"] is False
    refused = host_door.handle({"op": "apps.replace_folder", "args": {**args, "stage": "/etc"}}, 0)
    assert refused["ok"] is False and refused["kind"] == "permission"


def test_old_stages_a_restart_left_are_removed(apps, door_fake):
    fake = door_fake(lambda op, **a: app_replace_door.replace_here(**a))
    fresh = os.path.join(apps["root"], ".kiboto-app-replace-ffffffffffff")
    os.mkdir(fresh)
    os.utime(apps["stage"], (1000, 1000))
    assert app_replace_door.drop_old_stages(apps["folder"]) == [apps["stage"]]
    assert not os.path.exists(apps["stage"]) and os.path.isdir(fresh)  # one in use now stays
    assert [op for op, _ in fake.calls] == ["apps.replace_folder"]
    assert app_replace_door.drop_old_stages("/no/such/kuma") == []


# ---- the whole replace from App Center, on Kiboto OS ----


@pytest.fixture
def kiboto_os(home, offsite, monkeypatch, door_fake):  # noqa: F811
    """Kiboto OS: no root here; the door restores (copying the backup's folder into the stage) and
    swaps (the real replace_here). The app's folder is <apps' folder>/kuma."""
    from backend.services import apps_place

    root = os.path.realpath(home["apps"])
    monkeypatch.setattr(runtime, "without_root", lambda: True)
    monkeypatch.setattr(apps_place, "roots", lambda: [root])
    monkeypatch.setattr(ob, "_in_storage", lambda path: True)
    monkeypatch.setattr(ob, "_target_fits", lambda target: None)
    monkeypatch.setattr(kept_copies, "note", lambda path, origin, label="": noted.append((path, origin, label)) or "k1")
    noted: list[tuple[str, str, str]] = []
    state = {"code": "0", "swap_fails": False, "on_restore": None}

    def answer(op, **a):
        if op == "offsite.restore":
            assert a["path"] == str(home["folder"]) and os.path.basename(a["target"]).startswith(".kiboto-app-replace-")
            if state["on_restore"]:
                state["on_restore"]()
            if state["code"] == "0":
                shutil.copytree(offsite["saved"], a["target"] + a["path"], dirs_exist_ok=True)
            with open(offsite_reader.out_base(a["repo_id"]) + ".code", "w", encoding="utf-8") as f:
                f.write(state["code"])
            return {"done": True}
        if op == "offsite.stop_read":
            return True
        if op == "apps.replace_folder" and state["swap_fails"] and a["swap"]:
            app_replace_door.replace_here(a["folder"], a["stage"], False)
            raise RuntimeError("no room")
        return app_replace_door.replace_here(**a)

    fake = door_fake(answer)
    return {"fake": fake, "state": state, "noted": noted, "root": root}


def test_an_administrator_replaces_the_app_on_kiboto_os(home, offsite, kiboto_os):  # noqa: F811
    (home["folder"] / "kuma.db").write_text("live data")
    assert aro.sources(APP, admin=True)["replace_offsite"] is True
    res = aro.start(APP, "offsite:nas2:cafe1234", "replace", admin=True)
    assert _job(home, res["job"])["status"] == "done"
    assert (home["folder"] / "kuma.db").read_text() == "good"
    ops = [op for op, _ in kiboto_os["fake"].calls]
    assert ops == ["offsite.restore", "apps.replace_folder"]
    (_, swap) = kiboto_os["fake"].calls[1]
    assert swap["swap"] is True and swap["folder"] == str(home["folder"])
    [(kept, origin, label)] = kiboto_os["noted"]
    assert origin == "app_restore" and label == APP and (home["folder"] / os.path.basename(kept) / "kuma.db").exists()
    assert not [n for n in os.listdir(home["apps"]) if n.startswith(".kiboto-app-replace-")]


def test_app_managers_and_rclone_backups_get_a_copy_on_kiboto_os(home, offsite, kiboto_os):  # noqa: F811
    assert aro.sources(APP, admin=False)["replace_offsite"] is False
    with pytest.raises(aro.Refused) as e:
        aro.check(APP, "offsite:nas2:cafe1234", "replace", admin=False)
    assert e.value.code == "replace_here"
    offsite["repo"]["location"] = "rclone:b2:kiboto"
    with pytest.raises(aro.Refused) as e:
        aro.start(APP, "offsite:nas2:cafe1234", "replace", admin=True)
    assert e.value.code == "replace_here" and kiboto_os["fake"].calls == []
    assert aro.replace_offsite_here(str(home["folder"] / "sub"), True) is False  # not <apps' folder>/<name>
    assert aro.check(APP, "offsite:nas2:cafe1234", "copy", admin=False)["fits"]


def test_a_stop_while_the_backup_is_read_leaves_the_app_as_it_was(home, offsite, kiboto_os):  # noqa: F811
    (home["folder"] / "kuma.db").write_text("live data")
    holder = {}

    def stop():
        [job] = [j for j in home["jobs"].list(everyone=True)["active"] if j["kind"] == "restore"]
        holder["job"] = job["id"]
        assert home["jobs"].cancel(job["id"])

    kiboto_os["state"].update(code="1", on_restore=stop)
    aro.start(APP, "offsite:nas2:cafe1234", "replace", admin=True)
    assert _job(home, holder["job"])["status"] == "cancelled"
    assert (home["folder"] / "kuma.db").read_text() == "live data"
    ops = [(op, a.get("swap")) for op, a in kiboto_os["fake"].calls]
    assert ops == [("offsite.restore", None), ("offsite.stop_read", None), ("apps.replace_folder", False)]
    assert not [n for n in os.listdir(home["apps"]) if n.startswith(".kiboto-app-replace-")]


def test_a_failed_swap_starts_the_app_again(home, offsite, kiboto_os, monkeypatch):  # noqa: F811
    monkeypatch.setattr(box_restore_swap, "stop_apps_in", lambda path: [APP])
    kiboto_os["state"]["swap_fails"] = True
    res = aro.start(APP, "offsite:nas2:cafe1234", "replace", admin=True)
    job = _job(home, res["job"])
    assert job["status"] == "error" and "no room" in job["error"]
    assert home["docker"].posts().count("start") == 1
    assert (home["folder"] / "kuma.db").read_text() == "good"  # the copy of the backup was "good" before too
    assert kiboto_os["noted"] == []


def test_the_restore_never_falls_back_to_kibotos_own_user(monkeypatch):
    monkeypatch.setattr(
        ob,
        "_restore_plan",
        lambda *a: ({"id": "r1"}, ["restore", "--json", "abc", "--target", "/t", "--include", "/a"], ""),
    )

    def not_here(*a, **kw):
        raise offsite_reader.NotHere("no root service here")

    monkeypatch.setattr(offsite_reader, "run", not_here)
    with pytest.raises(ob.ResticError):
        ob.restore_keeping_owners("r1", "abc", "/a", "/t")
    monkeypatch.setattr(offsite_reader, "run", lambda *a, **kw: (3, "", "Fatal: wrong password\n"))
    with pytest.raises(ob.ResticError, match="wrong password"):
        ob.restore_keeping_owners("r1", "abc", "/a", "/t")

    def lost(*a, **kw):
        raise OSError("door down")

    monkeypatch.setattr(offsite_reader, "run", lost)
    with pytest.raises(ob.ResticError, match="could not be started"):
        ob.restore_keeping_owners("r1", "abc", "/a", "/t")


def test_the_api_lets_only_administrators_replace_on_kiboto_os(client, auth_headers, home, offsite, kiboto_os):  # noqa: F811
    r = client.get(f"/api/backup/app-restore/{APP}/sources", headers=auth_headers)
    assert r.status_code == 200 and r.json()["replace_offsite"] is True
    r = client.get(
        f"/api/backup/app-restore/{APP}/check",
        params={"source": "offsite:nas2:cafe1234", "how": "replace"},
        headers=auth_headers,
    )
    assert r.status_code == 200 and r.json()["how"] == "replace"
    from backend.api import backup as api

    class Manager:
        is_system = False

        def has_any_scope(self, *scopes):
            return False

    assert api._restore_admin(Manager()) is False and api._restore_admin(None) is False
