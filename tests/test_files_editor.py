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


@pytest.mark.asyncio
async def test_encoding_autodetect_reopen_and_save(sandbox: Path):
    admin = _principal("*")

    # UTF-8 with BOM
    bom_file = sandbox / "bom.txt"
    bom_file.write_bytes(b"\xef\xbb\xbfhello\n")
    res_bom = await editor.fs_editor_read(str(bom_file), admin)
    assert res_bom.encoding == "utf-8-sig"
    assert res_bom.content == "hello\n"

    # UTF-16 LE with BOM and CRLF
    u16le = sandbox / "u16le.txt"
    u16le.write_bytes(b"\xff\xfe" + "café\r\nok\r\n".encode("utf-16-le"))
    res_le = await editor.fs_editor_read(str(u16le), admin)
    assert res_le.encoding == "utf-16-le"
    assert res_le.eol == "crlf"
    assert res_le.content == "café\nok\n"
    # Save without explicit encoding preserves utf-16-le + crlf + BOM
    saved_le = await editor.fs_editor_save(
        editor.EditorSaveRequest(path=str(u16le), content="café\nupdated\n", expected_etag=res_le.etag),
        admin,
    )
    assert saved_le.encoding == "utf-16-le"
    assert saved_le.eol == "crlf"
    assert u16le.read_bytes() == b"\xff\xfe" + "café\r\nupdated\r\n".encode("utf-16-le")

    # UTF-16 BE with BOM
    u16be = sandbox / "u16be.txt"
    u16be.write_bytes(b"\xfe\xff" + "hello\n".encode("utf-16-be"))
    res_be = await editor.fs_editor_read(str(u16be), admin)
    assert res_be.encoding == "utf-16-be"
    assert res_be.content == "hello\n"
    saved_be = await editor.fs_editor_save(
        editor.EditorSaveRequest(path=str(u16be), content="world\n", expected_etag=res_be.etag, encoding="utf-16-be"),
        admin,
    )
    assert saved_be.encoding == "utf-16-be"
    assert u16be.read_bytes() == b"\xfe\xff" + "world\n".encode("utf-16-be")

    # Windows-1252 fallback (C0 < 1%)
    win_file = sandbox / "legacy.txt"
    win_file.write_bytes("Price: 5 € — café\n".encode("cp1252"))
    res_cp = await editor.fs_editor_read(str(win_file), admin)
    assert res_cp.encoding == "cp1252"
    assert "5 €" in res_cp.content

    # Explicit reopen with iso-8859-1
    res_latin = await editor.fs_editor_read(str(win_file), admin, encoding="iso-8859-1")
    assert res_latin.encoding == "iso-8859-1"

    # Reject non-UTF8 with >= 1% C0 control bytes as binary
    noisy = sandbox / "noisy.bin"
    noisy.write_bytes(b"\x80" + b"\x01\x02" * 5 + b"a" * 20)
    with pytest.raises(ApiError) as exc_c0:
        await editor.fs_editor_read(str(noisy), admin)
    assert exc_c0.value.status_code == 415
    assert exc_c0.value.error == "binary_file"

    # Explicit non-UTF16 encoding still rejects NUL bytes
    nul_file = sandbox / "nul.bin"
    nul_file.write_bytes(b"abc\x00def")
    with pytest.raises(ApiError) as exc_nul:
        await editor.fs_editor_read(str(nul_file), admin, encoding="iso-8859-1")
    assert exc_nul.value.status_code == 415

    # Explicit UTF-8 fails on invalid cp1252 bytes
    with pytest.raises(ApiError) as exc_dec:
        await editor.fs_editor_read(str(win_file), admin, encoding="utf-8")
    assert exc_dec.value.status_code == 415

    # Save with unencodable character in cp1252 returns 422 encoding_error
    with pytest.raises(ApiError) as exc_enc:
        await editor.fs_editor_save(
            editor.EditorSaveRequest(
                path=str(sandbox / "out.txt"),
                content="emoji 😀",
                encoding="cp1252",
            ),
            admin,
        )
    assert exc_enc.value.status_code == 422
    assert exc_enc.value.error == "encoding_error"

    # Verify new file preserves 0o600 mode
    new_f = sandbox / "secret-mode.txt"
    await editor.fs_editor_save(
        editor.EditorSaveRequest(path=str(new_f), content="ok\n", encoding="utf-8-sig"),
        admin,
    )
    assert (new_f.stat().st_mode & 0o777) == 0o600
    assert new_f.read_bytes() == b"\xef\xbb\xbfok\n"


