"""Restore one app from any backup that holds it (mkt-a): its archives and the off-site versions of
its folder, newest first; as a new stopped copy (the default) or in its place; refused without room,
for another app's backup, for a version that does not hold it, and on a sleeping drive unless asked;
Cancel leaves the running app as it was. No Docker, restic or drive of this machine is reached."""

from __future__ import annotations

import json
import os
import shutil

import pytest
import yaml

from backend.services import app_backup, app_folder_remove, box_restore_swap, container_mutator, jobs, sleep_wait
from backend.services import app_restore_one as aro
from backend.services import offsite_backup as ob

APP = "kuma"
NOW = 1_797_336_000.0  # 15 Dec 2026, midday UTC


class FakeDocker:
    """Docker as the restore sees it: one app (kuma) of one container, publishing 3001."""

    def __init__(self, folder: str, running: bool = True):
        self.calls: list[tuple[str, str]] = []
        self.made: dict[str, dict] = {}
        self.info = {
            "Id": "c0ffee" * 6,
            "Name": f"/{APP}",
            "State": {"Running": running},
            "Config": {"Image": "louislam/uptime-kuma:1", "Env": ["TZ=UTC"], "Labels": {}},
            "HostConfig": {"PortBindings": {"3001/tcp": [{"HostPort": "3001"}]}, "RestartPolicy": {"Name": "always"}},
            "Mounts": [
                {"Type": "bind", "Source": folder, "Destination": "/app/data", "RW": True},
                {"Type": "bind", "Source": "/mnt/user/media", "Destination": "/media", "RW": False},
            ],
        }

    def __call__(self, method, path, body=None, timeout=15.0, headers=None, **_kw):
        self.calls.append((method, path))
        bare = path.split("?")[0]
        if method == "GET" and bare == "/containers/json":
            row = {"Id": self.info["Id"], "Names": [f"/{APP}"], "State": "running", "Labels": {}}
            row["Ports"] = [{"PublicPort": 3001, "PrivatePort": 3001, "Type": "tcp"}]
            return 200, [row]
        if method == "GET" and bare.startswith("/containers/"):
            return 200, self.info
        if method == "GET" and bare.startswith(("/images/", "/networks/", "/volumes/")):
            return 200, {}
        if method == "POST" and bare == "/containers/create":
            self.made[path.split("name=")[1]] = body
            return 201, {"Id": f"id{len(self.made)}"}
        return 204, {}

    def posts(self):
        return [p.split("?")[0].rsplit("/", 1)[1] for m, p in self.calls if m == "POST"]


@pytest.fixture
def home(tmp_path, monkeypatch):
    """An apps' folder with kuma in it, Docker, a fresh job list, every drive awake, ports free."""
    apps = tmp_path / "apps"
    folder = apps / APP
    folder.mkdir(parents=True)
    (folder / "kuma.db").write_text("good")
    (folder / "sub").mkdir()
    (folder / "sub" / "notes.txt").write_text("kept in the backup")
    docker = FakeDocker(str(folder))
    asleep: set[str] = set()
    manager = jobs.JobManager()
    monkeypatch.setattr(jobs, "job_manager", manager)
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    monkeypatch.setattr(container_mutator, "check_port_available", lambda p, *a, **kw: p != 3002)
    monkeypatch.setattr(app_backup, "_docker_request", docker)
    monkeypatch.setattr(app_backup, "restore_roots", lambda: [str(apps)])
    monkeypatch.setattr(app_backup, "get_app_backup_base_dir", lambda: str(tmp_path / "backups"))
    monkeypatch.setattr(app_backup, "APP_BACKUPS_REGISTRY_FILE", str(tmp_path / "app_backups.json"))
    monkeypatch.setattr(aro, "_apps_root", lambda: str(apps))
    monkeypatch.setattr(aro, "_spawn", lambda fn, *args: fn(*args))  # the job runs here, start to end
    monkeypatch.setattr(aro.time, "time", lambda: NOW)
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda p: any(p.startswith(a) for a in asleep))
    monkeypatch.setattr(app_folder_remove, "apps_roots", lambda: [str(apps)])
    monkeypatch.setattr(app_folder_remove, "mounted_folders", lambda: set())
    monkeypatch.setattr(ob, "list_repos", lambda: [])
    (tmp_path / "backups").mkdir()
    return {"tmp": tmp_path, "apps": apps, "folder": folder, "docker": docker, "jobs": manager, "asleep": asleep}


