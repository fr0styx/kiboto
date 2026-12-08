"""My account: a person's picture (upload, own photo, ready-made), kept on the system disk and served
to signed-in pages only. Pictures are untrusted: decoded safely, metadata gone, never read from a
folder the person may not open."""

import io
import os
import struct
import zlib

import pytest
from PIL import Image

from backend import config, places
from backend.services import avatar_presets, avatars
from backend.users_db import create_user, get_user_by_username, users_db_session

PASSWORD = "GoodPass123!"


def _login(client, username, role_id="share_user"):
    if not get_user_by_username(username):
        create_user(username, username.title(), PASSWORD, role_id=role_id)
    r = client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _jpeg(width=40, height=20, orientation=None, gps=False) -> bytes:
    """Left half red, right half blue; optionally an EXIF orientation and a place."""
    img = Image.new("RGB", (width, height), (0, 0, 255))
    img.paste((255, 0, 0), (0, 0, width // 2, height))
    exif = Image.Exif()
    exif[0x010F] = "Camera Maker"
    if orientation:
        exif[0x0112] = orientation
    if gps:
        exif.get_ifd(0x8825).update({1: "N", 2: (51.0, 30.0, 0.0), 3: "W", 4: (0.0, 7.0, 0.0)})
    out = io.BytesIO()
    img.save(out, "JPEG", exif=exif.tobytes(), quality=95)
    return out.getvalue()


def _png_claiming(width, height) -> bytes:
    """A PNG whose header claims a huge picture (a decompression bomb's shape)."""

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"\x00" * 16)) + chunk(b"IEND", b"")
    )


@pytest.fixture(autouse=True)
def _own_data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    os.makedirs(tmp_path / "data", exist_ok=True)


# --- the picture itself ---------------------------------------------------------------------------


def test_a_picture_is_made_upright_cropped_and_without_metadata():
    pics = avatars.make_pictures(_jpeg(orientation=6, gps=True), avatars.Crop.of(0, 0, 1))
    assert set(pics) == {256, 64}
    big = Image.open(io.BytesIO(pics[256]))
    assert big.format == "WEBP" and big.size == (256, 256)
    # orientation 6: the left (red) half is on top once upright; the top square is red
    r, g, b = big.convert("RGB").getpixel((128, 128))
    assert r > 200 and b < 60
    for key in ("exif", "xmp", "icc_profile"):
        assert key not in big.info
    assert not big.getexif()
    assert Image.open(io.BytesIO(pics[64])).size == (64, 64)


def test_the_crop_box_stays_inside_the_picture():
    assert avatars.Crop.of().box(40, 20) == (10, 0, 30, 20)  # centred
    assert avatars.Crop.of(0.9, 0.9, 0.5).box(100, 50) == (75, 25, 100, 50)  # pushed back in
    for bad in ({"x": "abc"}, {"s": 0}, {"y": 2}, {"x": float("nan")}):
        with pytest.raises(avatars.Refused) as e:
            avatars.Crop.of(**bad)
        assert e.value.error == "bad_crop"


