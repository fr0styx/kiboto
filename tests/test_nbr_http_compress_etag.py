"""Tests for HTTP compression expansion, global weak ETag/304, header trimming,
LCD HTML compression, /openapi.json caching, minimal preferences PUT, /api/sync-hub/badge,
and GET /api/jobs default exclusion."""

from __future__ import annotations

import gzip
from pathlib import Path

from fastapi import FastAPI, Response
from fastapi.responses import PlainTextResponse, StreamingResponse
from fastapi.testclient import TestClient

from backend import auth as auth_mod
from backend import main as main_mod
from backend.asgi_middleware import CorrelationId, SecurityHeaders
from backend.auth import JsonGzip, _etag_matches, _merge_vary, _weaken_etag


def test_etag_and_vary_helpers():
    assert _etag_matches(b'W/"abc"', b'W/"abc"')
    assert _etag_matches(b'"abc"', b'W/"abc"')
    assert _etag_matches(b'W/"other", "abc"', b'"abc"')
    assert _etag_matches(b"*", b'W/"abc"')
    assert not _etag_matches(b'W/"other"', b'W/"abc"')
    assert not _etag_matches(b"", b'W/"abc"')
    assert not _etag_matches(b'"abc"', b"")

    assert _weaken_etag(b'"abc"') == b'W/"abc"'
    assert _weaken_etag(b'W/"abc"') == b'W/"abc"'

    merged = _merge_vary([(b"Content-Type", b"application/json"), (b"Vary", b"Origin, Accept-Encoding")])
    vary_vals = [v for k, v in merged if k.lower() == b"vary"]
    assert vary_vals == [b"Origin, Accept-Encoding"]

    merged2 = _merge_vary([(b"Vary", b"Origin"), (b"Vary", b"Cookie")])
    vary_vals2 = [v for k, v in merged2 if k.lower() == b"vary"]
    assert vary_vals2 == [b"Origin, Cookie, Accept-Encoding"]


