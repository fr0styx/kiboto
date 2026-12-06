"""The copy before an update keeps the parts being updated and the parts tied to them, not every
app that shares their Compose project: one that waits for another (depends_on, either way, and
through each other) or shares one of its own folders or a named volume. Kiboto itself never."""

import json
import tarfile

import pytest

from backend.services import app_backup, app_data_guard
from tests.test_whole_app import app  # noqa: F401 (the fixture)

PROJECT = "com.docker.compose.project"
SERVICE = "com.docker.compose.service"
DEPENDS = "com.docker.compose.depends_on"


@pytest.fixture
def appdata(tmp_path, monkeypatch):
    """The apps' folder and a media share of this test machine."""
    root = tmp_path / "appdata"
    media = tmp_path / "Media"
    for d in (root, media):
        d.mkdir()
    monkeypatch.setattr("backend.services.app_catalog.default_storage_root", lambda: str(root))
    monkeypatch.setattr("backend.services.app_catalog.share_mounts", lambda: {"Media": str(media)})
    monkeypatch.setattr("backend.services.apps_place.recorded", lambda: "")
    monkeypatch.setattr(app_backup, "POOL_PATH", str(tmp_path))
    monkeypatch.setattr(app_backup, "volume_folder", lambda name: "")
    monkeypatch.setattr("backend.places.homes_root", lambda: str(tmp_path / "homes"))
    monkeypatch.setattr("backend.hardware.docker_stats.is_kiboto_itself", lambda cid, name="": name == "kiboto")
    monkeypatch.setattr(app_data_guard, "_file_depends", lambda project: {})
    return root, media


def _part(root, name, *, waits="", folders=(), volumes=(), media=None, project="arr"):
    mounts = []
    for f in folders or [name]:
        (root / f).mkdir(parents=True, exist_ok=True)
        mounts.append({"Type": "bind", "Source": str(root / f), "Destination": "/config", "RW": True})
    if media is not None:
        mounts.append({"Type": "bind", "Source": str(media), "Destination": "/data", "RW": True})
    mounts += [{"Type": "volume", "Name": v, "Destination": "/v"} for v in volumes]
    labels = {PROJECT: project, SERVICE: name, **({DEPENDS: waits} if waits else {})}
    return {"Id": f"id-{name}", "Name": f"/{name}", "Config": {"Labels": labels}, "Mounts": mounts}


def _names(parts):
    return [p["Name"].lstrip("/") for p in parts]


def _every(monkeypatch, project_parts, chosen):
    monkeypatch.setattr(app_data_guard, "_project_parts", lambda p: project_parts)
    return app_data_guard.every_part("x", chosen)


ARR = ["qbittorrent", "sonarr", "profilarr", "jellyfin", "dozzle", "flaresolverr", "radarr", "qui", "seerr", "prowlarr"]


def test_independent_apps_in_one_project_copy_only_the_updated_ones(appdata, monkeypatch):
    root, media = appdata
    parts = [_part(root, n, media=media if n != "dozzle" else None) for n in ARR]
    chosen = [p for p in parts if p["Name"] in ("/sonarr", "/dozzle")]
    project, covered = _every(monkeypatch, parts, chosen)
    # every one reads the media share, which is never their own folder: it ties nothing
    assert project == "arr" and _names(covered) == ["sonarr", "dozzle"]


def test_an_app_and_its_database_go_together_whichever_is_updated(appdata, monkeypatch):
    root, _ = appdata
    server = _part(root, "server", waits="db:service_healthy:false", project="photos")
    db = _part(root, "db", project="photos")
    other = _part(root, "other", project="photos")
    assert _names(_every(monkeypatch, [server, db, other], [server])[1]) == ["server", "db"]
    assert _names(_every(monkeypatch, [server, db, other], [db])[1]) == ["db", "server"]


