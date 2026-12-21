"""Where apps installed from now on keep their data, and the shared folders an install offers (appcv-g).

- An administrator picks a pool for new apps; apps already installed stay where they are. Only pools
  the installer may use are listed; a pool that is away or can't be written is refused with a plain
  reason; a picked pool that goes away makes installs use Kiboto's own place again. Each change is in
  the security log, and every pool picked stays an apps' folder (backups, removal, the root service).
- An install offers Media (read only) and Downloads (read and write) by default, only those that
  exist, only to apps of Kiboto's own catalog; the mode is always the list's.
- App Center's Settings says whether this NAS has a graphics chip apps can use (no program started).
No test touches a live container: Docker is never asked."""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from backend import door, door_places
from backend.hardware import pal_storage
from backend.hardware.pal import pool_registry, system_disk
from backend.services import app_catalog, apps_new_place, apps_place, operator_mounts
from backend.users_db import create_user, get_user_by_username


def _login(client, username, role_id, password="GoodPass123!"):
    if not get_user_by_username(username):
        create_user(username, username, password, role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


@pytest.fixture
def nas(tmp_path, monkeypatch):
    """Pools as the storage lists them, which are mounted, the shared folders, and the security log."""
    top = tmp_path / "storage"
    pools: list[SimpleNamespace] = []
    mounted: set[str] = set()
    shares: dict[str, str] = {}
    log: list[tuple[str, dict]] = []
    rows: list[dict] = []
    monkeypatch.setattr(apps_place, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(app_catalog, "default_storage_root", lambda: str(top / "tank" / "appdata"))
    monkeypatch.setattr(app_catalog, "share_mounts", lambda: dict(shares))
    monkeypatch.setattr(app_catalog, "_docker_request", lambda *a, **k: pytest.fail("Docker is never asked"))
    real = pal_storage.get_storage_platform()

    class Storage:  # the pools are the test's; everything else (shares for new accounts…) as before
        def list_pools(self):
            return list(pools)

        def __getattr__(self, name):
            return getattr(real, name)

    monkeypatch.setattr(pal_storage, "get_storage_platform", Storage)
    monkeypatch.setattr(system_disk, "applies", lambda: True)
    monkeypatch.setattr(system_disk, "on_it", lambda p, rows=None: p == "/")
    monkeypatch.setattr(os.path, "ismount", lambda p: p in mounted)
    monkeypatch.setattr(pool_registry, "load", lambda: rows)
    monkeypatch.setattr("backend.services.sleep_wait.path_asleep", lambda p: False)
    monkeypatch.setattr("backend.media_tools.render_nodes", lambda: [])
    monkeypatch.setattr(
        "backend.users_db.log_security_event", lambda event, status, **kw: log.append((event, kw.get("details")))
    )

    def pool(name, **kw):
        mp = top / name
        mp.mkdir(parents=True, exist_ok=True)
        if kw.pop("here", True):
            mounted.add(str(mp))
        p = SimpleNamespace(id=name, name=kw.pop("label", name), mountpoint=str(mp), free_bytes=4 * 10**11)
        for k, v in {"pool_type": "mergerfs", "fs_type": "xfs", "read_only": False, "locked": False, **kw}.items():
            setattr(p, k, v)
        pools.append(p)
        rows.append({"name": p.name, "mountpoint": str(mp)})
        return str(mp)

    def share(name):
        folder = tmp_path / "shares" / name
        folder.mkdir(parents=True, exist_ok=True)
        shares[name] = str(folder)
        return str(folder)

    return SimpleNamespace(pool=pool, share=share, pools=pools, mounted=mounted, log=log, top=top, shares=shares)


def test_only_pools_the_installer_may_use_are_listed(nas):
    tank = nas.pool("tank")
    fast = nas.pool("fast", label="Apps (SSD)")
    nas.pool("ro", read_only=True)
    nas.pool("locked", locked=True)
    nas.pool("boot", pool_type="os_boot")
    nas.pool("over", fs_type="overlay")
    nas.pools.append(SimpleNamespace(id="sys", name="sys", mountpoint="/", free_bytes=1))
    nas.pools.append(SimpleNamespace(id="nomp", name="nomp", mountpoint="", free_bytes=1))
    nas.pools.append(SimpleNamespace(id="flash", name="flash", mountpoint="/boot", free_bytes=1))
    got = apps_new_place.choices()
    assert [(c["name"], c["folder"]) for c in got] == [
        ("tank", os.path.join(tank, "appdata")),
        ("Apps (SSD)", os.path.join(fast, "appdata")),
    ]
    assert got[1]["free_bytes"] == 4 * 10**11


def test_a_protected_folder_is_never_a_place(nas, monkeypatch):
    nas.pool("tank")
    monkeypatch.setattr("backend.fsutil.is_protected", lambda p: True)
    assert apps_new_place.choices() == []


def test_until_picked_kiboto_chooses_and_nothing_changes_for_apps_already_here(nas):
    tank = nas.pool("tank")
    assert apps_new_place.for_new_apps() == os.path.join(tank, "appdata")
    assert apps_new_place.picked_folder() == ""
    view = apps_new_place.view()
    assert view["new_data_folder"] == os.path.join(tank, "appdata")
    assert view["new_data_picked"] is False and view["new_data_away"] is False
    assert view["new_data_name"] == "tank"
    assert isinstance(view["new_data_free"], int)
    assert view["offered"] == [{"name": "Media", "read_only": True}, {"name": "Downloads", "read_only": False}]
    assert view["gpu"] is False


def test_a_pick_is_for_new_apps_only_and_is_logged(nas):
    tank = nas.pool("tank")
    fast = nas.pool("fast", label="Apps (SSD)")
    before = app_catalog.default_storage_root()
    folder = os.path.join(fast, "appdata")
    assert apps_new_place.pick(folder, SimpleNamespace(user_id="u1", username="sam")) == folder
    assert apps_new_place.for_new_apps() == folder
    assert app_catalog.default_storage_root() == before  # the apps already installed keep theirs
    assert nas.log == [(apps_new_place.EVENT_PLACE, {"from": "kiboto", "to": folder})]
    assert not os.path.exists(folder)  # nothing is made or copied by the pick itself
    # Kiboto's own place again: the pool picked before stays an apps' folder for its apps
    assert apps_new_place.pick("") == os.path.join(tank, "appdata")
    assert nas.log[-1] == (apps_new_place.EVENT_PLACE, {"from": folder, "to": "kiboto"})
    assert os.path.realpath(folder) in apps_place.roots()
    assert operator_mounts.path_reason(os.path.join(folder, "wiki"), "sam") == ""


def test_a_pick_is_refused_with_a_plain_reason(nas, monkeypatch):
    nas.pool("tank")
    away = nas.pool("away", here=False)
    ro = nas.pool("full")
    with pytest.raises(ValueError, match="only on one of the pools listed"):
        apps_new_place.pick("/etc/appdata")
    with pytest.raises(ValueError, match="away is not here now"):
        apps_new_place.pick(os.path.join(away, "appdata"))
    monkeypatch.setattr(os, "access", lambda p, mode: not p.startswith(ro))
    with pytest.raises(ValueError, match="Kiboto can't write to full"):
        apps_new_place.pick(os.path.join(ro, "appdata"))
    assert nas.log == [] and apps_new_place.picked_folder() == ""


def test_a_picked_pool_that_is_away_sends_new_apps_to_kibotos_place(nas):
    tank = nas.pool("tank")
    fast = nas.pool("fast")
    apps_new_place.pick(os.path.join(fast, "appdata"))
    nas.mounted.discard(fast)
    assert apps_new_place.for_new_apps() == os.path.join(tank, "appdata")
    view = apps_new_place.view()
    assert view["new_data_picked"] is True and view["new_data_away"] is True


def test_a_place_on_a_sleeping_drive_is_not_woken(nas, monkeypatch):
    nas.pool("tank")
    monkeypatch.setattr("backend.services.sleep_wait.path_asleep", lambda p: True)
    monkeypatch.setattr("shutil.disk_usage", lambda p: pytest.fail("the drive sleeps"))
    assert apps_new_place.view()["new_data_free"] is None


def test_the_door_trusts_only_the_pools_the_kernel_has_mounted(nas, monkeypatch):
    fast = nas.pool("fast")
    apps_new_place.pick(os.path.join(fast, "appdata"))
    monkeypatch.setattr(door, "inside", lambda: True)
    monkeypatch.setattr(door_places, "recorded", lambda what: "")
    monkeypatch.setattr(door_places, "live_pools", lambda: ["/mnt/storage/tank"])
    assert apps_place.picked() == ["/mnt/storage/tank/appdata"]  # not the web process's file
    # a forged record is never an apps' folder outside the door either
    apps_new_place._save({"used": ["/etc", "/home/sam/appdata", 7]})
    monkeypatch.setattr(door, "inside", lambda: False)
    assert apps_place.picked() == ["/home/sam/appdata"]
    assert apps_new_place.picked_folder() == ""


def test_offered_folders_are_the_defaults_that_exist(nas):
    media = nas.share("Media")
    jelly = app_catalog.get_catalog_app("jellyfin")
    assert apps_new_place.offers_for(jelly) == [
        {"name": "Media", "read_only": True, "target": "/shares/Media", "path": media}
    ]
    downloads = nas.share("downloads")  # matched by name whatever the case
    binds, why = apps_new_place.binds_for(jelly, ["Media", "downloads"])
    assert why == "" and binds == [f"{media}:/shares/Media:ro", f"{downloads}:/shares/downloads:rw"]
    assert apps_new_place.paths_of(binds) == [media, downloads]
    assert apps_new_place.binds_for(jelly, []) == ([], "")
    assert apps_new_place.binds_for(jelly, ["Family"]) == ([], "Family is not offered to new apps.")
    # not to an app from another catalog
    assert apps_new_place.offers_for({**jelly, "source_id": "community_portainer"}) == []
    assert apps_new_place.offers_for({}) == []


def test_the_media_library_an_app_has_already_is_not_offered_twice(nas, monkeypatch):
    media = nas.share("Media")
    nas.share("Downloads")
    monkeypatch.setattr(app_catalog, "media_library_bind", lambda app: f"{media}:/media:ro")
    names = [o["name"] for o in apps_new_place.offers_for(app_catalog.get_catalog_app("jellyfin"))]
    assert names == ["Downloads"]


def test_the_offered_list_takes_only_shared_folders_here(nas):
    nas.share("Family")
    assert apps_new_place.set_offered(
        [{"name": "Family", "read_only": False}, {"name": "media"}, {"name": "FAMILY", "read_only": True}]
    ) == [{"name": "Family", "read_only": False}, {"name": "media", "read_only": True}]
    assert nas.log[-1][0] == apps_new_place.EVENT_OFFERED
    assert nas.log[-1][1]["to"] == apps_new_place.offered()
    with pytest.raises(ValueError, match="no shared folder called Nope"):
        apps_new_place.set_offered([{"name": "Nope"}])
    with pytest.raises(ValueError, match="by its name"):
        apps_new_place.set_offered([{"name": "../etc"}])
    with pytest.raises(ValueError, match="At most 12"):
        apps_new_place.set_offered([{"name": "Family"}] * 13)
    assert apps_new_place.set_offered([]) == []
    assert apps_new_place.offered() == []


def test_a_graphics_chip_is_seen_without_starting_anything(nas, monkeypatch):
    monkeypatch.setattr("backend.media_tools.render_nodes", lambda: ["/dev/dri/renderD128"])
    assert apps_new_place.gpu_here() is True
    assert apps_new_place.view()["gpu"] is True


def test_a_broken_share_list_offers_nothing(nas, monkeypatch):
    def broken():
        raise OSError("down")

    monkeypatch.setattr(app_catalog, "share_mounts", broken)
    assert apps_new_place.shares() == {}
    assert apps_new_place.offers_for(app_catalog.get_catalog_app("jellyfin")) == []


def test_api_administrators_only(client, auth_headers, nas):
    nas.pool("tank")
    fast = nas.pool("fast", label="Apps (SSD)")
    nas.share("Media")
    places = client.get("/api/docker/app-center/places", headers=auth_headers)
    assert places.status_code == 200, places.text
    body = places.json()
    assert [p["name"] for p in body["pools"]] == ["tank", "Apps (SSD)"]
    assert body["picked"] == "" and body["shares"] == ["Media"]
    folder = os.path.join(fast, "appdata")
    res = client.put("/api/docker/app-center/new-place", headers=auth_headers, json={"folder": folder})
    assert res.status_code == 200, res.text
    assert res.json()["new_data_folder"] == folder and res.json()["new_data_name"] == "Apps (SSD)"
    assert client.get("/api/docker/catalog/defaults", headers=auth_headers).json()["storage_root"] == folder
    bad = client.put("/api/docker/app-center/new-place", headers=auth_headers, json={"folder": "/etc"})
    assert bad.status_code == 400 and "pools listed" in bad.text
    res = client.put(
        "/api/docker/app-center/offered",
        headers=auth_headers,
        json={"folders": [{"name": "Media", "read_only": False}]},
    )
    assert res.status_code == 200 and res.json()["offered"] == [{"name": "Media", "read_only": False}]
    bad = client.put("/api/docker/app-center/offered", headers=auth_headers, json={"folders": [{"name": "Nope"}]})
    assert bad.status_code == 400
    settings = client.get("/api/docker/app-center/settings", headers=auth_headers).json()
    assert settings["new_data_picked"] is True and settings["gpu"] is False
    # someone who runs apps but is no administrator changes neither
    op = _login(client, "opplace", "app_operator")
    assert client.get("/api/docker/app-center/places", headers=op).status_code == 403
    assert client.put("/api/docker/app-center/new-place", headers=op, json={"folder": ""}).status_code == 403
    assert client.put("/api/docker/app-center/offered", headers=op, json={"folders": []}).status_code == 403
    assert [e for e, _ in nas.log] == [apps_new_place.EVENT_PLACE, apps_new_place.EVENT_OFFERED]


def test_install_dialog_lists_and_mounts_the_offered_folders(client, auth_headers, nas):
    nas.pool("tank")
    media = nas.share("Media")
    got = client.get("/api/docker/catalog/jellyfin/share-folders", headers=auth_headers).json()
    assert got["offered"] == [{"name": "Media", "read_only": True, "target": "/shares/Media"}]
    assert got["folders"] and {s["name"] for s in got["shares"]} == {"Media"}
    comp = client.post("/api/docker/catalog/jellyfin/compose", headers=auth_headers, json={"offered": ["Media"]})
    assert comp.status_code == 200, comp.text
    assert f"{media}:/shares/Media:ro" in comp.json()["compose_yaml"]
    plain = client.post("/api/docker/catalog/jellyfin/compose", headers=auth_headers, json={"offered": []})
    assert "/shares/Media" not in plain.json()["compose_yaml"]
    bad = client.post("/api/docker/catalog/jellyfin/compose", headers=auth_headers, json={"offered": ["Family"]})
    assert bad.status_code == 400 and "not offered" in bad.text
    # an app with no folder for a share still gets the offered ones listed
    assert client.get("/api/docker/catalog/adguardhome/share-folders", headers=auth_headers).json() == {
        "folders": [],
        "shares": [],
        "offered": [{"name": "Media", "read_only": True, "target": "/shares/Media"}],
    }


def test_install_hands_the_offered_binds_to_the_deploy(nas, monkeypatch, tmp_path):
    seen = {}

    def stop_after_compose(app_id, *a, **k):
        seen.update(k)
        return {"compose_yaml": "services: {}\n"}

    monkeypatch.setattr(app_catalog, "generate_compose_for_app", stop_after_compose)
    monkeypatch.setattr(app_catalog, "media_library_bind", lambda app: None)
    monkeypatch.setattr(app_catalog, "_docker_request", lambda *a, **k: (500, {}))
    monkeypatch.setattr(app_catalog, "check_port_available_detailed", lambda *a, **k: (False, "test"))
    extra = ["/x/Media:/shares/Media:ro"]
    list(app_catalog.stream_deploy_catalog_app("jellyfin", storage_root=str(tmp_path), extra_binds=extra))
    assert seen["extra_volumes"] == extra


def test_a_non_administrator_gives_offered_folders_only_with_a_password(nas, monkeypatch):
    from backend.api import catalog

    media = nas.share("Media")
    monkeypatch.setattr(operator_mounts, "path_reason", lambda p, u: f"the folder ({p})" if p == media else "")
    req = catalog.AppDeployRequest(offered=["Media"])
    who = SimpleNamespace(username="alex", user_id="u2", scopes=["containers:manage"], role_id="app_operator")
    monkeypatch.setattr(operator_mounts, "is_admin", lambda p: False)
    assert catalog._install_folders_need_admin("jellyfin", req, who) == [f"the folder ({media})"]
    assert catalog._install_folders_need_admin("jellyfin", catalog.AppDeployRequest(), who) == []


# ---- apps on a picked pool are found by everything that finds existing apps ----


def _picked(nas):
    """Kiboto's place on tank, and an app installed on the pool picked for new apps (fast)."""
    tank = nas.pool("tank")
    fast = nas.pool("fast", label="Apps (SSD)")
    own, there = os.path.join(tank, "appdata"), os.path.join(fast, "appdata")
    for place, app in ((own, "wiki"), (there, "notes")):
        os.makedirs(os.path.join(place, app))
        with open(os.path.join(place, app, "compose.yaml"), "w") as f:
            f.write("services:\n  app:\n    image: x:1\n")
    apps_new_place.pick(there)
    return own, there


def _row(name, folder):
    return {
        "Id": f"{name}1",
        "State": "running",
        "Image": f"{name}:1",
        "Labels": {"com.docker.compose.project": name, "com.docker.compose.project.working_dir": folder},
        "Mounts": [],
    }


def test_every_place_apps_were_put_is_remembered(nas):
    own, there = _picked(nas)
    assert apps_new_place.app_places() == [own, there]
    apps_new_place.pick("")  # Kiboto's own place again: the apps put on fast are still found there
    assert apps_new_place.app_places() == [own, there]
    assert apps_new_place.folder_of("notes") == os.path.join(there, "notes")
    assert apps_new_place.folder_of("wiki") == os.path.join(own, "wiki")
    assert apps_new_place.folder_of("new") == os.path.join(own, "new")


def test_a_scheduled_app_backup_holds_an_app_on_a_picked_pool(nas, monkeypatch):
    from backend import config
    from backend.services import backup_apps

    own, there = _picked(nas)
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(nas.top)])
    monkeypatch.setattr(backup_apps, "_managed_host", lambda: True)
    monkeypatch.setattr(backup_apps, "SETTINGS_FILE", str(nas.top / "backup_apps.json"))
    rows = [_row("wiki", os.path.join(own, "wiki")), _row("notes", os.path.join(there, "notes")), _row("x", "/opt/x")]

    def request(method, path, **_kw):
        return (200, rows) if path.startswith("/containers/json") else (404, {})

    monkeypatch.setattr(backup_apps, "_docker", lambda: request)
    assert backup_apps.summary()["names"] == ["notes", "wiki"]  # the app-backup list
    assert backup_apps.folders() == [own, there]
    family = str(nas.top / "family")
    assert backup_apps.paths_for({"paths": [family], "apps": True}) == [family, own, there]  # the job's plan
    listed = backup_apps.manifest([family, own, there])
    assert [(a["name"], a["in_copy"]) for a in listed["apps"]] == [("notes", True), ("wiki", True)]
    assert listed["places"] == [own, there]
    # while fast is away its folder is not in the plan; the backup of the rest goes on
    nas.mounted.discard(os.path.dirname(there))
    os.rename(there, there + ".gone")
    assert backup_apps.folders() == [own]


