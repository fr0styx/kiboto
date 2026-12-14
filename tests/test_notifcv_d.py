"""A personal bell feed (notifcv-d): each person's bell also lists their own news (a folder shared with
them, files that came in through their upload link), kept 30 days, read per person, by their In the
bell tick, and nobody can read or mark another person's lines."""

import pytest

from backend.services import my_news, notif_prefs, notifications, web_push
from backend.users_db import create_user, get_user_by_username, update_user_profile

PASSWORD = "GoodPass123!"
NOW = 1_797_246_400.0  # 14 Dec 2026, 11:06:40 UTC
TEXT = notifications.alert_text("folder_shared", by="Sam", folder="House projects")


@pytest.fixture
def feed(monkeypatch, tmp_path):
    monkeypatch.setattr(my_news, "FEED_FILE", str(tmp_path / "mine.json"))
    monkeypatch.setattr(notif_prefs, "HELD_FILE", str(tmp_path / "held.json"))
    return tmp_path


@pytest.fixture
def people(feed):
    made = []

    def make(name, role, prefs=None):
        user = get_user_by_username(name) or create_user(name, name.title(), PASSWORD, role_id=role)
        update_user_profile(user["id"], preferences=prefs or {}, status="active")
        made.append(user["id"])
        return get_user_by_username(name)

    yield make
    for uid in made:
        update_user_profile(uid, preferences={}, status="active")


def _login(client, name):
    r = client.post("/api/auth/login", json={"username": name, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _share(who, now=NOW):
    return my_news.add(
        who, "files_shared", "A folder was shared with you", "Sam shared “House projects” with you.", TEXT, now=now
    )


def test_a_line_is_kept_thirty_days_newest_first_and_capped(people, monkeypatch):
    people("nd_ana", "share_user")
    first = _share("nd_ana", NOW - my_news.KEEP_S - 5)
    second = _share("nd_ana", NOW - 60)
    third = my_news.add("nd_ana", "files_upload", "Files received", "A file (10 bytes) arrived in Scans.", now=NOW)
    got = my_news.mine("nd_ana", now=NOW)
    assert [i["id"] for i in got] == [third, second] and first  # the 31-day-old line is gone
    line = got[1]
    assert line["link"] == "files" and line["level"] == "info" and line["read"] is False
    assert line["details"] == {"alert": "files_shared", **TEXT}  # the page writes it in the reader's language
    monkeypatch.setattr(my_news, "PER_PERSON", 3)
    for n in range(4):
        _share("nd_ana", NOW + n)
    assert len(my_news.mine("nd_ana", now=NOW + 5)) == 3


def test_only_files_own_kinds_of_an_active_account_with_the_bell_tick_on(people):
    people(
        "nd_bo", "share_user", {"notif": {"kinds": {"files_upload": {"bell": False, "phone": True, "email": False}}}}
    )
    assert my_news.add("nd_bo", "files_upload", "t", "m", now=NOW) == ""  # its bell tick is off
    assert _share("nd_bo")  # the other kind's is on
    people("nd_cy", "share_user", {"notif": {"apps": {"files": {"bell": False, "phone": True, "email": False}}}})
    assert _share("nd_cy") == ""  # the Files row's tick, for a kind without its own
    assert my_news.add("nd_bo", "backup", "t", "m", now=NOW) == ""  # the household's news is not a personal line
    assert _share("nd_nobody") == "" and _share("") == ""
    people("nd_gone", "share_user")
    update_user_profile(get_user_by_username("nd_gone")["id"], status="disabled")
    assert _share("nd_gone") == ""


def test_a_kid_gets_their_own_news_and_loses_it_with_their_account(people):
    people("nd_den", "kid")
    assert _share("nd_den")
    assert [i["details"]["alert"] for i in my_news.mine("nd_den", now=NOW)] == ["files_shared"]
    update_user_profile(get_user_by_username("nd_den")["id"], status="disabled")
    assert my_news.mine("nd_den", now=NOW) == []  # not theirs to see while the account is off
    assert my_news.forget_person("ND_DEN") is True and my_news.forget_person("nd_den") is False


def test_read_marks_are_each_persons_own(people):
    people("nd_sam", "share_user")
    people("nd_alex", "share_user")
    mine, theirs = _share("nd_sam"), _share("nd_alex")
    assert my_news.mark_read("nd_sam", [theirs], now=NOW) == 0  # another person's line changes nothing
    assert my_news.mark_read("nd_sam", [mine], now=NOW) == 1
    assert my_news.mine("nd_alex", now=NOW)[0]["read"] is False
    _share("nd_sam", NOW + 1)
    assert my_news.mark_read("nd_sam", now=NOW + 2) == 1  # Mark all read: the one left
    assert all(i["read"] for i in my_news.mine("nd_sam", now=NOW + 2))


def test_nobody_reads_or_marks_another_persons_feed_through_the_api(client, people):
    people("nd_sam", "share_user")
    people("nd_alex", "share_user")
    sams, alexs = _share("nd_sam", None), _share("nd_alex", None)
    sam, alex = _login(client, "nd_sam"), _login(client, "nd_alex")
    url = "/api/notifications/notifications/me/news"
    got = client.get(url, headers=sam).json()["items"]
    assert [i["id"] for i in got] == [sams] and got[0]["message"].startswith("Sam shared")
    assert client.get(url + "?username=nd_alex", headers=sam).json()["items"][0]["id"] == sams  # no way to name one
    r = client.post(url + "/read", json={"ids": [alexs]}, headers=sam)
    assert r.status_code == 200 and r.json() == {"changed": 0}
    assert client.get(url, headers=alex).json()["items"][0]["read"] is False
    assert client.post(url + "/read", json={"all": True}, headers=alex).json() == {"changed": 1}
    assert client.get(url, headers=alex).json()["items"][0]["read"] is True
    client.cookies.clear()
    assert client.get(url).status_code == 401


def test_news_about_me_goes_into_my_bell_as_well_as_my_phone(people, monkeypatch, tmp_path):
    monkeypatch.setattr(notifications, "ROUTES_FILE", str(tmp_path / "routes.json"))
    pushed = []
    monkeypatch.setattr(web_push, "notify", lambda t, b, **kw: pushed.append(kw) or {"e": 201})
    people("nd_jo", "share_user")
    assert notifications.tell_about_me("nd_jo", "files_shared", "A folder was shared with you", "M", text=TEXT)
    assert pushed and my_news.mine("nd_jo")[0]["title"] == "A folder was shared with you"

    def broken(*_a, **_kw):
        raise OSError("disk full")

    monkeypatch.setattr(my_news, "add", broken)
    assert notifications.tell_about_me("nd_jo", "files_shared", "T", "M") is True  # the push still goes


def test_deleting_an_account_forgets_its_bell_lines(people):
    from backend.api import auth as auth_api

    people("nd_olga", "share_user")
    _share("nd_olga")
    auth_api._forget_name_grants("nd_olga")
    assert my_news.mine("nd_olga") == []