@pytest.mark.parametrize(
    "data, error",
    [
        (b"<html><script>alert(1)</script></html>", "not_a_picture"),
        (b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', "not_a_picture"),
        (_png_claiming(20000, 20000), "too_many_pixels"),
        (_jpeg()[:200], "not_a_picture"),  # cut off
    ],
    ids=["html", "svg", "bomb", "truncated"],
)
def test_what_is_not_a_safe_picture_is_refused(data, error):
    with pytest.raises(avatars.Refused) as e:
        avatars.make_pictures(data)
    assert e.value.error == error


def test_files_are_named_by_a_plain_account_id_only():
    with pytest.raises(avatars.Refused):
        avatars.save("../users", _jpeg())
    assert avatars.picture_file("../x") is None and avatars.preset_of("a/b") == ""


def test_every_ready_made_picture_is_a_round_svg_with_no_script():
    assert len(avatar_presets.PRESETS) >= 12
    for name, svg in avatar_presets.PRESETS.items():
        assert svg.startswith("<svg") and "<script" not in svg and "href=" not in svg.replace("url(#c)", ""), name
    assert avatar_presets.svg_of("nope") is None


def test_the_colours_offered_are_the_ones_the_account_takes():
    from typing import get_args

    from backend.api.auth import MyPreferences

    allowed = get_args(get_args(MyPreferences.model_fields["avatar_color"].annotation)[0])
    assert tuple(allowed) == avatars.COLORS


# --- the API ---------------------------------------------------------------------------------------


def test_a_person_uploads_a_picture_and_anyone_signed_in_sees_it(client):
    headers = _login(client, "av_ana")
    r = client.post(
        "/api/auth/me/avatar?x=0&y=0&s=1", content=_jpeg(gps=True), headers={**headers, "Content-Type": "image/jpeg"}
    )
    assert r.status_code == 200, r.text
    url = r.json()["avatar_url"]
    me = client.get("/api/auth/me", headers=headers).json()
    assert me["avatar_url"] == url and url.startswith(f"/api/auth/avatar/{me['id']}?v=")
    stored = os.path.join(config.DATA_DIR, "avatars", f"{me['id']}-256.webp")
    assert os.path.isfile(stored)  # in the data folder, named by the account

    other = _login(client, "av_ben")
    pic = client.get(url, headers=other)
    assert pic.status_code == 200 and pic.headers["content-type"] == "image/webp"
    assert "private" in pic.headers["cache-control"] and pic.headers["etag"]
    assert b"Camera Maker" not in pic.content
    again = client.get(url, headers={**other, "If-None-Match": pic.headers["etag"]})
    assert again.status_code == 304 and not again.content
    small = client.get(url + "&size=64", headers=other)
    assert Image.open(io.BytesIO(small.content)).size == (64, 64)


def test_no_picture_before_sign_in_and_none_on_the_sign_in_page(client):
    headers = _login(client, "av_cat")
    client.post("/api/auth/me/avatar", content=_jpeg(), headers={**headers, "Content-Type": "image/jpeg"})
    me = client.get("/api/auth/me", headers=headers).json()
    client.cookies.clear()  # the sign-in left its cookie in the test client
    assert client.get(f"/api/auth/avatar/{me['id']}").status_code == 401
    from backend.services import login_chooser

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(login_chooser, "on", lambda: True)
        listed = client.get("/api/auth/users-list").json()
    assert listed and all(u["avatar_url"] == "" for u in listed)


def test_a_ready_made_picture_replaces_an_upload_and_remove_goes_back_to_the_initial(client):
    headers = _login(client, "av_dee", role_id="kid")  # kids change their picture too
    client.post("/api/auth/me/avatar", content=_jpeg(), headers={**headers, "Content-Type": "image/jpeg"})
    r = client.post("/api/auth/me/avatar", json={"preset": "owl"}, headers=headers)
    assert r.status_code == 200 and r.json()["preset"] == "owl"
    me = client.get("/api/auth/me", headers=headers).json()
    assert not os.path.exists(os.path.join(config.DATA_DIR, "avatars", f"{me['id']}-256.webp"))
    pic = client.get(me["avatar_url"], headers=headers)
    assert pic.headers["content-type"].startswith("image/svg+xml") and b"<svg" in pic.content
    assert "sandbox" in pic.headers["content-security-policy"]
    assert (
        client.post("/api/auth/me/avatar", json={"preset": "../etc"}, headers=headers).json()["error"]
        == "unknown_preset"
    )
    gone = client.delete("/api/auth/me/avatar", headers=headers)
    assert gone.status_code == 200 and gone.json()["avatar_url"] == ""
    assert client.get("/api/auth/me", headers=headers).json()["avatar_url"] == ""
    assert client.get(f"/api/auth/avatar/{me['id']}", headers=headers).status_code == 404


def test_guests_and_api_tokens_change_no_picture(client, auth_headers):
    guest = _login(client, "av_gus", role_id="guest")
    r = client.post("/api/auth/me/avatar", json={"preset": "fox"}, headers=guest)
    assert r.status_code == 403 and r.json()["error"] == "guest"
    assert client.delete("/api/auth/me/avatar", headers=guest).status_code == 403
    tok = client.post("/api/tokens", json={"name": "t", "scopes": ["*"]}, headers=auth_headers)
    assert tok.status_code == 200, tok.text
    bearer = {"Authorization": f"Bearer {tok.json()['token']}"}
    r = client.post("/api/auth/me/avatar", json={"preset": "fox"}, headers=bearer)
    assert r.status_code == 403 and r.json()["error"] == "session_required"


def test_a_picture_up_to_its_own_limit_gets_past_the_body_limit(client, monkeypatch):
    """Trial 41: a 16.5 MB picture passed the dialog's 20 MB check and was then refused by the default 16 MB body
    limit as payload_too_large, with words about File Explorer."""
    from backend.auth import body_limit_for

    assert body_limit_for("/api/auth/me/avatar") == avatars.MAX_UPLOAD_BYTES + 64 * 1024
    assert body_limit_for("/api/v1/auth/me/avatar") == avatars.MAX_UPLOAD_BYTES + 64 * 1024
    assert body_limit_for("/api/auth/me/profile") == config.MAX_BODY_BYTES
    monkeypatch.setattr(config, "MAX_BODY_BYTES", 1024)  # a small default makes the same case cheap to send
    headers = {**_login(client, "av_big"), "Content-Type": "image/png"}
    r = client.post("/api/auth/me/avatar", content=b"MZ" + b"\0" * 4096, headers=headers)
    assert r.status_code == 415 and r.json()["error"] == "not_a_picture"  # the route read it: not cut off at 1 KB
    r = client.put("/api/auth/me/profile", content=b"{" + b" " * 4096 + b"}", headers=headers)
    assert r.status_code == 413  # other routes keep the default


def test_uploads_that_are_not_pictures_or_too_large_are_refused(client, monkeypatch):
    headers = {**_login(client, "av_eve"), "Content-Type": "image/png"}
    r = client.post("/api/auth/me/avatar", content=b"MZ\x90\x00 not a picture", headers=headers)
    assert r.status_code == 415 and r.json()["error"] == "not_a_picture"
    r = client.post("/api/auth/me/avatar", content=_png_claiming(30000, 30000), headers=headers)
    assert r.status_code == 413 and r.json()["error"] == "too_many_pixels"
    monkeypatch.setattr(avatars, "MAX_UPLOAD_BYTES", 100)
    r = client.post("/api/auth/me/avatar", content=_jpeg(), headers=headers)
    assert r.status_code == 413 and r.json()["error"] == "too_large"
    r = client.post("/api/auth/me/avatar?s=7", content=b"x", headers=headers)
    assert r.status_code == 422 or r.json()["error"] == "bad_crop"
    assert (
        client.post(
            "/api/auth/me/avatar", content=b"{", headers={**headers, "Content-Type": "application/json"}
        ).status_code
        == 400
    )


@pytest.fixture
def pool(tmp_path, monkeypatch):
    root = tmp_path / "pool"
    for d in ("homes/av_fay", "homes/av_gil", "photos"):
        (root / d).mkdir(parents=True)
    (root / "homes" / "av_fay" / "me.jpg").write_bytes(_jpeg(gps=True))
    (root / "homes" / "av_gil" / "secret.jpg").write_bytes(_jpeg())
    (root / "photos" / "family.jpg").write_bytes(_jpeg())
    (root / "homes" / "av_fay" / "notes.txt").write_text("hello")
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(root)])
    monkeypatch.setattr(places, "homes_root", lambda: str(root / "homes"))
    return root