@pytest.mark.asyncio
async def test_editor_check_all_languages_format_and_security():
    # JSON valid + format (2 and 4 spaces) + invalid with line/col
    ok_json = await editor.fs_editor_check(
        editor.EditorCheckRequest(content='{"b":1,"a":"café"}', language="json", format=True, indent=2)
    )
    assert ok_json.valid is True
    assert ok_json.formatted == '{\n  "b": 1,\n  "a": "café"\n}\n'

    ok_json4 = await editor.fs_editor_check(
        editor.EditorCheckRequest(content='{"x":1}', language="json", format=True, indent=4)
    )
    assert ok_json4.formatted == '{\n    "x": 1\n}\n'

    bad_json = await editor.fs_editor_check(editor.EditorCheckRequest(content='{\n  "a": @\n}', language="json"))
    assert bad_json.valid is False
    assert bad_json.line == 2
    assert bad_json.col is not None

    # YAML valid (multi-doc) formats cleanly with 2 or 4 spaces, invalid with line/col, alias bomb rejected
    ok_yaml = await editor.fs_editor_check(
        editor.EditorCheckRequest(content="# comment\na: 1\n---\nb: 2\n", language="yaml", format=True)
    )
    assert ok_yaml.valid is True
    assert ok_yaml.formatted == "a: 1\n---\nb: 2\n"
    ok_yaml4 = await editor.fs_editor_check(
        editor.EditorCheckRequest(content="parent:\n  child: 1\n", language="yaml", format=True, indent=4)
    )
    assert ok_yaml4.valid is True
    assert ok_yaml4.formatted == "parent:\n    child: 1\n"

    bad_yaml = await editor.fs_editor_check(editor.EditorCheckRequest(content="a: [1, 2\nb: 3\n", language="yaml"))
    assert bad_yaml.valid is False
    assert bad_yaml.line is not None
    assert bad_yaml.col is not None

    bomb = "a: &a [1]\nb: [" + ", ".join(["*a"] * (editor.MAX_YAML_ALIASES + 5)) + "]\n"
    bomb_res = await editor.fs_editor_check(editor.EditorCheckRequest(content=bomb, language="yaml"))
    assert bomb_res.valid is False
    assert "alias" in (bomb_res.error or "").lower()

    # TOML valid + invalid with line/col parsed
    ok_toml = await editor.fs_editor_check(
        editor.EditorCheckRequest(content="[server]\nport = 8080\n", language="toml")
    )
    assert ok_toml.valid is True
    assert ok_toml.formatted is None

    bad_toml = await editor.fs_editor_check(editor.EditorCheckRequest(content="[server]\nport = \n", language="toml"))
    assert bad_toml.valid is False
    assert bad_toml.line == 2
    assert bad_toml.col is not None

    # XML valid + format + invalid + DOCTYPE/ENTITY rejection
    ok_xml = await editor.fs_editor_check(
        editor.EditorCheckRequest(content="<root><child>hi</child></root>", language="xml", format=True, indent=2)
    )
    assert ok_xml.valid is True
    assert ok_xml.formatted == "<root>\n  <child>hi</child>\n</root>\n"

    bad_xml = await editor.fs_editor_check(
        editor.EditorCheckRequest(content="<root>\n  <unclosed>\n</root>", language="xml")
    )
    assert bad_xml.valid is False
    assert bad_xml.line is not None

    xxe_xml = await editor.fs_editor_check(
        editor.EditorCheckRequest(
            content='<?xml version="1.0"?>\n<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><r/>',
            language="xml",
        )
    )
    assert xxe_xml.valid is False
    assert xxe_xml.line == 2
    assert "DOCTYPE" in (xxe_xml.error or "")

    # INI valid (standard + headerless .env), invalid with adjusted line numbers
    ok_ini = await editor.fs_editor_check(
        editor.EditorCheckRequest(content="[app]\nhost = localhost\n", language="ini")
    )
    assert ok_ini.valid is True

    ok_env = await editor.fs_editor_check(
        editor.EditorCheckRequest(content="# comment\nFOO=bar\nBAZ=123\n", language="ini")
    )
    assert ok_env.valid is True

    bad_env = await editor.fs_editor_check(editor.EditorCheckRequest(content="FOO=bar\nBROKEN LINE\n", language="ini"))
    assert bad_env.valid is False
    assert bad_env.line == 2

    dup_ini = await editor.fs_editor_check(editor.EditorCheckRequest(content="[s]\nk = 1\nk = 2\n", language="ini"))
    assert dup_ini.valid is False
    assert dup_ini.line == 3

    # Oversized payload returns 413
    with pytest.raises(ApiError) as exc_big:
        await editor.fs_editor_check(
            editor.EditorCheckRequest(content="a" * (editor.MAX_EDITOR_BYTES + 1), language="ini")
        )
    assert exc_big.value.status_code == 413


