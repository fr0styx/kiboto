"""Watch together: what a link reaches, how long it lives, the outside switch, who controls, the page."""

import asyncio
import os
import time

import pytest

from backend.api import watch_together as api
from backend.services import watch_page
from backend.services import watch_together as wt

SAME = {"origin": "http://testserver"}
FUNNEL = {**SAME, "tailscale-funnel-request": "?1"}


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    from backend import config

    wt._SESSIONS.clear()
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(api, "_ip", lambda request: "192.168.1.9")
    seen = []
    monkeypatch.setattr(wt, "audit", lambda event, status="success", **kw: seen.append((event, status, kw)))
    yield seen
    wt._SESSIONS.clear()


@pytest.fixture
def film(tmp_path):
    from tests.media_samples import make_mkv

    pool = os.environ["POOL_PATH"]
    folder = os.path.join(pool, "watch-together-test")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "Film.mkv")
    make_mkv(path, seconds=2.0)
    with open(os.path.join(folder, "Film.de.srt"), "w", encoding="utf-8") as f:
        f.write("1\n00:00:00,500 --> 00:00:01,500\nHallo\n")
    yield path
    for name in os.listdir(folder):
        os.remove(os.path.join(folder, name))
    os.rmdir(folder)


def _start(client, auth_headers, film):
    r = client.post("/api/watch/sessions", json={"path": film}, headers=auth_headers)
    assert r.status_code == 200, r.text
    return r.json()


def _join(client, token, name="Ana", headers=SAME):
    return client.post("/watch/api/join", json={"token": token, "name": name}, headers=headers)


def test_a_session_link_lets_a_guest_watch_that_one_film(client, auth_headers, film, _clean):
    s = _start(client, auth_headers, film)
    assert s["link"].startswith("/watch/#zwt_") and s["outside"] is False and "shared" not in s
    assert [x["label"] for x in s["subs"]][:1] and any(x["language"] == "de" for x in s["subs"])
    client.cookies.clear()
    r = _join(client, s["token"])
    assert r.status_code == 200, r.text
    cookie = r.headers["set-cookie"]
    assert "Path=/watch" in cookie and "HttpOnly" in cookie and "samesite=strict" in cookie.lower()
    assert r.json()["film"] == "Film.mkv" and r.json()["can_control"] is False and "token" not in r.json()
    with open(film, "rb") as f:
        whole = f.read()
    got = client.get("/watch/api/stream", headers={"Range": "bytes=0-99"})
    assert got.status_code == 206 and got.content == whole[:100]
    # the film is fixed by the session: a path in the address is ignored
    other = client.get("/watch/api/stream", params={"path": "/etc/passwd"}, headers={"Range": "bytes=0-9"})
    assert other.content == whole[:10]
    de = next(x["n"] for x in s["subs"] if x["language"] == "de")
    vtt = client.get(f"/watch/api/subs/{de}")
    assert vtt.status_code == 200 and "Hallo" in vtt.text
    assert client.get("/watch/api/subs/99").status_code == 404
    assert ("watch.start", "success") in [(e, st) for e, st, _ in _clean]
    assert ("watch.join", "success") in [(e, st) for e, st, _ in _clean]


def test_a_guest_reaches_nothing_else(client, auth_headers, film):
    s = _start(client, auth_headers, film)
    client.cookies.clear()
    cookie = _join(client, s["token"]).cookies.get(wt.COOKIE)
    client.cookies.clear()
    for headers in ({"Authorization": f"Bearer {s['token']}"}, {"Cookie": f"{wt.COOKIE}={cookie}"}):
        assert client.get("/api/fs/stream", params={"path": film}, headers=headers).status_code == 401
        assert client.get("/api/watch/sessions", headers=headers).status_code == 401
        assert client.get("/api/browse", params={"path": os.path.dirname(film)}, headers=headers).status_code == 401
    # the host's routes refuse a guest, and a guest's routes refuse anyone without the cookie
    assert client.get("/watch/api/state").json()["why"] == "no_cookie"
    assert client.get("/watch/api/stream").status_code == 401