@pytest.fixture
def archive(home):
    """A real archive of kuma (app_backup, as Back up now makes it)."""
    record = app_backup.create_app_backup(APP, reason="on-demand")
    home["docker"].calls.clear()
    return record


def _job(home, job_id):
    return next(j for j in home["jobs"].list(everyone=True)["history"] if j["id"] == job_id)


# ---- what is listed ----


def test_every_backup_of_the_app_is_listed_newest_first_with_where_and_size(home, archive, monkeypatch):
    other = {**archive, "id": "abk_other_1", "app_name": "grafana", "container_name": "grafana"}
    older = {**archive, "id": "abk_kuma_old", "created_at": archive["created_at"] - 86400}
    app_backup.save_app_backup_record(other)
    app_backup.save_app_backup_record(older)
    repo = {"id": "usb1", "name": "USB disk", "location": "/mnt/disks/BACKUP/kiboto", "apps": True, "initialized": True}
    monkeypatch.setattr(ob, "list_repos", lambda: [repo, {**repo, "id": "noapps", "apps": False}])
    monkeypatch.setattr(ob, "disk_missing", lambda loc: None)
    versions = [
        {"id": "aaaa1111", "time": "2099-01-01T03:00:00Z", "paths": [str(home["apps"])]},
        {"id": "bbbb2222", "time": "2026-12-01T03:00:00Z", "paths": ["/mnt/user/photos"]},  # not the apps
    ]
    monkeypatch.setattr(ob, "snapshots", lambda rid: versions)
    out = aro.sources(APP)
    ids = [s["id"] for s in out["sources"]]
    assert ids == ["offsite:usb1:aaaa1111", f"archive:{archive['id']}", "archive:abk_kuma_old"]
    first = out["sources"][0]
    assert first["place"] == {"kind": "usb", "name": "BACKUP"} and first["size_bytes"] is None
    assert out["sources"][1]["size_bytes"] == archive["size_bytes"] > 0 and out["held_back"] == []


def test_a_sleeping_backup_drive_is_not_read_unasked(home, archive, monkeypatch):
    repo = {"id": "usb1", "name": "USB disk", "location": "/mnt/disks/BACKUP/kiboto", "apps": True, "initialized": True}
    monkeypatch.setattr(ob, "list_repos", lambda: [repo])
    monkeypatch.setattr(ob, "disk_missing", lambda loc: None)
    read = []
    monkeypatch.setattr(ob, "snapshots", lambda rid: read.append(rid) or [])
    home["asleep"].update({"/mnt/disks/BACKUP", str(home["tmp"] / "backups")})
    out = aro.sources(APP)
    assert read == [] and out["held_back"] == [{"repo": "usb1", "name": "USB disk", "why": "asleep"}]
    assert out["sources"][0]["asleep"] is True and out["sources"][0]["missing"] is False
    with pytest.raises(aro.Refused) as e:
        aro.check(APP, f"archive:{archive['id']}")
    assert e.value.code == "asleep"
    assert aro.check(APP, f"archive:{archive['id']}", wake=True)["fits"]  # Wake and restore
    aro.sources(APP, wake=True)
    assert read == ["usb1"]


# ---- as a copy ----


