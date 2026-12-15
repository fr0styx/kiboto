"""A wallpaper never flashes on a refresh (instant refresh, reload-a): each picture has one address
with its own version, which the browser keeps for good (immutable), and a browser that asks again
with the picture's ETag gets 304 instead of the whole picture."""

import base64
import io
import os

import pytest
from PIL import Image

import backend.config as config
from backend.users_db import create_user, get_user_by_username

PASSWORD = "GoodPass123!"


def _png(colour=(58, 111, 142)) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), colour).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _upload(client, headers, name, **extra):
    r = client.post("/api/wallpapers/upload", headers=headers, json={"image": _png(), "filename": name, **extra})
    assert r.status_code == 200, r.text
    return r.json()["filename"]


@pytest.fixture
def lake(client, auth_headers):
    """A picture of everyone's set and its version (its time)."""
    name = _upload(client, auth_headers, "lake.png")
    yield name, int(os.path.getmtime(os.path.join(config.WALLPAPERS_DIR, name)))
    client.delete(f"/api/wallpapers/{name}", headers=auth_headers)


def test_each_picture_lists_its_own_version(client, auth_headers, lake):
    name, version = lake
    other = _upload(client, auth_headers, "hill.png")
    os.utime(os.path.join(config.WALLPAPERS_DIR, other), (version - 50, version - 50))
    try:
        body = client.get("/api/wallpapers", headers=auth_headers).json()
        assert body["versions"][name] == version
        assert body["versions"][other] == version - 50
        assert body["mine_versions"] == {}
    finally:
        client.delete(f"/api/wallpapers/{other}", headers=auth_headers)


def test_the_address_with_the_pictures_version_is_kept_for_good(client, lake):
    name, version = lake
    fixed = client.get(f"/api/wallpapers/download/{name}?v={version}")
    assert fixed.status_code == 200
    assert fixed.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert fixed.headers["vary"] == "Accept"  # WebP or the original, by what the browser takes
    assert fixed.headers["x-content-type-options"] == "nosniff"
    # another version, none, or a made-up one: the picture may have changed, so not kept for good
    for query in ("", f"?v={version - 1}", "?v=abc", f"?v={version}0"):
        answer = client.get(f"/api/wallpapers/download/{name}{query}")
        assert answer.status_code == 200
        assert "immutable" not in answer.headers["cache-control"], query
    thumb = client.get(f"/api/wallpapers/thumb/{name}?v={version}")
    assert thumb.status_code == 200 and thumb.headers["cache-control"].endswith("immutable")


def test_a_browser_holding_the_picture_gets_304(client, lake):
    name, version = lake
    first = client.get(f"/api/wallpapers/download/{name}?v={version}")
    etag = first.headers["etag"]
    for held in (etag, f"W/{etag}", f'"other", {etag}'):
        again = client.get(f"/api/wallpapers/download/{name}?v={version}", headers={"If-None-Match": held})
        assert again.status_code == 304, held
        assert again.content == b""
        assert again.headers["etag"] == etag
        assert again.headers["cache-control"].endswith("immutable")
    changed = client.get(f"/api/wallpapers/download/{name}", headers={"If-None-Match": '"not-these-bytes"'})
    assert changed.status_code == 200 and changed.content == first.content
    thumb = client.get(f"/api/wallpapers/thumb/{name}")
    assert (
        client.get(f"/api/wallpapers/thumb/{name}", headers={"If-None-Match": thumb.headers["etag"]}).status_code == 304
    )


def test_a_persons_own_picture_stays_private_and_needs_them(client, auth_headers):
    if not get_user_by_username("wp_gil"):
        create_user("wp_gil", "Gil", PASSWORD, role_id="share_user")
    token = client.post("/api/auth/login", json={"username": "wp_gil", "password": PASSWORD}).json()["token"]
    gil = {"Authorization": f"Bearer {token}"}
    name = _upload(client, gil, "mine.png")
    version = client.get("/api/wallpapers", headers=gil).json()["mine_versions"][name]
    got = client.get(f"/api/wallpapers/mine/{name}?v={version}", headers=gil)
    assert got.status_code == 200
    assert got.headers["cache-control"] == "private, max-age=31536000, immutable"
    held = {**gil, "If-None-Match": got.headers["etag"]}
    assert client.get(f"/api/wallpapers/mine/{name}?v={version}", headers=held).status_code == 304
    # the ETag opens nothing: without the person (no token, no sign-in cookie) it is still refused
    client.cookies.clear()
    assert client.get(
        f"/api/wallpapers/mine/{name}?v={version}", headers={"If-None-Match": got.headers["etag"]}
    ).status_code in (401, 403, 404)
    assert (
        client.get(f"/api/wallpapers/download/{name}", headers={"If-None-Match": got.headers["etag"]}).status_code
        == 404
    )


def test_a_path_outside_the_wallpapers_folder_is_never_served(tmp_path, monkeypatch):
    from backend.api import wallpapers as wp

    monkeypatch.setattr(wp, "WALLPAPERS_DIR", str(tmp_path / "wallpapers"))
    inside = os.path.join(wp.WALLPAPERS_DIR, "people", "u1", "lake.png")
    assert wp._within_wallpapers(inside) == os.path.normpath(inside)
    for outside in (
        str(tmp_path / "secret.png"),
        os.path.join(wp.WALLPAPERS_DIR, "..", "secret.png"),
        wp.WALLPAPERS_DIR + "-other/lake.png",
        wp.WALLPAPERS_DIR,
    ):
        with pytest.raises(ValueError):
            wp._within_wallpapers(outside)
