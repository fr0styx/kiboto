"""A11-SEC-1: changing a share link (Files › Shared by me) asks the same as making one. A rule
tightened since the link was made ("Who may make links: administrators only", the maker's write
access taken away, the maker now a kid) refuses the change; and a link's end is capped at the
longest end Files offers, when it is made and when it is changed."""

from backend.api.files import share_links
from backend.services import files_settings, share_access
from tests.test_filescv_d_shared_by_me import _login, _make, pool  # noqa: F401  (the fixture)


def _patch(client, token, headers, **body):
    return client.patch(f"/api/fs/share-links/{token}", json=body, headers=headers)


def test_a_link_is_not_lengthened_after_links_became_administrators_only(client, pool):
    name, headers = _login(client)
    home = pool / "homes" / name
    home.mkdir(parents=True)
    (home / "f.txt").write_text("hi")
    token = _make(client, headers, home / "f.txt", expires_hours=1)
    end = made_end(token)
    files_settings.save({"links": {"who": "admins", "allow_no_end": True}})
    made = client.post("/api/fs/share-links", json={"path": str(home / "f.txt"), "expires_hours": 1}, headers=headers)
    assert made.status_code == 403  # a new one is refused ...
    res = _patch(client, token, headers, expires_hours=720)
    assert res.status_code == 403 and res.json()["error"] == "share_link_admins"  # ... and so is the change
    res = _patch(client, token, headers, expires_hours=None, password="Xx-123456")
    assert res.status_code == 403
    assert made_end(token) == end


def made_end(token):
    return share_links._load_share_links()[token]["expires_at"]


def test_a_link_is_not_changed_after_the_makers_write_access_went(client, pool):
    name, headers = _login(client)
    share_access.save_config({"shares": {"Media": {"users": {name: "write"}}}})
    share_access.invalidate()
    token = _make(client, headers, pool / "Media" / "song.txt", expires_hours=1)
    end = made_end(token)
    share_access.save_config({"shares": {"Media": {"users": {name: "read"}}}})
    share_access.invalidate()
    assert _patch(client, token, headers, expires_hours=720).status_code == 403
    assert made_end(token) == end
    # with the household's "everyone who can open a folder" rule, looking is enough, as for a new link
    files_settings.save({"links": {"who": "everyone"}})
    assert _patch(client, token, headers, expires_hours=24).status_code == 200


def test_a_maker_who_is_a_kid_now_changes_nothing(client, pool):
    from backend.users_db import get_user_by_username, update_user_profile

    name, headers = _login(client)
    share_access.save_config({"shares": {"Media": {"users": {name: "write"}}}})
    share_access.invalidate()
    token = _make(client, headers, pool / "Media" / "song.txt", expires_hours=1)
    update_user_profile(get_user_by_username(name)["id"], role_id="kid")
    _, kid = _relogin(client, name)
    res = _patch(client, token, kid, expires_hours=720)
    assert res.status_code == 403 and res.json()["error"] == "share_link_role"


def _relogin(client, name):
    res = client.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"})
    assert res.status_code == 200, res.text
    return name, {"Authorization": f"Bearer {res.json()['token']}"}


def test_a_links_end_is_capped_at_the_longest_end_files_offers(client, pool):
    assert max(files_settings.LINK_DAYS) * 24 == share_links.LINK_MAX_HOURS
    _, headers = _login(client, "storage_admin")
    song = str(pool / "Media" / "song.txt")
    century = 24 * 365 * 100
    res = client.post("/api/fs/share-links", json={"path": song, "expires_hours": century}, headers=headers)
    assert res.status_code == 422
    token = _make(client, headers, song, expires_hours=share_links.LINK_MAX_HOURS)
    assert _patch(client, token, headers, expires_hours=century).status_code == 422
    assert _patch(client, token, headers, expires_hours=share_links.LINK_MAX_HOURS + 1).status_code == 422
    assert _patch(client, token, headers, expires_hours=-5).status_code == 422
    assert _patch(client, token, headers, expires_hours=share_links.LINK_MAX_HOURS).status_code == 200