def test_restore_as_a_copy_makes_a_new_stopped_app_and_touches_nothing_of_the_running_one(home, archive):
    (home["folder"] / "kuma.db").write_text("live data")
    res = aro.start(APP, f"archive:{archive['id']}", "copy")
    assert res["copy_name"] == "kuma-restored-15dec"
    copy = home["apps"] / "kuma-restored-15dec"
    assert (copy / "kuma.db").read_text() == "good" and (copy / "sub" / "notes.txt").exists()
    assert (home["folder"] / "kuma.db").read_text() == "live data"  # the original's folder as it was
    assert "stop" not in home["docker"].posts() and "start" not in home["docker"].posts()  # made, never started
    [(name, body)] = home["docker"].made.items()
    assert name == "kuma-restored-15dec"
    assert body["HostConfig"]["PortBindings"] == {"3001/tcp": [{"HostIp": "", "HostPort": "3003"}]}  # 3002 is taken
    binds = body["HostConfig"]["Binds"]
    assert f"{copy}:/app/data:rw" in binds and not any(b.startswith(str(home["folder"]) + ":") for b in binds)
    job = _job(home, res["job"])
    assert job["status"] == "done" and job["detail_id"] == "aro.j_copy_made"
    assert job["detail_params"] == {"name": "kuma-restored-15dec"} and job["title_id"] == "jobs.t.app_restore_copy"
    compose = yaml.safe_load((copy / "compose.yaml").read_text())
    assert compose["name"] == "kuma-restored-15dec"


def test_a_second_copy_the_same_day_gets_its_own_name(home, archive):
    (home["apps"] / "kuma-restored-15dec").mkdir()
    assert aro.check(APP, f"archive:{archive['id']}")["copy_name"] == "kuma-restored-15dec-2"


def test_cancel_while_unpacking_removes_the_half_made_copy_and_leaves_the_app(home, archive, monkeypatch):
    (home["folder"] / "kuma.db").write_text("live data")
    said = aro._say

    def say(job_id, percent=None, step=""):
        said(job_id, percent, step)
        if step == "unpacking":
            assert home["jobs"].cancel(job_id)

    monkeypatch.setattr(aro, "_say", say)
    res = aro.start(APP, f"archive:{archive['id']}", "copy")
    assert _job(home, res["job"])["status"] == "cancelled"
    assert not (home["apps"] / "kuma-restored-15dec").exists()
    assert (home["folder"] / "kuma.db").read_text() == "live data" and home["docker"].made == {}
    assert home["docker"].posts() == []


def test_pause_holds_the_read_and_resume_goes_on(home, archive):
    ctl = aro._Control()
    assert ctl.pause(True) and not ctl.going.is_set()
    assert ctl.pause(False) and ctl.going.is_set()
    seen = []
    read = aro.read_archive(archive["filepath"], ctl, seen.append)
    assert read["bytes"] >= len("good") and read["manifest"]["app_name"] == APP and seen[-1] == pytest.approx(1.0)


def test_a_folder_of_another_app_becomes_an_empty_folder_in_the_copy(tmp_path):
    apps = tmp_path / "apps"
    compose = {
        "services": {
            "web": {
                "image": "nginx:1",
                "container_name": "web",
                "ports": ["8080:80", {"target": 443, "published": 8443}, "9000"],
                "volumes": [
                    f"{apps}/web:/data",
                    f"{apps}/other-app/cache:/cache:ro",
                    "/mnt/user/media:/media",
                    "./conf:/conf",
                ],
                "labels": {"net.unraid.docker.webui": "http://[IP]:[PORT:8080]/", "com.docker.compose.project": "web"},
            }
        }
    }
    moved = [(str(apps / "web"), str(apps / "web-copy"))]
    keep = lambda real: not real.startswith(str(apps))  # noqa: E731
    text, changed = aro.reshape(yaml.safe_dump(compose), "web-copy", str(apps / "web-copy"), moved, keep, {8081})
    svc = yaml.safe_load(text)["services"]["web"]
    assert svc["container_name"] == "web-copy"
    assert svc["ports"][0].startswith("8082:") and svc["ports"][1]["published"] != 8443 and svc["ports"][2] == "9000"
    assert svc["volumes"][0] == f"{apps}/web-copy:/data"
    assert svc["volumes"][1] == f"{apps}/web-copy/not-in-backup/cache:/cache:ro"
    assert svc["volumes"][2:] == ["/mnt/user/media:/media", "./conf:/conf"]
    assert svc["labels"] == {"net.unraid.docker.webui": "http://[IP]:[PORT:8082]/"}
    assert changed["emptied"] == [f"{apps}/other-app/cache"] and (apps / "web-copy/not-in-backup/cache").is_dir()


