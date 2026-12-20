"""A file backup can succeed without being a complete recovery point."""

import json

import pytest

from backend.services import backup_apps, backup_hooks, backup_migration
from backend.services import backup_verdict as bv
from backend.services import offsite_backup as ob
from backend.services.backup_coverage import last_good, run_coverage


@pytest.fixture
def saved(tmp_path, monkeypatch):
    monkeypatch.setattr(ob, "REPOS_FILE", str(tmp_path / "repos.json"))
    monkeypatch.setattr(ob, "KEY_DIR", str(tmp_path / "keys"))
    monkeypatch.setattr(ob, "_unlock", lambda repo: None)
    monkeypatch.setattr(ob, "rename_old_marks", lambda repo: None)
    monkeypatch.setattr(ob, "_forget", lambda *args: None)
    monkeypatch.setattr(ob, "_log_finished", lambda *args: None)
    monkeypatch.setattr(ob, "host_id", lambda: "test-host")
    rows = [
        {"id": "b" * 64, "tags": [ob.FILE_TAG], "paths": ["/pool/apps"], "time": "2026-01-01T12:00:00+00:00"},
        {"id": "a" * 64, "tags": [ob.SETTINGS_TAG, ob.FILES_TAG + "b" * 64]},
    ]
    monkeypatch.setattr(ob, "run_restic", lambda *a, **kw: json.dumps(rows))
    monkeypatch.setattr(backup_apps, "paths_for", lambda repo: ["/pool/apps"])
    monkeypatch.setattr(backup_hooks, "run_dumps", lambda paths: [])
    monkeypatch.setattr(backup_apps, "manifest", lambda paths: {"apps": []})
    monkeypatch.setattr(ob, "backup_settings", lambda *a, **kw: "a" * 64)

    def read(repo, cmd, line, **kw):
        line('{"message_type":"summary","snapshot_id":"' + "b" * 64 + '"}')
        return 0, ""

    monkeypatch.setattr(ob, "_read_all", read)
    ob.save_repo("demo", "Backup", "rclone:demo:backup", [], apps=True)
    ob._update("demo", initialized=True, kit_saved_at=1)
    return rows


def test_settings_failure_survives_verification_and_schedule_edits(saved, monkeypatch):
    ob.backup("demo")
    first = ob.get_repo("demo")
    assert first["last_complete_backup"] == first["last_backup"]
    with monkeypatch.context() as patch:
        patch.setattr(ob, "backup_settings", lambda *a, **kw: None)
        assert ob.backup("demo")["snapshot"] == "bbbbbbbb"
    ob.check("demo")
    ob.save_repo("demo", "Updated", "rclone:demo:backup", [], hour=9)
    repo = ob.get_repo("demo")
    assert repo["backup_gaps"] == ["settings_copy"]
    assert last_good(repo) == first["last_backup"]
    assert [x["kind"] for x in bv._repo_issues(repo, repo["last_backup"])] == ["settings_copy"]
    ob._update("demo", replaces_job="old")
    assert backup_migration.retire_replaced_jobs() == []
    ob.backup("demo")
    assert ob.get_repo("demo")["backup_gaps"] == []


def test_active_machine_missing_recovery_material_keeps_files_only(tmp_path, monkeypatch):
    import io

    from backend import machine_key
    from backend.services import backup_engine

    monkeypatch.setattr(ob, "SETTINGS_DIR", str(tmp_path))
    monkeypatch.setattr(ob, "recovery_key", lambda rid: "fixture")
    monkeypatch.setattr(backup_engine, "generate_backup_zip_stream", lambda **kw: io.BytesIO(b"settings"))
    monkeypatch.setattr(machine_key, "active", lambda: True)
    monkeypatch.setattr(machine_key, "wrapped_text", lambda: (_ for _ in ()).throw(OSError("no key")))
    monkeypatch.setattr(ob, "run_restic", lambda *a, **kw: pytest.fail("do not store unusable settings"))
    apps = {"apps": []}
    assert ob.backup_settings({"id": "demo", "name": "Family"}, apps=apps, files_id="a" * 64) is None
    fields = run_coverage({}, {"settings_copy": None, "unreadable": 0, "dumps": []}, apps, [], "a" * 64)
    assert fields["backup_gaps"] == ["recovery_key"]
    assert fields["last_complete_backup"] is None


def test_database_status_survives_reload_without_dump_output(saved, monkeypatch):
    dumps = [
        {"name": "wiki-db", "kind": "postgres", "ok": False, "error": "private detail"},
        {"name": "music-db", "kind": "mysql", "ok": True},
    ]
    monkeypatch.setattr(backup_hooks, "run_dumps", lambda paths: dumps)
    manifest = {}
    monkeypatch.setattr(ob, "backup_settings", lambda *a, **kw: manifest.update(kw["apps"]) or "a" * 8)
    ob.backup("demo")
    ob.save_repo("demo", "Updated", "rclone:demo:backup", [], hour=9)
    repo = ob.list_repos()[0]
    assert repo["backup_gaps"] == ["database"]
    assert (
        manifest["database_exports"]
        == repo["database_exports"]
        == [
            {"name": "wiki-db", "ok": False},
            {"name": "music-db", "ok": True},
        ]
    )
    assert "private detail" not in str(repo)


