"""ADR 0008: apps and their data in the off-site backups, and a whole-box restore that brings the
apps back after their files."""

import io
import json
import os
import time

import pytest

from backend import config
from backend.services import (
    app_catalog,
    apps_back,
    backup_apps,
    backup_verdict,
    box_restore,
    box_restore_apps,
    box_restore_flag,
)
from backend.services import offsite_backup as ob

DIGEST = "sha256:" + "a" * 64
OTHER = "sha256:" + "b" * 64


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A machine set up for Kiboto: shares and the apps' folder on the storage, a stand-in Docker."""
    storage = tmp_path / "storage"
    root = storage / "appdata"
    (root / "wiki" / "db").mkdir(parents=True)
    (root / "wiki" / "docker-compose.yml").write_text("services:\n  web:\n    image: wiki:2\n")
    (root / "notes").mkdir()
    (root / "notes" / "compose.yaml").write_text("services:\n  app:\n    image: notes:1\n")
    (storage / "family").mkdir()
    (storage / "media").mkdir()
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(storage)])
    monkeypatch.setattr(app_catalog, "default_storage_root", lambda: str(root))
    monkeypatch.setattr(backup_apps, "_managed_host", lambda: True)
    monkeypatch.setattr(backup_apps, "SETTINGS_FILE", str(tmp_path / "backup_apps.json"))
    monkeypatch.setattr(box_restore_flag, "FLAG_FILE", str(tmp_path / "box_restore.json"))
    monkeypatch.setattr(ob, "REPOS_FILE", str(tmp_path / "repos.json"))
    monkeypatch.setattr(ob, "KEY_DIR", str(tmp_path / "keys"))
    monkeypatch.setattr(ob, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(ob, "SETTINGS_DIR", str(tmp_path / "offsite-settings"))
    from backend.services import start_order

    monkeypatch.setattr(start_order, "order_file", lambda: str(tmp_path / "start_order.json"))  # empty: name order
    calls = []
    rows = [
        {
            "Id": "w1",
            "State": "running",
            "Image": "wiki:2",
            "ImageID": "sha256:img-wiki",
            "Labels": {
                "com.docker.compose.project": "wiki",
                "com.docker.compose.project.working_dir": str(root / "wiki"),
                "com.docker.compose.service": "web",
            },
            "Mounts": [
                {"Type": "bind", "Source": str(root / "wiki" / "db"), "Destination": "/db"},
                {"Type": "bind", "Source": str(storage / "media"), "Destination": "/media"},
                {"Type": "bind", "Source": "/etc/localtime", "Destination": "/etc/localtime"},
                {"Type": "volume", "Name": "wiki_cache", "Source": "/var/lib/docker/volumes/wiki_cache"},
            ],
        },
        {
            "Id": "n1",
            "State": "exited",
            "Image": "notes:1",
            "ImageID": "sha256:img-notes",
            "Labels": {
                "com.docker.compose.project": "notes",
                "com.docker.compose.project.working_dir": str(root / "notes"),
                "com.docker.compose.service": "app",
            },
            "Mounts": [],
        },
        {  # a stack outside the apps' folder is the host's, not an app of this backup
            "Id": "x1",
            "State": "running",
            "Image": "other",
            "Labels": {"com.docker.compose.project": "other", "com.docker.compose.project.working_dir": "/opt/other"},
        },
    ]

    def request(method, path, body=None, timeout=15.0, headers=None):
        calls.append((method, path))
        if path.startswith("/containers/json"):
            return 200, rows
        if path == "/images/sha256:img-wiki/json":
            return 200, {"RepoDigests": [f"docker.io/library/wiki@{DIGEST}", f"mirror.io/wiki@{OTHER}"]}
        if path.endswith(("/stop?t=60", "/start")):
            return 204, None
        return 404, {}

    monkeypatch.setattr(backup_apps, "_docker", lambda: request)
    return type("Box", (), {"storage": storage, "root": root, "calls": calls, "rows": rows, "request": request})()


# ---- in the backup ----


def test_the_apps_are_asked_of_docker_by_where_their_folder_is(box, monkeypatch):
    found = backup_apps.projects(box.rows, str(box.root), managed_host=True)
    assert sorted(found) == ["notes", "wiki"]
    # on a host Kiboto runs on as a container, only the apps Kiboto made count
    box.rows[1]["Labels"]["com.kiboto.managed"] = "1"
    assert sorted(backup_apps.projects(box.rows, str(box.root), managed_host=False)) == ["notes"]
    assert backup_apps.summary()["count"] == 2
    assert backup_apps.containers(lambda *a, **k: (_ for _ in ()).throw(OSError("no socket"))) == []


def test_on_a_host_only_the_folders_of_apps_kiboto_made_are_in_the_entry(box, monkeypatch):
    monkeypatch.setattr(backup_apps, "_managed_host", lambda: False)
    box.rows[1]["Labels"]["com.kiboto.managed"] = "1"
    assert backup_apps.folders() == [str(box.root / "notes")]


def test_apps_and_their_data_add_the_apps_folder_only_to_a_backup_that_holds_them(box):
    repo = {"paths": [str(box.storage / "family")], "apps": False}
    assert backup_apps.paths_for(repo) == [str(box.storage / "family")]
    assert backup_apps.paths_for({**repo, "apps": True}) == [str(box.storage / "family"), str(box.root)]
    # a backup of the whole storage already holds the apps' folder: not twice
    assert backup_apps.paths_for({"paths": [str(box.storage)], "apps": True}) == [str(box.storage)]


def test_the_list_of_apps_names_digests_and_what_is_outside_the_copy(box):
    data = backup_apps.manifest([str(box.root)])
    assert data["edition"] == "os" and data["folder"] == str(box.root)
    wiki = next(a for a in data["apps"] if a["name"] == "wiki")
    assert wiki["images"] == [{"service": "web", "image": "wiki:2", "digest": DIGEST}]
    assert wiki["in_copy"] is True and len(wiki["compose_sha256"]) == 64
    assert wiki["outside"] == [str(box.storage / "media")]  # the media share is not in this copy
    assert wiki["volumes"] == ["wiki_cache"]
    assert str(box.root / "wiki" / "db") in wiki["folders"] and "/etc/localtime" not in wiki["folders"]
    assert backup_apps.outside_lines(data) == [
        {"app": "wiki", "folders": [str(box.storage / "media")], "volumes": ["wiki_cache"]}
    ]
    # a backup without the apps names nothing as left out: all of it is
    assert backup_apps.outside_lines(backup_apps.manifest([str(box.storage / "family")])) == []


def test_an_app_marked_stop_while_backing_up_stops_for_the_copy_and_starts_again(box):
    assert backup_apps.stop_list() == []  # off for every app until a person marks one
    assert backup_apps.set_stop("wiki", True) == ["wiki"]
    with pytest.raises(ValueError):
        backup_apps.set_stop("../x", True)
    with pytest.raises(RuntimeError), backup_apps.stopped_for_backup([str(box.root)]) as stopped:
        assert stopped == ["wiki"]
        assert ("POST", "/containers/w1/stop?t=60") in box.calls
        raise RuntimeError("the copy failed")
    assert box.calls[-1] == ("POST", "/containers/w1/start")  # started again whatever happened
    box.calls.clear()
    with backup_apps.stopped_for_backup([str(box.storage / "family")]) as stopped:
        assert stopped == []  # its folder is not in this backup
    assert not [c for c in box.calls if c[0] == "POST"]
    backup_apps.set_stop("wiki", False)
    assert backup_apps.summary()["stop"] == []


def _run_backup(monkeypatch, repo_id):
    seen = {}

    def run(repo, args, **kw):
        if args[0] == "backup":
            seen["paths"] = args[args.index(".RecycleBin") + 1 :]
        return 0, ""

    def restic(repo, args, **kw):
        if args[0] == "backup" and ob.SETTINGS_TAG in args:
            with open(os.path.join(args[-1], backup_apps.MANIFEST)) as f:
                seen["listed"] = json.load(f)
        return ""

    from backend.services import backup_engine, backup_hooks

    monkeypatch.setattr(backup_hooks, "run_dumps", lambda paths: seen.setdefault("dumped", paths) and [])
    monkeypatch.setattr(ob, "_unlock", lambda repo: None)
    monkeypatch.setattr(ob, "_run", run)
    monkeypatch.setattr(ob, "run_restic", restic)
    monkeypatch.setattr(ob, "_run_full", lambda *a, **k: (0, "", ""))
    monkeypatch.setattr(ob, "recovery_key", lambda rid: "k" * 32)
    monkeypatch.setattr(backup_engine, "generate_backup_zip_stream", lambda passphrase="": io.BytesIO(b"zip"))
    seen["result"] = ob.backup(repo_id)
    return seen


def test_a_backup_with_the_apps_copies_and_dumps_their_folder_and_lists_them(box, monkeypatch):
    ob.save_repo("usb", "USB", str(box.storage / "usb"), [str(box.storage / "family")], hour=None, apps=True)
    ob._update("usb", initialized=True)
    seen = _run_backup(monkeypatch, "usb")
    assert seen["paths"] == [str(box.storage / "family"), str(box.root)]
    assert seen["dumped"] == seen["paths"]
    assert [a["name"] for a in seen["listed"]["apps"]] == ["notes", "wiki"]
    repo = ob.get_repo("usb")
    assert repo["apps_seen"] == 2 and repo["apps_outside"][0]["app"] == "wiki"
    assert seen["result"]["apps_stopped"] == []


def test_a_backup_made_before_is_never_widened_by_itself(box, monkeypatch):
    ob.save_repo("old", "Old", str(box.storage / "usb"), [str(box.storage / "family")], hour=None)
    assert ob.get_repo("old")["apps"] is False and ob.get_repo("old")["apps_offered"] is False
    ob.save_repo("old", "Old", str(box.storage / "usb"), [str(box.storage / "family")], hour=3)
    assert ob.get_repo("old")["apps"] is False  # saving it again keeps it as it was
    ob._update("old", initialized=True)
    seen = _run_backup(monkeypatch, "old")
    assert seen["paths"] == [str(box.storage / "family")]
    assert ob.get_repo("old")["apps_seen"] == 2  # the apps were there: the verdict says so
    assert ob.set_apps("old", True)["apps"] is True
    ob.save_repo("old", "Old", str(box.storage / "usb"), [str(box.storage / "family")])
    assert ob.get_repo("old")["apps"] is True
    assert ob.set_apps("old", False)["apps_offered"] is True  # "Not now" is not asked again
    # a backup of only the apps needs no shared folder
    ob.save_repo("apps", "Apps", str(box.storage / "usb2"), [], hour=None, apps=True)
    with pytest.raises(ValueError, match="at least one folder"):
        ob.save_repo("none", "None", str(box.storage / "usb3"), [], hour=None)


def test_a_backup_of_only_the_apps_with_no_apps_folder_says_so(box, monkeypatch):
    ob.save_repo("apps", "Apps", str(box.storage / "usb"), [], hour=None, apps=True)
    ob._update("apps", initialized=True)
    monkeypatch.setattr(backup_apps, "folders", lambda request=None: [])
    with pytest.raises(ob.ResticError, match="Nothing to back up"):
        ob.backup("apps")


def test_the_settings_copy_never_keeps_an_earlier_list(box, monkeypatch, tmp_path):
    folder = tmp_path / "offsite-settings" / "usb"
    folder.mkdir(parents=True)
    (folder / backup_apps.MANIFEST).write_text("{}")
    from backend.services import backup_engine

    monkeypatch.setattr(ob, "recovery_key", lambda rid: "k" * 32)
    monkeypatch.setattr(ob, "run_restic", lambda *a, **k: "")
    monkeypatch.setattr(backup_engine, "generate_backup_zip_stream", lambda passphrase="": io.BytesIO(b"zip"))
    ob.backup_settings({"id": "usb", "name": "USB"})
    assert not (folder / backup_apps.MANIFEST).exists()


def test_the_verdict_says_when_apps_are_in_no_backup():
    repo = {"id": "r", "name": "USB", "location": "rclone:x:y", "apps_seen": 3, "apps": False}
    assert backup_verdict._apps_issues([repo]) == [
        {"name": None, "id": None, "engine": "offsite", "kind": "apps_out", "count": 3}
    ]
    assert backup_verdict._apps_issues([repo, {**repo, "id": "s", "apps": True}]) == []
    assert backup_verdict._apps_issues([{**repo, "apps_seen": 0}]) == []


# ---- the whole-box restore: where it stands ----


def test_apps_wait_while_a_whole_box_restore_brings_their_files_back(box, monkeypatch):
    monkeypatch.setattr(ob, "list_repos", lambda: [{"id": "usb", "location": "/mnt/disks/usb/b"}])
    assert box_restore_apps.state() == {"state": "none"} and not box_restore_apps.holds_apps()
    box_restore_apps.begin("/mnt/disks/usb/b", "abcd1234")
    st = box_restore_apps.state()
    assert st["state"] == "files_pending" and st["repo"] == "usb"  # the old id, back with the settings
    started = []
    monkeypatch.setattr(apps_back, "waiting", lambda root, request: started.append(root) or [])
    assert apps_back.start_all(request=lambda *a, **k: (200, [])) == {}
    assert started == []  # not even looked for
    box_restore_apps.files_done(box_restore_apps.restore_token())
    assert box_restore_apps.state()["state"] == "apps_pending" and box_restore_apps.holds_apps()
    assert box_restore_apps.clear() is True and not box_restore_apps.holds_apps()
    assert box_restore_apps.clear() is False
    apps_back.start_all(request=lambda *a, **k: (200, []))
    assert started  # no restore under way: as before


def test_the_settings_restore_starts_the_whole_box_restore(box, monkeypatch, tmp_path):
    repo = {"id": "usb", "name": "USB", "location": "/mnt/disks/usb/b"}
    monkeypatch.setattr(ob, "get_repo", lambda rid: repo)
    monkeypatch.setattr(ob, "settings_copies", lambda rid: [{"id": "abcd1234", "time": "t", "paths": ["/s"]}])

    def restic(repo_, args, timeout=0):
        target = args[args.index("--target") + 1]
        os.makedirs(os.path.join(target, "s"))
        open(os.path.join(target, "s", ob.SETTINGS_FILE), "wb").close()
        return ""

    monkeypatch.setattr(ob, "run_restic", restic)
    monkeypatch.setattr(ob, "recovery_key", lambda rid: "k" * 32)
    from backend.services import backup_engine

    monkeypatch.setattr(backup_engine, "restore_backup_archive", lambda f, **kw: {"restored": 3})
    monkeypatch.setattr(box_restore, "restart_to_apply", lambda: {"restarting": False})
    assert box_restore.restore_settings("usb")["restored"] == 3
    flag = json.loads((tmp_path / "box_restore.json").read_text())
    assert flag["state"] == "files_pending" and flag["location"] == repo["location"]


def test_the_restore_flag_is_never_in_a_settings_export():
    from backend.services import backup_engine

    assert "box_restore.json" in backup_engine.BACKUP_EXCLUSIONS


# ---- the files step ----


def test_the_apps_folders_come_first_and_replace_only_what_was_made_since(box):
    family, apps = str(box.storage / "family"), str(box.root)
    # no whole-box restore: as before, nothing is overwritten
    assert box_restore_apps.overwrite_modes([family, apps]) == {family: "never", apps: "never"}
    assert box_restore_apps.apps_first([family, apps]) == [family, apps]
    box_restore_apps.begin("/x", "abcd1234")
    assert box_restore_apps.apps_first([family, apps]) == [apps, family]
    assert box_restore_apps.overwrite_modes([family]) == {family: "never"}  # no app folder in it
    # the app folders hold files from before the settings came back: the page asks
    with pytest.raises(box_restore_apps.AskFirst) as asked:
        box_restore_apps.overwrite_modes([family, apps])
    assert asked.value.folders == [apps]
    assert box_restore_apps.overwrite_modes([family, apps], answer=False)[apps] == "never"
    assert box_restore_apps.overwrite_modes([family, apps])[apps] == "never"  # the answer is kept
    box_restore_apps.mark("files_pending", apps_overwrite=None)
    assert box_restore_apps.overwrite_modes([family, apps], answer=True) == {family: "never", apps: "always"}


def test_an_empty_or_new_apps_folder_is_put_back_without_asking(box, tmp_path):
    fresh = box.storage / "fresh"
    fresh.mkdir()
    box_restore_apps.begin("/x", "abcd1234")
    box_restore_apps.mark("files_pending", settings_at=time.time() - 60)
    (fresh / "db.sqlite").write_text("made by an app that started too early")
    assert not box_restore_apps.holds_older(str(fresh), time.time() - 60)
    assert box_restore_apps.holds_older(str(box.root), time.time() + 60)
    assert box_restore_apps.holds_older(str(fresh), 0, limit=1) is False
    assert box_restore_apps.holds_older(str(fresh), time.time() + 60, limit=1) is True
    (fresh / "two.txt").write_text("more than the limit")
    assert box_restore_apps.holds_older(str(fresh), 0, limit=1) is True  # too big to look through
    os.utime(box.root, (time.time(), time.time()))
    for top, dirs, files in os.walk(box.root):
        for n in dirs + files:
            os.utime(os.path.join(top, n), (time.time(), time.time()))
    assert box_restore_apps.overwrite_modes([str(box.root)]) == {str(box.root): "always"}


def test_the_files_restore_puts_the_apps_folder_back_first(box, monkeypatch):
    repo = {"id": "usb", "name": "USB", "location": "/l"}
    family, apps = str(box.storage / "family"), str(box.root)
    monkeypatch.setattr(ob, "get_repo", lambda rid: repo)
    monkeypatch.setattr(ob, "snapshots", lambda rid: [{"id": "abcd1234", "time": "t", "paths": [family, apps]}])
    box_restore_apps.begin("/l", "s1")
    box_restore_apps.mark("files_pending", apps_overwrite="always")
    _, runs, paths = box_restore._files_plan("usb", "latest")
    assert paths == [apps, family]
    assert runs[0][-1] == "always" and runs[1][-1] == "never"
    ran = []
    monkeypatch.setattr(ob, "_start", lambda rid, fn, *a, **k: fn(*a, **k))
    monkeypatch.setattr(ob, "_run", lambda repo_, args, **kw: ran.append(args[2]) or (0, ""))
    from backend.services import box_restore_swap

    monkeypatch.setattr(box_restore_swap, "stop_apps_in", lambda path: [])  # no Docker in tests
    box_restore.start_files_restore("usb")
    assert ran == [f"abcd1234:{apps}", f"abcd1234:{family}"]
    assert box_restore_apps.state()["state"] == "apps_pending"


# ---- the apps step ----


FILES_ID = "abcd1234" + "a" * 56


def _version(monkeypatch, listing, copies=None):
    repo = {"id": "usb", "location": "/l"}
    monkeypatch.setattr(ob, "get_repo", lambda rid: repo)
    monkeypatch.setattr(
        ob,
        "snapshots",
        lambda rid: [{"id": "abcd1234", "full_id": FILES_ID, "time": "2026-12-03T02:00:05.5+00:00", "paths": ["/p"]}],
    )
    monkeypatch.setattr(
        ob,
        "settings_copies",
        lambda rid: (
            copies
            or [
                {"id": "later111", "time": "2026-12-04T02:00:00Z", "paths": ["/data/s/usb"]},
                {
                    "id": "same2222",
                    "files_id": FILES_ID,
                    "time": "2026-12-03T02:00:00.999999+00:00",
                    "paths": ["/data/s/usb"],
                },
            ]
        ),
    )
    dumped = []

    def restic(repo_, args, timeout=0):
        dumped.append(args)
        if isinstance(listing, Exception):
            raise listing
        return json.dumps({"files_id": FILES_ID, **listing})

    monkeypatch.setattr(ob, "run_restic", restic)
    return dumped


def test_the_apps_of_a_version_come_from_the_settings_copy_of_the_same_run(box, monkeypatch):
    listing = {
        "database_exports": [{"name": "wiki-db", "ok": False, "error": "private"}],
        "edition": "os",
        "apps": [
            {"name": "wiki", "folder": str(box.root / "wiki"), "images": []},
            {"name": "gone", "folder": str(box.root / "gone"), "images": []},
            {"name": "bad", "folder": "relative"},
        ],
    }
    dumped = _version(monkeypatch, listing)
    monkeypatch.setattr(
        ob,
        "snapshots",
        lambda rid: [
            {"id": "abcd1234", "full_id": FILES_ID, "time": "2026-12-03T02:00:05.5+00:00", "paths": [str(box.root)]}
        ],
    )
    out = box_restore_apps.version_apps("usb", "latest")
    assert out["database_exports"] == [{"name": "wiki-db", "ok": False}]
    assert dumped[0] == ["dump", "same2222", "/data/s/usb/apps.json"]  # not the later run's list
    assert out["found"] and [a["name"] for a in out["apps"]] == ["wiki", "gone"]
    assert out["apps"][0]["here"] is True and out["apps"][1]["here"] is False
    assert out["apps"][0]["in_version"] is True
    with pytest.raises(ValueError):
        box_restore_apps.version_apps("usb", "../x")
    with pytest.raises(KeyError):
        box_restore_apps.version_apps("usb", "ffffffff")


def test_yesterdays_list_is_not_used_when_todays_settings_failed(box, monkeypatch):
    listing = {"apps": [{"name": "old", "folder": "/p/old"}]}
    prior = {"id": "abcd1111", "time": "2026-12-02T02:00:00Z", "files_id": "a" * 64}
    dumped = _version(monkeypatch, listing, copies=[prior])
    assert not box_restore_apps.version_apps("usb")["found"]
    assert not dumped
    # Even at the same instant a legacy copy cannot prove which files it accompanied.
    dumped = _version(monkeypatch, listing, copies=[{"id": "abcd2222", "time": "2026-12-03T02:00:05.5+00:00"}])
    assert not box_restore_apps.version_apps("usb")["found"]
    assert not dumped


def test_a_manifest_must_match_the_full_file_id_and_come_from_one_copy(box, monkeypatch):
    listing = {"apps": [{"name": "old", "folder": "/p/old"}]}
    _version(monkeypatch, {**listing, "files_id": FILES_ID[:8] + "f" * 56})
    assert not box_restore_apps.version_apps("usb")["found"]
    _version(monkeypatch, {**listing, "error": "could not list apps"})
    assert not box_restore_apps.version_apps("usb")["found"]
    duplicate = {"files_id": FILES_ID}
    dumped = _version(monkeypatch, listing, copies=[duplicate, duplicate])
    assert not box_restore_apps.version_apps("usb")["found"]
    assert not dumped


def test_restore_stays_on_the_files_of_its_settings_after_another_backup(box, monkeypatch):
    _version(monkeypatch, {"apps": []})
    extra = {"id": "abcd1234", "full_id": FILES_ID[:8] + "f" * 56}
    match = {"id": "abcd1234", "full_id": FILES_ID, "paths": [str(box.root)]}
    monkeypatch.setattr(ob, "snapshots", lambda rid: [extra, match])
    with pytest.raises(KeyError):  # ambiguous short ID
        box_restore_apps.version_apps("usb", "abcd1234")
    assert not box_restore_apps.version_apps("usb", "latest")["found"]
    box_restore_apps.begin("/l", "same2222", FILES_ID)
    assert box_restore_apps.version_apps("usb")["found"]
    _, args, _ = box_restore._files_plan("usb", "latest", apps_overwrite=False)
    assert args[0][2] == f"{FILES_ID}:{box.root}"
    with pytest.raises(KeyError):
        box_restore._files_plan("usb", extra["full_id"])
    monkeypatch.setattr(ob, "snapshots", lambda rid: [extra])
    with pytest.raises(KeyError):  # retention removed the matching files
        box_restore_apps.version_apps("usb")


@pytest.mark.parametrize("settings_first", [True, False])
def test_app_retries_keep_the_exact_version_until_explicitly_finished(box, monkeypatch, settings_first):
    listing = {"apps": [{"name": "wiki", "folder": str(box.root / "wiki")}]}
    _version(monkeypatch, listing)
    if settings_first:
        box_restore_apps.begin("/l", "same2222", FILES_ID)
        box_restore_apps.files_done(box_restore_apps.restore_token())
    monkeypatch.setattr(box_restore_apps, "_run_later", lambda fn: fn())
    monkeypatch.setattr(ob, "list_repos", lambda: [{"id": "usb", "location": "/l"}])
    seen = []

    def restore(app, tags):
        seen.append(tags)
        return {"status": "started"} if tags else {"status": "needs_tag_ok", "image": "wiki:2"}

    monkeypatch.setattr(box_restore_apps, "restore_one", restore)
    box_restore_apps.start_apps("usb", "latest", ["wiki"])
    assert box_restore_apps.state()["files_id"] == FILES_ID
    assert box_restore_apps.state()["state"] == "done"
    assert not box_restore_apps.holds_apps()
    monkeypatch.setattr(box_restore_flag, "RUN", "after-restart")
    original = ob.snapshots("usb")[0]
    newer = {**original, "full_id": FILES_ID[:8] + "b" * 56}
    versions = [newer, original]
    monkeypatch.setattr(ob, "snapshots", lambda rid: versions)
    repo = ob.get_repo("usb")
    from backend.api import offsite

    assert box_restore_apps.pick_version(repo, versions, "latest") == original
    assert offsite.version_apps("usb", newer["full_id"])["found"] is False
    assert offsite.version_apps("usb", "latest")["files_id"] == FILES_ID
    assert box_restore_apps.state()["files_id"] == FILES_ID
    with pytest.raises(ValueError, match="another backup"):
        box_restore_apps.pick_version({"location": "/other"}, versions, "latest")
    with pytest.raises(KeyError):
        box_restore_apps.start_apps("usb", newer["full_id"], ["wiki"], ["wiki:2"])
    box_restore_apps.start_apps("usb", "latest", ["wiki"], ["wiki:2"])
    assert seen == [[], ["wiki:2"]]
    versions.remove(original)
    with pytest.raises(KeyError):
        box_restore_apps.start_apps("usb", "latest", ["wiki"])
    assert seen == [[], ["wiki:2"]]
    assert box_restore_apps.clear()
    assert box_restore_apps.pick_version(repo, versions, "latest") == newer


def test_restarted_app_job_and_old_unpinned_summary_never_choose_newer_files(box, monkeypatch):
    repo = {"location": "/l"}
    versions = [{"full_id": "b" * 64}, {"full_id": FILES_ID}]
    box_restore_flag.write({"location": "/l", "state": "apps_running", "run": "old", "files_id": FILES_ID})
    assert box_restore_flag.settle_stale()
    assert box_restore_apps.pick_version(repo, versions, "latest") == versions[1]
    box_restore_apps.mark("done", files_id="")
    with pytest.raises(ValueError, match="select"):
        box_restore_apps.pick_version(repo, versions, "latest")


def test_legacy_settings_keep_the_selected_files_for_the_apps_step(box, monkeypatch):
    _version(monkeypatch, {"apps": []})
    first = {"id": "abcd1234", "full_id": FILES_ID, "paths": [str(box.root)]}
    newer = {**first, "full_id": "c" * 64}
    monkeypatch.setattr(ob, "snapshots", lambda rid: [newer, first])
    box_restore_apps.begin("/l", "legacy")
    box_restore._files_plan("usb", FILES_ID, apps_overwrite=False)
    box_restore_apps.files_done(box_restore_apps.restore_token())
    assert box_restore_apps.version_apps("usb", "latest")["files_id"] == FILES_ID


def test_a_version_made_before_the_list_existed_has_no_apps(box, monkeypatch):
    _version(monkeypatch, ob.ResticError("path not found"))
    out = box_restore_apps.version_apps("usb", "abcd1234")
    assert out["found"] is False and out["apps"] == []
    with pytest.raises(ValueError, match="no list of apps"):
        box_restore_apps.start_apps("usb", "abcd1234", ["wiki"])


def _docker(images, tag_status=201):
    calls = []

    def request(method, path, body=None, timeout=15.0, headers=None):
        calls.append((method, path))
        if method == "GET" and path.startswith("/images/"):
            name = path[len("/images/") : -len("/json")]
            return (200, images[name]) if name in images else (404, {})
        if "/tag?" in path:
            return tag_status, None
        return 404, {}

    return request, calls


def test_the_image_comes_back_at_the_digest_it_ran(box):
    img = {"image": "wiki:2", "digest": DIGEST}
    request, calls = _docker({"wiki:2": {"RepoDigests": [f"wiki@{DIGEST}"]}})
    assert box_restore_apps.image_ready(img, [], request, lambda ref: (False, "not asked")) == ""
    request, calls = _docker({})
    pulled = []
    assert box_restore_apps.image_ready(img, [], request, lambda ref: pulled.append(ref) or (True, "")) == ""
    assert pulled == [f"wiki@{DIGEST}"]
    assert ("POST", f"/images/wiki@{DIGEST}/tag?repo=wiki&tag=2") in calls  # named as the file asks
    # a file that pins the digest itself, and an image built here, are left to the apply
    assert box_restore_apps.image_ready({"image": f"wiki:2@{DIGEST}", "digest": DIGEST}, [], request, None) == ""
    assert box_restore_apps.image_ready({"image": "local", "digest": ""}, [], request, None) == ""
    request, _ = _docker({}, tag_status=500)
    assert "did not name" in box_restore_apps.image_ready(img, [], request, lambda ref: (True, ""))


def test_a_digest_gone_from_its_registry_waits_for_a_yes(box):
    img = {"image": "wiki:2", "digest": DIGEST}
    request, _ = _docker({"wiki:2": {"RepoDigests": [f"wiki@{OTHER}"]}})
    why = box_restore_apps.image_ready(img, [], request, lambda ref: (False, "manifest unknown"))
    assert why == "manifest unknown"
    never = lambda ref: pytest.fail("no pull once the person said yes")  # noqa: E731
    assert box_restore_apps.image_ready(img, ["wiki:2"], request, never) == ""


def test_each_app_starts_from_its_restored_folder_or_says_why_not(box, monkeypatch):
    request, _ = _docker({})
    wiki = {"name": "wiki", "folder": str(box.root / "wiki"), "images": [], "outside": []}
    applied = []
    monkeypatch.setattr(
        apps_back, "start_one", lambda name, root, folder="": applied.append((name, root, folder)) or ""
    )
    assert box_restore_apps.restore_one(wiki, [], request, None) == {"status": "started"}
    assert applied == [("wiki", str(box.root), str(box.root / "wiki"))]
    assert box_restore_apps.restore_one({**wiki, "folder": str(box.root / "gone")}, [], request, None) == {
        "status": "no_files"
    }
    missing = str(box.storage / "films")
    assert box_restore_apps.restore_one({**wiki, "outside": [missing]}, [], request, None) == {
        "status": "folders_missing",
        "folders": [missing],
    }
    gone = {**wiki, "images": [{"image": "wiki:2", "digest": DIGEST}]}
    out = box_restore_apps.restore_one(gone, [], request, lambda ref: (False, "manifest unknown"))
    assert out == {"status": "needs_tag_ok", "image": "wiki:2", "error": "manifest unknown"}
    monkeypatch.setattr(apps_back, "start_one", lambda name, root, folder="": "needs_ok")
    assert box_restore_apps.restore_one(wiki, [], request, None) == {"status": "needs_ok"}
    monkeypatch.setattr(apps_back, "start_one", lambda name, root, folder="": "image q could not be downloaded")
    assert box_restore_apps.restore_one(wiki, [], request, None)["status"] == "failed"

    def broken(name, root, folder=""):
        raise OSError("the file could not be read")

    monkeypatch.setattr(apps_back, "start_one", broken)
    assert box_restore_apps.restore_one(wiki, [], request, None)["error"] == "the file could not be read"


def test_the_apps_step_runs_as_a_job_and_leaves_one_summary(box, monkeypatch):
    listing = {"apps": [{"name": "wiki", "folder": str(box.root / "wiki")}, {"name": "notes", "folder": "/n"}]}
    _version(monkeypatch, listing)
    monkeypatch.setattr(box_restore_apps, "_run_later", lambda fn: fn())
    monkeypatch.setattr(ob, "list_repos", lambda: [{"id": "usb", "location": "/l"}])
    seen = []
    monkeypatch.setattr(
        box_restore_apps,
        "restore_one",
        lambda app, use_tag: seen.append((app["name"], use_tag)) or {"status": "started"},
    )
    box_restore_apps.begin("/l", "s1")
    box_restore_apps.mark("apps_pending")
    out = box_restore_apps.start_apps("usb", "latest", ["wiki"], ["wiki:2"], owner="admin")
    assert out["apps"] == ["wiki"] and out["job"]
    assert seen == [("wiki", ["wiki:2"])]
    st = box_restore_apps.state()
    assert st["state"] == "done" and st["results"] == {"wiki": {"status": "started"}}
    assert not box_restore_apps.holds_apps()
    with pytest.raises(ValueError, match="at least one app"):
        box_restore_apps.start_apps("usb", "latest", ["nothing"])


def test_the_apps_step_starts_apps_in_the_shared_start_order(box, monkeypatch, tmp_path):
    """A15: one start order for apps and machines; a box restore follows it, name order after."""
    from backend.services import start_order

    names = ["zeta", "Alpha", "wiki", "notes", "db"]
    _version(monkeypatch, {"apps": [{"name": n, "folder": f"/a/{n}"} for n in names]})
    monkeypatch.setattr(box_restore_apps, "_run_later", lambda fn: fn())
    seen = []
    monkeypatch.setattr(
        box_restore_apps, "restore_one", lambda app, use_tag: seen.append(app["name"]) or {"status": "started"}
    )
    order = [{"kind": "vm", "name": "db"}, {"kind": "app", "name": "db"}, {"kind": "app", "name": "wiki"}]
    with open(tmp_path / "start_order.json", "w", encoding="utf-8") as f:
        json.dump({"entries": [{**e, "wait": "healthy", "seconds": 0, "limit": 180} for e in order]}, f)
    box_restore_apps.begin("/l", "s1")
    box_restore_apps.files_done(box_restore_apps.restore_token())
    out = box_restore_apps.start_apps("usb", "latest", names)
    assert seen == ["db", "wiki", "Alpha", "notes", "zeta"] and out["apps"] == seen
    assert start_order.apps_in_order(["b", "A", "c"]) == ["A", "b", "c"]
    os.remove(tmp_path / "start_order.json")
    assert start_order.apps_in_order(["wiki", "db"]) == ["db", "wiki"]  # no list: name order


# ---- the API ----


def test_the_restore_routes_need_the_admin_scope():
    from backend.api import offsite

    routes = {(r.path, tuple(sorted(r.methods))): r for r in offsite.router.routes}
    assert offsite.ADMIN in routes[("/offsite/repos/{repo_id}/restore-apps", ("POST",))].dependencies
    assert offsite.ADMIN in routes[("/offsite/restore-state", ("DELETE",))].dependencies
    assert offsite.MANAGE in routes[("/offsite/apps/{name}/stop", ("PUT",))].dependencies
    assert offsite.READ in routes[("/offsite/repos/{repo_id}/snapshots/{snapshot_id}/apps", ("GET",))].dependencies


def test_files_restore_answers_409_with_the_question(monkeypatch):
    from backend.api import offsite

    def ask(*a, **k):
        raise box_restore_apps.AskFirst(["/mnt/pool/appdata"])

    monkeypatch.setattr(box_restore, "start_files_restore", ask)
    r = offsite.restore_all("usb", offsite.FilesIn(snapshot="latest"), principal=None)
    body = json.loads(r.body)
    assert r.status_code == 409 and body["ask"] == "apps_overwrite" and body["folders"] == ["/mnt/pool/appdata"]


def test_the_api_routes_call_through(box, monkeypatch):
    from backend.api import offsite

    monkeypatch.setattr(
        box_restore_apps, "version_apps", lambda rid, sid, **kw: {"found": False, "apps": [], "rid": rid}
    )
    monkeypatch.setattr(box_restore_apps, "start_apps", lambda *a: {"status": "started", "args": a})
    assert offsite.version_apps("usb", "latest")["rid"] == "usb"
    req = offsite.RestoreAppsIn(snapshot="latest", apps=["wiki"], use_tag=["wiki:2"])
    assert offsite.restore_apps("usb", req, principal=None)["args"] == ("usb", "latest", ["wiki"], ["wiki:2"], None)
    assert offsite.restore_state() == {"state": "none"}
    assert offsite.close_restore() == {"closed": False}
    assert offsite.put_app_stop("wiki", offsite.StopIn(stop=True)) == {"stop": ["wiki"]}
    assert offsite.overview()["apps"]["count"] == 2
    ob.save_repo("usb", "USB", str(box.storage / "usb"), [str(box.storage / "family")], hour=None)
    assert offsite.put_repo_apps("usb", offsite.AppsIn(apps=True))["apps"] is True


@pytest.mark.parametrize("pin", ["", FILES_ID])
def test_other_backup_cannot_inherit_a_whole_restore_or_its_overwrite_choice(box, monkeypatch, pin):
    _version(monkeypatch, {"apps": []})
    box_restore_apps.begin("/other", "settings", pin)
    box_restore_apps.mark("files_pending", apps_overwrite="always")
    with pytest.raises(ValueError, match="another backup"):
        box_restore._files_plan("usb", "latest", apps_overwrite=False)
    assert box_restore_apps.state()["apps_overwrite"] == "always"
    with pytest.raises(ValueError, match="current recovery"):
        box_restore_apps.start_apps("usb", "latest", ["wiki"])
    box_restore_apps.mark("apps_pending")
    with pytest.raises(ValueError, match="another backup"):
        box_restore_apps.start_apps("usb", "latest", ["wiki"])


def test_an_old_file_job_cannot_advance_another_recovery(box):
    box_restore_apps.begin("/l", "first", FILES_ID)
    old = box_restore_apps.restore_token()
    box_restore_apps.begin("/l", "second", "e" * 64)
    box_restore_apps.files_done(old)
    box_restore_apps.files_done(None)
    assert box_restore_apps.state()["state"] == "files_pending"


def _other_steps_are_busy():
    from fastapi import HTTPException

    from backend.api import offsite
    from backend.services import backup_engine

    with pytest.raises(HTTPException) as closed:
        offsite.close_restore()
    assert closed.value.status_code == 409
    with pytest.raises(backup_engine.RestoreBusy), backup_engine.one_restore():
        pytest.fail("another settings restore was allowed to stage")
    with pytest.raises(ob.BusyError):
        box_restore.start_files_restore("another")
    with pytest.raises(ob.BusyError):
        box_restore_apps.start_apps("another", "latest", ["wiki"])


def test_file_job_keeps_its_recovery_until_the_swap_finishes(box, monkeypatch):
    from backend.services import box_restore_swap

    repo = {"id": "usb", "name": "USB", "location": "/l"}
    monkeypatch.setattr(ob, "get_repo", lambda rid: repo)
    monkeypatch.setattr(ob, "snapshots", lambda rid: [{"id": "abcd1234", "paths": [str(box.root)]}])
    monkeypatch.setattr(box_restore_swap, "stop_apps_above", lambda path: [])
    queue = []
    monkeypatch.setattr(ob, "_start", lambda rid, fn, *args: queue.append(lambda: fn(*args)))
    monkeypatch.setattr(ob, "_run", lambda *a, **kw: _other_steps_are_busy())
    box_restore_apps.begin("/l", "first")
    box_restore.start_files_restore("usb", apps_overwrite=True)
    _other_steps_are_busy()
    queue.pop()()
    assert box_restore_swap.replaced() == [str(box.root)]
    assert box_restore_flag.read()["state"] == "apps_pending"
    assert box_restore_apps.clear()
    box_restore_apps.begin("/other", "second")
    assert not box_restore_swap.replaced()


def test_app_job_keeps_its_recovery_and_releases_it_on_launch_failure(box, monkeypatch):
    _version(monkeypatch, {"apps": [{"name": "wiki", "folder": str(box.root / "wiki")}]})
    box_restore_apps.begin("/l", "first", FILES_ID)
    box_restore_apps.files_done(box_restore_apps.restore_token())

    def refused(fn):
        raise RuntimeError("no worker")

    def start(*args):
        _other_steps_are_busy()
        return {"status": "started"}

    monkeypatch.setattr(box_restore_apps, "_run_later", refused)
    with pytest.raises(RuntimeError, match="no worker"):
        box_restore_apps.start_apps("usb", "latest", ["wiki"])
    assert box_restore_flag.read()["state"] == "apps_pending"
    queue = []
    monkeypatch.setattr(box_restore_apps, "_run_later", queue.append)
    monkeypatch.setattr(box_restore_apps, "restore_one", start)
    box_restore_apps.start_apps("usb", "latest", ["wiki"])
    _other_steps_are_busy()
    queue.pop()()
    assert box_restore_flag.read()["state"] == "done"
    assert box_restore_apps.clear()


def test_individual_app_swap_cannot_mark_an_unrelated_whole_restore_complete(box, monkeypatch):
    from backend.services import box_restore_guard, box_restore_swap

    box_restore_apps.begin("/l", "first")
    monkeypatch.setattr(box_restore_swap, "stop_apps_above", lambda path: [])
    with box_restore_guard.recovery_step(), pytest.raises(ob.BusyError):
        box_restore_swap.replace_folder(str(box.root), lambda stage: pytest.fail("overlap"), origin="app_restore")
    box_restore_swap.replace_folder(str(box.root), lambda stage: None, origin="app_restore")
    assert not box_restore_swap.replaced()


def test_selected_writers_stop_before_dump_and_databases_restart_first(box):
    box.rows.insert(0, dict(box.rows[0], Id="db1", Image="postgres:17"))
    backup_apps.set_stop("wiki", True)

    def dump():
        box.calls.append(("DUMP", "db1"))

    with backup_apps.stopped_for_backup([str(box.root)], export=dump) as stopped:
        assert stopped == ["wiki"]
        box.calls.append(("COPY", "files"))
    assert [(verb, path) for verb, path in box.calls if verb != "GET"] == [
        ("POST", "/containers/w1/stop?t=60"),
        ("DUMP", "db1"),
        ("POST", "/containers/db1/stop?t=60"),
        ("COPY", "files"),
        ("POST", "/containers/db1/start"),
        ("POST", "/containers/w1/start"),
    ]


@pytest.mark.parametrize("case", ["stop", "export", "inventory", "already_stopped"])
def test_incomplete_pause_is_unwound_before_leaving(box, case):
    backup_apps.set_stop("wiki", True)
    box.rows.insert(1, dict(box.rows[0], Id="w2"))
    seen = []

    def docker(method, path, **kw):
        if method == "GET":
            return (503, None) if case == "inventory" else (200, box.rows)
        seen.append(path)
        if "/w2/stop" in path:
            if case == "stop":
                return 500, None
            if case == "already_stopped":
                return 304, None
        return 204, None

    def export():
        if case == "export":
            raise RuntimeError("export interrupted")

    with pytest.raises(RuntimeError):
        with backup_apps.stopped_for_backup([str(box.root)], docker, export=export):
            assert case == "already_stopped"
            raise RuntimeError("copy interrupted")
    assert ("/containers/w1/start" in seen) == (case != "inventory")
    assert ("/containers/w2/start" in seen) == (case == "export")


@pytest.mark.parametrize("direct", [True, False])
def test_compose_in_a_link_is_not_covered_or_silently_left_running(box, direct):
    link = box.root / "linked-wiki"
    link.symlink_to(box.root / "wiki")
    box.rows[0]["Labels"][backup_apps._WORKDIR] = str(link)
    box.rows[0]["Mounts"] = []
    paths = [str(link if direct else box.root)]
    app = next(a for a in backup_apps.manifest(paths)["apps"] if a["name"] == "wiki")
    assert not app["in_copy"]
    backup_apps.set_stop("wiki", True)
    with pytest.raises(backup_apps.StopError, match="linked"), backup_apps.stopped_for_backup(paths):
        pytest.fail("the app would be left running")


def test_restarting_writer_prevents_an_export(box):
    backup_apps.set_stop("wiki", True)
    box.rows[0]["State"] = "restarting"
    with (
        pytest.raises(backup_apps.StopError, match="restarting"),
        backup_apps.stopped_for_backup([str(box.root)], export=lambda: pytest.fail("writer may resume")),
    ):
        pytest.fail("no file copy yet")
    assert not any(method == "POST" for method, _ in box.calls)


def test_another_destination_waits_until_the_app_has_restarted(box, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from backend.services import backup_hooks

    backup_apps.set_stop("wiki", True)
    monkeypatch.setattr(backup_hooks, "targets", lambda *a, **kw: [])
    paths = [str(box.root)]
    blocked = Event()

    def second():
        if backup_hooks.COPY_LOCK.acquire(blocking=False):
            backup_hooks.COPY_LOCK.release()
            pytest.fail("a second backup can replace the export during the first copy")
        blocked.set()
        with backup_apps.stopped_for_backup(paths, export=lambda: box.calls.append(("EXPORT", "second"))):
            box.calls.append(("COPY", "second"))

    with ThreadPoolExecutor(max_workers=1) as workers:
        with backup_apps.stopped_for_backup(paths, export=lambda: backup_hooks.run_dumps([])):
            other = workers.submit(second)
            assert blocked.wait(5)
            box.calls.append(("COPY", "first"))
        other.result(timeout=5)
    assert [path for _, path in box.calls] == [
        "/containers/json?all=1",
        "/containers/w1/stop?t=60",
        "first",
        "/containers/w1/start",
        "/containers/json?all=1",
        "/containers/w1/stop?t=60",
        "second",
        "second",
        "/containers/w1/start",
    ]
