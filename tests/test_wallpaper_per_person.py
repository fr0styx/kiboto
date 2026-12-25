"""Each person picks their own wallpaper (3 Dec): the choice follows their account, their own pictures
are theirs alone, and the admin's household choice is the default for anyone who has not picked."""

import base64
import io
import os

import pytest
from PIL import Image

import backend.config as config
from backend.services import desktop_prefs, wallpaper_choice
from backend.users_db import create_user, get_user_by_username

PASSWORD = "GoodPass123!"


def _png(colour=(10, 200, 120)) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), colour).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _sign_in(client, name: str, role: str = "share_user") -> dict[str, str]:
    if not get_user_by_username(name):
        create_user(name, name.title(), PASSWORD, role_id=role)
    r = client.post("/api/auth/login", json={"username": name, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _choose(client, headers, choice):
    r = client.put("/api/auth/me/preferences", json={"desktop": {wallpaper_choice.CHOICE_KEY: choice}}, headers=headers)
    assert r.status_code == 200, r.text


def _upload(client, headers, name="pic.png", **extra):
    return client.post("/api/wallpapers/upload", headers=headers, json={"image": _png(), "filename": name, **extra})


@pytest.fixture
def household(client, auth_headers):
    """A shared picture the admin made the household default."""
    r = _upload(client, auth_headers, "home.png")
    assert r.status_code == 200, r.text
    name = r.json()["filename"]
    assert r.json()["own"] is False  # an admin's upload goes to the shared set by default
    assert client.post("/api/wallpapers/select", json={"filename": name}, headers=auth_headers).status_code == 200
    yield name
    client.post("/api/wallpapers/select", json={"filename": None}, headers=auth_headers)
    client.delete(f"/api/wallpapers/{name}", headers=auth_headers)


# ---- the stored choice -------------------------------------------------------------------------


def test_parse_reads_each_kind_and_anything_else_is_the_default():
    assert wallpaper_choice.parse(None) == ("default", None)
    assert wallpaper_choice.parse("") == ("default", None)
    assert wallpaper_choice.parse("none") == ("none", None)
    assert wallpaper_choice.parse("shared:a.png") == ("shared", "a.png")
    assert wallpaper_choice.parse("mine:b.jpg") == ("mine", "b.jpg")
    assert wallpaper_choice.parse("mine:") == ("default", None)
    assert wallpaper_choice.parse("theirs:x.png") == ("default", None)
    assert wallpaper_choice.parse(42) == ("default", None)


def test_choice_of_reads_the_desktop_settings():
    assert wallpaper_choice.choice_of(None) is None
    assert wallpaper_choice.choice_of({"preferences": {"desktop": {"kiboto_wallpaper_choice": "none"}}}) == "none"
    assert wallpaper_choice.choice_of({"preferences": {"desktop": {"kiboto_wallpaper_choice": ""}}}) is None
    assert wallpaper_choice.choice_of({"preferences": {"desktop": "x"}}) is None


def test_the_choice_is_a_desktop_setting():
    assert wallpaper_choice.CHOICE_KEY in desktop_prefs.DESKTOP_KEYS


def test_person_dir_refuses_odd_ids_and_links(tmp_path):
    assert wallpaper_choice.person_dir("../etc", str(tmp_path)) is None
    assert wallpaper_choice.person_dir("", str(tmp_path)) is None
    assert wallpaper_choice.person_dir("a/b", str(tmp_path)) is None
    ok = wallpaper_choice.person_dir("user-1", str(tmp_path))
    assert ok == os.path.join(str(tmp_path), ".people", "user-1")
    (tmp_path / ".people").mkdir()
    (tmp_path / "elsewhere").mkdir()
    os.symlink(tmp_path / "elsewhere", tmp_path / ".people" / "user-2")
    assert wallpaper_choice.person_dir("user-2", str(tmp_path)) is None


def test_forget_person_removes_the_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "WALLPAPERS_DIR", str(tmp_path))
    assert wallpaper_choice.forget_person("user-9") is False
    folder = tmp_path / ".people" / "user-9"
    folder.mkdir(parents=True)
    (folder / "a.png").write_bytes(b"x")
    assert wallpaper_choice.forget_person("user-9") is True
    assert not folder.exists()


def test_forget_person_says_when_it_could_not(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "WALLPAPERS_DIR", str(tmp_path))
    (tmp_path / ".people" / "user-8").mkdir(parents=True)

    def refuse(*a, **k):
        raise OSError("busy")

    monkeypatch.setattr(wallpaper_choice.shutil, "rmtree", refuse)
    assert wallpaper_choice.forget_person("user-8") is False


# ---- nobody's look changes on update -----------------------------------------------------------


def test_everyone_starts_on_the_household_default(client, household):
    headers = _sign_in(client, "wp_ann")
    # someone who already kept desktop settings before the update
    r = client.put("/api/auth/me/preferences", json={"desktop": {"kiboto_dock_size": "large"}}, headers=headers)
    assert r.status_code == 200
    body = client.get("/api/wallpapers", headers=headers).json()
    assert body["choice"] is None
    assert body["household"] == body["active"] == household
    assert household in body["files"]
    url = client.get("/api/wallpaper_url", headers=headers).json()["url"]
    assert url.startswith(f"/api/wallpapers/download/{household}?v=")


# ---- a person's own choice ---------------------------------------------------------------------


def test_a_person_picks_their_own_and_goes_back_to_the_default(client, auth_headers, household):
    other = _upload(client, auth_headers, "lake.png").json()["filename"]
    headers = _sign_in(client, "wp_ben")
    _choose(client, headers, f"shared:{other}")
    assert (
        client.get("/api/wallpaper_url", headers=headers)
        .json()["url"]
        .startswith(f"/api/wallpapers/download/{other}?v=")
    )
    # the admin's own desktop still shows the household default
    assert f"/download/{household}?" in client.get("/api/wallpaper_url", headers=auth_headers).json()["url"]
    _choose(client, headers, "none")
    assert client.get("/api/wallpaper_url", headers=headers).json()["url"] is None
    _choose(client, headers, None)  # "Use the household default"
    assert f"/download/{household}?" in client.get("/api/wallpaper_url", headers=headers).json()["url"]
    client.delete(f"/api/wallpapers/{other}", headers=auth_headers)


def test_a_choice_whose_picture_is_gone_shows_the_default(client, household):
    headers = _sign_in(client, "wp_cat")
    _choose(client, headers, "shared:gone.png")
    assert f"/download/{household}?" in client.get("/api/wallpaper_url", headers=headers).json()["url"]
    _choose(client, headers, "mine:gone.png")
    assert f"/download/{household}?" in client.get("/api/wallpaper_url", headers=headers).json()["url"]


def test_renaming_a_shared_picture_keeps_everyones_choice_of_it(client, auth_headers, household):
    lake = _upload(client, auth_headers, "lake.png").json()["filename"]
    headers = _sign_in(client, "wp_eve")
    _choose(client, headers, f"shared:{lake}")
    for new in ("pond", "mere"):  # renamed twice: the first name still finds it
        r = client.post(
            "/api/wallpapers/rename",
            json={"old_name": lake if new == "pond" else "pond.png", "new_name": new},
            headers=auth_headers,
        )
        assert r.status_code == 200 and r.json()["new_name"] == f"{new}.png"
        url = client.get("/api/wallpaper_url", headers=headers).json()["url"]
        assert url.startswith(f"/api/wallpapers/download/{new}.png?v=")
        assert client.get("/api/wallpapers", headers=headers).json()["choice"] == f"shared:{new}.png"
    r = client.post("/api/wallpapers/rename", json={"old_name": household, "new_name": "hearth"}, headers=auth_headers)
    assert client.get("/api/wallpapers", headers=auth_headers).json()["household"] == "hearth.png"
    # a new picture that takes the old name is that one, not the renamed picture
    assert _upload(client, auth_headers, lake).json()["filename"] == lake
    assert (
        client.get("/api/wallpaper_url", headers=headers)
        .json()["url"]
        .startswith(f"/api/wallpapers/download/{lake}?v=")
    )
    client.post("/api/wallpapers/rename", json={"old_name": "hearth.png", "new_name": household}, headers=auth_headers)
    for name in (lake, "mere.png"):
        client.delete(f"/api/wallpapers/{name}", headers=auth_headers)


def test_with_no_household_default_and_no_choice_there_is_no_picture(client):
    headers = _sign_in(client, "wp_dan")
    assert client.get("/api/wallpaper_url", headers=headers).json()["url"] is None


# ---- a person's own pictures -------------------------------------------------------------------


def test_own_uploads_are_private_to_their_owner(client, auth_headers):
    eve = _sign_in(client, "wp_eve")
    fay = _sign_in(client, "wp_fay")
    r = _upload(client, eve, "My Cat!.png")
    assert r.status_code == 200, r.text
    name = r.json()["filename"]
    assert r.json()["own"] is True and r.json()["url"] == f"/api/wallpapers/mine/{name}"
    eve_id = get_user_by_username("wp_eve")["id"]
    assert os.path.isfile(os.path.join(config.WALLPAPERS_DIR, ".people", eve_id, name))

    listed = client.get("/api/wallpapers", headers=eve).json()
    assert listed["mine"] == [name] and name not in listed["files"]
    assert listed["mine_version"]
    assert listed["can_upload"] is True and listed["can_manage"] is False
    got = client.get(f"/api/wallpapers/mine/{name}", headers=eve)
    assert got.status_code == 200 and got.headers["cache-control"].startswith("private")
    assert client.get(f"/api/wallpapers/mine/thumb/{name}", headers=eve).status_code == 200

    # nobody else lists or opens it: not another person, not the admin, not the public route
    assert client.get("/api/wallpapers", headers=fay).json()["mine"] == []
    assert client.get(f"/api/wallpapers/mine/{name}", headers=fay).status_code == 404
    assert client.get(f"/api/wallpapers/mine/thumb/{name}", headers=fay).status_code == 404
    assert client.get(f"/api/wallpapers/mine/{name}", headers=auth_headers).status_code == 404
    assert client.get(f"/api/wallpapers/download/{name}").status_code == 404
    assert client.get("/api/wallpapers/download/..%2F.people").status_code == 404

    _choose(client, eve, f"mine:{name}")
    assert client.get("/api/wallpaper_url", headers=eve).json()["url"].startswith(f"/api/wallpapers/mine/{name}?v=")
    # the same choice stored for someone else points at nothing of theirs
    _choose(client, fay, f"mine:{name}")
    assert client.get("/api/wallpaper_url", headers=fay).json()["url"] is None


def test_a_person_renames_and_deletes_only_their_own(client, auth_headers):
    gus = _sign_in(client, "wp_gus")
    shared = _upload(client, auth_headers, "sky.png").json()["filename"]
    mine = _upload(client, gus, "dog.png").json()["filename"]

    r = client.post("/api/wallpapers/rename", json={"old_name": mine, "new_name": "rex", "own": True}, headers=gus)
    assert r.status_code == 200 and r.json()["new_name"] == "rex.png"
    assert client.get("/api/wallpapers", headers=gus).json()["mine"] == ["rex.png"]

    # the shared set is the admins': no rename, no delete, no upload to it, no household default
    r = client.post("/api/wallpapers/rename", json={"old_name": shared, "new_name": "x"}, headers=gus)
    assert r.status_code == 403
    assert client.delete(f"/api/wallpapers/{shared}", headers=gus).status_code == 403
    assert _upload(client, gus, "x.png", own=False).status_code == 403
    assert client.post("/api/wallpapers/select", json={"filename": shared}, headers=gus).status_code == 403
    assert shared in client.get("/api/wallpapers", headers=gus).json()["files"]

    assert client.delete("/api/wallpapers/rex.png?own=true", headers=gus).status_code == 200
    assert client.get("/api/wallpapers", headers=gus).json()["mine"] == []
    client.delete(f"/api/wallpapers/{shared}", headers=auth_headers)


def test_an_admin_keeps_own_pictures_too(client, auth_headers, household):
    r = _upload(client, auth_headers, "mine.png", own=True)
    assert r.status_code == 200 and r.json()["own"] is True
    name = r.json()["filename"]
    body = client.get("/api/wallpapers", headers=auth_headers).json()
    assert name in body["mine"] and name not in body["files"]
    assert body["can_manage"] is True and body["household"] == household
    # adding a picture never changes the household default
    assert client.get("/api/wallpapers", headers=auth_headers).json()["active"] == household
    assert client.delete(f"/api/wallpapers/{name}?own=true", headers=auth_headers).status_code == 200


def test_a_guest_picks_but_does_not_upload(client, household):
    guest = _sign_in(client, "wp_hal", role="guest")
    body = client.get("/api/wallpapers", headers=guest).json()
    assert body["can_upload"] is False and household in body["files"]
    assert _upload(client, guest).status_code == 403
    _choose(client, guest, "none")  # a desktop setting like the others
    assert client.get("/api/wallpaper_url", headers=guest).json()["url"] is None


def test_a_kid_keeps_own_pictures(client):
    kid = _sign_in(client, "wp_ida", role="kid")
    r = _upload(client, kid, "rocket.png")
    assert r.status_code == 200 and r.json()["own"] is True
    assert client.get("/api/wallpapers", headers=kid).json()["mine"] == [r.json()["filename"]]


def test_own_pictures_have_a_limit(client, monkeypatch):
    monkeypatch.setattr(wallpaper_choice, "MAX_OWN", 2)
    jo = _sign_in(client, "wp_jo")
    assert _upload(client, jo, "a.png").status_code == 200
    assert _upload(client, jo, "a.png").json()["filename"] == "a_1.png"  # a free name, made at once
    r = _upload(client, jo, "c.png")
    assert r.status_code == 409 and "2 pictures" in r.json()["detail"]


def test_own_uploads_keep_the_existing_checks(client, monkeypatch):
    import backend.api.wallpapers as wp

    kim = _sign_in(client, "wp_kim")
    html = "data:image/png;base64," + base64.b64encode(b"<html></html>").decode()
    assert _upload(client, kim, "x.png").status_code == 200
    r = client.post("/api/wallpapers/upload", headers=kim, json={"image": html, "filename": "x.png"})
    assert r.status_code == 415
    assert client.post("/api/wallpapers/upload", headers=kim, json={"filename": "x.png"}).status_code == 400
    assert client.post("/api/wallpapers/upload", headers=kim, json={"image": "abc", "own": True}).status_code == 400
    monkeypatch.setattr(wp, "MAX_WALLPAPER_BYTES", 10)
    assert _upload(client, kim).status_code == 413


def test_an_api_token_has_no_own_pictures(client, auth_headers):
    r = client.post("/api/tokens", json={"name": "wp-tok", "scopes": ["*"]}, headers=auth_headers)
    if r.status_code not in (200, 201):
        pytest.skip(f"token route answered {r.status_code}")
    body = r.json()
    tok = body.get("token") or body.get("raw_token") or (body.get("data") or {}).get("token")
    assert tok, body
    headers = {"Authorization": f"Bearer {tok}"}
    listed = client.get("/api/wallpapers", headers=headers).json()
    assert listed["mine"] == [] and listed["choice"] is None and listed["can_upload"] is False
    assert _upload(client, headers, own=True).status_code == 400


def test_deleting_the_account_removes_their_pictures(client, auth_headers):
    lou = _sign_in(client, "wp_lou")
    assert _upload(client, lou).status_code == 200
    uid = get_user_by_username("wp_lou")["id"]
    folder = os.path.join(config.WALLPAPERS_DIR, ".people", uid)
    assert os.path.isdir(folder)
    from backend.auth import AuthenticatedPrincipal
    from backend.confirmations import issue

    admin = AuthenticatedPrincipal(user_id="admin-00000000-0000-0000-0000-000000000001", scopes=["*"])
    headers = dict(auth_headers)
    try:
        headers["X-Confirm-Token"] = issue(admin, "user.delete", uid)
    except ValueError:
        pass
    r = client.delete(f"/api/users/{uid}", headers=headers)
    if r.status_code != 200:
        pytest.skip(f"account delete needs another confirmation here: {r.status_code} {r.text[:120]}")
    assert not os.path.exists(folder)


# ---- FM-11: own pictures go into settings backups, with a size cap per person -----------------


def test_own_pictures_have_a_size_cap_checked_at_upload(client, monkeypatch):
    lou = _sign_in(client, "wp_lou")
    first = _upload(client, lou, "a.png")
    assert first.status_code == 200
    used = os.path.getsize(os.path.join(wallpaper_choice.person_dir(_user_id("wp_lou")), first.json()["filename"]))
    monkeypatch.setattr(wallpaper_choice, "MAX_OWN_BYTES", used * 2 + 10)
    assert _upload(client, lou, "b.png").status_code == 200  # two fit
    r = _upload(client, lou, "c.png")  # a third would pass the cap
    assert r.status_code == 409 and "MB together" in r.json()["detail"]
    assert "srv.wallpaper_own_bytes" in r.text and r.json()["text"]["params"] == {"mb": 0}  # said in each language
    assert len(client.get("/api/wallpapers", headers=lou).json()["mine"]) == 2


def test_the_cap_is_fifty_megabytes():
    assert wallpaper_choice.MAX_OWN_BYTES == 50 * 1024 * 1024


def test_the_shared_set_has_no_per_person_cap(client, auth_headers, monkeypatch):
    monkeypatch.setattr(wallpaper_choice, "MAX_OWN_BYTES", 1)
    r = _upload(client, auth_headers, "everyone.png", own=False)
    assert r.status_code == 200 and r.json()["own"] is False
    client.delete(f"/api/wallpapers/{r.json()['filename']}", headers=auth_headers)


def _user_id(name: str) -> str:
    return str(get_user_by_username(name)["id"])


def test_own_pictures_are_backed_up_and_restored_whatever_their_kind(tmp_path, monkeypatch):
    from backend.services import backup_engine

    src = tmp_path / "src"
    person = src / "wallpapers" / ".people" / "u1"
    (person / ".cache").mkdir(parents=True)
    for name in ("a.jpg", "b.png", "c.jpeg", "d.webp", "e.gif"):
        (person / name).write_bytes(b"picture " + name.encode())
    (person / ".cache" / "a.jpg.webp").write_bytes(b"resized")
    (person / "notes.txt").write_text("not a picture")
    (src / "wallpapers" / ".cache").mkdir()
    (src / "wallpapers" / ".cache" / "thumb_x.png.webp").write_bytes(b"resized")
    (src / "photo_undo").mkdir()
    (src / "photo_undo" / "tok.bin").write_bytes(b"an original photo")
    (src / "settings.json").write_text("{}")
    monkeypatch.setattr(backup_engine, "DATA_DIR", str(src))
    buf = backup_engine.generate_backup_zip_stream()
    import zipfile

    names = sorted(zipfile.ZipFile(buf).namelist())
    people = [n for n in names if n.startswith("wallpapers/")]
    assert people == [f"wallpapers/.people/u1/{n}" for n in ("a.jpg", "b.png", "c.jpeg", "d.webp", "e.gif")]
    assert not [n for n in names if n.startswith("photo_undo")]
    buf.seek(0)
    dst = tmp_path / "dst"
    dst.mkdir()
    monkeypatch.setattr(backup_engine, "DATA_DIR", str(dst))
    backup_engine.restore_backup_archive(buf, snapshot=False)
    assert (dst / "wallpapers" / ".people" / "u1" / "a.jpg").read_bytes() == b"picture a.jpg"


def test_one_backup_takes_own_pictures_only_up_to_its_budget(tmp_path, monkeypatch, caplog):
    from backend.services import backup_engine

    src = tmp_path / "src"
    for uid in ("u1", "u2", "u3"):
        folder = src / "wallpapers" / ".people" / uid
        folder.mkdir(parents=True)
        (folder / "big.jpg").write_bytes(b"x" * 100)
    (src / "settings.json").write_text("{}")
    monkeypatch.setattr(backup_engine, "DATA_DIR", str(src))
    monkeypatch.setattr(backup_engine, "OWN_WALLPAPERS_MAX_BYTES", 250)
    import zipfile

    with caplog.at_level("WARNING"):
        names = zipfile.ZipFile(backup_engine.generate_backup_zip_stream()).namelist()
    assert len([n for n in names if n.startswith("wallpapers/")]) == 2 and "settings.json" in names
    assert "did not fit" in caplog.text
    monkeypatch.setattr(backup_engine, "OWN_WALLPAPERS_MAX_BYTES", 10_000)
    monkeypatch.setattr(backup_engine, "OWN_WALLPAPERS_MAX_FILES", 1)
    names = zipfile.ZipFile(backup_engine.generate_backup_zip_stream()).namelist()
    assert len([n for n in names if n.startswith("wallpapers/")]) == 1


def test_the_rules_of_what_goes_in(monkeypatch):
    from backend.services import backup_engine as be

    j = os.path.join
    assert be._wanted(j("wallpapers", ".people", "u1", "a.jpg"), 10)
    assert not be._wanted(j("wallpapers", ".people", "u1", ".cache", "a.jpg.webp"), 10)
    assert not be._wanted(j("wallpapers", ".people", "u1", ".hidden.png"), 10)
    assert not be._wanted(j("wallpapers", ".people", "u1", "x.tmp"), 10)
    assert not be._wanted(j("wallpapers", ".people", "stray.jpg"), 10)
    assert not be._wanted(j("wallpapers", ".cache", "thumb_a.png.webp"), 10)
    assert not be._wanted(j("photo_undo", "index.json"), 10)
    assert be._wanted("settings.json", 10)
    budget = be._OwnWallpaperBudget()
    assert budget.take("settings.json", 10**12)  # anything else is never counted


def test_builtin_preset_wallpapers_parse_and_resolve(client, auth_headers):
    from pathlib import Path

    assert len(wallpaper_choice.BUILTIN_PRESET_IDS) == 37
    assert wallpaper_choice.parse("preset:live-nordic-aurora") == ("preset", "live-nordic-aurora")
    assert wallpaper_choice.preset_url("live-alabaster-mist") == "/wallpapers/live-alabaster-mist.webp"
    assert "kiboto_wallpaper_motion" in desktop_prefs.DESKTOP_KEYS
    assert wallpaper_choice.parse("preset:scenic-alpine-lake") == ("preset", "scenic-alpine-lake")
    assert wallpaper_choice.parse("preset:not-a-real-preset") == ("default", None)
    assert wallpaper_choice.preset_url("scenic-alpine-lake") == "/wallpapers/scenic-alpine-lake.webp"
    assert wallpaper_choice.preset_url("not-a-real-preset") is None

    # Every URL resolves offline. Full photos are QHD+ (2560w), and gallery cards use smaller files.
    pub_dir = Path(__file__).resolve().parent.parent / "frontend" / "public" / "wallpapers"
    for pid in wallpaper_choice.BUILTIN_PRESET_IDS:
        url = wallpaper_choice.preset_url(pid)
        assert url
        asset = pub_dir / Path(url).name
        assert asset.is_file(), f"missing preset: {pid}"
        if asset.suffix == ".webp":
            from PIL import Image

            with Image.open(asset) as full, Image.open(pub_dir / "thumbs" / asset.name) as thumb:
                if pid.startswith("scenic-collection-"):
                    assert full.size == (2560, 1600)
                    assert thumb.size in {(320, 200), (240, 150)}
                else:
                    assert full.size == (2560, 1440)
                    assert thumb.size == (320, 180)
                assert not full.getexif()

    alice = _sign_in(client, "preset_alice")

    # Admin selects a built-in preset as the household default
    res = client.post("/api/wallpapers/select", headers=auth_headers, json={"filename": "preset:black-starfield"})
    assert res.status_code == 200, res.text
    assert res.json() == {"success": True, "url": "/wallpapers/black-starfield.webp"}
    listed = client.get("/api/wallpapers", headers=auth_headers).json()
    assert listed["active"] == "preset:black-starfield"
    assert listed["version"] is None
    assert client.get("/api/wallpaper_url", headers=alice).json() == {"url": "/wallpapers/black-starfield.webp"}

    # Person chooses their own built-in preset, overriding the household default
    _choose(client, alice, "preset:neon-cyber-grid")
    assert client.get("/api/wallpaper_url", headers=alice).json() == {"url": "/wallpapers/neon-cyber-grid.svg"}

    # Unknown preset falls back to household default
    _choose(client, alice, "preset:does-not-exist")
    assert client.get("/api/wallpaper_url", headers=alice).json() == {"url": "/wallpapers/black-starfield.webp"}


def test_independent_saves_merge_even_with_the_same_stale_profile(client, monkeypatch):
    from backend.api import auth

    auth_headers = _sign_in(client, "wallpaper_patch")

    # Model two requests authenticated against the same snapshot before either PUT commits.
    original = auth._get_authenticated_user
    snapshots = []

    def same_profile(request):
        if not snapshots:
            snapshots.append(original(request))
        return snapshots[0]

    with monkeypatch.context() as patch:
        patch.setattr(auth, "_get_authenticated_user", same_profile)
        for payload in (
            {"look": {"theme": "fern"}},
            {"kib": {"style": "holo-prism"}},
            {"desktop": {wallpaper_choice.CHOICE_KEY: "preset:scenic-collection-iris"}},
            {"kib": {"buddy": False}},
            {"desktop": {"kiboto_wallpaper_dim": "21"}},
        ):
            assert client.put("/api/auth/me/preferences", json=payload, headers=auth_headers).status_code == 200

    prefs = client.get("/api/auth/me", headers=auth_headers).json()["preferences"]
    assert prefs["look"]["theme"] == "fern"
    assert prefs["kib"]["style"] == "holo-prism"
    assert prefs["kib"]["buddy"] is False
    assert prefs["desktop"][wallpaper_choice.CHOICE_KEY] == "preset:scenic-collection-iris"
    assert prefs["desktop"]["kiboto_wallpaper_dim"] == "21"


def test_changing_kib_outfit_keeps_theme_default_until_a_skin_is_chosen(client):
    auth_headers = _sign_in(client, "wallpaper_outfit")

    def change(**kib):
        res = client.put("/api/auth/me/preferences", json={"kib": kib}, headers=auth_headers)
        assert res.status_code == 200
        return client.get("/api/auth/me", headers=auth_headers).json()["preferences"]["kib"]

    assert "style" not in change(season="halloween")
    assert "style" not in change(buddy=False)
    assert change(style="neo-flat")["style"] == "neo-flat"
    assert change(buddy=True)["style"] == "neo-flat"
