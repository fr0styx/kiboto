"""Tests for backend.api.editor — bounded UTF-8 read, atomic save, conflict guard & security."""

from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest
from fastapi import HTTPException

from backend.api import editor
from backend.auth import AuthenticatedPrincipal
from backend.errors import ApiError


def _principal(*scopes: str, username: str = "alex", role: str = "admin") -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        {"user_id": f"u-{username}", "username": username, "role_id": role, "scopes": list(scopes)}
    )


@pytest.fixture
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "share"
    root.mkdir()
    monkeypatch.setattr(editor, "ALLOWED_BROWSE_ROOTS", [str(root)])
    monkeypatch.setattr("backend.api.files.common.ALLOWED_BROWSE_ROOTS", [str(root)])
    monkeypatch.setattr(editor, "check_user_path_access", lambda path, p, write=False: True)
    monkeypatch.setattr(editor, "refuse_private_inside", lambda path, p: None)
    monkeypatch.setattr(editor, "refuse_encrypted_mount", lambda path: None)
    monkeypatch.setattr(editor, "refuse_system_folder", lambda path: None)
    monkeypatch.setattr(editor.remote_guard, "require_reachable", lambda path: None)
    monkeypatch.setattr(editor, "_observe_write", lambda *a, **kw: None)
    monkeypatch.setattr(editor, "record_activity", lambda *a, **kw: None)
    monkeypatch.setattr(editor, "changed", lambda dirs, p: list(dirs))
    monkeypatch.setattr(editor.owned, "like_before", lambda target, before: None)
    return root


def test_detect_language():
    assert editor.detect_language("README.md") == "markdown"
    assert editor.detect_language("docker-compose.yml") == "yaml"
    assert editor.detect_language(".env.local") == "ini"
    assert editor.detect_language("Dockerfile") == "dockerfile"
    assert editor.detect_language("script.py") == "python"
    assert editor.detect_language("notes.unknown") == "plaintext"


@pytest.mark.asyncio
async def test_read_and_save_roundtrip_preserves_eol_etag_and_ownership(sandbox: Path, monkeypatch: pytest.MonkeyPatch):
    target = sandbox / "config.yaml"
    target.write_bytes(b"host: local\r\nport: 8080\r\n")
    admin = _principal("*")
    seen_before: list[object] = []
    monkeypatch.setattr(editor.owned, "like_before", lambda path, before: seen_before.append(before))

    res = await editor.fs_editor_read(str(target), admin)
    assert res.name == "config.yaml"
    assert res.language == "yaml"
    assert res.eol == "crlf"
    assert res.content == "host: local\nport: 8080\n"
    assert res.writable is True

    saved = await editor.fs_editor_save(
        editor.EditorSaveRequest(path=str(target), content="host: nas\nport: 8084\n", expected_etag=res.etag),
        admin,
    )
    assert saved.status == "ok"
    assert saved.eol == "crlf"
    assert saved.etag != res.etag
    assert target.read_bytes() == b"host: nas\r\nport: 8084\r\n"
    assert len(seen_before) == 1 and seen_before[0] is not None


@pytest.mark.asyncio
async def test_read_only_user_and_readonly_parent_set_writable_false(sandbox: Path, monkeypatch: pytest.MonkeyPatch):
    target = sandbox / "notes.txt"
    target.write_text("hello", encoding="utf-8")
    viewer = _principal("shares:read", username="viewer", role="share_user")
    res = await editor.fs_editor_read(str(target), viewer)
    assert res.content == "hello"
    assert res.writable is False

    admin = _principal("*")
    monkeypatch.setattr(editor.os, "access", lambda p, mode: p != str(sandbox))
    res_ro_dir = await editor.fs_editor_read(str(target), admin)
    assert res_ro_dir.writable is False


@pytest.mark.asyncio
async def test_save_conflict_returns_409_and_force_overwrites(sandbox: Path):
    target = sandbox / "notes.md"
    target.write_text("# v1\n", encoding="utf-8")
    admin = _principal("*")

    initial = await editor.fs_editor_read(str(target), admin)
    target.write_text("# v2 from disk\n", encoding="utf-8")

    with pytest.raises(ApiError) as exc_info:
        await editor.fs_editor_save(
            editor.EditorSaveRequest(path=str(target), content="# v3 from browser\n", expected_etag=initial.etag),
            admin,
        )
    assert exc_info.value.status_code == 409
    assert exc_info.value.error == "editor_conflict"
    assert exc_info.value.body_extra is not None
    assert "current_etag" in exc_info.value.body_extra

    forced = await editor.fs_editor_save(
        editor.EditorSaveRequest(
            path=str(target), content="# v3 from browser\n", expected_etag=initial.etag, force=True
        ),
        admin,
    )
    assert forced.status == "ok"
    assert target.read_text(encoding="utf-8") == "# v3 from browser\n"