@pytest.mark.asyncio
async def test_editor_check_dos_recursion_format_caps_and_hardening(sandbox: Path, monkeypatch: pytest.MonkeyPatch):
    admin = _principal("*")

    # Deep nesting RecursionError caught cleanly across JSON, YAML, TOML, XML
    deep_json = "[" * 10000 + "]" * 10000
    res_dj = await editor.fs_editor_check(editor.EditorCheckRequest(content=deep_json, language="json"))
    assert res_dj.valid is False
    assert "depth" in (res_dj.error or "").lower()

    deep_yaml = "[" * 2000 + "]" * 2000
    res_dy = await editor.fs_editor_check(editor.EditorCheckRequest(content=deep_yaml, language="yaml"))
    assert res_dy.valid is False

    deep_toml = "a = " + "[" * 2000 + "]" * 2000
    res_dt = await editor.fs_editor_check(editor.EditorCheckRequest(content=deep_toml, language="toml"))
    assert res_dt.valid is False

    # Deterministic MAX_PARSE_DEPTH (256) rejections independent of sys.getrecursionlimit()
    res_j260 = await editor.fs_editor_check(editor.EditorCheckRequest(content="[" * 260 + "]" * 260, language="json"))
    assert res_j260.valid is False
    assert "depth" in (res_j260.error or "").lower()

    res_t260 = await editor.fs_editor_check(
        editor.EditorCheckRequest(content="a = " + "[" * 260 + "]" * 260, language="toml")
    )
    assert res_t260.valid is False
    assert "depth" in (res_t260.error or "").lower()

    # Simulate RecursionError inside XML parser as well
    with monkeypatch.context() as mp:
        mp.setattr(editor.ET, "fromstring", lambda _s: (_ for _ in ()).throw(RecursionError("deep xml")))
        res_dx = await editor.fs_editor_check(editor.EditorCheckRequest(content="<a/>", language="xml"))
        assert res_dx.valid is False
        assert "depth" in (res_dx.error or "").lower()

    # format=True depth limit (> MAX_FORMAT_DEPTH = 128) refused cleanly for JSON and XML
    nested_json = '{"a":' * 140 + "1" + "}" * 140
    res_fj = await editor.fs_editor_check(editor.EditorCheckRequest(content=nested_json, language="json", format=True))
    assert res_fj.valid is False
    assert res_fj.formatted is None

    nested_xml = "<a>" * 140 + "x" + "</a>" * 140
    res_fx = await editor.fs_editor_check(editor.EditorCheckRequest(content=nested_xml, language="xml", format=True))
    assert res_fx.valid is False
    assert res_fx.formatted is None

    # format=True output exceeding MAX_EDITOR_BYTES raises 413
    with monkeypatch.context() as mp:
        mp.setattr(editor, "MAX_EDITOR_BYTES", 64)
        with pytest.raises(ApiError) as exc_fmt_big:
            await editor.fs_editor_check(
                editor.EditorCheckRequest(
                    content="[1,2,3,4,5,6,7,8,9,10,11,12]", language="json", format=True, indent=4
                )
            )
        assert exc_fmt_big.value.status_code == 413
        with pytest.raises(ApiError) as exc_xml_big:
            await editor.fs_editor_check(
                editor.EditorCheckRequest(
                    content="<a><b/><b/><b/><b/><b/><b/></a>", language="xml", format=True, indent=4
                )
            )
        assert exc_xml_big.value.status_code == 413

    # XML case/whitespace <!doctype and <!  ENTITY rejected; BOM + <?xml preserved when formatting
    for payload in ("<!doctype html><r/>", "<!  ENTITY x 'y'><r/>"):
        res_x = await editor.fs_editor_check(editor.EditorCheckRequest(content=payload, language="xml"))
        assert res_x.valid is False
        assert "DOCTYPE" in (res_x.error or "")

    bom_xml = await editor.fs_editor_check(
        editor.EditorCheckRequest(content='\ufeff<?xml version="1.0"?><r><c/></r>', language="xml", format=True)
    )
    assert bom_xml.valid is True
    assert bom_xml.formatted is not None and bom_xml.formatted.startswith("<?xml")

    # YAML !!python/... rejected cleanly without executing anything
    py_yaml = await editor.fs_editor_check(
        editor.EditorCheckRequest(content='x: !!python/object/apply:os.system ["id"]\n', language="yaml")
    )
    assert py_yaml.valid is False

    # Static messages (no raw str(exc) / <string> leakage)
    dup_sec = await editor.fs_editor_check(editor.EditorCheckRequest(content="[a]\nx=1\n[a]\ny=2\n", language="ini"))
    assert dup_sec.valid is False
    assert dup_sec.error == "Duplicate section."
    assert dup_sec.line == 3

    # UTF-32 LE/BE BOMs and cp1252 undefined 0x81 rejected as 415 binary_file
    for fname, raw_bytes in (
        ("u32le.txt", b"\xff\xfe\x00\x00a\x00\x00\x00"),
        ("u32be.txt", b"\x00\x00\xfe\xff\x00\x00\x00a"),
        ("bad1252.txt", b"hello " + b"\x81" + b" world" * 40),
    ):
        f = sandbox / fname
        f.write_bytes(raw_bytes)
        with pytest.raises(ApiError) as exc_b:
            await editor.fs_editor_read(str(f), admin)
        assert exc_b.value.status_code == 415
        assert exc_b.value.error == "binary_file"