def test_a_photo_of_their_own_becomes_their_picture(client, pool):
    headers = _login(client, "av_fay")
    r = client.post(
        "/api/auth/me/avatar?s=0.5", json={"photo_path": str(pool / "homes" / "av_fay" / "me.jpg")}, headers=headers
    )
    assert r.status_code == 200, r.text
    me = client.get("/api/auth/me", headers=headers).json()
    pic = client.get(me["avatar_url"], headers=headers)
    assert pic.status_code == 200 and b"Camera Maker" not in pic.content


def test_a_photo_in_another_persons_private_folder_is_never_read(client, pool, auth_headers, monkeypatch):
    fay = _login(client, "av_fay")
    _login(client, "av_gil")
    other = str(pool / "homes" / "av_gil" / "secret.jpg")
    r = client.post("/api/auth/me/avatar", json={"photo_path": other}, headers=fay)
    assert r.status_code == 403 and r.json()["error"] == "no_access"
    # a link in their own folder to someone else's photo leads nowhere either
    link = pool / "homes" / "av_fay" / "link.jpg"
    os.symlink(other, link)
    assert client.post("/api/auth/me/avatar", json={"photo_path": str(link)}, headers=fay).status_code == 403
    # an administrator who opened that private folder in Files still can't take a picture from it
    from backend.services import private_pass

    monkeypatch.setattr(private_pass, "shut_to", lambda *a, **k: None)
    r = client.post("/api/auth/me/avatar", json={"photo_path": other}, headers=auth_headers)
    assert r.status_code == 403 and r.json()["error"] == "no_access"
    # a shared photo is fine for them; a text file or a path outside the folders is not a photo
    assert (
        client.post(
            "/api/auth/me/avatar", json={"photo_path": str(pool / "photos" / "family.jpg")}, headers=auth_headers
        ).status_code
        == 200
    )
    r = client.post(
        "/api/auth/me/avatar", json={"photo_path": str(pool / "homes" / "av_fay" / "notes.txt")}, headers=fay
    )
    assert r.json()["error"] == "not_a_picture"
    r = client.post("/api/auth/me/avatar", json={"photo_path": "/etc/passwd.jpg"}, headers=auth_headers)
    assert r.status_code in (403, 404) and r.json()["error"] == "no_access"