def test_after_a_restore_an_app_on_a_picked_pool_starts_from_its_own_folder(nas, monkeypatch):
    from backend.services import apps_back, box_restore_flag, compose_apply, docker_stacks

    own, there = _picked(nas)
    monkeypatch.setattr(box_restore_flag, "FLAG_FILE", str(nas.top / "box_restore.json"))
    monkeypatch.setattr("backend.state.add_event", lambda *a, **k: None)
    bases = {}

    def inputs(name, compose, env, base="", **_kw):
        bases[name] = base
        return {"built": name, "current": []}

    monkeypatch.setattr(docker_stacks, "_apply_inputs", inputs)
    monkeypatch.setattr(compose_apply, "apply_built", lambda *a, **k: {"ok": True})
    done = apps_back.start_all(request=lambda *a, **k: (200, []), sleep=lambda s: None)
    assert done == {"wiki": "", "notes": ""}
    assert bases == {"wiki": os.path.join(own, "wiki"), "notes": os.path.join(there, "notes")}


def test_a_whole_box_restore_puts_an_app_back_on_its_own_pool_or_refuses(nas, monkeypatch):
    from backend.services import apps_back, box_restore, box_restore_apps
    from backend.services import offsite_backup as ob

    own, there = _picked(nas)
    notes = {"name": "notes", "folder": os.path.join(there, "notes"), "images": []}
    started = []
    monkeypatch.setattr(apps_back, "start_one", lambda name, root, folder="": started.append(folder) or "")
    assert box_restore_apps.restore_one(notes, [], request=lambda *a, **k: (404, {}), pull=None) == {
        "status": "started"
    }
    assert started == [os.path.join(there, "notes")]  # where it was, not Kiboto's own place
    assert box_restore_apps.apps_first([str(nas.top / "family"), there]) == [str(nas.top / "family"), there]
    # fast is away: the app is not started anywhere else, and its files are not put back
    nas.mounted.discard(os.path.dirname(there))
    got = box_restore_apps.restore_one(notes, [], request=lambda *a, **k: (404, {}), pull=None)
    assert got["status"] == "pool_away" and "The pool Apps (SSD)" in got["error"]
    assert started == [os.path.join(there, "notes")]
    monkeypatch.setattr(ob, "_in_storage", lambda p: True)
    monkeypatch.setattr(ob, "get_repo", lambda rid: {"id": "usb", "name": "USB", "location": "/l"})
    monkeypatch.setattr(ob, "snapshots", lambda rid: [{"id": "abcd1234", "time": "t", "paths": [own, there]}])
    with pytest.raises(ValueError, match="Apps \\(SSD\\) that holds .* is not here now"):
        box_restore._files_plan("usb", "latest")


