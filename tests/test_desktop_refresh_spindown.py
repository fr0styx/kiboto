"""PR 5: Pre-resolution spindown guards on browse, editor/read, docs/open, and preview/image.

Verifies that sleeping drives are rejected via `asleep_by_words()` BEFORE any `os.stat`, `os.open`,
`resolve_within`, `contained`, or `check_user_path_access` call, returning HTTP 409 with
`{"error": "drive_asleep", "asleep": true, "path": ...}` (bypassing HTTP 428 confirmation modal).
"""

import os
from unittest.mock import MagicMock

import pytest

from backend.api import editor as editor_api
from backend.api.files import browse, preview
from backend.services import docs_suite, rag_standby, standby_paths


def _forbid(name):
    def _boom(*args, **kwargs):
        raise AssertionError(f"{name} must NOT be called before asleep_by_words() on a sleeping path")

    return _boom


# --- standby_paths unit tests -----------------------------------------------------------------


def test_standby_paths_reexported_from_browse():
    assert browse.asleep_by_words is standby_paths.asleep_by_words
    assert browse.folder_asleep is standby_paths.folder_asleep
    assert browse._disk_standby is standby_paths._disk_standby


def test_asleep_by_words_fast_rejects_and_error_handling(monkeypatch):
    monkeypatch.setattr(standby_paths, "ALLOWED_BROWSE_ROOTS", ["/mnt/user", "/mnt/remotes"])
    # Empty, relative, null byte, .RecycleBin, outside allowed roots -> False without disk probe
    probe = MagicMock(side_effect=AssertionError("should not probe"))
    monkeypatch.setattr(standby_paths, "resolve_path_backing_dev", probe)
    for bad in ("", "relative/path", "/mnt/user/a\x00b", "/mnt/user/.RecycleBin", "/etc/passwd"):
        assert standby_paths.asleep_by_words(bad) is False

    # Standby backing dev -> True
    monkeypatch.setattr(standby_paths, "resolve_path_backing_dev", lambda _p: "sda")
    monkeypatch.setattr(standby_paths, "is_backing_disk_in_standby", lambda dev: dev == "sda")
    assert standby_paths.asleep_by_words("/mnt/user/Media/film.mkv") is True

    # Unknown dev -> False
    monkeypatch.setattr(standby_paths, "resolve_path_backing_dev", lambda _p: rag_standby.UNKNOWN_BACKING_DEV)
    assert standby_paths.asleep_by_words("/mnt/user/Media") is False

    # OSError / ValueError -> False
    monkeypatch.setattr(standby_paths, "resolve_path_backing_dev", MagicMock(side_effect=OSError("no device")))
    assert standby_paths.asleep_by_words("/mnt/user/Media") is False


def test_folder_asleep_short_circuits_before_fs_and_handles_awake_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(standby_paths, "ALLOWED_BROWSE_ROOTS", [str(tmp_path)])
    monkeypatch.setattr(standby_paths, "asleep_by_words", lambda _p: True)
    monkeypatch.setattr(standby_paths, "resolve_within", _forbid("resolve_within"))
    assert standby_paths.folder_asleep(str(tmp_path / "sleeping")) is True

    # Now awake by words: test null byte, outside root, .RecycleBin, missing dir, and existing dir
    monkeypatch.setattr(standby_paths, "asleep_by_words", lambda _p: False)
    monkeypatch.undo()
    monkeypatch.setattr(standby_paths, "ALLOWED_BROWSE_ROOTS", [str(tmp_path)])
    monkeypatch.setattr(standby_paths, "asleep_by_words", lambda _p: False)
    assert standby_paths.folder_asleep(str(tmp_path / "bad\x00name")) is False
    assert standby_paths.folder_asleep("/etc/passwd") is False
    bin_dir = tmp_path / ".RecycleBin"
    bin_dir.mkdir()
    assert standby_paths.folder_asleep(str(bin_dir)) is False
    assert standby_paths.folder_asleep(str(tmp_path / "does_not_exist")) is False

    existing = tmp_path / "docs"
    existing.mkdir()
    monkeypatch.setattr(standby_paths, "_disk_standby", lambda p: p == os.path.realpath(str(existing)))
    assert standby_paths.folder_asleep(str(existing)) is True


# --- Endpoint pre-resolution spindown tests (ALL 4 endpoints) ---------------------------------


def test_browse_no_wake_returns_409_before_any_fs_or_access_call(client, auth_headers, monkeypatch):
    target = "/mnt/user/Archive/2025"
    monkeypatch.setattr(browse, "asleep_by_words", lambda p: p == target)
    monkeypatch.setattr(browse, "folder_asleep", _forbid("folder_asleep"))
    monkeypatch.setattr(browse, "own_home_made", _forbid("own_home_made"))
    monkeypatch.setattr(browse, "check_user_path_access", _forbid("check_user_path_access"))
    monkeypatch.setattr(browse, "_contained", _forbid("_contained"))
    monkeypatch.setattr(browse, "cached_listing", _forbid("cached_listing"))

    res = client.get("/api/browse", params={"path": target, "no_wake": "1"}, headers=auth_headers)
    assert res.status_code == 409, res.text
    body = res.json()
    assert body["error"] == "drive_asleep"
    assert body["asleep"] is True
    assert body["path"] == target