def test_a_copy_that_asks_for_host_access_is_left_for_a_look(home, archive, monkeypatch):
    from backend.services import docker_stacks

    monkeypatch.setattr(docker_stacks, "elevated_reasons_for", lambda body: ["privileged"])
    res = aro.start(APP, f"archive:{archive['id']}", "copy")
    job = _job(home, res["job"])
    assert job["detail_id"] == "aro.j_needs_review" and home["docker"].made == {}
    assert (home["apps"] / "kuma-restored-15dec" / "compose.yaml").exists()


# ---- in its place ----


def test_replace_puts_the_backup_back_keeps_today_and_starts_the_app_again(home, archive):
    (home["folder"] / "kuma.db").write_text("live data")
    res = aro.start(APP, f"archive:{archive['id']}", "replace")
    assert (home["folder"] / "kuma.db").read_text() == "good"
    kept = [p for p in os.listdir(home["apps"]) if p.startswith(f"{APP}.before-restore-")]
    assert len(kept) == 1 and (home["apps"] / kept[0] / "kuma.db").read_text() == "live data"
    assert home["docker"].posts() == ["stop", "start"]
    job = _job(home, res["job"])
    assert (
        job["status"] == "done"
        and job["detail_id"] == "aro.j_running_again"
        and job["title_id"] == "jobs.t.app_restore"
    )


def test_cancel_while_the_archive_is_read_changes_nothing_in_a_replace(home, archive, monkeypatch):
    (home["folder"] / "kuma.db").write_text("live data")
    monkeypatch.setattr(aro, "read_archive", lambda path, ctl, tell: (ctl.cancel(), ctl.step()))
    res = aro.start(APP, f"archive:{archive['id']}", "replace")
    assert _job(home, res["job"])["status"] == "cancelled"
    assert (home["folder"] / "kuma.db").read_text() == "live data" and home["docker"].posts() == []


# ---- refused ----


def test_no_room_is_refused_with_the_numbers_before_anything_is_written(home, archive, monkeypatch):
    monkeypatch.setattr(aro, "_free", lambda path: 10)
    plan = aro.check(APP, f"archive:{archive['id']}")
    assert plan["fits"] is False and plan["need_bytes"] == int(archive["size_bytes"] * 1.1) and plan["free_bytes"] == 10
    with pytest.raises(aro.Refused) as e:
        aro.start(APP, f"archive:{archive['id']}", "copy")
    assert e.value.code == "no_room" and e.value.params == {"need": plan["need_bytes"], "free": 10}
    # only this module's restore jobs: on a shared CI worker another test may leave its own job (a SMART test) running
    restores = [j for j in home["jobs"].list(everyone=True)["active"] if j["kind"] == "restore"]
    assert restores == [] and not (home["apps"] / "kuma-restored-15dec").exists()


def test_another_apps_backup_is_refused(home, archive):
    app_backup.save_app_backup_record(
        {**archive, "id": "abk_grafana_1", "app_name": "grafana", "container_name": "grafana"}
    )
    with pytest.raises(aro.Refused) as e:
        aro.start(APP, "archive:abk_grafana_1", "copy")
    assert e.value.code == "wrong_app" and home["docker"].made == {}
    for bad in ("archive:nope", "offsite:x:zz", "/etc/passwd"):
        with pytest.raises(aro.Refused):
            aro.check(APP, bad)
    with pytest.raises(aro.Refused):
        aro.sources("../etc")


