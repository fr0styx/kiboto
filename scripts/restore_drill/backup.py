"""Run in the test image. Only the disposable project's Docker inventory is visible."""

import json
import os
from pathlib import Path

from backend import config
from backend.services import backup_apps, backup_hooks, docker_client, offsite_backup

ROOT = Path("/work/apps")
PROJECT = ROOT / "gitea"
RESTORED = Path("/work/recovered")


def export(container_id, command, destination):
    # The host relays only the selected hook to the new database. No Docker socket in the worker.
    print("DUMP " + json.dumps([container_id, command, destination]), flush=True)
    if input() != "ok":
        raise backup_hooks.HookError("The disposable database export failed.")


def backup():
    meta = json.loads(input())

    def inventory(method, url, **kwargs):
        if method == "GET" and url in ("/containers/json", "/containers/json?all=1"):
            return 200, [row for row in meta["rows"] if row["State"] == "running" or "all=1" in url]
        if method == "GET" and url == "/volumes/" + meta["volume"]["Name"]:
            return 200, meta["volume"]
        raise AssertionError(f"Unexpected Docker operation {method} {url}")

    config.ALLOWED_BROWSE_ROOTS = ["/work"]
    backup_apps._roots = lambda: [str(ROOT)]
    backup_apps._root = lambda: str(ROOT)
    backup_apps._managed_host = lambda: True
    docker_client.request = inventory
    backup_hooks._exec = export

    offsite_backup.save_repo("drill", "drill", "/work/repo", [], apps=True, hour=None)
    paths = backup_apps.paths_for(offsite_backup.get_repo("drill"))
    manifest = backup_apps.manifest(paths)
    assert len(manifest["apps"]) == 1 and not backup_apps.outside_lines(manifest)
    assert set(manifest["apps"][0]["folders"]) == {str(PROJECT / "db"), str(PROJECT / "data")}
    result = offsite_backup.backup("drill")
    repo = offsite_backup.get_repo("drill")
    assert repo["last_complete_backup"] and not repo["backup_gaps"]
    assert repo["database_exports"] == [{"name": "gitea-db", "ok": True}]
    assert result["snapshot"] and result["settings_copy"] and result["unreadable"] == 0
    (dump,) = result["dumps"]
    assert dump["ok"] and dump["kind"] == meta["kind"]
    offsite_backup.restore_contents("drill", result["snapshot"], str(ROOT), str(RESTORED))
    for relative in ("db/.kiboto-dump.sql", "data/gitea/conf/app.ini"):
        source = (PROJECT / relative).read_bytes()
        assert source and source == (RESTORED / "gitea" / relative).read_bytes(), relative
    print(f"Restored {result['files_new']} files, snapshot {result['snapshot']}, settings {result['settings_copy']}")


if __name__ == "__main__":
    os.makedirs(config.DATA_DIR, exist_ok=True)
    backup()