def test_an_app_backup_is_put_back_where_the_app_had_it_or_refused(nas):
    from backend.services import app_backup

    _, there = _picked(nas)
    manifest = {
        "mounts": [{"source": os.path.join(there, "notes", "data")}],
        "working_dir": os.path.join(there, "notes"),
    }
    assert app_backup._pool_away(manifest) == ""
    nas.mounted.discard(os.path.dirname(there))
    assert "is not here now" in app_backup._pool_away(manifest)
    assert app_backup._pool_away({"mounts": "x"}) == ""


def test_a_removal_or_a_sign_in_setup_without_docker_finds_the_app_on_its_pool(nas, monkeypatch):
    from backend.services import immich_sso, whole_app

    _, there = _picked(nas)
    os.makedirs(os.path.join(there, "immich"))

    def no_docker(*a, **k):
        raise OSError("no socket")

    monkeypatch.setattr("backend.docker_client.docker_request", no_docker)
    monkeypatch.setattr("backend.services.container_mutator._docker_request", no_docker)
    assert whole_app._compose_folders("notes", [{"id": "n1"}]) == [os.path.join(there, "notes")]
    assert immich_sso.app_dir() == os.path.join(there, "immich")


def test_the_root_service_takes_an_apps_folder_only_on_a_mounted_pool(nas, monkeypatch):
    from backend.services import app_folders_root

    _, there = _picked(nas)
    apps_new_place._save({"used": [there, "/srv/forged/appdata"]})  # what the web process could write
    monkeypatch.setattr(door, "inside", lambda: True)
    monkeypatch.setattr(door_places, "recorded", lambda what: "")
    monkeypatch.setattr(door_places, "live_pools", lambda: [])
    roots = app_folders_root._apps_roots()
    assert not any(r.endswith(("fast/appdata", "forged/appdata")) for r in roots)
    with pytest.raises(PermissionError):
        app_folders_root.app_folder(os.path.join(there, "notes"), mounted=False)
    monkeypatch.setattr(door_places, "live_pools", lambda: [os.path.dirname(there)])
    assert os.path.realpath(there) in app_folders_root._apps_roots()
    assert not any(r.endswith("forged/appdata") for r in app_folders_root._apps_roots())


def test_app_folder_checks_the_child_before_lookup(tmp_path, monkeypatch):
    monkeypatch.setattr(apps_new_place, "app_places", lambda own: [str(tmp_path)])
    for name in ("", ".", "..", "one/two", "/absolute"):
        with pytest.raises(ValueError):
            apps_new_place.folder_of(name)
    assert apps_new_place.folder_of("Team.wiki-2_2") == str(tmp_path / "Team.wiki-2_2")
    monkeypatch.setattr(apps_new_place, "app_places", lambda own: [])
    with pytest.raises(ValueError, match="No app storage"):
        apps_new_place.folder_of("notes")