def test_waiting_is_followed_through_each_other_and_from_the_compose_file(appdata, monkeypatch):
    root, _ = appdata
    web = _part(root, "web", project="shop")
    api = _part(root, "api", project="shop")
    db = _part(root, "db", project="shop")
    alone = _part(root, "alone", project="shop")
    monkeypatch.setattr(app_data_guard, "_file_depends", lambda p: {"web": {"api"}, "api": {"db"}})
    assert _names(_every(monkeypatch, [web, api, db, alone], [web])[1]) == ["web", "api", "db"]


def test_a_shared_folder_or_volume_ties_parts(appdata, monkeypatch):
    root, _ = appdata
    a = _part(root, "a", folders=["stack/a"])
    inside = _part(root, "inside", folders=["stack/a/cache"])  # a folder inside a's own
    b = _part(root, "b", volumes=["shared-vol"])
    c = _part(root, "c", volumes=["shared-vol"])
    d = _part(root, "d")
    parts = [a, inside, b, c, d]
    assert _names(_every(monkeypatch, parts, [a])[1]) == ["a", "inside"]
    assert _names(_every(monkeypatch, parts, [c])[1]) == ["c", "b"]


def test_kiboto_itself_in_the_project_keeps_only_the_parts_given(appdata, monkeypatch):
    root, _ = appdata
    server = _part(root, "server", waits="kiboto")
    me = _part(root, "kiboto")
    assert app_data_guard.tied_parts("arr", [server], []) == []
    assert _every(monkeypatch, [server, me], [server]) == ("", [server])


def test_the_compose_files_waits_are_read_only_from_a_real_file(monkeypatch):
    from backend.services import docker_stacks

    details = {"has_real_file": True, "compose_yaml": "services:\n  a: {depends_on: [b]}\n  b: {}\n"}
    monkeypatch.setattr(docker_stacks, "get_stack_details", lambda name: details)
    assert app_data_guard._file_depends("shop") == {"a": {"b"}, "b": set()}
    details["has_real_file"] = False
    assert app_data_guard._file_depends("shop") == {}

    def gone(name):
        raise RuntimeError("Docker went away")

    monkeypatch.setattr(docker_stacks, "get_stack_details", gone)
    assert app_data_guard._file_depends("shop") == {}


def test_the_archive_before_an_update_holds_only_the_parts_given(app):  # noqa: F811 (the fixture)
    rec = app_backup.create_stack_backup("shop", reason="before-update", data_only=True, only=["shop-web-1"])
    assert rec["containers"] == ["shop-web-1"] and rec["mounts_count"] == 1
    with tarfile.open(rec["filepath"]) as tar:
        manifest = json.loads(tar.extractfile("manifest.json").read())
        compose = tar.extractfile("docker-compose.yml").read().decode()
        names = tar.getnames()
    assert manifest["containers"] == ["shop-web-1"]  # a restore stops and starts only this part
    assert compose == app["details"]["compose_yaml"]  # still the whole app's file
    assert any(n.endswith("site.conf") for n in names) and not any(n.endswith("data.sql") for n in names)
    assert ("POST", "/containers/b2/pause") not in app["calls"]


def test_guard_data_archives_the_covered_parts_only(monkeypatch):
    made = {}
    monkeypatch.setattr(
        app_data_guard,
        "every_part",
        lambda app, inspects, stack="", **_kw: ("arr", [{"Name": "/sonarr"}, {"Name": "/db"}]),
    )
    monkeypatch.setattr(app_backup, "guard_folders", lambda parts: (["/srv/appdata/sonarr"], []))
    monkeypatch.setattr(app_data_guard, "snapshot_folders", lambda app, folders: None)
    monkeypatch.setattr(
        app_backup,
        "create_stack_backup",
        lambda stack, reason="", data_only=False, only=None, **_kw: made.update(only=only) or {"id": "abk_1"},
    )
    guard = app_data_guard.guard_data("arr", [{"Name": "/sonarr"}], stack="arr")
    assert made["only"] == ["sonarr", "db"] and guard["backup_id"] == "abk_1"
