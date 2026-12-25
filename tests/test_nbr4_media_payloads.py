"""Tests for NBR Pod 4 media, thumbnails, catalog, and heavy app payload optimizations."""

from __future__ import annotations

import base64
import io
import json
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from backend.auth import AuthenticatedPrincipal, get_current_principal


def _make_png(w: int = 512, h: int = 512, *, rgba: bool = True) -> bytes:
    import random

    rng = random.Random(42)
    mode = "RGBA" if rgba else "RGB"
    img = Image.new(mode, (w, h))
    px = img.load()
    for y in range(h):
        for x in range(w):
            r = (x * 255 // max(1, w) + rng.randint(0, 7)) % 256
            g = (y * 255 // max(1, h) + rng.randint(0, 7)) % 256
            b = ((x + y) * 127 // max(1, w + h) + (x // 4 + y // 4) % 16) % 256
            px[x, y] = (r, g, b, 220) if rgba else (r, g, b)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg(w: int = 640, h: int = 360) -> bytes:
    img = Image.new("RGB", (w, h), (40, 120, 200))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def _make_webp(w: int = 512, h: int = 512) -> bytes:
    img = Image.new("RGB", (w, h))
    px = img.load()
    for y in range(0, h, 16):
        for x in range(0, w, 16):
            color = ((x * 5) % 255, (y * 3) % 255, ((x ^ y) * 7) % 255)
            for dy in range(min(16, h - y)):
                for dx in range(min(16, w - x)):
                    px[x + dx, y + dy] = color
    buf = io.BytesIO()
    img.save(buf, format="WEBP", quality=92)
    return buf.getvalue()


def test_catalog_logo_transcodes_to_128_webp_and_supports_etag_304(tmp_path, monkeypatch, client, auth_headers):
    from backend.services import catalog_logos

    icon_url = "https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/jellyfin.png"
    big_png = _make_png(300, 300, rgba=True)

    monkeypatch.setattr(catalog_logos, "cache_dir", lambda: str(tmp_path))
    monkeypatch.setattr(catalog_logos, "_known", {"at": 0.0, "urls": frozenset()})
    monkeypatch.setattr("backend.services.app_catalog.get_all_catalog_apps", lambda: [{"id": "jf", "logo": icon_url}])
    monkeypatch.setattr(catalog_logos, "fetch", lambda url: (big_png, "image/png"))

    r1 = client.get("/api/docker/catalog/logo", params={"url": icon_url}, headers=auth_headers)
    assert r1.status_code == 200
    assert r1.headers["content-type"] == "image/webp"
    assert len(r1.content) < len(big_png)
    assert r1.headers.get("etag")
    with Image.open(io.BytesIO(r1.content)) as out:
        assert max(out.size) <= 128

    r2 = client.get(
        "/api/docker/catalog/logo",
        params={"url": icon_url},
        headers={**auth_headers, "If-None-Match": r1.headers["etag"]},
    )
    assert r2.status_code == 304
    assert r2.content == b""

    # Lazy upgrade: an older .png cached on disk is upgraded to .webp on read
    old_url = "https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/plex.png"
    import hashlib

    key = hashlib.sha256(old_url.encode()).hexdigest()[:40]
    old_png = tmp_path / f"{key}.png"
    old_png.write_bytes(big_png)
    opt = catalog_logos.logo(old_url)
    assert opt is not None and opt[1] == "image/webp"
    assert (tmp_path / f"{key}.webp").exists()
    assert not old_png.exists()


def test_catalog_summary_view_omits_install_fields_and_caches(monkeypatch):
    from backend.api import catalog

    sample = [
        {
            "id": "demo",
            "name": "Demo",
            "description": "Browse description",
            "image": "demo/app:latest",
            "logo": "https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/demo.png",
            "category": "Media",
            "env": {"SECRET": "1"},
            "volumes": {"/config": "/data/config"},
            "stack_services": {"db": {"image": "postgres:16"}},
            "credentials": {"username": "admin", "password": "secret"},
            "after_start": [{"wait": 5}],
            "share_folders": {"media": "Media"},
            "sso": {"oidc": True},
        }
    ]
    catalog.invalidate_catalog_cache()
    monkeypatch.setattr("backend.services.app_catalog.get_all_catalog_apps", lambda: list(sample))
    monkeypatch.setattr("backend.services.catalog_trust.with_trust", lambda xs: xs)
    monkeypatch.setattr("backend.services.app_wiring.with_wires", lambda xs: xs)

    app = FastAPI()
    app.include_router(catalog.router, prefix="/api")
    app.dependency_overrides[get_current_principal] = lambda: AuthenticatedPrincipal(
        {"user_id": "u1", "username": "alice", "role_id": "admin", "scopes": ["*"]}
    )
    c = TestClient(app)

    r_sum = c.get("/api/docker/catalog?view=summary")
    assert r_sum.status_code == 200
    assert "max-age=300" in r_sum.headers["cache-control"]
    assert "stale-while-revalidate=3600" in r_sum.headers["cache-control"]
    item = r_sum.json()[0]
    assert item["id"] == "demo" and item["name"] == "Demo" and item["description"] == "Browse description"
    for heavy in ("env", "volumes", "stack_services", "credentials", "after_start", "share_folders", "sso"):
        assert heavy not in item

    r_304 = c.get("/api/docker/catalog?view=summary", headers={"If-None-Match": r_sum.headers["etag"]})
    assert r_304.status_code == 304

    r_full = c.get("/api/docker/catalog")
    assert r_full.status_code == 200
    assert "env" in r_full.json()[0]
    assert r_full.headers["etag"] != r_sum.headers["etag"]
    catalog.invalidate_catalog_cache()


@pytest.mark.asyncio
async def test_contacts_overview_omits_inline_photo_and_serves_binary_webp_photo(tmp_path, monkeypatch):
    from backend.api import contacts_app as api
    from backend.services import calendar_store as cs
    from backend.services import contacts_store as ct

    monkeypatch.setattr(cs, "DATA_FILE", str(tmp_path / "calendar.json"))
    monkeypatch.setattr(ct, "DB_PATH", str(tmp_path / "carddav.db"))
    monkeypatch.setattr(api.contact_face_photo, "enabled", lambda: False)

    alice = AuthenticatedPrincipal({"user_id": "u-alice", "username": "alice", "role_id": "admin", "scopes": ["*"]})
    png_b64 = base64.b64encode(_make_png(300, 300, rgba=True)).decode("ascii")
    data_url = f"data:image/png;base64,{png_b64}"

    created = await api.create_contact(
        "contacts",
        api.ContactWrite(fn="Ada Photo", photo_action="set", photo_data_url=data_url),
        principal=alice,
    )
    name = created["contact"]["name"]

    # Default overview omits inline base64 photo_data_url and exposes photo_url
    ov = await api.get_contacts_overview(principal=alice)
    card = next(c for c in ov["contacts"] if c["name"] == name)
    assert card["has_photo"] is True
    assert "photo_data_url" not in card
    assert card["photo_url"].startswith(f"/api/contacts/contacts/{name}/photo?v=")

    # Opt-in include_photos=True preserves legacy inline base64
    ov_full = await api.get_contacts_overview(include_photos=True, principal=alice)
    card_full = next(c for c in ov_full["contacts"] if c["name"] == name)
    assert card_full["photo_data_url"].startswith("data:image/png;base64,")

    # Binary photo endpoint serves resized WebP + ETag + 304 + immutable
    resp96 = await api.get_contact_photo("contacts", name, s=96, v="abc", principal=alice)
    assert resp96.status_code == 200
    assert resp96.media_type == "image/webp"
    assert "immutable" in resp96.headers["cache-control"]
    with Image.open(io.BytesIO(resp96.body)) as img96:
        assert max(img96.size) <= 96

    resp304 = await api.get_contact_photo(
        "contacts", name, s=96, v="abc", if_none_match=resp96.headers["etag"], principal=alice
    )
    assert resp304.status_code == 304

    resp256 = await api.get_contact_photo("contacts", name, s=256, v=None, principal=alice)
    assert resp256.status_code == 200
    assert "max-age=86400" in resp256.headers["cache-control"]
    assert resp256.headers["etag"] != resp96.headers["etag"]
    with Image.open(io.BytesIO(resp256.body)) as img256:
        assert 96 < max(img256.size) <= 256


@pytest.mark.asyncio
async def test_notes_overview_omits_body_by_default_and_honors_include_body(tmp_path, monkeypatch):
    from backend.api import notes as api
    from backend.services import notes_store as ns

    monkeypatch.setattr(ns, "DB_PATH", str(tmp_path / "notes.db"))
    alice = AuthenticatedPrincipal({"user_id": "u-alice", "username": "alice", "role_id": "admin", "scopes": ["*"]})

    ov0 = await api.get_notes_overview(principal=alice)
    nb_id = ov0["notebooks"][0]["id"]
    long_body = "# Plan\n- [ ] Pack tent\n" + ("Long paragraph content. " * 200)
    created = await api.create_note(
        api.NoteCreate(notebook_id=nb_id, scope="personal", title="Camping", body=long_body),
        principal=alice,
    )
    nid = created["note"]["id"]

    ov_slim = await api.get_notes_overview(principal=alice)
    item = next(n for n in ov_slim["notes"] if n["id"] == nid)
    assert "body" not in item
    assert item["excerpt"]
    assert item["checklist_total"] == 1

    ov_full = await api.get_notes_overview(include_body=True, principal=alice)
    item_full = next(n for n in ov_full["notes"] if n["id"] == nid)
    assert item_full["body"] == long_body

    single = await api.get_note(nid, principal=alice)
    assert single["note"]["body"] == long_body


def test_media_thumbnail_w256_downscale_and_pre_blob_304(tmp_path, monkeypatch):
    from backend.api import media

    db_path = tmp_path / "rag.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "CREATE TABLE indexed_files (file_id INTEGER PRIMARY KEY, canonical_path TEXT, mtime_ns INTEGER, size_bytes INTEGER)"
    )
    conn.execute(
        "CREATE TABLE photo_assets (file_id INTEGER PRIMARY KEY, thumb_edge INTEGER, thumb_webp BLOB, dominant_hex TEXT, file_name TEXT)"
    )
    big_webp = _make_webp(512, 512)
    conn.execute("INSERT INTO indexed_files VALUES (7, ?, 123456789, 4096)", ("/mnt/user/Photos/a.jpg",))
    conn.execute("INSERT INTO photo_assets VALUES (7, 512, ?, ?, ?)", (big_webp, "#112233", "a.jpg"))
    conn.commit()
    conn.close()

    blob_reads = {"n": 0}

    class FakeRag:
        def _ensure_schema(self):
            return None

        def _private_folders_clause(self, principal, alias="f"):
            return "1", ()

        def _search_conn(self, need_vec=False):
            c = sqlite3.connect(str(db_path))
            c.row_factory = sqlite3.Row
            return c

        def get_thumbnail(self, file_id, principal=None):
            blob_reads["n"] += 1
            return big_webp, "image/webp"

    monkeypatch.setattr(media, "get_rag_engine", lambda: FakeRag())
    monkeypatch.setattr("backend.services.rag_engine_search.thumb_checker", lambda principal: lambda path: True)
    with media._THUMB_256_LOCK:
        media._THUMB_256_CACHE.clear()

    app = FastAPI()
    app.include_router(media.router, prefix="/api")
    app.dependency_overrides[get_current_principal] = lambda: AuthenticatedPrincipal(
        {"user_id": "u1", "username": "alice", "role_id": "admin", "scopes": ["*"]}
    )
    c = TestClient(app)

    r1 = c.get("/api/ai/thumbnail/7?v=512&w=256")
    assert r1.status_code == 200
    assert r1.headers["content-type"] == "image/webp"
    assert len(r1.content) < len(big_webp)
    assert blob_reads["n"] == 1
    with Image.open(io.BytesIO(r1.content)) as out:
        assert max(out.size) <= 256

    # Conditional 304 must short-circuit BEFORE calling rag.get_thumbnail (pre-BLOB)
    r2 = c.get("/api/ai/thumbnail/7?v=512&w=256", headers={"If-None-Match": r1.headers["etag"]})
    assert r2.status_code == 304
    assert blob_reads["n"] == 1


def test_vm_screenshot_webp_resize_and_etag_304(client, auth_headers, monkeypatch):
    import backend.api.vms as vms_api
    from backend.services import vm_qemu

    big_png = _make_png(960, 540, rgba=False)
    vm_qemu._save_vms([{"id": "vm-opt", "name": "opt", "state": "running", "video_adapter": "virtio"}])
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: True)

    def dump(vm_id, cmd, args=None, *a, **k):
        Path(args["filename"]).write_bytes(big_png)
        return {"return": {}}

    monkeypatch.setattr(vm_qemu, "_qmp_command", dump)
    vms_api._SCREENS.clear()

    r1 = client.get("/api/vms/vm-opt/screenshot?w=640&fmt=webp", headers=auth_headers)
    assert r1.status_code == 200
    assert r1.headers["content-type"] == "image/webp"
    assert r1.headers["cache-control"] == "private, no-cache"
    assert r1.headers["vary"] == "Accept"
    assert len(r1.content) < len(big_png)
    with Image.open(io.BytesIO(r1.content)) as img:
        assert img.width == 640 and img.height == 360

    r2 = client.get(
        "/api/vms/vm-opt/screenshot?w=640&fmt=webp",
        headers={**auth_headers, "If-None-Match": r1.headers["etag"]},
    )
    assert r2.status_code == 304

    # Auto-negotiates WebP via Accept header too
    r3 = client.get("/api/vms/vm-opt/screenshot", headers={**auth_headers, "Accept": "image/webp,*/*"})
    assert r3.status_code == 200 and r3.headers["content-type"] == "image/webp"


def test_db_log_metrics_projects_disks_json_to_compact_fields(tmp_path, monkeypatch):
    from backend import db

    db_file = str(tmp_path / "hist.db")
    monkeypatch.setattr(db, "DB_PATH", db_file)
    db._METRICS_COLS.pop(db_file, None)
    db.close_history_connection()
    db.init_db()

    now = int(time.time())
    rich_disks = [
        {
            "name": "sda",
            "temp": 34,
            "standby": False,
            "model": "WDC WD140EDGZ",
            "serial": "SERIAL123456",
            "size": 14_000_000_000_000,
            "smart_raw": {"attrs": [1, 2, 3, 4, 5]},
        },
        {"name": "sdb", "temp": 39, "standby": True, "model": "ST14000NM", "extra": "dropped"},
    ]
    db.log_metrics(now - 60, 44.0, 12.0, 48.0, rich_disks, [1200])

    conn = sqlite3.connect(db_file)
    raw_disks = json.loads(conn.execute("SELECT disks_json FROM metrics").fetchone()[0])
    conn.close()
    assert raw_disks == [
        {"name": "sda", "temp": 34, "standby": False},
        {"name": "sdb", "temp": 39, "standby": True},
    ]

    pts = db.query_history("24h")
    assert pts[-1]["disks"] == [
        {"name": "sda", "temp": 34, "standby": False},
        {"name": "sdb", "temp": None, "standby": True},
    ]
    db.close_history_connection()


@pytest.mark.asyncio
async def test_papers_download_sha256_etag_304_and_inline_cache_control(tmp_path, monkeypatch):
    from backend.api import papers as api
    from backend.services import papers_store as store

    monkeypatch.setattr(store, "DB_PATH", str(tmp_path / "papers.db"))
    monkeypatch.setattr(store, "_verified_stored_path", lambda p, principal=None, write=False: p)
    alice = AuthenticatedPrincipal({"user_id": "u-alice", "username": "alice", "role_id": "admin", "scopes": ["*"]})

    raw = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
    saved_file = tmp_path / "files" / "sample.pdf"
    saved_file.parent.mkdir(parents=True, exist_ok=True)
    saved_file.write_bytes(raw)

    monkeypatch.setattr(
        store, "get_download_info", lambda who, pid, principal=None: (str(saved_file), "application/pdf", "sample.pdf")
    )
    monkeypatch.setattr(store, "get_paper", lambda who, pid: {"id": pid, "sha256": "deadbeef" * 8})

    resp = await api.download_paper("p1", inline=True, principal=alice)
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "private, no-cache"
    assert resp.headers["etag"] == f'"{"deadbeef" * 8}"'

    resp304 = await api.download_paper("p1", inline=True, if_none_match=resp.headers["etag"], principal=alice)
    assert resp304.status_code == 304

    resp_att = await api.download_paper("p1", inline=False, principal=alice)
    assert resp_att.headers["cache-control"] == "private, no-store"


def test_cameras_event_thumb_cache_304_and_live_webp(client, auth_headers, monkeypatch):
    from backend.services import cameras as cams

    jpg = _make_jpeg(640, 360)
    monkeypatch.setattr(cams, "allowed", lambda *a, **k: None)
    monkeypatch.setattr(cams, "thumbnail", lambda event_id, seen=None: (jpg, "image/jpeg"))
    monkeypatch.setattr(cams, "latest", lambda camera, h=360: (jpg, "image/jpeg"))

    r1 = client.get("/api/cameras/events/ev-1/thumbnail", headers=auth_headers)
    assert r1.status_code == 200
    assert r1.headers["cache-control"] == "private, max-age=86400"
    assert r1.headers.get("etag")

    r2 = client.get(
        "/api/cameras/events/ev-1/thumbnail",
        headers={**auth_headers, "If-None-Match": r1.headers["etag"]},
    )
    assert r2.status_code == 304

    r_live = client.get("/api/cameras/live/front?h=360", headers={**auth_headers, "Accept": "image/webp,*/*"})
    assert r_live.status_code == 200
    assert r_live.headers["content-type"] == "image/webp"
    assert "no-store" in r_live.headers["cache-control"]
    assert r_live.headers["vary"] == "Accept"


def test_preview_bucket_max_dim_snaps_to_fixed_buckets():
    from backend.api.files import preview

    assert preview._bucket_max_dim(100) == 256
    assert preview._bucket_max_dim(256) == 256
    assert preview._bucket_max_dim(300) == 512
    assert preview._bucket_max_dim(900) == 1024
    assert preview._bucket_max_dim(1400) == 1600
    assert preview._bucket_max_dim(1900) == 2048
    assert preview._bucket_max_dim(2500) <= 3072