# ---- off-site ----


@pytest.fixture
def offsite(home, monkeypatch, tmp_path):
    """An encrypted off-site backup (restic, the household's key) whose version holds kuma's folder."""
    repo = {"id": "nas2", "name": "Other NAS", "location": "rest:https://192.0.2.10:8000/kiboto/", "apps": True}
    repo["initialized"] = True
    monkeypatch.setattr(ob, "get_repo", lambda rid: repo if rid == "nas2" else (_ for _ in ()).throw(KeyError(rid)))
    monkeypatch.setattr(ob, "list_repos", lambda: [repo])
    monkeypatch.setattr(
        ob, "snapshots", lambda rid: [{"id": "cafe1234", "time": "2026-12-12T03:00:00Z", "paths": [str(home["apps"])]}]
    )
    saved = tmp_path / "in-backup"
    shutil.copytree(home["folder"], saved)
    (saved / "compose.yaml").write_text(
        yaml.safe_dump(
            {
                "services": {
                    "kuma": {"image": "louislam/uptime-kuma:1", "ports": ["3001:3001"], "volumes": ["./:/app/data"]}
                }
            }
        )
    )
    ran: list[list[str]] = []
    state = {"cancel_at": None}

    def run_restic(r, args, timeout=0, track=False):
        assert r is repo
        if args[0] == "ls":
            nodes = [{"struct_type": "node", "path": str(home["folder"]), "type": "dir"}]
            nodes += [{"struct_type": "node", "path": f"{home['folder']}/kuma.db", "type": "file", "size": 4000}]
            return "\n".join(
                json.dumps(n) for n in nodes if os.path.dirname(n["path"]).startswith(args[-1]) or n["path"] == args[-1]
            )
        raise AssertionError(args)

    def run(r, args, timeout=0, track=False, ok=(0,), on_line=None):
        # the household's key opens it: restic is pointed at the key file, nothing is asked of the person
        assert ob._env(r)["RESTIC_PASSWORD_FILE"] == ob._key_file("nas2") and "RESTIC_PASSWORD" not in ob._env(r)
        ran.append(args)
        on_line('{"message_type":"status","percent_done":0.5}')
        if state["cancel_at"]:
            state["cancel_at"]()
            raise ob.ResticError("restic was stopped")
        target = args[args.index("--target") + 1]
        shutil.copytree(saved, target, dirs_exist_ok=True)
        return 0, ""

    monkeypatch.setattr(ob, "run_restic", run_restic)
    monkeypatch.setattr(ob, "_run", run)
    monkeypatch.setattr(box_restore_swap, "_containers", lambda: [])
    return {"repo": repo, "ran": ran, "state": state, "saved": saved}


def test_offsite_app_restore_carries_the_full_snapshot_id_from_selection_to_restic(home, offsite, monkeypatch):
    full_id = "cafe1234" + "f" * 56
    version = {"id": full_id[:8], "full_id": full_id, "paths": [str(home["apps"])]}
    monkeypatch.setattr(ob, "snapshots", lambda rid: [version])
    source = aro.sources(APP)["sources"][0]["id"]
    assert source == f"offsite:nas2:{full_id}"
    assert aro.check(APP, source)["source"] == source
    aro.start(APP, source, "copy")
    assert offsite["ran"][0][2] == f"{full_id}:{home['folder']}"