@pytest.mark.real_confirmations
def test_browse_no_wake_symlink_fallback_and_default_428(client, auth_headers, monkeypatch):
    target = "/mnt/user/LinkToArchive"
    monkeypatch.setattr(browse, "asleep_by_words", lambda _p: False)
    monkeypatch.setattr(browse, "folder_asleep", lambda _p: True)
    monkeypatch.setattr(browse, "check_user_path_access", _forbid("check_user_path_access"))

    # With no_wake=1: returns 409 drive_asleep (not 428)
    r409 = client.get("/api/browse", params={"path": target, "no_wake": "1"}, headers=auth_headers)
    assert r409.status_code == 409, r409.text
    assert r409.json()["error"] == "drive_asleep"
    assert r409.json()["asleep"] is True

    # Without no_wake: preserves 428 confirmation_required
    r428 = client.get("/api/browse", params={"path": target}, headers=auth_headers)
    assert r428.status_code == 428, r428.text


def test_editor_read_no_wake_returns_409_before_any_fs_or_access_call(client, auth_headers, monkeypatch):
    target = "/mnt/user/Archive/notes.txt"
    monkeypatch.setattr(editor_api, "asleep_by_words", lambda p: p == target)
    monkeypatch.setattr(editor_api, "_resolve_parent_and_child", _forbid("_resolve_parent_and_child"))
    monkeypatch.setattr(editor_api, "check_user_path_access", _forbid("check_user_path_access"))
    monkeypatch.setattr(editor_api, "contained", _forbid("contained"))
    monkeypatch.setattr(editor_api, "resolve_within", _forbid("resolve_within"))

    res = client.get("/api/fs/editor/read", params={"path": target, "no_wake": "1"}, headers=auth_headers)
    assert res.status_code == 409, res.text
    body = res.json()
    assert body["error"] == "drive_asleep"
    assert body["asleep"] is True
    assert body["path"] == target


def test_docs_open_no_wake_returns_409_before_any_fs_or_access_call(client, auth_headers, monkeypatch):
    target = "/mnt/user/Archive/budget.kdoc.md"
    monkeypatch.setattr(docs_suite, "asleep_by_words", lambda p: p == target)
    monkeypatch.setattr(docs_suite, "resolve_doc_path", _forbid("resolve_doc_path"))
    monkeypatch.setattr(docs_suite, "check_user_path_access", _forbid("check_user_path_access"))
    monkeypatch.setattr(docs_suite, "resolve_within", _forbid("resolve_within"))

    res = client.get("/api/docs/open", params={"path": target, "no_wake": "1"}, headers=auth_headers)
    assert res.status_code == 409, res.text
    body = res.json()
    assert body["error"] == "drive_asleep"
    assert body["asleep"] is True
    assert body["path"] == target


@pytest.mark.parametrize(
    "extra_params",
    [
        {"no_wake": "1"},
        {"thumb": "1"},
    ],
)
def test_preview_image_no_wake_and_thumb_return_409_before_access_check(
    client, auth_headers, monkeypatch, extra_params
):
    target = "/mnt/user/Archive/photo.jpg"
    monkeypatch.setattr(preview, "asleep_by_words", lambda p: p == target)
    monkeypatch.setattr(preview, "check_user_path_access", _forbid("check_user_path_access"))
    monkeypatch.setattr(preview, "_contained", _forbid("_contained"))
    monkeypatch.setattr(preview, "_drive_asleep", _forbid("_drive_asleep"))

    params = {"path": target, **extra_params}
    res = client.get("/api/fs/preview/image", params=params, headers=auth_headers)
    assert res.status_code == 409, res.text
    body = res.json()
    assert body["error"] == "drive_asleep"
    assert body["asleep"] is True
    assert body["path"] == target


def test_awake_endpoints_succeed_with_no_wake_true(client, auth_headers, tmp_path, monkeypatch):
    monkeypatch.setattr("backend.config.ALLOWED_BROWSE_ROOTS", [str(tmp_path)])
    monkeypatch.setattr(browse, "asleep_by_words", lambda _p: False)
    monkeypatch.setattr(browse, "folder_asleep", lambda _p: False)
    monkeypatch.setattr(editor_api, "asleep_by_words", lambda _p: False)
    monkeypatch.setattr(docs_suite, "asleep_by_words", lambda _p: False)

    txt = tmp_path / "hello.txt"
    txt.write_text("hello world\n", encoding="utf-8")
    doc = tmp_path / "plan.kdoc.md"
    doc.write_text("# Plan\n", encoding="utf-8")

    r_browse = client.get("/api/browse", params={"path": str(tmp_path), "no_wake": "1"}, headers=auth_headers)
    assert r_browse.status_code == 200, r_browse.text

    r_ed = client.get("/api/fs/editor/read", params={"path": str(txt), "no_wake": "1"}, headers=auth_headers)
    assert r_ed.status_code == 200, r_ed.text
    assert r_ed.json()["content"] == "hello world\n"

    r_doc = client.get("/api/docs/open", params={"path": str(doc), "no_wake": "1"}, headers=auth_headers)
    assert r_doc.status_code == 200, r_doc.text
    assert r_doc.json()["name"] == "plan.kdoc.md"
