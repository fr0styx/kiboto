"""Tests for Notes inline images: sanitization, EXIF stripping, WebP re-encoding, ACLs,
cascade cleanup, and locked-notebook AES-GCM encryption parity + lock/unlock migration."""

from __future__ import annotations

import io
import os
import sqlite3
import stat
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from PIL import Image
from starlette.requests import Request

from backend.api import notes as api
from backend.api import notes_locked as lapi
from backend.auth import AuthenticatedPrincipal
from backend.errors import ApiError
from backend.services import folder_keyslots as fk
from backend.services import notes_locked as nl
from backend.services import notes_store as ns

PASS = "correct horse battery"


def _person(
    uid: str,
    *,
    role: str = "share_user",
    scopes: list[str] | None = None,
    **flags: Any,
) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        {
            "user_id": uid,
            "username": uid,
            "role_id": role,
            "scopes": scopes if scopes is not None else ["shares:read", "shares:user_write"],
            **flags,
        }
    )


def _multipart_request(
    fields: list[tuple[str, bytes, str | None, str | None]],
    *,
    token: str = "tok-alice-1",
    content_type_override: str | None = None,
) -> Request:
    boundary = "----KibotoNotesImgBoundary99"
    parts: list[bytes] = []
    for name, payload, filename, ctype in fields:
        head = f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"'
        if filename is not None:
            head += f'; filename="{filename}"'
        head += "\r\n"
        if ctype:
            head += f"Content-Type: {ctype}\r\n"
        head += "\r\n"
        parts.append(head.encode("utf-8") + payload + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    body = b"".join(parts)
    ctype_hdr = content_type_override or f"multipart/form-data; boundary={boundary}"
    sent = False

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    headers = [
        (b"content-type", ctype_hdr.encode("latin-1")),
        (b"authorization", f"Bearer {token}".encode("latin-1")),
    ]
    return Request(
        {"type": "http", "method": "POST", "path": "/api/notes/x/images", "headers": headers, "query_string": b""},
        receive=receive,
    )


def _get_request(*, token: str = "tok-alice-1", if_none_match: str = "") -> Request:
    headers: list[tuple[bytes, bytes]] = [(b"authorization", f"Bearer {token}".encode("latin-1"))]
    if if_none_match:
        headers.append((b"if-none-match", if_none_match.encode("latin-1")))
    return Request(
        {"type": "http", "method": "GET", "path": "/api/notes/images/x", "headers": headers, "query_string": b""}
    )


def _make_png(w: int = 80, h: int = 40, mode: str = "RGB") -> bytes:
    buf = io.BytesIO()
    color = (20, 120, 220, 180) if mode == "RGBA" else (20, 120, 220)
    Image.new(mode, (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_with_exif(w: int = 60, h: int = 30, orientation: int = 6) -> bytes:
    """Creates a JPEG with Orientation=6 (90deg rotate -> transposed 30x60) and GPS/Make EXIF tags."""
    img = Image.new("RGB", (w, h), (180, 40, 40))
    exif = Image.Exif()
    exif[0x0112] = orientation  # Orientation
    exif[0x010F] = "SecretCameraMake"  # Make
    exif[0x0131] = "GPS-37.7749N-122.4194W"  # Software
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


def _make_gif(w: int = 32, h: int = 24) -> bytes:
    buf = io.BytesIO()
    Image.new("P", (w, h), 1).save(buf, format="GIF")
    return buf.getvalue()


def _make_webp(w: int = 50, h: int = 50) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (50, 200, 90)).save(buf, format="WEBP")
    return buf.getvalue()


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(ns, "DB_PATH", str(tmp_path / "notes.db"))
    monkeypatch.setattr(ns, "_RAG_HOOKS", [])
    monkeypatch.setattr(fk, "ARGON2", {"t": 1, "m": 8, "p": 1})
    monkeypatch.setattr(nl, "_OPEN", {})
    return tmp_path


@pytest.mark.asyncio
async def test_upload_sanitize_exif_resize_webp_and_headers(isolated: Path) -> None:
    alice = _person("u-alice")
    note = (await api.create_note(api.NoteCreate(scope="personal", title="Photos", body="hi"), principal=alice))["note"]

    # 1. JPEG with EXIF Orientation=6 (60x30 -> transposed 30x60) + EXIF metadata stripped
    jpg = _make_jpeg_with_exif(60, 30, orientation=6)
    assert b"SecretCameraMake" in jpg and b"GPS-37.7749N" in jpg
    req = _multipart_request(
        [("file", jpg, "vacation photo.jpg", "image/jpeg"), ("alt", b"Sunset [beach]\nview", None, None)]
    )
    res = await api.upload_note_image(note["id"], req, principal=alice)
    asset = res["asset"]
    assert asset["mime_type"] == "image/webp"
    assert asset["width"] == 30 and asset["height"] == 60
    assert asset["url"] == f"/api/notes/images/{asset['id']}"
    assert asset["markdown"] == f"![Sunset beach view](/api/notes/images/{asset['id']})"

    # Stored on system disk under notes_assets/<id>.webp with 0o600 permissions
    disk_path = isolated / "notes_assets" / f"{asset['id']}.webp"
    assert disk_path.is_file()
    assert stat.S_IMODE(os.stat(disk_path).st_mode) == 0o600
    disk_bytes = disk_path.read_bytes()
    assert disk_bytes.startswith(b"RIFF") and b"WEBP" in disk_bytes[:16]
    assert b"SecretCameraMake" not in disk_bytes
    assert b"GPS-37.7749N" not in disk_bytes
    with Image.open(io.BytesIO(disk_bytes)) as parsed:
        assert parsed.format == "WEBP"
        assert parsed.size == (30, 60)
        assert not parsed.getexif()

    # 2. GET serves WebP with ETag, Cache-Control, nosniff, CSP none + 304 on If-None-Match
    resp = await api.get_note_image(asset["id"], _get_request(), principal=alice)
    assert resp.status_code == 200
    assert resp.media_type == "image/webp"
    assert resp.headers["cache-control"] == "private, max-age=86400"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["content-security-policy"] == "default-src 'none'"
    etag = resp.headers["etag"]
    assert etag == f'"{asset["sha256"]}"'

    resp_304 = await api.get_note_image(asset["id"], _get_request(if_none_match=etag), principal=alice)
    assert resp_304.status_code == 304
    resp_weak = await api.get_note_image(asset["id"], _get_request(if_none_match=f"W/{etag}"), principal=alice)
    assert resp_weak.status_code == 304
    resp_star = await api.get_note_image(asset["id"], _get_request(if_none_match="*"), principal=alice)
    assert resp_star.status_code == 304

    # 3. Oversized dimensions (>2048px) resized to <=2048px long side, plus PNG RGBA, GIF, WebP
    big_png = _make_png(3000, 1500, mode="RGBA")
    big_asset = (
        await api.upload_note_image(
            note["id"],
            _multipart_request([("file", big_png, "big.png", "image/png")]),
            principal=alice,
        )
    )["asset"]
    assert big_asset["width"] == 2048 and big_asset["height"] == 1024

    gif_asset = (
        await api.upload_note_image(
            note["id"],
            _multipart_request([("file", _make_gif(), "anim.gif", "image/gif")]),
            principal=alice,
        )
    )["asset"]
    assert gif_asset["mime_type"] == "image/webp"

    webp_asset = (
        await api.upload_note_image(
            note["id"],
            _multipart_request([("file", _make_webp(), "already.webp", "image/webp")]),
            principal=alice,
        )
    )["asset"]
    assert webp_asset["width"] == 50

    # List returns all 4 assets in order, and overview/get_note report asset_count == 4
    listed = (await api.list_note_images(note["id"], principal=alice))["assets"]
    assert [a["id"] for a in listed] == [asset["id"], big_asset["id"], gif_asset["id"], webp_asset["id"]]
    got_note = (await api.get_note(note["id"], principal=alice))["note"]
    assert got_note["asset_count"] == 4

    # DELETE removes DB row and unlinks file from disk
    await api.delete_note_image(note["id"], asset["id"], principal=alice)
    assert not disk_path.exists()
    with pytest.raises(HTTPException) as exc_gone:
        await api.get_note_image(asset["id"], _get_request(), principal=alice)
    assert exc_gone.value.status_code == 404


@pytest.mark.asyncio
async def test_svg_invalid_oversize_and_quota_rejections(isolated: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    alice = _person("u-alice")
    note = (await api.create_note(api.NoteCreate(scope="personal", title="Guard", body=""), principal=alice))["note"]

    svg_payload = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    xml_svg_payload = b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"/>'
    # SVG rejected by content, extension, MIME, and XML+SVG header
    for payload, fname, ct in [
        (svg_payload, "pic.svg", "image/svg+xml"),
        (svg_payload, "spoofed.png", "image/png"),
        (xml_svg_payload, "xml.png", "image/png"),
        (_make_png(), "evil.svg", "image/png"),
        (_make_png(), "pic.png", "image/svg+xml"),
    ]:
        with pytest.raises(HTTPException) as exc:
            await api.upload_note_image(note["id"], _multipart_request([("file", payload, fname, ct)]), principal=alice)
        assert exc.value.status_code == 400

    # Empty, garbage bytes, unsupported format (BMP), bad content-type, missing file part
    for payload, fname, ct in [
        (b"", "empty.png", "image/png"),
        (b"not-an-image-at-all", "bad.png", "image/png"),
    ]:
        with pytest.raises(HTTPException) as exc:
            await api.upload_note_image(note["id"], _multipart_request([("file", payload, fname, ct)]), principal=alice)
        assert exc.value.status_code == 400

    bmp_buf = io.BytesIO()
    Image.new("RGB", (10, 10)).save(bmp_buf, format="BMP")
    with pytest.raises(HTTPException) as exc_bmp:
        await api.upload_note_image(
            note["id"], _multipart_request([("file", bmp_buf.getvalue(), "a.bmp", "image/bmp")]), principal=alice
        )
    assert exc_bmp.value.status_code == 400

    with pytest.raises(HTTPException) as exc_ct:
        await api.upload_note_image(
            note["id"],
            _multipart_request([("file", _make_png(), "a.png", "image/png")], content_type_override="application/json"),
            principal=alice,
        )
    assert exc_ct.value.status_code == 400

    with pytest.raises(HTTPException) as exc_nof:
        await api.upload_note_image(note["id"], _multipart_request([("alt", b"only alt", None, None)]), principal=alice)
    assert exc_nof.value.status_code == 400

    # Oversize (> MAX_IMAGE_UPLOAD_BYTES) -> 413
    monkeypatch.setattr(ns, "MAX_IMAGE_UPLOAD_BYTES", 200)
    with pytest.raises(ApiError) as exc_big:
        await api.upload_note_image(
            note["id"], _multipart_request([("file", b"x" * 300, "big.png", "image/png")]), principal=alice
        )
    assert exc_big.value.status_code == 413
    monkeypatch.setattr(ns, "MAX_IMAGE_UPLOAD_BYTES", 10 * 1024 * 1024)

    # Decompression bomb / too many pixels -> 400
    monkeypatch.setattr(ns, "MAX_IMAGE_PIXELS", 100)
    with pytest.raises(HTTPException) as exc_px:
        await api.upload_note_image(
            note["id"], _multipart_request([("file", _make_png(20, 20), "bomb.png", "image/png")]), principal=alice
        )
    assert exc_px.value.status_code == 400
    monkeypatch.setattr(ns, "MAX_IMAGE_PIXELS", 40_000_000)

    # Per-note quota -> 507
    monkeypatch.setattr(ns, "MAX_IMAGES_PER_NOTE", 1)
    await api.upload_note_image(
        note["id"], _multipart_request([("file", _make_png(), "1.png", "image/png")]), principal=alice
    )
    with pytest.raises(ApiError) as exc_q1:
        await api.upload_note_image(
            note["id"], _multipart_request([("file", _make_png(), "2.png", "image/png")]), principal=alice
        )
    assert exc_q1.value.status_code == 507

    # Per-user quota -> 507
    monkeypatch.setattr(ns, "MAX_IMAGES_PER_NOTE", 30)
    monkeypatch.setattr(ns, "MAX_ASSETS_PER_USER", 1)
    note2 = (await api.create_note(api.NoteCreate(scope="personal", title="Note2", body=""), principal=alice))["note"]
    with pytest.raises(ApiError) as exc_q2:
        await api.upload_note_image(
            note2["id"], _multipart_request([("file", _make_png(), "3.png", "image/png")]), principal=alice
        )
    assert exc_q2.value.status_code == 507

    # Invalid asset id format -> 404
    with pytest.raises(HTTPException) as exc_id:
        await api.get_note_image("../etc/passwd", _get_request(), principal=alice)
    assert exc_id.value.status_code == 404


@pytest.mark.asyncio
async def test_acl_isolation_move_and_cascade_purge(isolated: Path) -> None:
    alice = _person("u-alice")
    bob = _person("u-bob")
    admin = _person("u-admin", role="admin", scopes=["system:config", "shares:read", "shares:user_write"])
    kid = _person("u-kid", role="kid", scopes=["shares:read", "shares:user_write"])
    guest = _person("u-guest", role="guest", scopes=["shares:read"])
    api_tok = _person("u-alice", is_api_token=True)

    # Personal note image strictly private to Alice
    p_note = (await api.create_note(api.NoteCreate(scope="personal", title="Secret", body=""), principal=alice))["note"]
    p_asset = (
        await api.upload_note_image(
            p_note["id"], _multipart_request([("file", _make_png(), "p.png", "image/png")]), principal=alice
        )
    )["asset"]

    for intruder in (bob, admin):
        with pytest.raises(HTTPException) as e1:
            await api.get_note_image(p_asset["id"], _get_request(), principal=intruder)
        assert e1.value.status_code == 404
        with pytest.raises(HTTPException) as e2:
            await api.list_note_images(p_note["id"], principal=intruder)
        assert e2.value.status_code == 404
        with pytest.raises(HTTPException) as e3:
            await api.delete_note_image(p_note["id"], p_asset["id"], principal=intruder)
        assert e3.value.status_code == 404

    with pytest.raises(HTTPException) as e_guest:
        await api.get_note_image(p_asset["id"], _get_request(), principal=guest)
    assert e_guest.value.status_code == 403
    with pytest.raises(ApiError) as e_tok:
        await api.get_note_image(p_asset["id"], _get_request(), principal=api_tok)
    assert e_tok.value.status_code == 403

    # Household note image: Kid reads (200) but cannot upload/delete (403)
    h_note = (await api.create_note(api.NoteCreate(scope="household", title="Family", body=""), principal=alice))[
        "note"
    ]
    h_asset = (
        await api.upload_note_image(
            h_note["id"], _multipart_request([("file", _make_png(), "h.png", "image/png")]), principal=alice
        )
    )["asset"]
    assert (await api.get_note_image(h_asset["id"], _get_request(), principal=kid)).status_code == 200
    assert len((await api.list_note_images(h_note["id"], principal=kid))["assets"]) == 1
    with pytest.raises(HTTPException) as e_kid_up:
        await api.upload_note_image(
            h_note["id"], _multipart_request([("file", _make_png(), "k.png", "image/png")]), principal=kid
        )
    assert e_kid_up.value.status_code == 403
    with pytest.raises(HTTPException) as e_kid_del:
        await api.delete_note_image(h_note["id"], h_asset["id"], principal=kid)
    assert e_kid_del.value.status_code == 403

    # Moving personal note into Household makes its image readable by Bob!
    ov = await api.get_notes_overview(principal=alice)
    hh_nb = next(nb for nb in ov["notebooks"] if nb["scope"] == "household")
    await api.update_note(p_note["id"], api.NoteUpdate(notebook_id=hh_nb["id"]), principal=alice)
    assert (await api.get_note_image(p_asset["id"], _get_request(), principal=bob)).status_code == 200

    # Soft delete keeps file, permanent purge unlinks it
    p_disk = isolated / "notes_assets" / f"{p_asset['id']}.webp"
    h_disk = isolated / "notes_assets" / f"{h_asset['id']}.webp"
    await api.delete_note(p_note["id"], principal=alice)
    assert p_disk.is_file()
    await api.purge_one_deleted_note(p_note["id"], principal=alice)
    assert not p_disk.exists()

    # Empty trash unlinks remaining trashed notes' assets
    await api.delete_note(h_note["id"], principal=alice)
    assert h_disk.is_file()
    await api.empty_deleted_notes(principal=alice)
    assert not h_disk.exists()

    # Expired trash pruning also unlinks assets
    e_note = (await api.create_note(api.NoteCreate(scope="personal", title="Old", body=""), principal=alice))["note"]
    e_asset = (
        await api.upload_note_image(
            e_note["id"], _multipart_request([("file", _make_png(), "old.png", "image/png")]), principal=alice
        )
    )["asset"]
    e_disk = isolated / "notes_assets" / f"{e_asset['id']}.webp"
    await api.delete_note(e_note["id"], principal=alice)
    with sqlite3.connect(ns.DB_PATH) as conn:
        conn.execute(
            "UPDATE notes SET deleted_at = ? WHERE id = ?", (time.time() - ns.KEEP_DELETED_S - 100, e_note["id"])
        )
        conn.commit()
    await api.empty_deleted_notes(principal=alice)
    assert not e_disk.exists()


@pytest.mark.asyncio
async def test_locked_notebook_encryption_migration_export_and_cascade(isolated: Path) -> None:
    alice = _person("u-alice")
    admin = _person("u-admin", role="admin", scopes=["system:config", "shares:read", "shares:user_write"])
    tok = "tok-alice-locked-1"

    await api.get_notes_overview(principal=alice)
    nb = (await api.create_notebook(api.NotebookCreate(scope="personal", name="Vault"), principal=alice))["notebook"]
    note = (
        await api.create_note(api.NoteCreate(notebook_id=nb["id"], title="Receipts", body="Initial"), principal=alice)
    )["note"]

    # 1. Attach a plain image before locking and reference it in the note body
    pre_asset = (
        await api.upload_note_image(
            note["id"],
            _multipart_request([("file", _make_png(64, 48), "receipt-secret.png", "image/png")], token=tok),
            principal=alice,
        )
    )["asset"]
    pre_id = pre_asset["id"]
    plain_path = isolated / "notes_assets" / f"{pre_id}.webp"
    plain_bytes = plain_path.read_bytes()
    await api.update_note(note["id"], api.NoteUpdate(body=f"Before lock\n{pre_asset['markdown']}"), principal=alice)

    # 2. Lock the notebook -> migrates plain asset to AES-GCM .enc and rewrites Markdown URL
    lock_req = _get_request(token=tok)
    await lapi.lock_notebook(nb["id"], lapi.Passphrase(passphrase=PASS), lock_req, principal=alice)
    enc_path = isolated / "notes_assets" / "locked" / f"{pre_id}.enc"
    assert not plain_path.exists()
    assert enc_path.is_file()
    assert stat.S_IMODE(os.stat(enc_path).st_mode) == 0o600
    enc_bytes = enc_path.read_bytes()
    # Encrypted at rest: no RIFF/WEBP header and no plaintext filename!
    assert b"WEBP" not in enc_bytes
    assert b"receipt-secret" not in enc_bytes

    # SQLite locked_note_assets holds zero plaintext metadata
    with sqlite3.connect(ns.DB_PATH) as conn:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(locked_note_assets)").fetchall()]
        assert cols == ["id", "notebook_id", "note_id", "size_bytes", "created_at"]
        assert conn.execute("SELECT COUNT(*) FROM note_assets WHERE id = ?", (pre_id,)).fetchone()[0] == 0

    # Note body URL was rewritten to locked URL, and locked GET returns exact WebP bytes with no-store
    locked_note = (await lapi.get_locked_note(nb["id"], note["id"], lock_req, principal=alice))["note"]
    assert f"/api/notes/locked/{nb['id']}/images/{pre_id}" in locked_note["body"]
    assert f"/api/notes/images/{pre_id}" not in locked_note["body"]
    assert locked_note["asset_count"] == 1

    got_enc = await lapi.get_locked_note_image(nb["id"], pre_id, lock_req, principal=alice)
    assert got_enc.status_code == 200
    assert got_enc.body == plain_bytes
    assert got_enc.headers["cache-control"] == "no-store"
    assert got_enc.headers["x-content-type-options"] == "nosniff"
    assert got_enc.headers["content-security-policy"] == "default-src 'none'"

    # 3. Upload a second image directly inside the open locked notebook
    up2 = await lapi.upload_locked_note_image(
        nb["id"],
        note["id"],
        _multipart_request(
            [("file", _make_png(40, 40), "second-secret.png", "image/png"), ("alt", b"Private pic", None, None)],
            token=tok,
        ),
        principal=alice,
    )
    a2 = up2["asset"]
    a2_id = a2["id"]
    a2_enc_path = isolated / "notes_assets" / "locked" / f"{a2_id}.enc"
    assert a2["url"] == f"/api/notes/locked/{nb['id']}/images/{a2_id}"
    assert a2["markdown"] == f"![Private pic](/api/notes/locked/{nb['id']}/images/{a2_id})"
    assert a2_enc_path.is_file()
    assert b"second-secret" not in a2_enc_path.read_bytes()
    await lapi.update_locked_note(
        nb["id"],
        note["id"],
        api.NoteUpdate(body=locked_note["body"] + f"\n{a2['markdown']}"),
        lock_req,
        principal=alice,
    )

    listed_lk = (await lapi.list_locked_note_images(nb["id"], note["id"], lock_req, principal=alice))["assets"]
    assert [a["id"] for a in listed_lk] == [pre_id, a2_id]

    # Admin cannot access locked images even while open (404)
    with pytest.raises(ApiError) as exc_adm:
        await lapi.get_locked_note_image(nb["id"], pre_id, _get_request(token="tok-admin"), principal=admin)
    assert exc_adm.value.status_code == 404

    # 4. Export locked notebook ZIP includes decrypted assets/<id>.webp
    z_resp = await lapi.export_locked_notebook(nb["id"], lock_req, principal=alice)
    with zipfile.ZipFile(io.BytesIO(z_resp.body)) as zf:
        names = set(zf.namelist())
        assert f"assets/{pre_id}.webp" in names
        assert f"assets/{a2_id}.webp" in names
        assert zf.read(f"assets/{pre_id}.webp") == plain_bytes

    # 5. Closing the notebook immediately returns 423 on all locked image routes
    await lapi.close_notebook(nb["id"], lock_req, principal=alice)
    with pytest.raises(ApiError) as e_423_get:
        await lapi.get_locked_note_image(nb["id"], pre_id, lock_req, principal=alice)
    assert e_423_get.value.status_code == 423
    with pytest.raises(ApiError) as e_423_list:
        await lapi.list_locked_note_images(nb["id"], note["id"], lock_req, principal=alice)
    assert e_423_list.value.status_code == 423
    with pytest.raises(ApiError) as e_423_up:
        await lapi.upload_locked_note_image(
            nb["id"],
            note["id"],
            _multipart_request([("file", _make_png(), "x.png", "image/png")], token=tok),
            principal=alice,
        )
    assert e_423_up.value.status_code == 423
    with pytest.raises(ApiError) as e_423_del:
        await lapi.delete_locked_note_image(nb["id"], note["id"], a2_id, lock_req, principal=alice)
    assert e_423_del.value.status_code == 423

    # 6. Re-open, verify tamper detection (500 locked_asset_damaged), then restore and test delete + remove_lock
    await lapi.open_notebook(nb["id"], lapi.Passphrase(passphrase=PASS), lock_req, principal=alice)
    orig_a2 = a2_enc_path.read_bytes()
    a2_enc_path.write_bytes(orig_a2[:-1] + bytes([orig_a2[-1] ^ 0xFF]))
    with pytest.raises(ApiError) as e_tamper:
        await lapi.get_locked_note_image(nb["id"], a2_id, lock_req, principal=alice)
    assert e_tamper.value.status_code == 500
    a2_enc_path.write_bytes(orig_a2)

    # Remove lock -> decrypts back to plain storage and rewrites URLs back to /api/notes/images/<id>
    await lapi.remove_lock(nb["id"], lapi.Passphrase(passphrase=PASS), lock_req, principal=alice)
    assert not enc_path.exists() and not a2_enc_path.exists()
    assert (isolated / "notes_assets" / f"{pre_id}.webp").is_file()
    assert (isolated / "notes_assets" / f"{a2_id}.webp").is_file()
    plain_note = (await api.get_note(note["id"], principal=alice))["note"]
    assert f"/api/notes/images/{pre_id}" in plain_note["body"]
    assert f"/api/notes/images/{a2_id}" in plain_note["body"]
    assert f"/api/notes/locked/{nb['id']}/images/" not in plain_note["body"]
    assert (await api.get_note_image(a2_id, _get_request(token=tok), principal=alice)).status_code == 200

    # 7. Re-lock and test cascade unlink on delete_locked_note and delete_notebook
    await lapi.lock_notebook(nb["id"], lapi.Passphrase(passphrase=PASS), lock_req, principal=alice)
    note_b = (
        await lapi.create_locked_note(nb["id"], api.NoteCreate(title="Temp", body=""), lock_req, principal=alice)
    )["note"]
    b_asset = (
        await lapi.upload_locked_note_image(
            nb["id"],
            note_b["id"],
            _multipart_request([("file", _make_png(), "b.png", "image/png")], token=tok),
            principal=alice,
        )
    )["asset"]
    b_enc = isolated / "notes_assets" / "locked" / f"{b_asset['id']}.enc"
    assert b_enc.is_file()
    await lapi.delete_locked_note(nb["id"], note_b["id"], lock_req, principal=alice)
    assert not b_enc.exists()

    # Explicit delete_locked_note_image while open deletes row + unlinks .enc file
    del_asset = (
        await lapi.upload_locked_note_image(
            nb["id"],
            note["id"],
            _multipart_request([("file", _make_png(), "del.png", "image/png")], token=tok),
            principal=alice,
        )
    )["asset"]
    del_enc = isolated / "notes_assets" / "locked" / f"{del_asset['id']}.enc"
    assert del_enc.is_file()
    await lapi.delete_locked_note_image(nb["id"], note["id"], del_asset["id"], lock_req, principal=alice)
    assert not del_enc.exists()
    with pytest.raises(ApiError) as e_del_404:
        await lapi.delete_locked_note_image(nb["id"], note["id"], del_asset["id"], lock_req, principal=alice)
    assert e_del_404.value.status_code == 404

    # Delete locked notebook -> unlinks all remaining locked .enc files
    assert enc_path.is_file() and a2_enc_path.is_file()
    await api.delete_notebook(nb["id"], principal=alice)
    assert not enc_path.exists() and not a2_enc_path.exists()


@pytest.mark.asyncio
async def test_household_quota_symlink_safety_and_restore_notebook_sync(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice = _person("u-alice")

    # 1. Household uploads (where owner_id == "") count toward uploader's MAX_ASSETS_PER_USER
    monkeypatch.setattr(ns, "MAX_ASSETS_PER_USER", 2)
    h_note = (await api.create_note(api.NoteCreate(scope="household", title="Shared", body=""), principal=alice))[
        "note"
    ]
    a1 = (
        await api.upload_note_image(
            h_note["id"], _multipart_request([("file", _make_png(), "h1.png", "image/png")]), principal=alice
        )
    )["asset"]
    a2 = (
        await api.upload_note_image(
            h_note["id"], _multipart_request([("file", _make_png(), "h2.png", "image/png")]), principal=alice
        )
    )["asset"]
    assert a1["id"] != a2["id"]
    with pytest.raises(ApiError) as exc_hh_quota:
        await api.upload_note_image(
            h_note["id"], _multipart_request([("file", _make_png(), "h3.png", "image/png")]), principal=alice
        )
    assert exc_hh_quota.value.status_code == 507
    monkeypatch.setattr(ns, "MAX_ASSETS_PER_USER", 500)

    # 2. Symlink replacement of an asset file is refused with 404 (no_link_below + O_NOFOLLOW)
    outside = isolated / "secret.txt"
    outside.write_text("do-not-read", encoding="utf-8")
    a1_path = isolated / "notes_assets" / f"{a1['id']}.webp"
    a1_path.unlink()
    a1_path.symlink_to(outside)
    with pytest.raises(HTTPException) as exc_sym:
        await api.get_note_image(a1["id"], _get_request(), principal=alice)
    assert exc_sym.value.status_code == 404
    a1_path.unlink()

    # 3. restore_deleted into a fallback notebook syncs note_assets.notebook_id
    await api.get_notes_overview(principal=alice)
    extra_nb = (await api.create_notebook(api.NotebookCreate(scope="personal", name="TempNB"), principal=alice))[
        "notebook"
    ]
    p_note = (
        await api.create_note(api.NoteCreate(notebook_id=extra_nb["id"], title="Movable", body=""), principal=alice)
    )["note"]
    p_asset = (
        await api.upload_note_image(
            p_note["id"], _multipart_request([("file", _make_png(), "m.png", "image/png")]), principal=alice
        )
    )["asset"]
    await api.delete_notebook(extra_nb["id"], principal=alice)
    restored = (await api.restore_deleted_note(p_note["id"], principal=alice))["note"]
    assert restored["notebook_id"] != extra_nb["id"]
    assert restored["asset_count"] == 1
    with sqlite3.connect(ns.DB_PATH) as conn:
        row = conn.execute("SELECT notebook_id FROM note_assets WHERE id = ?", (p_asset["id"],)).fetchone()
        assert row is not None and row[0] == restored["notebook_id"]
