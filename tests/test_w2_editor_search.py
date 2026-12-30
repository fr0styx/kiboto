"""Tests for bounded, symlink-safe, standby-safe GET /api/editor/search."""

from __future__ import annotations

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
    monkeypatch.setattr(editor.remote_guard, "require_reachable", lambda path: None)
    monkeypatch.setattr(editor, "asleep_by_words", lambda path: False)
    return root


@pytest.mark.asyncio
async def test_search_finds_substring_matches_case_modes_and_skips_symlinks_binary_vcs(sandbox: Path, tmp_path: Path):
    (sandbox / "app.py").write_text("alpha = 1\nNeedleValue = 2\n", encoding="utf-8")
    sub = sandbox / "nested"
    sub.mkdir()
    (sub / "readme.md").write_text("intro\nfind needlevalue here\n", encoding="utf-8")
    # Binary file must be skipped
    (sandbox / "blob.bin").write_bytes(b"\x00\x01needlevalue\x02")
    # VCS dir must be skipped
    git_dir = sandbox / ".git"
    git_dir.mkdir()
    (git_dir / "config").write_text("needlevalue inside git\n", encoding="utf-8")
    # Outside secret & symlink must be skipped
    secret = tmp_path / "secret.txt"
    secret.write_text("needlevalue outside root\n", encoding="utf-8")
    (sandbox / "escape.txt").symlink_to(secret)

    admin = _principal("*")
    res = await editor.editor_search_folder(
        str(sandbox), "needlevalue", case_sensitive=False, no_wake=True, principal=admin
    )
    assert res.truncated is False
    assert res.scanned_files == 2
    assert [(m.rel_path, m.line, m.col) for m in res.matches] == [
        ("app.py", 2, 1),
        ("nested/readme.md", 2, 6),
    ]

    res_cs = await editor.editor_search_folder(
        str(sandbox), "NeedleValue", case_sensitive=True, no_wake=True, principal=admin
    )
    assert [(m.rel_path, m.line) for m in res_cs.matches] == [("app.py", 2)]


@pytest.mark.asyncio
async def test_search_respects_no_wake_rbac_bounds_and_validation(sandbox: Path, monkeypatch: pytest.MonkeyPatch):
    admin = _principal("*")
    (sandbox / "a.txt").write_text("hit 1\nhit 2\nhit 3\n", encoding="utf-8")
    (sandbox / "b.txt").write_text("hit 4\n", encoding="utf-8")

    # Bound on matches triggers truncated=True
    monkeypatch.setattr(editor, "SEARCH_MAX_MATCHES", 2)
    res_trunc = await editor.editor_search_folder(
        str(sandbox), "hit", case_sensitive=False, no_wake=True, principal=admin
    )
    assert len(res_trunc.matches) == 2
    assert res_trunc.truncated is True

    # Bound on file count triggers truncated=True
    monkeypatch.setattr(editor, "SEARCH_MAX_MATCHES", 200)
    monkeypatch.setattr(editor, "SEARCH_MAX_FILES", 1)
    res_ftrunc = await editor.editor_search_folder(
        str(sandbox), "hit", case_sensitive=False, no_wake=True, principal=admin
    )
    assert res_ftrunc.scanned_files == 1
    assert res_ftrunc.truncated is True

    # Standby no_wake raises 409 drive_asleep
    monkeypatch.setattr(editor, "asleep_by_words", lambda path: True)
    with pytest.raises(ApiError) as exc_sleep:
        await editor.editor_search_folder(str(sandbox), "hit", case_sensitive=False, no_wake=True, principal=admin)
    assert exc_sleep.value.status_code == 409

    # Reset sleep, check invalid args & RBAC
    monkeypatch.setattr(editor, "asleep_by_words", lambda path: False)
    with pytest.raises(HTTPException) as exc_file:
        await editor.editor_search_folder(
            str(sandbox / "a.txt"), "hit", case_sensitive=False, no_wake=True, principal=admin
        )
    assert exc_file.value.status_code == 400

    with pytest.raises(HTTPException) as exc_badq:
        await editor.editor_search_folder(str(sandbox), "a\x00b", case_sensitive=False, no_wake=True, principal=admin)
    assert exc_badq.value.status_code == 400

    def deny(path, p, write=False):
        raise HTTPException(status_code=403, detail="Denied")

    monkeypatch.setattr(editor, "check_user_path_access", deny)
    with pytest.raises(HTTPException) as exc_403:
        await editor.editor_search_folder(str(sandbox), "hit", case_sensitive=False, no_wake=True, principal=admin)
    assert exc_403.value.status_code == 403


@pytest.mark.asyncio
async def test_search_rejects_intermediate_symlink_skips_sleeping_child_and_nonblocks_fifo(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
):
    import os

    admin = _principal("*")
    real_sub = sandbox / "real_sub"
    real_sub.mkdir()
    (real_sub / "ok.txt").write_text("needle here\n", encoding="utf-8")
    link_dir = sandbox / "link_sub"
    link_dir.symlink_to(real_sub)

    # Intermediate symlink component in requested path must be refused with 403
    with pytest.raises(HTTPException) as exc_link:
        await editor.editor_search_folder(str(link_dir), "needle", case_sensitive=False, no_wake=True, principal=admin)
    assert exc_link.value.status_code == 403

    # Sleeping child dir is skipped without waking or failing the parent search
    sleeping_dir = sandbox / "cold_share"
    sleeping_dir.mkdir()
    (sleeping_dir / "cold.txt").write_text("needle in cold\n", encoding="utf-8")

    # FIFO inside folder must be safely skipped without blocking
    fifo_path = sandbox / "pipe.fifo"
    os.mkfifo(fifo_path)

    monkeypatch.setattr(editor, "asleep_by_words", lambda p: "cold_share" in str(p))
    res = await editor.editor_search_folder(str(sandbox), "needle", case_sensitive=False, no_wake=True, principal=admin)
    assert [m.rel_path for m in res.matches] == ["real_sub/ok.txt"]