def test_check_cannot_erase_backup_failure_and_vice_versa(saved, monkeypatch):
    ob._update("demo", last_result="failed: interrupted")
    ob.check("demo")
    assert ob.get_repo("demo")["last_result"] == "failed: interrupted"

    def broken(*args, **kwargs):
        raise ob.ResticError("probe")

    with monkeypatch.context() as patch, pytest.raises(ob.ResticError):
        patch.setattr(ob, "run_restic", broken)
        ob.check("demo")
    ob.backup("demo")
    assert ob.get_repo("demo")["check_failed"]
    ob.check("demo")
    assert not ob.get_repo("demo")["check_failed"]


@pytest.mark.parametrize(
    ("apps", "dumps", "expected"),
    [
        ({"error": "private detail"}, [], "app_inventory"),
        ({"apps": [{"in_copy": False}]}, [], "app_inventory"),
        ({}, [{"kind": "inventory", "ok": False}], "app_inventory"),
        ({}, [{"kind": "postgres", "ok": False, "error": "private detail"}], "database"),
    ],
)
def test_partial_coverage_contains_only_the_reason(apps, dumps, expected):
    fields = run_coverage(
        {"apps": True}, {"settings_copy": "a", "snapshot": "b", "dumps": dumps, "unreadable": 0}, apps, [], "b" * 64
    )
    assert fields["backup_gaps"] == [expected]
    assert fields["last_complete_backup"] is None and "private detail" not in str(fields)


def test_file_only_backup_without_docker():
    result = {"settings_copy": "a", "snapshot": "b", "dumps": [{"kind": "inventory", "ok": False}], "unreadable": 0}
    assert not run_coverage({}, result, {"error": "Docker unavailable"}, [], "b" * 64)["backup_gaps"]
    for incomplete in ("", "b" * 8):
        assert run_coverage({}, result, {}, [], incomplete)["backup_gaps"] == ["settings_copy"]


def test_excluded_volume_prevents_fine_even_with_recent_files(monkeypatch):
    repo = dict(
        id="demo",
        name="Demo",
        location="rclone:demo:backup",
        last_result="ok",
        apps=True,
        apps_outside=[{"app": "db", "volumes": ["db_store"]}],
        last_backup=999,
    )
    monkeypatch.setattr(bv, "_repos", lambda: [repo])
    monkeypatch.setattr(bv, "copies", lambda: [{"engine": "offsite", "kind": "cloud", "last_ok": 999, "name": "Demo"}])
    monkeypatch.setattr(bv, "_protection_rows", lambda now: [])
    out = bv.verdict(1000)
    assert out["level"] == "look" and [x["kind"] for x in out["issues"]] == ["excluded"]
    assert last_good(repo) is None


@pytest.mark.parametrize("change", ["folders", "destination", "apps", "offer"])
def test_previous_result_does_not_cover_changed_backup(saved, monkeypatch, change):
    monkeypatch.setattr(ob, "_in_storage", lambda path: True)
    ob.save_repo("demo", "Backup", "rclone:demo:backup", ["/pool/a"], apps=True)
    ob.backup("demo")
    ob._update(
        "demo",
        database_exports=[{"name": "db", "ok": True}],
        kit_saved_at=2,
        restored_from_kit=1,
        last_drill=3,
        last_drill_result="ok",
        last_drill_verified="sha256",
        last_check=4,
    )
    old = ob.get_repo("demo")
    assert old["last_complete_backup"]
    if change == "offer":
        ob.set_apps("demo", False)
    else:
        paths = ["/pool/a", "/pool/b"] if change == "folders" else ["/pool/a"]
        loc = "rclone:other:backup" if change == "destination" else old["location"]
        ob.save_repo("demo", "Backup", loc, paths, apps=change != "apps")
    current = ob.get_repo("demo")
    assert last_good(current) is None and current["last_complete_backup"] is None
    assert not current["database_exports"] and not current["last_drill"] and not current["kit_saved_at"]
    assert current["initialized"] == (change != "destination")
    assert current.get("restored_from_kit") == (None if change == "destination" else 1)
    assert current["last_check"] == (None if change == "destination" else 4)


def test_apps_only_form_and_offer_keep_at_least_one_source(saved, client, auth_headers):
    body = {"id": "demo", "location": "rclone:demo:backup", "paths": [], "apps": True}
    response = client.put("/api/offsite/repos", json=body, headers=auth_headers)
    assert response.status_code == 200 and response.json()["apps"]
    ob.backup("demo")
    before = ob.get_repo("demo")
    assert before["last_complete_backup"] and before["kit_saved_at"]
    form = client.put("/api/offsite/repos", json={**body, "apps": False}, headers=auth_headers)
    offer = client.post("/api/offsite/repos/demo/apps", json={"apps": False}, headers=auth_headers)
    assert form.status_code == offer.status_code == 400
    assert "at least one folder" in form.json()["detail"] == offer.json()["detail"]
    assert ob.get_repo("demo") == before


