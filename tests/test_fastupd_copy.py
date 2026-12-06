"""An app's archive is written at gzip's fastest level and is still a .tar.gz: a new one and one
written at the old default level are both restored the same way."""

import os

from backend.services import app_backup
from tests.test_whole_app import app  # noqa: F401 (the fixture)

FAST, BEST = 4, 2  # the gzip header's XFL byte for the fastest and the best level


def _xfl(path):
    with open(path, "rb") as f:
        head = f.read(10)
    assert head[:2] == b"\x1f\x8b"  # still gzip: every restore opens it with "r:gz"
    return head[8]


def test_the_whole_apps_archive_is_written_fast_and_restores(app):  # noqa: F811 (the fixture)
    assert app_backup.ARCHIVE_LEVEL == 1
    rec = app_backup.create_stack_backup("shop", reason="before-update", data_only=True)
    assert _xfl(rec["filepath"]) == FAST and rec["filename"].endswith(".tar.gz")
    (app["db"] / "data.sql").write_text("changed")
    app_backup.restore_app_backup(rec["id"], recreate_container=False)
    assert (app["db"] / "data.sql").read_text() == "db"


def test_an_archive_from_before_still_restores(app, monkeypatch):  # noqa: F811 (the fixture)
    monkeypatch.setattr(app_backup, "ARCHIVE_LEVEL", 9)
    rec = app_backup.create_stack_backup("shop")
    assert _xfl(rec["filepath"]) == BEST
    (app["shared"] / "site.conf").write_text("changed")
    app_backup.restore_app_backup(rec["id"], recreate_container=False)
    assert (app["shared"] / "site.conf").read_text() == "web"


def test_one_containers_archive_is_written_fast(app):  # noqa: F811 (the fixture)
    rec = app_backup.create_app_backup("shop-web-1", reason="before-update", data_only=True)
    assert _xfl(rec["filepath"]) == FAST and os.path.getsize(rec["filepath"]) > 0