def test_json_gzip_expanded_types_threshold_and_global_etag_304():
    app = FastAPI()
    app.add_middleware(JsonGzip)

    @app.get("/small-json")
    def small_json():
        return {"ok": True}

    @app.api_route("/medium-json", methods=["GET", "HEAD"])
    def medium_json():
        return {"payload": "a" * 300}

    @app.get("/plain")
    def plain():
        return PlainTextResponse("hello " * 80)

    @app.get("/svg")
    def svg():
        return Response(content=b"<svg>" + b"x" * 300 + b"</svg>", media_type="image/svg+xml")

    @app.get("/csv")
    def csv():
        return Response(content=("a,b,c\n" * 80).encode(), media_type="text/csv")

    @app.get("/html")
    def html():
        return Response(content=("<html>" + "p" * 300 + "</html>").encode(), media_type="text/html")

    @app.get("/no-store")
    def no_store():
        return Response(
            content=b'{"secret":"' + b"s" * 300 + b'"}',
            media_type="application/json",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/strong-etag")
    def strong_etag():
        return Response(
            content=b'{"data":"' + b"d" * 400 + b'"}',
            media_type="application/json",
            headers={"ETag": '"strong123"', "Vary": "Origin"},
        )

    @app.get("/sse")
    def sse():
        return StreamingResponse(iter([b"data: " + b"x" * 400 + b"\n\n"]), media_type="text/event-stream")

    @app.get("/range")
    def range_resp():
        return Response(content=b"a" * 400, status_code=206, media_type="text/plain")

    @app.get("/precompressed")
    def precompressed():
        return Response(
            content=gzip.compress(b'{"already":"' + b"z" * 400 + b'"}'),
            media_type="application/json",
            headers={"Content-Encoding": "gzip"},
        )

    @app.get("/caldav-item")
    def caldav_item():
        return Response(
            content=("BEGIN:VCALENDAR\r\n" + "X-PAD:" + "a" * 300 + "\r\nEND:VCALENDAR\r\n").encode(),
            media_type="text/calendar",
            headers={"ETag": '"cal-strong"'},
        )

    client = TestClient(app)

    # Small JSON (< 256 B) is not gzipped, still gets global weak ETag + private, no-cache + 304
    r_small = client.get("/small-json")
    assert r_small.status_code == 200
    assert r_small.headers.get("content-encoding") is None
    assert r_small.headers["etag"].startswith('W/"')
    assert r_small.headers["cache-control"] == "private, no-cache"

    r_small_304 = client.get("/small-json", headers={"If-None-Match": r_small.headers["etag"]})
    assert r_small_304.status_code == 304
    assert r_small_304.content == b""
    assert r_small_304.headers["etag"] == r_small.headers["etag"]

    # Weak equivalence: stripping W/ still matches
    strong_form = r_small.headers["etag"].removeprefix("W/")
    assert client.get("/small-json", headers={"If-None-Match": f'"other", {strong_form}'}).status_code == 304

    # Medium JSON (>= 256 B) is gzipped AND ETagged (same weak ETag across gzip vs identity!)
    r_med_gz = client.get("/medium-json", headers={"Accept-Encoding": "gzip"})
    r_med_id = client.get("/medium-json", headers={"Accept-Encoding": "identity"})
    assert r_med_gz.headers.get("content-encoding") == "gzip"
    assert r_med_id.headers.get("content-encoding") is None
    assert r_med_gz.headers["etag"] == r_med_id.headers["etag"]
    assert client.get("/medium-json", headers={"If-None-Match": r_med_gz.headers["etag"]}).status_code == 304

    # HEAD gets ETag and 304 cleanly
    r_head = client.head("/medium-json")
    assert r_head.status_code == 200
    assert r_head.headers.get("content-encoding") is None
    assert r_head.headers["etag"] == r_med_gz.headers["etag"]
    assert client.head("/medium-json", headers={"If-None-Match": r_head.headers["etag"]}).status_code == 304

    # Expanded compressible MIME types
    for path in ("/plain", "/svg", "/csv", "/html"):
        r = client.get(path, headers={"Accept-Encoding": "gzip"})
        assert r.status_code == 200
        assert r.headers.get("content-encoding") == "gzip", f"{path} should be gzipped"
    assert client.get("/plain").headers["etag"].startswith('W/"')
    assert client.get("/svg").headers["etag"].startswith('W/"')

    # Cache-Control: no-store gets compressed when eligible but NEVER gets an ETag or 304
    r_ns = client.get("/no-store", headers={"Accept-Encoding": "gzip"})
    assert r_ns.status_code == 200
    assert r_ns.headers.get("content-encoding") == "gzip"
    assert "etag" not in r_ns.headers

    # Strong route ETag weakened when gzip-compressed + Vary merged without duplicates, including on 304
    r_strong = client.get("/strong-etag", headers={"Accept-Encoding": "gzip"})
    assert r_strong.headers.get("content-encoding") == "gzip"
    assert r_strong.headers["etag"] == 'W/"strong123"'
    assert r_strong.headers.get_list("vary") == ["Origin, Accept-Encoding"]
    r_strong_304 = client.get("/strong-etag", headers={"Accept-Encoding": "gzip", "If-None-Match": 'W/"strong123"'})
    assert r_strong_304.status_code == 304
    assert r_strong_304.headers["etag"] == 'W/"strong123"'

    # Never compress SSE, 206 Range, or already-encoded responses
    r_sse = client.get("/sse", headers={"Accept-Encoding": "gzip"})
    assert r_sse.headers.get("content-encoding") is None
    r_range = client.get("/range", headers={"Accept-Encoding": "gzip"})
    assert r_range.status_code == 206 and r_range.headers.get("content-encoding") is None
    r_pre = client.get("/precompressed", headers={"Accept-Encoding": "gzip"})
    assert r_pre.headers.get("content-encoding") == "gzip"

    # CalDAV strong ETag preserved untouched for If-Match compatibility
    r_cal = client.get("/caldav-item", headers={"Accept-Encoding": "gzip"})
    assert r_cal.headers["etag"] == '"cal-strong"'
    assert r_cal.headers.get("content-encoding") is None


def test_security_and_correlation_header_trimming():
    app = FastAPI()
    app.add_middleware(SecurityHeaders)
    app.add_middleware(CorrelationId)

    @app.get("/api/items")
    def api_items():
        return {"items": []}

    @app.get("/api/auth/check")
    def api_auth_check():
        return {"ok": True}

    @app.get("/api/fail")
    def api_fail():
        return Response(content=b'{"error":"bad"}', status_code=400, media_type="application/json")

    @app.get("/page.html")
    def page():
        return Response(content=b"<html></html>", media_type="text/html")

    @app.get("/assets/app.js")
    def asset_js():
        return Response(content=b"console.log(1);", media_type="application/javascript")

    @app.get("/icon.svg")
    def icon_svg():
        return Response(content=b"<svg/>", media_type="image/svg+xml")

    client = TestClient(app)

    # Normal API JSON keeps nosniff + X-Correlation-ID, omits HTML-only security headers
    r_api = client.get("/api/items")
    assert r_api.headers["x-content-type-options"] == "nosniff"
    assert "x-correlation-id" in r_api.headers
    assert "x-frame-options" not in r_api.headers
    assert "referrer-policy" not in r_api.headers
    assert "permissions-policy" not in r_api.headers

    # /api/health, errors, HTML, and SVG retain full security headers
    for path in ("/api/auth/check", "/api/fail", "/page.html", "/icon.svg"):
        r = client.get(path)
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["x-frame-options"] == "SAMEORIGIN"
        assert r.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert "camera=()" in r.headers["permissions-policy"]

    # Static JS omits X-Correlation-ID unless client sent one, and omits HTML-only security headers
    r_js = client.get("/assets/app.js")
    assert r_js.headers["x-content-type-options"] == "nosniff"
    assert "x-correlation-id" not in r_js.headers
    assert "x-frame-options" not in r_js.headers

    r_js_echo = client.get("/assets/app.js", headers={"X-Correlation-ID": "custom-cid-123"})
    assert r_js_echo.headers["x-correlation-id"] == "custom-cid-123"


def test_lcd_index_compression_build_header_and_openapi_cache(tmp_path: Path, monkeypatch, auth_headers):
    html = '<html><body class="studio-workbench">' + ("hello " * 200) + "</body></html>"
    (tmp_path / "index.html").write_text(html, encoding="utf-8")
    monkeypatch.setattr(main_mod, "STATIC_DIR", str(tmp_path))
    monkeypatch.setenv("BUILD_COMMIT", "abcdef1234567890")
    main_mod._INDEX_CACHE.clear()

    client = TestClient(main_mod.app)

    # LCD index is gzip-compressed when client accepts gzip and supports 304
    r_lcd = client.get("/?mode=lcd", headers={"Accept-Encoding": "gzip"})
    assert r_lcd.status_code == 200
    assert r_lcd.headers.get("content-encoding") == "gzip"
    assert "studio-workbench lcd-direct" in r_lcd.text
    assert r_lcd.headers["x-kiboto-build"] == "abcdef123456"
    r_lcd_304 = client.get("/?mode=lcd", headers={"Accept-Encoding": "gzip", "If-None-Match": r_lcd.headers["etag"]})
    assert r_lcd_304.status_code == 304

    # Identity fallback for LCD
    r_lcd_id = client.get("/?mode=lcd", headers={"Accept-Encoding": "gzip;q=0"})
    assert r_lcd_id.status_code == 200
    assert r_lcd_id.headers.get("content-encoding") is None
    assert "studio-workbench lcd-direct" in r_lcd_id.text

    # X-Kiboto-Build present on /api/health and omitted on non-boot API routes
    assert client.get("/api/health").headers.get("x-kiboto-build") == "abcdef123456"
    r_jobs = client.get("/api/jobs", headers=auth_headers)
    assert "x-kiboto-build" not in r_jobs.headers

    # /openapi.json is pre-serialized, pre-gzipped, and ETagged with 304
    from backend import config as cfg_mod

    monkeypatch.setattr(cfg_mod, "ENABLE_API_DOCS", True)
    r_oa = client.get("/openapi.json", headers={**auth_headers, "Accept-Encoding": "gzip"})
    assert r_oa.status_code == 200
    assert r_oa.headers.get("content-encoding") == "gzip"
    assert r_oa.headers["cache-control"] == "private, no-cache"
    assert r_oa.headers["etag"].startswith('W/"')
    assert "paths" in r_oa.json()
    r_oa_304 = client.get("/openapi.json", headers={**auth_headers, "If-None-Match": r_oa.headers["etag"]})
    assert r_oa_304.status_code == 304
    assert r_oa_304.headers["cache-control"] == "private, no-cache"
    r_oa_id = client.get("/openapi.json", headers={**auth_headers, "Accept-Encoding": "identity"})
    assert r_oa_id.status_code == 200 and r_oa_id.headers.get("content-encoding") is None


def test_preferences_minimal_and_jobs_exclude_defaults(client, auth_headers):
    # Minimal via query param
    r_min = client.put(
        "/api/auth/me/preferences?minimal=1",
        json={"desktop": {"kiboto_dock_size": "small"}},
        headers=auth_headers,
    )
    assert r_min.status_code == 200
    assert r_min.json() == {"ok": True}

    # Minimal via Prefer header
    r_pref = client.put(
        "/api/auth/me/preferences",
        json={"desktop": {"kiboto_dock_size": "large"}},
        headers={**auth_headers, "Prefer": "return=minimal"},
    )
    assert r_pref.status_code == 200
    assert r_pref.json() == {"ok": True}

    # Default still returns full preferences + advanced and persisted the minimal write
    r_full = client.put(
        "/api/auth/me/preferences",
        json={"timezone": "auto"},
        headers=auth_headers,
    )
    assert r_full.status_code == 200
    body = r_full.json()
    assert body["preferences"]["desktop"]["kiboto_dock_size"] == "large"
    assert "advanced" in body

    # GET /api/jobs omits default fields on returned jobs
    from backend.services.jobs import job_manager

    j = job_manager.register("backup", "Nightly backup", owner="admin")
    jid = j.id
    try:
        res = client.get("/api/jobs", headers=auth_headers)
        assert res.status_code == 200
        active = [row for row in res.json()["active"] if row["id"] == jid]
        assert len(active) == 1
        row = active[0]
        assert row["title"] == "Nightly backup"
        assert "can_cancel" not in row
        assert "skipped" not in row
        assert "wait" not in row
        assert "can_pause" not in row
    finally:
        job_manager.forget(jid)


def test_sync_hub_badge_endpoint(client, auth_headers, monkeypatch):
    from backend.services import sync_hub as sync_hub_svc

    monkeypatch.setattr(sync_hub_svc.two_way_sync, "list_pairs", lambda: [{"id": "p1", "local": "/a", "running": True}])
    monkeypatch.setattr(sync_hub_svc, "_active_rclone_jobs", lambda: {})
    monkeypatch.setattr(
        sync_hub_svc, "_syncthing_overview", lambda principal, checker: {"computers": [{"state": "syncing"}]}
    )
    monkeypatch.setattr(
        sync_hub_svc,
        "_load_conflicts_store",
        lambda: {
            "conflicts": [
                {
                    "id": "c1",
                    "pair_id": "p1",
                    "pair_name": "Docs",
                    "path": "/a/doc.txt",
                    "filename": "doc.txt",
                    "source": "cloud",
                    "source_label": "Cloud",
                    "detected_at": 1.0,
                    "status": "pending",
                }
            ]
        },
    )
    monkeypatch.setattr(sync_hub_svc, "_conflict_visible_to", lambda c, checker: True)

    r = client.get("/api/sync-hub/badge", headers=auth_headers)
    assert r.status_code == 200
    assert r.json() == {"is_syncing": True, "active_count": 2, "conflict_count": 1}
    assert r.headers["etag"].startswith('W/"')
    r2 = client.get("/api/sync-hub/badge", headers={**auth_headers, "If-None-Match": r.headers["etag"]})
    assert r2.status_code == 304

    # Kids/guests are refused
    from backend.users_db import create_user, delete_user, get_user_by_username

    existing_kid = get_user_by_username("nbr_kid")
    if existing_kid:
        delete_user(existing_kid["id"])
    kid_user = create_user(username="nbr_kid", display_name="Kid", password="StrongKidPass!123", role_id="kid")
    kid_tok = auth_mod.create_session("nbr_kid")
    try:
        rk = client.get("/api/sync-hub/badge", headers={"Authorization": f"Bearer {kid_tok}"})
        assert rk.status_code == 403
    finally:
        auth_mod.revoke_session(kid_tok)
        delete_user(kid_user["id"])


def test_json_gzip_bypasses_dav_byte_ranges_attachments_and_empty_head():
    app = FastAPI()
    app.add_middleware(JsonGzip)

    @app.get("/webdav/notes.txt")
    def webdav_doc():
        return Response(
            content=b"hello webdav " * 40,
            media_type="text/plain",
            headers={"ETag": '"wd-strong-1"'},
        )

    @app.get("/dav/addressbooks/card.vcf")
    def dav_card():
        return Response(
            content=b"BEGIN:VCARD\r\n" + b"NOTE:" + b"x" * 300 + b"\r\nEND:VCARD\r\n",
            media_type="text/vcard",
            headers={"ETag": '"dav-strong-1"'},
        )

    @app.get("/rangeable")
    def rangeable():
        return Response(
            content=b"rangeable content " * 30,
            media_type="text/plain",
            headers={"Accept-Ranges": "bytes", "ETag": '"rng-strong-1"'},
        )

    @app.get("/non-rangeable")
    def non_rangeable():
        return Response(
            content=b"compressible content " * 30,
            media_type="text/plain",
            headers={"Accept-Ranges": "none"},
        )

    @app.get("/download.csv")
    def download_csv():
        return Response(
            content=b"a,b,c\n" * 80,
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="export.csv"', "ETag": '"att-strong-1"'},
        )

    @app.head("/head-no-cl")
    def head_no_cl():
        return Response(content=b"", media_type="application/json")

    @app.head("/head-nonzero-cl")
    def head_nonzero_cl():
        return Response(content=b"", media_type="application/json", headers={"Content-Length": "512"})

    client = TestClient(app)

    # /webdav/* and /dav/* pass through untouched with strong ETag intact
    r_wd = client.get("/webdav/notes.txt", headers={"Accept-Encoding": "gzip"})
    assert r_wd.status_code == 200
    assert r_wd.headers.get("content-encoding") is None
    assert r_wd.headers["etag"] == '"wd-strong-1"'

    r_dav = client.get("/dav/addressbooks/card.vcf", headers={"Accept-Encoding": "gzip"})
    assert r_dav.status_code == 200
    assert r_dav.headers.get("content-encoding") is None
    assert r_dav.headers["etag"] == '"dav-strong-1"'

    # Accept-Ranges: bytes passes through untouched; Accept-Ranges: none still compresses
    r_rng = client.get("/rangeable", headers={"Accept-Encoding": "gzip"})
    assert r_rng.status_code == 200
    assert r_rng.headers.get("content-encoding") is None
    assert r_rng.headers["etag"] == '"rng-strong-1"'

    r_norng = client.get("/non-rangeable", headers={"Accept-Encoding": "gzip"})
    assert r_norng.status_code == 200
    assert r_norng.headers.get("content-encoding") == "gzip"

    # Content-Disposition: attachment passes through untouched with strong ETag intact
    r_att = client.get("/download.csv", headers={"Accept-Encoding": "gzip"})
    assert r_att.status_code == 200
    assert r_att.headers.get("content-encoding") is None
    assert r_att.headers["etag"] == '"att-strong-1"'

    # Empty-body HEAD without Content-Length: 0 must NOT synthesize an ETag of b""
    # Note: Starlette Response sets Content-Length: 0 for b""; test explicit non-zero CL and ASGI omitting CL
    r_head_cl = client.head("/head-nonzero-cl")
    assert r_head_cl.status_code == 200
    assert "etag" not in r_head_cl.headers

    # Raw ASGI app sending HEAD with empty body and NO Content-Length header
    async def bare_head_app(scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": b""})

    bare_client = TestClient(JsonGzip(bare_head_app))
    r_bare = bare_client.head("/anything")
    assert r_bare.status_code == 200
    assert "etag" not in r_bare.headers