def test_reconnected_kit_requires_the_matching_app_and_folder(home, offsite, monkeypatch):
    from backend.services import box_restore_apps

    offsite["repo"].update(apps=False, restored_from_kit=1)
    source = "offsite:nas2:cafe1234"
    assert source in [s["id"] for s in aro.sources(APP)["sources"]]
    item = {"name": APP, "folder": str(home["folder"]), "in_version": True}

    def listing(repo, version):
        assert (repo, version) == ("nas2", "cafe1234")
        return {"found": True, "apps": [item]}

    monkeypatch.setattr(box_restore_apps, "version_apps", listing)
    assert aro.check(APP, source)["size_bytes"] == 4000
    for field, wrong in [("folder", "/other"), ("name", "other"), ("in_version", False)]:
        previous, item[field] = item[field], wrong
        with pytest.raises(aro.Refused) as refused:
            aro.start(APP, source, "copy")
        assert refused.value.code == "not_in_backup"
        item[field] = previous
    assert not offsite["ran"]


def test_an_off_site_version_comes_back_as_a_copy_with_the_households_key(home, offsite):
    plan = aro.check(APP, "offsite:nas2:cafe1234")
    assert plan["size_bytes"] == 4000 and plan["need_bytes"] == 4400
    res = aro.start(APP, "offsite:nas2:cafe1234", "copy")
    copy = home["apps"] / "kuma-restored-15dec"
    assert offsite["ran"] == [["restore", "--json", f"cafe1234:{home['folder']}", "--target", str(copy)]]
    assert (copy / "kuma.db").read_text() == "good" and _job(home, res["job"])["detail_id"] == "aro.j_copy_made"
    [(name, body)] = home["docker"].made.items()
    assert name.startswith("kuma-restored-15dec") and f"{copy}:/app/data:rw" in body["HostConfig"]["Binds"]
    assert yaml.safe_load((copy / "compose.yaml").read_text())["services"]["kuma"]["ports"] == ["3003:3001"]


def test_a_version_without_the_app_is_refused(home, offsite, monkeypatch):
    monkeypatch.setattr(ob, "run_restic", lambda r, args, timeout=0, track=False: "")
    with pytest.raises(aro.Refused) as e:
        aro.check(APP, "offsite:nas2:cafe1234")
    assert e.value.code == "not_in_backup"


def test_cancel_during_an_off_site_copy_removes_it(home, offsite):
    holder = {}

    def cancel():
        [job] = [j for j in home["jobs"].list(everyone=True)["active"] if j["kind"] == "restore"]
        holder["job"] = job["id"]
        assert home["jobs"].cancel(job["id"])

    offsite["state"]["cancel_at"] = cancel
    aro.start(APP, "offsite:nas2:cafe1234", "copy")
    assert _job(home, holder["job"])["status"] == "cancelled"
    assert not (home["apps"] / "kuma-restored-15dec").exists() and home["docker"].made == {}


def test_an_off_site_replace_swaps_the_folder_and_keeps_today(home, offsite):
    (home["folder"] / "kuma.db").write_text("live data")
    res = aro.start(APP, "offsite:nas2:cafe1234", "replace")
    assert (home["folder"] / "kuma.db").read_text() == "good"
    kept = [n for n in os.listdir(home["folder"]) if ".before-restore-" in n]
    assert len(kept) == 1 and (home["folder"] / kept[0] / "kuma.db").read_text() == "live data"
    assert _job(home, res["job"])["status"] == "done"


def test_without_root_an_off_site_version_comes_back_only_as_a_copy(home, offsite, monkeypatch):
    from backend import runtime

    monkeypatch.setattr(runtime, "without_root", lambda: True)
    assert aro.sources(APP)["replace_offsite"] is False
    with pytest.raises(aro.Refused) as e:
        aro.check(APP, "offsite:nas2:cafe1234", "replace")
    assert e.value.code == "replace_here"


def test_where_a_backup_is_said_without_waking_anything():
    assert aro.place_of("rclone:b2:kiboto") == {"kind": "cloud", "name": "b2"}
    assert aro.place_of("rest:https://192.0.2.10:8000/x/") == {"kind": "server", "name": "192.0.2.10"}
    assert aro.place_of("/mnt/remotes/office/backups")["kind"] == "network"
    assert aro.place_of("/mnt/addons/stick/b") == {"kind": "usb", "name": "stick"}