def test_the_outside_switch_is_off_by_default(client, auth_headers, film, _clean):
    s = _start(client, auth_headers, film)
    assert wt.get(s["id"]).outside is False and not wt.outside_on()
    client.cookies.clear()
    r = _join(client, s["token"], headers=FUNNEL)
    assert r.status_code == 403 and r.json()["why"] == "outside"
    assert ("watch.join", "failure") in [(e, st) for e, st, _ in _clean]
    assert _join(client, s["token"]).status_code == 200


def test_letting_people_outside_join_publishes_watch_and_takes_it_off_again(client, auth_headers, film, monkeypatch):
    from backend.services import public_links

    calls = []
    served = {}
    monkeypatch.setattr(public_links, "dns_name", lambda: "nas.tail0.ts.net")
    monkeypatch.setattr(public_links, "funnel_readiness", lambda: {"ready": True})
    monkeypatch.setattr(public_links, "port_state", lambda dns: (dict(served), bool(served), True))

    def fake_ts(args, timeout=8.0):
        calls.append(args)
        if args[-1] == "off":
            served.clear()
        else:
            served["/watch"] = {}
        return 0, ""

    monkeypatch.setattr(public_links, "tailscale", fake_ts)
    s = _start(client, auth_headers, film)
    r = client.put(f"/api/watch/sessions/{s['id']}", json={"outside": True}, headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["outside"] and body["outside_url"].startswith("https://nas.tail0.ts.net:8443/watch/#zwt_")
    assert calls[0][:5] == ["funnel", "--bg", "--yes", "--https=8443", "--set-path=/watch"]
    assert calls[0][-1].endswith("/watch") and wt.recorded_published()
    client.cookies.clear()
    joined = _join(client, s["token"], headers=FUNNEL)
    assert joined.status_code == 200 and "Secure" in joined.headers["set-cookie"]  # Funnel is always https
    client.cookies.set(wt.COOKIE, joined.cookies[wt.COOKIE])
    assert client.get("/watch/api/state", headers=FUNNEL).status_code == 200
    r = client.put(f"/api/watch/sessions/{s['id']}", json={"outside": False}, headers=auth_headers)
    assert r.json()["outside"] is False and calls[-1][-1] == "off" and not wt.recorded_published()
    assert client.get("/watch/api/state", headers=FUNNEL).json()["why"] == "outside"
    # ending a session that had it on takes the page off too
    client.put(f"/api/watch/sessions/{s['id']}", json={"outside": True}, headers=auth_headers)
    assert client.delete(f"/api/watch/sessions/{s['id']}", headers=auth_headers).status_code == 200
    assert calls[-1][-1] == "off" and not wt.recorded_published()


def test_funnel_not_ready_leaves_the_switch_off(client, auth_headers, film, monkeypatch):
    from backend.services import public_links

    monkeypatch.setattr(public_links, "dns_name", lambda: "nas.tail0.ts.net")
    monkeypatch.setattr(public_links, "funnel_readiness", lambda: {"ready": False, "approve_url": "x"})
    s = _start(client, auth_headers, film)
    body = client.put(f"/api/watch/sessions/{s['id']}", json={"outside": True}, headers=auth_headers).json()
    assert body["outside"] is False and body["result"]["funnel"]["ready"] is False
    monkeypatch.setattr(public_links, "dns_name", lambda: "")
    body = client.put(f"/api/watch/sessions/{s['id']}", json={"outside": True}, headers=auth_headers).json()
    assert body["outside"] is False and body["result"]["error"] == wt.NOT_CONNECTED


def test_refusals_to_publish_carry_a_code_and_the_approval_link_comes_back(monkeypatch):
    """The panel says each refusal in the reader's language (by code); Tailscale's words stay in `error`."""
    from backend.services import public_links

    monkeypatch.setattr(public_links, "dns_name", lambda: "")
    assert wt.publish(8080)["code"] == "not_connected"
    monkeypatch.setattr(public_links, "dns_name", lambda: "nas.tail0.ts.net")
    monkeypatch.setattr(public_links, "funnel_readiness", lambda: {"ready": False})
    assert wt.publish(8080)["code"] == "funnel"
    monkeypatch.setattr(public_links, "funnel_readiness", lambda: {"ready": True})
    monkeypatch.setattr(public_links, "port_state", lambda dns: ({}, False, True))
    monkeypatch.setattr(public_links, "others_on_port", lambda handlers: True)
    assert wt.publish(8080)["code"] == "others_on_port"
    monkeypatch.setattr(public_links, "others_on_port", lambda handlers: False)
    monkeypatch.setattr(public_links, "tailscale", lambda args, timeout=8.0: (1, "boom from tailscale"))
    res = wt.publish(8080)
    assert res["code"] == "tailscale_failed" and res["error"] == "boom from tailscale"
    monkeypatch.setattr(wt, "_record", lambda on: None)
    url = "https://login.tailscale.com/f/funnel?node=nX1"
    monkeypatch.setattr(public_links, "tailscale", lambda args, timeout=8.0: (1, f"Funnel is not enabled. Visit {url}"))
    res = wt.publish(8080)
    assert res["ok"] is True and res["approval_url"] == url
    monkeypatch.setattr(public_links, "port_state", lambda dns: ({"/watch": {}}, True, True))
    monkeypatch.setattr(public_links, "tailscale", lambda args, timeout=8.0: (0, ""))
    monkeypatch.setattr(wt, "_served", lambda handlers: True)
    assert wt.unpublish()["code"] == "not_off"


@pytest.mark.real_confirmations
def test_the_outside_switch_is_confirmed(client, auth_headers, film):
    s = _start(client, auth_headers, film)
    r = client.put(f"/api/watch/sessions/{s['id']}", json={"outside": True}, headers=auth_headers)
    assert r.status_code == 428
    assert client.put(f"/api/watch/sessions/{s['id']}", json={"shared": False}, headers=auth_headers).status_code == 200


def test_the_link_ends_with_the_session_and_after_24_hours(client, auth_headers, film, _clean):
    s = _start(client, auth_headers, film)
    session = wt.get(s["id"])
    assert session.expires - session.created == 24 * 3600
    client.cookies.clear()
    assert _join(client, s["token"]).status_code == 200
    session.host_seen = session.expires - 60  # the host's player is still there
    assert wt.sweep(session.created + 3600) == []
    assert wt.sweep(session.expires + 1) == [s["id"]]
    assert client.get("/watch/api/state").json()["why"] == "ended"
    assert _join(client, s["token"]).json()["why"] == "unknown"
    assert ("watch.end", "success") in [(e, st) for e, st, _ in _clean]
    s2 = _start(client, auth_headers, film)
    assert client.delete(f"/api/watch/sessions/{s2['id']}", headers=auth_headers).status_code == 200
    assert _join(client, s2["token"]).status_code == 404


def test_a_session_whose_host_left_ends(client, auth_headers, film, monkeypatch):
    s = _start(client, auth_headers, film)
    session = wt.get(s["id"])
    assert wt.sweep(session.host_seen + wt.HOST_IDLE_SECS + 1) == [s["id"]]
    s = _start(client, auth_headers, film)
    monkeypatch.setattr(wt, "_host_active", lambda user_id: False)
    assert wt.sweep(check_host=True) == [s["id"]]


def test_only_the_host_pauses_and_seeks_and_guests_watch_only(client, auth_headers, film, _clean):
    s = _start(client, auth_headers, film)
    client.cookies.clear()
    _join(client, s["token"])
    r = client.post("/watch/api/control", json={"action": "play", "position": 1}, headers=SAME)
    assert r.status_code == 403 and r.json()["why"] == "not_allowed"
    r = client.post(
        f"/api/watch/sessions/{s['id']}/control", json={"action": "play", "position": 1}, headers=auth_headers
    )
    assert r.json()["state"]["playing"] is True and r.json()["state"]["position"] == 1
    # an older page that still asks to share control is refused, and nothing changes for guests
    r = client.put(f"/api/watch/sessions/{s['id']}", json={"shared": True}, headers=auth_headers)
    assert r.status_code == 400 and r.json()["error"] == "control_not_shared"
    for action in ("play", "pause", "seek", "tick"):
        r = client.post("/watch/api/control", json={"action": action, "position": 1.5}, headers=SAME)
        assert r.status_code == 403 and r.json()["why"] == "not_allowed"
    assert wt.get(s["id"]).state["playing"] is True  # the guest's pause did nothing
    assert client.get("/watch/api/state").json()["can_control"] is False
    assert "shared" not in client.get("/watch/api/state").json()
    assert client.post("/watch/api/control", json={"action": "play"}, headers={}).json()["why"] == "cross_site"
    assert not [e for e, _st, _d in _clean if e == "watch.control"]


def test_a_guest_never_controls_even_if_a_session_said_so(film):
    """The service refuses a guest whatever the session holds (no flag can hand them control)."""
    from types import SimpleNamespace

    host = SimpleNamespace(user_id="u1", username="mo")
    session = wt.start(film, {"name": "Film.mkv", "duration": 100}, host)
    try:
        guest = wt.Person(id="g12345678", name="Ana")
        session.shared = True  # what an older build kept: no longer read
        with pytest.raises(wt.Refused) as e:
            wt.control(session, guest, "pause", 3.0)
        assert e.value.why == "not_allowed"
        assert wt.view(session, guest)["can_control"] is False
        assert wt.control(session, session.people["host"], "pause", 3.0)["position"] == 3.0
    finally:
        wt.end(session.id)


def test_the_play_state_moves_with_the_clock():
    st = {"playing": True, "position": 10.0, "rate": 1.0, "at": 100.0}
    assert wt.expected(st, 105.5) == 15.5
    assert wt.expected({**st, "playing": False}, 200.0) == 10.0
    assert wt.expected(st, 90.0) == 10.0  # a clock behind the state never goes back


def test_the_host_removes_someone_and_their_browser_stays_out(client, auth_headers, film, _clean):
    s = _start(client, auth_headers, film)
    client.cookies.clear()
    me = _join(client, s["token"]).json()["me"]
    people = client.get(f"/api/watch/sessions/{s['id']}", headers=auth_headers).json()["people"]
    assert [p["name"] for p in people] == ["admin", "Ana"] and people[0]["host"]
    assert client.delete(f"/api/watch/sessions/{s['id']}/people/{me}", headers=auth_headers).status_code == 200
    assert client.get("/watch/api/state").json()["why"] == "removed"
    assert _join(client, s["token"]).json()["why"] == "removed"
    assert client.delete(f"/api/watch/sessions/{s['id']}/people/{me}", headers=auth_headers).status_code == 404
    assert ("watch.remove", "success") in [(e, st) for e, st, _ in _clean]
    # a new link: the old one stops, the new one works
    new = client.post(f"/api/watch/sessions/{s['id']}/link", headers=auth_headers).json()["token"]
    client.cookies.clear()
    assert _join(client, s["token"]).json()["why"] == "unknown"
    assert _join(client, new).status_code == 200


def test_chat_is_kept_short_and_limited(client, auth_headers, film):
    s = _start(client, auth_headers, film)
    client.cookies.clear()
    _join(client, s["token"], name="  Bo\x00b  ")
    r = client.post("/watch/api/chat", json={"text": "hi\nthere"}, headers=SAME)
    assert r.json()["message"]["text"] == "hi there" and r.json()["message"]["name"] == "Bo b"
    codes = [client.post("/watch/api/chat", json={"text": "x"}, headers=SAME).status_code for _ in range(10)]
    assert 429 in codes
    assert client.post("/watch/api/chat", json={"text": "\x01"}, headers=SAME).status_code in (400, 429)
    host = client.post(f"/api/watch/sessions/{s['id']}/chat", json={"text": "welcome"}, headers=auth_headers)
    assert host.json()["message"]["host"] is True
    chat = client.get(f"/api/watch/sessions/{s['id']}", headers=auth_headers).json()["chat"]
    assert chat[0]["text"] == "hi there" and chat[-1]["text"] == "welcome"


def test_wrong_links_are_limited_per_address(client, auth_headers, film):
    _start(client, auth_headers, film)
    codes = [_join(client, "zwt_" + "x" * 40).status_code for _ in range(12)]
    assert codes[:10] == [404] * 10 and codes[-1] == 429


def test_limits_on_sessions_and_guests(client, auth_headers, film, monkeypatch):
    _start(client, auth_headers, film)
    _start(client, auth_headers, film)
    r = client.post("/api/watch/sessions", json={"path": film}, headers=auth_headers)
    assert r.status_code == 429 and r.json()["error"] == "busy"
    wt._SESSIONS.clear()
    monkeypatch.setattr(wt, "MAX_GUESTS", 1)
    s = _start(client, auth_headers, film)
    client.cookies.clear()
    assert _join(client, s["token"]).status_code == 200
    client.cookies.clear()
    assert _join(client, s["token"], name="Two").json()["why"] == "full"
    folder = os.path.dirname(film)
    assert client.post("/api/watch/sessions", json={"path": folder}, headers=auth_headers).status_code in (400, 415)


def test_a_returning_browser_is_the_same_person_and_can_leave(client, auth_headers, film):
    s = _start(client, auth_headers, film)
    client.cookies.clear()
    first = _join(client, s["token"]).json()["me"]
    again = _join(client, s["token"], name="Ana B").json()
    assert again["me"] == first and [p["name"] for p in again["people"]][-1] == "Ana B"
    assert client.post("/watch/api/ping", headers=SAME).json()["now"] > 0
    assert client.post("/watch/api/leave", headers=SAME).status_code == 200
    assert len(wt.get(s["id"]).people) == 1


def test_the_channel_carries_state_people_and_the_end():
    class P:
        user_id, username = "u1", "host"

    session = wt.start("/x/film.mkv", {"name": "film.mkv", "duration": 60}, P())

    async def run():
        q = wt.listen(session, session.people["host"])
        first = await asyncio.wait_for(q.get(), 1)
        wt.control(session, session.people["host"], "seek", 30)
        wt.end(session.id)
        got = [first["type"]]
        while True:
            msg = await asyncio.wait_for(q.get(), 1)
            got.append(msg["type"])
            if msg["type"] == "ended":
                break
        wt.stop_listening(session, session.people["host"], q)
        return got

    assert asyncio.run(run()) == ["people", "state", "ended"]
    assert session.people["host"].streams == 0


def test_the_guests_page_and_only_its_own_scripts(client, monkeypatch, tmp_path):
    from backend import config

    static = tmp_path / "static"
    (static / "watch").mkdir(parents=True)
    (static / "assets").mkdir()
    (static / "watch" / "index.html").write_text('<script type="module" src="/assets/watch-a1.js"></script>')
    (static / "assets" / "watch-a1.js").write_text(
        'import"./i18n-b2.js";const l=()=>import("./en-c3.js");["assets/x-d4.js"]'
    )
    for name in ("i18n-b2.js", "en-c3.js", "x-d4.js", "main-z9.js"):
        (static / "assets" / name).write_text("//")
    monkeypatch.setattr(config, "STATIC_DIR", str(static))
    watch_page._cache.clear()
    page = client.get("/watch/")
    assert page.status_code == 200 and 'src="/watch/assets/watch-a1.js"' in page.text
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    for name in ("watch-a1.js", "i18n-b2.js", "en-c3.js", "x-d4.js"):
        assert client.get(f"/watch/assets/{name}").status_code == 200, name
    assert client.get("/watch/assets/main-z9.js").status_code == 404
    assert client.get("/watch/assets/..%2Fwatch%2Findex.html").status_code == 404
    assert watch_page.asset("../index.html") is None
    monkeypatch.setattr(config, "STATIC_DIR", str(tmp_path / "none"))
    watch_page._cache.clear()
    assert client.get("/watch/").status_code == 404 and watch_page.asset("watch-a1.js") is None


def test_exposure_expects_watch_only_while_a_session_lets_people_in():
    from backend.services import exposure

    row = {"port": 8443, "owner": "share_links", "paths": ["/watch"]}
    assert exposure.judge("Running", False, [row], False, set(), None, watch_on=True)["unexpected"] == []
    off = exposure.judge("Running", False, [row], False, set(), None, watch_on=False)
    assert off["unexpected"] == [8443] and off["watch_together"]


def test_clean_text_folds_control_characters():
    assert wt.clean_text("a\tb‮c  d", 10) == "a b c d"
    assert wt.clean_text("x" * 50, 40) == "x" * 40


def test_a_session_needs_a_person_and_a_readable_video(client, auth_headers, film, monkeypatch):
    r = client.post("/api/watch/sessions", json={"path": film + ".nope"}, headers=auth_headers)
    assert r.status_code in (403, 404)
    assert client.get("/api/watch/sessions/0123456789abcdef", headers=auth_headers).status_code == 404
    listed = client.get("/api/watch/sessions", headers=auth_headers).json()
    assert listed == {"sessions": [], "max_hours": 24}
    started = time.time()
    s = _start(client, auth_headers, film)
    assert wt.get(s["id"]).created >= started


def _read_events(client, url, headers, stop):
    """Read a channel until it closes; `stop` runs once the channel has said hello, never on a timer."""
    seen = []
    with client.stream("GET", url, headers=headers) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        for line in r.iter_lines():
            if line.startswith("event: "):
                seen.append(line[7:])
            if line in ("event: ended", "event: removed"):
                break
            if line == "" and seen == ["hello"]:
                stop()
    return seen


def test_the_event_channels_of_host_and_guest(client, auth_headers, film):
    s = _start(client, auth_headers, film)
    seen = _read_events(client, f"/api/watch/sessions/{s['id']}/events", auth_headers, lambda: wt.end(s["id"]))
    assert seen[0] == "hello" and seen[-1] == "ended"
    s = _start(client, auth_headers, film)
    client.cookies.clear()
    me = _join(client, s["token"]).json()["me"]
    seen = _read_events(client, "/watch/api/events", {}, lambda: wt.remove(wt.get(s["id"]), me, "admin"))
    assert seen[0] == "hello" and seen[-1] == "removed"
    assert client.get("/watch/api/events").status_code == 403


def test_a_guest_whose_browser_cant_play_the_film_gets_it_converted(client, auth_headers, film, monkeypatch):
    from fastapi.responses import Response

    from backend.api.files import preview
    from backend.services import video_compat

    asked = {}

    def fake(target, start, opts, viewer, group=None):
        asked.update(target=target, start=start, opts=opts, viewer=viewer, group=group)
        return Response(b"mp4", media_type="video/mp4")

    monkeypatch.setattr(preview, "compat_response", fake)
    s = _start(client, auth_headers, film)
    client.cookies.clear()
    me = _join(client, s["token"]).json()["me"]
    r = client.get("/watch/api/compat", params={"start": 12.5, "path": "/etc/passwd"})
    assert r.content == b"mp4" and os.path.realpath(asked["target"]) == os.path.realpath(film)
    assert asked["start"] == 12.5 and asked["opts"].mode == video_compat.FULL
    assert asked["viewer"] == f"admin|watch-{s['id']}-{me}"
    assert asked["group"] == f"watch-{s['id']}"  # every guest of the session shares one conversion
    client.cookies.clear()
    assert client.get("/watch/api/compat").status_code == 401


def test_a_second_guest_is_told_the_sessions_conversion_is_taken(client, auth_headers, film, monkeypatch):
    """FM-4: guests of one session hold one conversion slot at most; the next one gets 409."""
    from backend.services import video_compat

    def taken(*a, **k):
        raise video_compat.Taken("in use")

    monkeypatch.setattr(video_compat, "open_stream", taken)
    s = _start(client, auth_headers, film)
    client.cookies.clear()
    _join(client, s["token"])
    r = client.get("/watch/api/compat")
    assert r.status_code == 409 and r.json()["why"] == "convert_taken"


def test_a_kid_cant_host_watch_together(client, film):
    """FM-8 / SE-6: like album links, kids don't open a film to people holding a link."""
    from backend.users_db import create_user

    create_user("wtkid", "Wtkid", "GoodPass123!", role_id="kid")
    login = client.post("/api/auth/login", json={"username": "wtkid", "password": "GoodPass123!"})
    kid = {"Authorization": f"Bearer {login.json()['token']}"}
    r = client.post("/api/watch/sessions", json={"path": film}, headers=kid)
    assert r.status_code == 403 and r.json()["error"] == "watch_role"
    assert wt._SESSIONS == {}


def test_a_read_only_person_can_watch_sessions_but_not_start_one(client, auth_headers, film):
    from app import app
    from backend.auth import AuthenticatedPrincipal, get_current_principal

    s = _start(client, auth_headers, film)
    reader = AuthenticatedPrincipal(user_id="r", username="reader", role_id="guest", scopes=["shares:read"])
    app.dependency_overrides[get_current_principal] = lambda: reader
    try:
        assert client.post("/api/watch/sessions", json={"path": film}).status_code == 403
        assert client.post(f"/api/watch/sessions/{s['id']}/link", json={}).status_code == 403
        assert client.get("/api/watch/sessions").json()["sessions"] == []  # not their session
    finally:
        app.dependency_overrides.pop(get_current_principal, None)


def _held_convert(path, start, sink, opts, on_origin=None):
    """A conversion that keeps its slot until its viewer leaves (the sink raises then)."""
    if on_origin:
        on_origin(start)
    while True:
        sink.write(b"x")  # blocks while the queue is full; BrokenPipeError once the viewer left


def test_one_live_conversion_per_session_and_the_household_keeps_a_slot(monkeypatch, tmp_path):
    """FM-4: a session's guests share one conversion; the same guest seeking replaces their own;
    once that guest leaves, another guest gets it; a refused guest takes no slot."""
    from backend.services import video_compat

    monkeypatch.setattr(video_compat, "_convert", _held_convert)
    monkeypatch.setattr(video_compat, "SLOT_WAIT_S", 0.5)
    clip = str(tmp_path / "a.mkv")
    lives = []
    try:
        ana = video_compat.open_stream(clip, 0, viewer="h|watch-s1-ga", group="watch-s1")
        lives.append(ana)
        with pytest.raises(video_compat.Taken):
            video_compat.open_stream(clip, 0, viewer="h|watch-s1-gb", group="watch-s1")
        seek = video_compat.open_stream(clip, 30, viewer="h|watch-s1-ga", group="watch-s1")  # Ana seeks
        lives.append(seek)
        assert ana.done.wait(5) and seek.wait_start(5) == 30
        household = video_compat.open_stream(clip, 0, viewer="mum|film")  # the second slot is still free
        lives.append(household)
        other_session = video_compat.open_stream  # another session's guests are their own group
        with pytest.raises(video_compat.Busy):
            other_session(clip, 0, viewer="h|watch-s2-gc", group="watch-s2")
        seek.halt()
        assert seek.done.wait(5)
        ben = video_compat.open_stream(clip, 0, viewer="h|watch-s1-gb", group="watch-s1")  # Ana left: Ben's turn
        lives.append(ben)
        assert ben.wait_start(5) == 0
    finally:
        for live in lives:
            live.halt()
        for live in lives:
            live.done.wait(5)
    assert video_compat._groups == {}


def test_the_hosts_own_converted_stream_is_in_the_sessions_group(client, auth_headers, film, monkeypatch):
    """R5-FILESMEDIA-9: the host's /fs/stream/compat shares the session's one conversion and leads it;
    the same film outside a session, or another person's, is in no group."""
    from fastapi.responses import Response

    from backend.api.files import preview

    asked = []

    def fake(target, start, opts, viewer, group=None, lead=False):
        asked.append((group, lead))
        return Response(b"mp4", media_type="video/mp4")

    monkeypatch.setattr(preview, "compat_response", fake)
    client.get("/api/fs/stream/compat", params={"path": film, "sid": "p1"}, headers=auth_headers)
    s = _start(client, auth_headers, film)
    client.get("/api/fs/stream/compat", params={"path": film, "sid": "p1"}, headers=auth_headers)
    assert asked == [(None, False), (f"watch-{s['id']}", True)]
    session = wt.get(s["id"])
    assert wt.host_group(session.host_id, film) == f"watch-{s['id']}"
    assert wt.host_group("someone-else", film) is None
    assert wt.host_group(session.host_id, film + ".other") is None
    assert wt.host_group("", film) is None


def test_the_host_takes_the_sessions_conversion_over_from_a_guest(monkeypatch, tmp_path):
    """R5-FILESMEDIA-9: host and guests hold one slot together, so the household keeps the other;
    the host's stream stops the guest's, and the guest is told it is taken."""
    from backend.services import video_compat

    monkeypatch.setattr(video_compat, "_convert", _held_convert)
    monkeypatch.setattr(video_compat, "SLOT_WAIT_S", 0.5)
    clip = str(tmp_path / "a.mkv")
    lives = []
    try:
        guest = video_compat.open_stream(clip, 0, viewer="h|watch-s1-ga", group="watch-s1")
        lives.append(guest)
        host = video_compat.open_stream(clip, 0, viewer="h|p1", group="watch-s1", lead=True)
        lives.append(host)
        assert guest.done.wait(5) and host.wait_start(5) == 0
        assert video_compat._groups["watch-s1"] is host
        with pytest.raises(video_compat.Taken):
            video_compat.open_stream(clip, 0, viewer="h|watch-s1-ga", group="watch-s1")
        household = video_compat.open_stream(clip, 0, viewer="mum|film")  # the second slot is still free
        lives.append(household)
        assert household.wait_start(5) == 0
    finally:
        for live in lives:
            live.halt()
        for live in lives:
            live.done.wait(5)
    assert video_compat._groups == {}


def test_removing_a_guest_or_ending_stops_their_converted_stream(client, auth_headers, film, monkeypatch):
    """FM-14: a guest's live conversion is checked only when it starts; removing them or ending the
    session stops it, so their slot is free again. The host's own stream is left alone."""
    from backend.services import video_compat

    halted = []
    monkeypatch.setattr(video_compat, "halt_viewer", lambda viewer, **_kw: halted.append(viewer) or True)
    s = _start(client, auth_headers, film)
    client.cookies.clear()
    ana = _join(client, s["token"]).json()["me"]
    client.cookies.clear()
    bo = _join(client, s["token"], name="Bo").json()["me"]
    assert client.delete(f"/api/watch/sessions/{s['id']}/people/{ana}", headers=auth_headers).status_code == 200
    assert halted == [f"admin|watch-{s['id']}-{ana}"]
    assert wt.end(s["id"])
    assert halted == [f"admin|watch-{s['id']}-{ana}", f"admin|watch-{s['id']}-{bo}"]


def test_halting_a_viewer_frees_its_live_conversion(monkeypatch):
    from backend.services import video_compat

    monkeypatch.setattr(video_compat, "_viewers", {})
    live = video_compat.LiveStream("admin|watch-x-p1")
    video_compat._viewers["admin|watch-x-p1"] = live
    assert video_compat.halt_viewer("admin|watch-x-p1") and live.stop.is_set()
    assert video_compat._viewers == {} and not video_compat.halt_viewer("admin|watch-x-p1")
