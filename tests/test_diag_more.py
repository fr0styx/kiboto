"""The diagnostics file's extra parts (diag_more): the app itself, jobs and checks, the way out."""

import io
import json
import zipfile

from backend.services import diag_more


def test_the_file_has_a_readme_and_the_new_parts(client, auth_headers):
    res = client.get("/api/system/diagnostics-bundle", headers=auth_headers)
    assert res.status_code == 200
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        names = zf.namelist()
        for part in ("README.txt", "app_health.json", "jobs_and_checks.json", "connectivity.json"):
            assert part in names
        readme = zf.read("README.txt").decode()
        assert all(p in readme for p in ("app_health.json", "connectivity.json"))
        health = json.loads(zf.read("app_health.json"))
        assert {"process", "data_folder", "update", "settings", "listening_ports"} <= set(health)


def test_the_data_folder_lists_databases_without_opening_them(tmp_path):
    (tmp_path / "plain.db").write_bytes(b"SQLite format 3\x00" + b"\x00" * 100)
    (tmp_path / "secret.db").write_bytes(b"\x8f\x13random-looking-bytes")
    (tmp_path / "plain.db-wal").write_bytes(b"x" * 4096)
    (tmp_path / "settings.json").write_text("{}")
    (tmp_path / "sub").mkdir()
    out = diag_more._data_folder(str(tmp_path))
    dbs = {d["name"]: d for d in out["databases"]}
    assert dbs["plain.db"]["plain_sqlite"] is True and dbs["secret.db"]["plain_sqlite"] is False
    assert dbs["plain.db-wal"]["bytes"] == 4096 and "plain_sqlite" not in dbs["plain.db-wal"]
    assert out["other_files"] == 1 and out["total_gb"] > 0


def test_settings_lose_their_secrets(monkeypatch):
    from types import SimpleNamespace

    from backend import config

    fake = SimpleNamespace(update_channel="edge", web_password="hunter2", api_token="abc", data_dir="/d")
    monkeypatch.setattr(config, "SETTINGS", fake)
    health = diag_more.app_health()
    text = json.dumps(health)
    assert "hunter2" not in text and "abc" not in text.replace("abc", "", 0)
    assert health["settings"]["update_channel"] == "edge"
    assert health["settings"]["web_password"] != "hunter2"


def test_a_part_that_fails_says_why_and_the_rest_is_written(monkeypatch):
    def broken():
        raise OSError("not here")

    monkeypatch.setattr(diag_more, "_listening_ports", broken)
    health = diag_more.app_health()
    assert health["listening_ports"] == {"error": "OSError: not here"}
    assert "process" in health


def test_connectivity_says_when_a_name_is_not_found(monkeypatch):
    import socket

    def no_dns(*a, **k):
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", no_dns)  # as on a NAS without DNS
    monkeypatch.setattr(diag_more, "CHECKED_HOSTS", ("ghcr.io", "kiboto.net"))
    out = diag_more.connectivity()
    assert [h["host"] for h in out["hosts"]] == ["ghcr.io", "kiboto.net"]
    assert all(h["dns"].startswith("failed") for h in out["hosts"])
    assert set(out["proxies"]) == {"HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY"}


def test_a_reachable_host_reports_its_connection(monkeypatch):
    import socket

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(socket.AF_INET, 1, 6, "", ("1.2.3.4", 443))])
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: Conn())
    out = diag_more._reach("ghcr.io")
    assert out["dns"] == "ok" and out["connect"] == "ok" and out["families"] == ["ipv4"]

    def refused(*a, **k):
        raise ConnectionRefusedError

    monkeypatch.setattr(socket, "create_connection", refused)
    assert diag_more._reach("ghcr.io")["connect"] == "failed: ConnectionRefusedError"


def test_backup_jobs_keep_only_plain_fields(monkeypatch, tmp_path):
    from backend.services import backup_engine

    monkeypatch.setattr(
        backup_engine,
        "get_backup_jobs",
        lambda: [{"id": "j1", "name": "Photos", "enabled": True, "last_status": "ok", "passphrase": "s3cret"}],
    )
    hist = tmp_path / "h.json"
    hist.write_text(json.dumps([{"job": "j1", "ok": True}] * 30))
    monkeypatch.setattr(backup_engine, "BACKUP_HISTORY_FILE", str(hist))
    out = diag_more._backup_jobs()
    assert out["jobs"] == [{"id": "j1", "name": "Photos", "enabled": True, "last_status": "ok"}]
    assert len(out["recent_runs"]) == 20