# ---- the API ----


def test_the_api_lists_checks_and_starts_for_app_managers(client, auth_headers, home, archive):
    r = client.get(f"/api/backup/app-restore/{APP}/sources", headers=auth_headers)
    assert r.status_code == 200 and r.json()["sources"][0]["id"] == f"archive:{archive['id']}"
    r = client.get(
        f"/api/backup/app-restore/{APP}/check", params={"source": f"archive:{archive['id']}"}, headers=auth_headers
    )
    assert r.status_code == 200 and r.json()["fits"] is True
    r = client.post(f"/api/backup/app-restore/{APP}", json={"source": f"archive:{archive['id']}"}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["copy_name"] == "kuma-restored-15dec"
    r = client.post(
        f"/api/backup/app-restore/{APP}", json={"source": "archive:x", "password": "s"}, headers=auth_headers
    )
    assert r.status_code == 422  # nothing more is asked: an encrypted backup opens with the household's key


def test_the_api_says_why_it_refuses(client, auth_headers, home, archive, monkeypatch):
    monkeypatch.setattr(aro, "_free", lambda path: 10)
    r = client.post(f"/api/backup/app-restore/{APP}", json={"source": f"archive:{archive['id']}"}, headers=auth_headers)
    body = r.json()
    assert r.status_code == 507 and body["error"] == "no_room" and body["free"] == 10 and body["need"] > 10


def test_the_restore_is_in_the_activity_log(home, archive):
    from backend.services import change_labels

    assert change_labels.LABELS[("POST", "/api/backup/app-restore/{app}")][0] == "app_restore"
    assert change_labels.DETAILED["app_restore"] == ("d_app_restore", "Restored {app} from a backup")


def test_folders_a_replace_did_not_put_back_are_named(home, archive, monkeypatch):
    def put_back(backup_id, recreate_container=True):
        return {"outcome": "running_again", "refused_mounts": [{"source": "/mnt/user/media"}, "odd"]}

    monkeypatch.setattr(app_backup, "restore_app_backup", put_back)
    res = aro.start(APP, f"archive:{archive['id']}", "replace")
    job = _job(home, res["job"])
    assert job["detail_id"] == "aro.j_back_part" and job["detail_params"] == {"name": APP, "folders": "/mnt/user/media"}
    assert aro.words("no_such_outcome", name=APP).key == "aro.j_back"


def test_an_app_whose_folder_is_not_an_apps_own_gets_nothing_from_off_site(home, offsite, monkeypatch):
    # a label naming a shared folder or a person's folder does not make it restorable (an app manager's way in)
    monkeypatch.setattr(aro, "app_folder", lambda app: "/mnt/user/homes/sam")
    out = aro.sources(APP)
    assert [s for s in out["sources"] if s["kind"] == "offsite"] == []
    with pytest.raises(aro.Refused) as e:
        aro.check(APP, "offsite:nas2:cafe1234")
    assert e.value.code == "not_in_backup" and offsite["ran"] == []
    monkeypatch.setattr(aro, "app_folder", lambda app: str(home["apps"]))  # the apps' folder itself: no
    with pytest.raises(aro.Refused):
        aro.check(APP, "offsite:nas2:cafe1234")


def test_the_app_folder_is_read_from_its_compose_label(home, monkeypatch):
    def docker(method, path, **_kw):
        labels = {"com.docker.compose.project": APP, "com.docker.compose.project.working_dir": "/srv/apps/kuma/"}
        return 200, [{"Labels": labels}, {"Labels": {"com.docker.compose.project": "other"}}]

    monkeypatch.setattr(container_mutator, "docker_request", docker)
    assert aro.app_folder(APP) == "/srv/apps/kuma"
    assert aro.app_folder("other") == str(home["apps"] / "other")  # no working_dir label: <apps' folder>/<app>