def test_inflight_backup_cannot_mark_a_different_selection_complete(saved, monkeypatch):
    monkeypatch.setattr(ob, "_in_storage", lambda path: True)
    ob.save_repo("demo", "Backup", "rclone:demo:backup", ["/pool/a"], apps=True)
    read = ob._read_all

    def during(*args, **kwargs):
        ob.set_apps("demo", False)
        return read(*args, **kwargs)

    monkeypatch.setattr(ob, "_read_all", during)
    ob.backup("demo")
    assert not last_good(ob.get_repo("demo"))


def test_reordering_folders_preserves_coverage_and_verified_drill(saved, monkeypatch):
    monkeypatch.setattr(ob, "_in_storage", lambda path: True)
    ob.save_repo("demo", "Backup", "rclone:demo:backup", ["/pool/a", "/pool/b"])
    ob.backup("demo")
    ob._update("demo", last_drill=3, last_drill_result="ok", last_drill_verified="sha256")
    current = ob.save_repo("demo", "Renamed", "rclone:demo:backup", ["/pool/b", "/pool/a"], hour=7)
    assert last_good(current) and current["last_drill_verified"] == "sha256"


@pytest.mark.parametrize("mode", ["deleted", "wrong_pair", "corrupt", "offline", "missing_time"])
def test_check_reconciles_the_recorded_recovery_point(saved, monkeypatch, mode):
    ob.backup("demo")
    assert ob.get_repo("demo")["complete_pair"] == {"files": "b" * 64, "settings": "a" * 64, "paths": ["/pool/apps"]}
    if mode == "deleted":
        saved.pop(0)
    elif mode == "wrong_pair":
        saved[1]["tags"][1] = ob.FILES_TAG + "c" * 64
    elif mode == "corrupt":
        saved.append(None)
    elif mode == "missing_time":
        saved[0].pop("time")
    else:

        def offline(repo, args, **kw):
            if args[0] == "snapshots":
                raise ob.ResticError("temporarily unavailable")
            return ""

        monkeypatch.setattr(ob, "run_restic", offline)
    ob.check("demo")
    repo = ob.get_repo("demo")
    assert repo["last_complete_backup"] is None and last_good(repo) is None
    assert "unverified" in repo["backup_gaps"]


def test_retention_checks_both_before_and_after_removal(saved, monkeypatch):
    seen = []

    def forget(repo, keep):
        assert ob.get_repo("demo")["complete_pair"]["files"] == "b" * 64
        seen.append("files")
        saved.pop()

    monkeypatch.setattr(ob, "_forget", forget)
    monkeypatch.setattr(ob, "_pruning_held", lambda: False)
    ob.backup("demo")
    assert seen == ["files"] and not last_good(ob.get_repo("demo"))
    assert ob.get_repo("demo")["backup_gaps"] == ["unverified"]
    ob.backup("demo")
    assert seen == ["files"]


def test_partial_run_retains_the_last_complete_pair(saved, monkeypatch):
    seen = []
    monkeypatch.setattr(ob, "_forget", lambda *args: seen.append("files"))
    monkeypatch.setattr(ob, "_forget_settings", lambda *args: seen.append("settings"))
    monkeypatch.setattr(ob, "_pruning_held", lambda: False)
    ob.backup("demo")
    assert seen == ["files", "settings"]
    previous = ob.get_repo("demo")["last_complete_backup"]
    monkeypatch.setattr(backup_hooks, "run_dumps", lambda paths: [{"name": "db", "ok": False}])
    ob.backup("demo")
    assert last_good(ob.get_repo("demo")) == previous
    saved.pop()
    ob.backup("demo")
    assert not last_good(ob.get_repo("demo"))
    assert seen == ["files", "settings"]


def test_pruning_requires_newest_and_writable(saved, monkeypatch):
    def unexpected(*a):
        pytest.fail("must keep versions")

    monkeypatch.setattr(ob, "_forget", unexpected)
    monkeypatch.setattr(ob, "_forget_settings", unexpected)
    saved.append({"id": "c" * 64, "tags": [ob.FILE_TAG], "time": saved[0]["time"]})
    ob.backup("demo")
    saved.pop()
    ob._update("demo", append_only=True)
    ob.backup("demo")
    assert last_good(ob.get_repo("demo"))


def test_snapshot_must_actually_contain_the_app_root_before_retention(saved, monkeypatch):
    saved[0]["paths"] = ["/pool/Photos", "/pool/apps-old"]
    monkeypatch.setattr(backup_apps, "paths_for", lambda repo: ["/pool/Photos", "/pool/apps", "/pool/apps-old"])
    monkeypatch.setattr(ob, "_forget", lambda *args: pytest.fail("missing application data"))
    ob.backup("demo")
    row = ob.get_repo("demo")
    assert row["backup_gaps"] == ["unverified"] and not last_good(row)
    assert ob._covers_sources(["/pool/apps"], ["/pool/apps/", "/pool/apps/one"])
    assert not ob._covers_sources(["/pool"], ["/pool/apps"])