@pytest.mark.asyncio
async def test_atomic_write_preserves_group_bits_and_rejects_readonly_0444(sandbox: Path):
    admin = _principal("*")
    # Preserve 0o664 group-write bits even under umask 0o022
    shared = sandbox / "shared.yaml"
    shared.write_text("a: 1\n", encoding="utf-8")
    os.chmod(shared, 0o664)
    old_umask = os.umask(0o022)
    try:
        res = await editor.fs_editor_read(str(shared), admin)
        assert res.writable is True
        await editor.fs_editor_save(
            editor.EditorSaveRequest(path=str(shared), content="a: 2\n", expected_etag=res.etag),
            admin,
        )
        assert (os.stat(shared).st_mode & 0o777) == 0o664
    finally:
        os.umask(old_umask)

    # Read-only 0o444 file reports writable=False and returns 403 on save without overwriting
    ro = sandbox / "locked.txt"
    ro.write_text("original\n", encoding="utf-8")
    os.chmod(ro, 0o444)
    try:
        ro_read = await editor.fs_editor_read(str(ro), admin)
        assert ro_read.writable is False
        with pytest.raises(HTTPException) as exc_info:
            await editor.fs_editor_save(
                editor.EditorSaveRequest(path=str(ro), content="hacked\n", expected_etag=ro_read.etag),
                admin,
            )
        assert exc_info.value.status_code == 403
        assert ro.read_text(encoding="utf-8") == "original\n"
    finally:
        os.chmod(ro, 0o644)


@pytest.mark.asyncio
async def test_non_ini_configs_jsonc_and_systemd_validation():
    for fname in ("Caddyfile", "site.caddyfile", "nginx.conf", "app.conf", ".gitignore", ".dockerignore"):
        assert editor.detect_language(fname) == "plaintext"
    assert editor.detect_language("settings.jsonc") == "jsonc"
    for unit in ("kiboto.service", "backup.timer", "api.socket", "data.mount"):
        assert editor.detect_language(unit) == "systemd"

    # JSONC strips // and /* */ comments while preserving string literals and line numbers
    ok_jsonc = await editor.fs_editor_check(
        editor.EditorCheckRequest(
            content='// header\n{\n  /* block\n     comment */\n  "url": "https://a//b",\n  "n": 1\n}\n',
            language="jsonc",
        )
    )
    assert ok_jsonc.valid is True
    bad_jsonc = await editor.fs_editor_check(
        editor.EditorCheckRequest(content='// line 1\n/* line 2\n   line 3 */\n{"a": @}\n', language="jsonc")
    )
    assert bad_jsonc.valid is False
    assert bad_jsonc.line == 4

    # Systemd units allow repeated keys (strict=False)
    unit_text = "[Unit]\nAfter=network.target\nAfter=zfs.target\n[Service]\nEnvironment=A=1\nEnvironment=B=2\n"
    ok_sysd = await editor.fs_editor_check(editor.EditorCheckRequest(content=unit_text, language="systemd"))
    assert ok_sysd.valid is True