@pytest.mark.asyncio
async def test_create_new_file_and_create_only_guard(sandbox: Path):
    target = sandbox / "new.json"
    admin = _principal("*")

    created = await editor.fs_editor_save(
        editor.EditorSaveRequest(path=str(target), content='{"ok": true}\n', create_only=True, eol="lf"),
        admin,
    )
    assert created.name == "new.json"
    assert created.language == "json"
    assert target.read_text(encoding="utf-8") == '{"ok": true}\n'

    with pytest.raises(ApiError) as exc_info:
        await editor.fs_editor_save(
            editor.EditorSaveRequest(path=str(target), content="{}", create_only=True),
            admin,
        )
    assert exc_info.value.status_code == 409
    assert exc_info.value.error == "name_taken"


@pytest.mark.asyncio
async def test_rejects_binary_oversized_directory_fifo_symlinks_and_escape(sandbox: Path, tmp_path: Path):
    admin = _principal("*")

    binary = sandbox / "blob.bin"
    binary.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
    with pytest.raises(ApiError) as exc_bin:
        await editor.fs_editor_read(str(binary), admin)
    assert exc_bin.value.status_code == 415

    huge = sandbox / "huge.log"
    huge.write_bytes(b"a" * (editor.MAX_EDITOR_BYTES + 16))
    with pytest.raises(ApiError) as exc_huge:
        await editor.fs_editor_read(str(huge), admin)
    assert exc_huge.value.status_code == 413

    subdir = sandbox / "folder"
    subdir.mkdir()
    with pytest.raises(ApiError) as exc_dir:
        await editor.fs_editor_read(str(subdir), admin)
    assert exc_dir.value.status_code == 400

    # FIFO must not block (opened with O_NONBLOCK) and must be rejected as non-regular file
    fifo = sandbox / "pipe.txt"
    os.mkfifo(fifo)
    with pytest.raises(ApiError) as exc_fifo:
        await editor.fs_editor_read(str(fifo), admin)
    assert exc_fifo.value.status_code == 400

    # In-root symlink must also be rejected consistently on read and save
    real_in_root = sandbox / "real.txt"
    real_in_root.write_text("ok", encoding="utf-8")
    in_root_link = sandbox / "alias.txt"
    os.symlink(real_in_root, in_root_link)
    with pytest.raises(HTTPException) as exc_in_link:
        await editor.fs_editor_read(str(in_root_link), admin)
    assert exc_in_link.value.status_code == 403
    with pytest.raises(HTTPException) as exc_in_save:
        await editor.fs_editor_save(editor.EditorSaveRequest(path=str(in_root_link), content="x"), admin)
    assert exc_in_save.value.status_code == 403

    outside = tmp_path / "secret.txt"
    outside.write_text("nope", encoding="utf-8")
    escape_link = sandbox / "escape.txt"
    os.symlink(outside, escape_link)
    with pytest.raises(HTTPException) as exc_link:
        await editor.fs_editor_read(str(escape_link), admin)
    assert exc_link.value.status_code == 403
    with pytest.raises(HTTPException) as exc_escape:
        await editor.fs_editor_save(editor.EditorSaveRequest(path=str(outside), content="x"), admin)
    assert exc_escape.value.status_code == 403


@pytest.mark.asyncio
async def test_maps_eacces_and_enospc_on_save(sandbox: Path, monkeypatch: pytest.MonkeyPatch):
    target = sandbox / "fail.txt"
    admin = _principal("*")

    monkeypatch.setattr(editor, "_atomic_write", lambda *a, **kw: (_ for _ in ()).throw(OSError(errno.EROFS, "ro")))
    with pytest.raises(HTTPException) as exc_ro:
        await editor.fs_editor_save(editor.EditorSaveRequest(path=str(target), content="x"), admin)
    assert exc_ro.value.status_code == 403

    monkeypatch.setattr(editor, "_atomic_write", lambda *a, **kw: (_ for _ in ()).throw(OSError(errno.ENOSPC, "full")))
    with pytest.raises(HTTPException) as exc_full:
        await editor.fs_editor_save(editor.EditorSaveRequest(path=str(target), content="x"), admin)
    assert exc_full.value.status_code == 507