def test_an_admin_resets_a_kids_picture_only(client, auth_headers):
    kid = _login(client, "av_kim", role_id="kid")
    client.post("/api/auth/me/avatar", json={"preset": "cat"}, headers=kid)
    kid_id = client.get("/api/auth/me", headers=kid).json()["id"]
    adult = _login(client, "av_lee")
    adult_id = client.get("/api/auth/me", headers=adult).json()["id"]
    assert client.delete(f"/api/users/{adult_id}/avatar", headers=auth_headers).json()["error"] == "not_a_kid"
    assert client.delete(f"/api/users/{kid_id}/avatar", headers=adult).status_code == 403  # not an admin
    r = client.delete(f"/api/users/{kid_id}/avatar", headers=auth_headers)
    assert r.status_code == 200
    assert client.get("/api/auth/me", headers=kid).json()["avatar_url"] == ""
    assert avatars.preset_of(kid_id) == ""
    assert client.delete("/api/users/nobody-here/avatar", headers=auth_headers).status_code == 404


def test_deleting_a_person_removes_their_picture(client, auth_headers):
    headers = _login(client, "av_max")
    client.post("/api/auth/me/avatar", content=_jpeg(), headers={**headers, "Content-Type": "image/jpeg"})
    uid = client.get("/api/auth/me", headers=headers).json()["id"]
    assert avatars.picture_file(uid)
    r = client.delete(f"/api/users/{uid}", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert avatars.picture_file(uid) is None and avatars.version(uid) is None


def test_the_initial_colour_is_kept_and_checked(client):
    headers = _login(client, "av_nia")
    r = client.put("/api/auth/me/preferences", json={"avatar_color": "violet"}, headers=headers)
    assert r.status_code == 200
    assert client.get("/api/auth/me", headers=headers).json()["avatar_color"] == "violet"
    assert client.put("/api/auth/me/preferences", json={"avatar_color": "#ff0000"}, headers=headers).status_code == 422
    from backend.users_db import list_users

    assert {u["username"]: u["avatar_color"] for u in list_users()}["av_nia"] == "violet"


def test_a_guest_keeps_the_colour_it_was_given_but_a_kid_picks_one(client):
    guest = _login(client, "av_gwen", role_id="guest")
    r = client.put("/api/auth/me/preferences", json={"avatar_color": "teal"}, headers=guest)
    assert r.status_code == 403 and r.json()["error"] == "guest"
    assert client.put("/api/auth/me/preferences", json={"timezone": "auto"}, headers=guest).status_code == 200
    kid = _login(client, "av_kip", role_id="kid")
    assert client.put("/api/auth/me/preferences", json={"avatar_color": "gold"}, headers=kid).status_code == 200


def test_a_broken_preferences_row_does_not_break_the_people_list():
    from backend.users_db import delete_user, list_users

    uid = create_user("av_odd", "Odd", PASSWORD)["id"]
    try:
        with users_db_session(None) as conn:
            conn.execute("UPDATE users SET preferences_json = 'not json' WHERE username = 'av_odd'")
        assert {u["username"]: u["avatar_color"] for u in list_users()}["av_odd"] == ""
    finally:  # other test files in this process read every person's settings
        with users_db_session(None) as conn:
            conn.execute("UPDATE users SET preferences_json = '{}' WHERE username = 'av_odd'")
        delete_user(uid)
    assert get_user_by_username("av_odd") is None


def test_a_locked_session_sees_only_its_own_picture(client):
    from backend import session_lock

    sess = {"locked": True, "user_id": "u-1"}
    assert not session_lock.refused("GET", "/api/v1/auth/avatar/u-1", sess)
    assert session_lock.refused("GET", "/api/auth/avatar/u-2", sess)
    assert session_lock.refused("DELETE", "/api/auth/avatar/u-1", sess)
    assert session_lock.refused("GET", "/api/auth/avatar/", {"locked": True})
