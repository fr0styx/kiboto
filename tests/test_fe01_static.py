"""FE-01: compressed copies are served when accepted, and hashed assets are cached as immutable."""

import gzip

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.static_files import IMMUTABLE, CompressedStaticFiles, accepted_encodings


def _app(tmp_path):
    (tmp_path / "assets").mkdir()
    js = b"console.log('hello');" * 200
    (tmp_path / "assets" / "app-abc123.js").write_bytes(js)
    (tmp_path / "assets" / "app-abc123.js.gz").write_bytes(gzip.compress(js))
    (tmp_path / "assets" / "app-abc123.js.br").write_bytes(b"BROTLI")
    (tmp_path / "manifest.json").write_text("{}")
    app = FastAPI()
    app.mount("/", CompressedStaticFiles(directory=str(tmp_path), html=True), name="static")
    return TestClient(app), js


def test_brotli_preferred_then_gzip_then_plain(tmp_path):
    client, js = _app(tmp_path)
    r = client.get("/assets/app-abc123.js", headers={"Accept-Encoding": "gzip, br"})
    assert r.headers["content-encoding"] == "br" and r.content == b"BROTLI"
    assert r.headers["cache-control"] == IMMUTABLE and "javascript" in r.headers["content-type"]
    r = client.get("/assets/app-abc123.js", headers={"Accept-Encoding": "gzip"})
    assert r.headers["content-encoding"] == "gzip" and r.content == js  # client decodes gzip
    r = client.get("/assets/app-abc123.js", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in r.headers and r.content == js
    assert r.headers["vary"] == "Accept-Encoding"


def test_non_hashed_files_revalidate(tmp_path):
    client, _ = _app(tmp_path)
    r = client.get("/manifest.json")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"


def test_q_zero_means_not_accepted():
    assert accepted_encodings("br;q=0, gzip") == {"gzip"}


def test_a_compressed_copy_is_revalidated_with_304(tmp_path):
    client, _ = _app(tmp_path)
    (tmp_path / "sprite.svg").write_text("<svg>" + "<symbol/>" * 300 + "</svg>")
    (tmp_path / "sprite.svg.br").write_bytes(b"BR-SPRITE")
    first = client.get("/sprite.svg", headers={"Accept-Encoding": "br"})
    tag = first.headers["etag"]
    assert first.status_code == 200 and first.content == b"BR-SPRITE" and tag.endswith('-br"')
    again = client.get("/sprite.svg", headers={"Accept-Encoding": "br", "If-None-Match": tag})
    assert again.status_code == 304 and again.content == b""
    assert again.headers["etag"] == tag and again.headers["cache-control"] == "no-cache"
    assert again.headers["vary"] == "Accept-Encoding"
    stale = client.get("/sprite.svg", headers={"Accept-Encoding": "br", "If-None-Match": '"old-br"'})
    assert stale.status_code == 200 and stale.content == b"BR-SPRITE"
    plain = client.get("/sprite.svg", headers={"Accept-Encoding": "identity"})
    assert plain.status_code == 200 and "content-encoding" not in plain.headers
    again_plain = client.get(
        "/sprite.svg", headers={"Accept-Encoding": "identity", "If-None-Match": plain.headers["etag"]}
    )
    assert again_plain.status_code == 304


def test_bundled_wallpapers_get_long_cache_control(tmp_path):
    from backend.static_files import WALLPAPER_CACHE

    (tmp_path / "wallpapers").mkdir()
    (tmp_path / "wallpapers" / "scenic-alpine.webp").write_bytes(b"WEBP-DATA")
    client, _ = _app(tmp_path)
    r = client.get("/wallpapers/scenic-alpine.webp")
    assert r.status_code == 200
    assert r.headers["cache-control"] == WALLPAPER_CACHE


def test_immutable_assets_cache_stat_and_etag_in_memory(tmp_path, monkeypatch):
    import os

    client, js = _app(tmp_path)
    # Prime cache on first request
    r1 = client.get("/assets/app-abc123.js", headers={"Accept-Encoding": "br"})
    assert r1.status_code == 200 and r1.headers["content-encoding"] == "br"
    etag_br = r1.headers["etag"]

    stat_calls = []
    real_stat = os.stat

    def spy_stat(path, *args, **kwargs):
        if "app-abc123.js" in str(path):
            stat_calls.append(str(path))
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", spy_stat)
    r2 = client.get("/assets/app-abc123.js", headers={"Accept-Encoding": "br"})
    r3 = client.get("/assets/app-abc123.js", headers={"Accept-Encoding": "br", "If-None-Match": etag_br})
    r4 = client.get("/assets/app-abc123.js", headers={"Accept-Encoding": "gzip"})
    r5 = client.get("/assets/app-abc123.js", headers={"Accept-Encoding": "identity"})
    assert r2.status_code == 200 and r2.content == b"BROTLI"
    assert r3.status_code == 304 and r3.headers["etag"] == etag_br
    assert r4.status_code == 200 and r4.content == js
    assert r5.status_code == 200 and r5.content == js
    assert stat_calls == []


def test_serve_index_caches_bytes_and_emits_build_header(tmp_path, monkeypatch):
    from backend import main

    (tmp_path / "index.html").write_text('<html><body class="studio-workbench">v1</body></html>', encoding="utf-8")
    (tmp_path / "index.html.br").write_bytes(b"BR-INDEX-V1")
    monkeypatch.setattr(main, "STATIC_DIR", str(tmp_path))
    monkeypatch.setenv("BUILD_COMMIT", "deadbeef12345678")
    main._INDEX_CACHE.clear()

    client = TestClient(main.app)
    r1 = client.get("/", headers={"Accept-Encoding": "br"})
    assert r1.status_code == 200
    assert r1.content == b"BR-INDEX-V1"
    assert r1.headers["x-kiboto-build"] == "deadbeef1234"

    # Second hit serves from _INDEX_CACHE without re-opening disk
    orig_open = open
    opens = []

    def spy_open(path, *args, **kwargs):
        if "index.html" in str(path):
            opens.append(str(path))
        return orig_open(path, *args, **kwargs)

    monkeypatch.setattr("builtins.open", spy_open)
    r2 = client.get("/", headers={"Accept-Encoding": "br"})
    assert r2.status_code == 200 and r2.content == b"BR-INDEX-V1"
    assert opens == []

    # LCD variant still rewrites class and caches separately
    monkeypatch.undo()
    monkeypatch.setattr(main, "STATIC_DIR", str(tmp_path))
    monkeypatch.setenv("BUILD_COMMIT", "deadbeef12345678")
    r_lcd = client.get("/?mode=lcd")
    assert r_lcd.status_code == 200
    assert "studio-workbench lcd-direct" in r_lcd.text
    assert r_lcd.headers["x-kiboto-build"] == "deadbeef1234"

    # /api/* responses also carry X-Kiboto-Build via _BuildHeaderMiddleware
    r_api = client.get("/api/health")
    assert r_api.headers["x-kiboto-build"] == "deadbeef1234"


def test_precompressed_wasm_serves_brotli_with_wasm_mime_and_immutable_cache(tmp_path):
    client, _ = _app(tmp_path)
    wasm_raw = b"\x00asm\x01\x00\x00\x00" + b"\x00" * 512
    (tmp_path / "assets" / "jassub-worker-abc123.wasm").write_bytes(wasm_raw)
    (tmp_path / "assets" / "jassub-worker-abc123.wasm.br").write_bytes(b"BR-WASM")

    r = client.get("/assets/jassub-worker-abc123.wasm", headers={"Accept-Encoding": "gzip, br"})
    assert r.status_code == 200
    assert r.content == b"BR-WASM"
    assert r.headers["content-encoding"] == "br"
    assert r.headers["content-type"] == "application/wasm"
    assert r.headers["cache-control"] == IMMUTABLE
    assert r.headers["vary"] == "Accept-Encoding"

    r_head = client.head("/assets/jassub-worker-abc123.wasm", headers={"Accept-Encoding": "br"})
    assert r_head.status_code == 200
    assert r_head.content == b""
    assert r_head.headers["content-type"] == "application/wasm"
    assert r_head.headers["content-encoding"] == "br"
    assert r_head.headers["content-length"] == str(len(b"BR-WASM"))

    r_range = client.get("/assets/jassub-worker-abc123.wasm", headers={"Accept-Encoding": "br", "Range": "bytes=0-7"})
    assert r_range.status_code == 206
    assert r_range.content == wasm_raw[:8]
    assert "content-encoding" not in r_range.headers

    r_plain = client.get("/assets/jassub-worker-abc123.wasm", headers={"Accept-Encoding": "identity"})
    assert r_plain.status_code == 200
    assert r_plain.content == wasm_raw
    assert "content-encoding" not in r_plain.headers
    assert r_plain.headers["content-type"] == "application/wasm"


def test_map_and_vendor_get_long_cache_control_while_img_and_sprite_revalidate(tmp_path):
    from backend.static_files import REVALIDATE, WALLPAPER_CACHE

    (tmp_path / "img").mkdir()
    (tmp_path / "img" / "icon-192.png").write_bytes(b"PNG")
    (tmp_path / "map").mkdir()
    (tmp_path / "map" / "land-50m.json").write_text("{}")
    (tmp_path / "vendor" / "spice-html5-0.3.0").mkdir(parents=True)
    (tmp_path / "vendor" / "spice-html5-0.3.0" / "spice.js").write_text("export {};")
    (tmp_path / "zi-sprite.svg").write_text("<svg/>")

    client, _ = _app(tmp_path)
    for path in ("/map/land-50m.json", "/vendor/spice-html5-0.3.0/spice.js"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert r.headers["cache-control"] == WALLPAPER_CACHE, path

    for path in ("/img/icon-192.png", "/zi-sprite.svg"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert r.headers["cache-control"] == REVALIDATE, path
