"""mkt-n: the Cameras window on the catalog's Frigate. Kiboto finds Frigate's container, reads its API
on the network they share (never from the page), and passes each camera's newest picture and the
recent people and cars through to administrators and the adults they tick (none by default). Kids,
guests and helpers never see them. Frigate is a fake at the HTTP boundary (httpx.MockTransport)."""

from __future__ import annotations

import httpx
import pytest

from backend.services import camera_access
from backend.services import cameras as cams

JPEG = b"\xff\xd8\xff\xe0fake-jpeg"
PW = "P@ssword123!"


class FakeFrigate:
    """Frigate's API on port 5000, as far as Kiboto reads it."""

    def __init__(self):
        self.calls: list[httpx.Request] = []
        self.events = [
            {
                "id": "1765800000.1-ab",
                "camera": "front_door",
                "label": "person",
                "start_time": 1765800000.1,
                "end_time": 1765800020.0,
                "data": {"top_score": 0.91},
                "zones": ["porch"],
            },
            {
                "id": "1765800100.2-cd",
                "camera": "drive",
                "label": "car",
                "start_time": 1765800100.2,
                "end_time": None,
                "top_score": 0.8,
            },
            {
                "id": "1765800200.3-ef",
                "camera": "drive",
                "label": "person",
                "start_time": 1765800200.3,
                "false_positive": True,
                "top_score": 0.5,
            },
            {"id": "../etc", "camera": "drive", "label": "car", "start_time": 1.0},
        ]

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        assert request.method == "GET"
        path = request.url.path
        if path == "/api/config":
            return httpx.Response(
                200, json={"cameras": {"front_door": {}, "drive": {"enabled": True}, "old_shed": {"enabled": False}}}
            )
        if path == "/api/events":
            labels = request.url.params["labels"].split(",")
            return httpx.Response(200, json=[e for e in self.events if e["label"] in labels])
        one = next((e for e in self.events if path == f"/api/events/{e['id']}"), None)
        if one:
            return httpx.Response(200, json=one)
        if path in (
            "/api/front_door/latest.jpg",
            "/api/events/1765800000.1-ab/thumbnail.jpg",
            "/api/events/1765800100.2-cd/thumbnail.jpg",
            "/api/events/1765800000.1-ab/snapshot.jpg",
            "/api/events/1765800100.2-cd/snapshot.jpg",
        ):
            return httpx.Response(200, content=JPEG, headers={"content-type": "image/jpeg"})
        if path in (
            "/api/events/1765800000.1-ab/clip.mp4",
            "/api/events/1765800100.2-cd/clip.mp4",
        ):
            return httpx.Response(
                200, content=b"\x00\x00\x00\x18ftypmp42fake-mp4", headers={"content-type": "video/mp4"}
            )
        if path == "/api/drive/latest.jpg":
            return httpx.Response(200, content=b"<html>", headers={"content-type": "text/html"})
        return httpx.Response(404)


def _box(state="running"):
    return {
        "Id": "f1",
        "Names": ["/frigate"],
        "Image": "ghcr.io/blakeblackshear/frigate:stable",
        "State": state,
        "NetworkSettings": {"Networks": {"kiboto-app-frigate": {"IPAddress": "172.30.9.2"}}},
    }


@pytest.fixture
def frigate(monkeypatch, tmp_path):
    from backend import config, docker_client

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    state = {"fake": FakeFrigate(), "listed": [{"Id": "x1", "Image": "nginx:latest", "State": "running"}, _box()]}

    def docker(method, path, body=None, **_kw):
        assert (method, path) == ("GET", "/containers/json?all=1")
        return 200, state["listed"]

    monkeypatch.setattr(docker_client, "docker_request", docker)
    monkeypatch.setattr(cams, "TRANSPORT", httpx.MockTransport(lambda r: state["fake"].handler(r)))
    from backend.services import app_networks

    monkeypatch.setattr(app_networks, "_me", lambda: {"NetworkSettings": {"Networks": {"kiboto-app-frigate": {}}}})
    monkeypatch.setitem(cams._FOUND, "at", -1e9)
    return state


def test_kiboto_reaches_frigate_on_their_own_network_and_lists_its_switched_on_cameras(frigate):
    out = cams.status()
    assert out == {"installed": True, "running": True, "cameras": ["drive", "front_door"], "problem": ""}
    assert {str(r.url.host) for r in frigate["fake"].calls} == {"172.30.9.2"}
    assert {r.url.port for r in frigate["fake"].calls} == {5000}


def test_events_are_newest_first_without_false_alarms_or_odd_ids_and_filter_by_label(frigate):
    rows = cams.events()
    assert [r["id"] for r in rows] == ["1765800100.2-cd", "1765800000.1-ab"]
    assert rows[1] == {
        "id": "1765800000.1-ab",
        "camera": "front_door",
        "label": "person",
        "start": 1765800000.1,
        "end": 1765800020.0,
        "score": 0.91,
        "zones": ["porch"],
    }
    assert [r["label"] for r in cams.events("car")] == ["car"]
    asked = frigate["fake"].calls[-1].url.params
    assert asked["labels"] == "car" and asked["limit"] == str(cams.EVENTS_MAX)
    cams.events("person", "front_door")
    assert frigate["fake"].calls[-1].url.params["cameras"] == "front_door"
    assert cams.events("dog") == []
    with pytest.raises(ValueError):
        cams.events("giraffe")
    with pytest.raises(ValueError):
        cams.events("", "../x")


def test_pictures_pass_through_only_when_they_are_pictures(frigate):
    assert cams.latest("front_door", 5000) == (JPEG, "image/jpeg")
    assert frigate["fake"].calls[-1].url.params["h"] == "1080"
    assert cams.thumbnail("1765800000.1-ab") == (JPEG, "image/jpeg")
    with pytest.raises(cams.CamerasError, match="not a picture"):
        cams.latest("drive")
    with pytest.raises(cams.NotFound):
        cams.latest("garden")
    with pytest.raises(cams.NotFound):
        cams.latest("../config")
    with pytest.raises(cams.NotFound):
        cams.thumbnail("a/b")


def test_a_stopped_missing_or_unreachable_frigate_is_said(frigate, monkeypatch):
    from backend import docker_client

    frigate["listed"] = [_box("exited")]
    assert cams.status() == {"installed": True, "running": False, "cameras": [], "problem": ""}
    with pytest.raises(cams.CamerasError, match="not running"):
        cams.latest("front_door")
    frigate["listed"] = []
    assert cams.status()["installed"] is False
    with pytest.raises(cams.CamerasError, match="not installed"):
        cams.events()
    frigate["listed"] = [_box()]

    def down(request):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(cams, "TRANSPORT", httpx.MockTransport(down))
    assert cams.status()["problem"] == "Frigate does not answer. Is it running?"
    monkeypatch.setattr(docker_client, "docker_request", lambda *a, **k: (500, None))
    assert "Docker does not answer" in cams.status()["problem"]
    lone = {**_box(), "NetworkSettings": {"Networks": {"bridge": {"IPAddress": "172.17.0.5"}}}}
    monkeypatch.setattr(docker_client, "docker_request", lambda *a, **k: (200, [lone]))
    with pytest.raises(cams.CamerasError, match="shares no network"):
        cams.events()


def test_administrators_see_every_camera_others_only_the_ones_they_were_picked_for(frigate, monkeypatch):
    assert cams.allowed("ana", "admin", ["system:config"]) is None
    assert cams.allowed("alex", "share_user", ["shares:read"]) == set()  # nobody else by default
    assert cams.may_see("alex", "share_user", ["shares:read"]) is False
    assert cams.allowed("x", "admin", ["*"], status="disabled") == set()
    assert cams.allowed("fixer", "helper", ["*"]) == set()  # a helper never
    people = {"alex": {"role_id": "share_user"}, "kiddo": {"role_id": "kid"}, "fixer": {"role_id": "helper"}}
    monkeypatch.setattr(camera_access, "_users", lambda: people)
    monkeypatch.setattr(camera_access, "_audit", lambda *a: frigate.setdefault("audit", []).append(a))
    assert cams.set_picks({"drive": ["Alex", "kiddo"], "front_door": []}, "ana") == {"drive": ["alex", "kiddo"]}
    assert frigate["audit"] == [("ana", {"before": {}, "after": {"drive": ["alex", "kiddo"]}})]
    assert cams.allowed("alex", "share_user", ["shares:read"]) == {"drive"}
    assert cams.allowed("kiddo", "kid", []) == {"drive"}  # a kid only once picked
    assert cams.may_see_camera("alex", "share_user", [], "front_door") is False
    assert cams.may_see_camera("ana", "admin", ["system:config"], "front_door") is True
    for bad in ({"drive": ["fixer"]}, {"drive": ["nobody"]}, {"../x": ["alex"]}):
        with pytest.raises(ValueError):
            cams.set_picks(bad)
    assert [e["camera"] for e in cams.events("", "", {"drive"})] == ["drive"]
    assert frigate["fake"].calls[-1].url.params["cameras"] == "drive"
    assert cams.events("", "", set()) == []
    with pytest.raises(cams.NotFound):
        cams.events("", "front_door", {"drive"})
    with pytest.raises(cams.NotFound):
        cams.thumbnail("1765800000.1-ab", {"drive"})  # an event of a camera not picked
    assert cams.thumbnail("1765800100.2-cd", {"drive"}) == (JPEG, "image/jpeg")
    user = {"username": "alex", "role_id": "share_user", "scopes": ["shares:read"]}
    assert cams.listed_for(user) is True
    frigate["listed"] = []
    assert cams.listed_for(user) is True  # Docker is asked at most once a minute
    cams._FOUND["at"] = -1e9
    assert cams.listed_for(user) is False
    assert cams.listed_for({"username": "den", "role_id": "share_user", "scopes": []}) is False


def test_a_camera_alert_reaches_only_people_who_may_see_that_camera(monkeypatch):
    from backend.services import frigate_events, notif_prefs, notifications

    alert = frigate_events.alert_for({"id": "e1", "camera": "drive", "label": "person", "start_time": 1765800000})
    assert alert["camera"] == "drive"
    routes = {n: {"events": ["camera"], "min_level": "info", "ntfy_topic": f"t-{n}"} for n in ("ana", "alex", "den")}
    monkeypatch.setattr(notifications, "get_routes", lambda: routes)
    monkeypatch.setattr(notif_prefs, "people_with_choices", lambda: [])
    monkeypatch.setattr(notif_prefs, "ways", lambda *a, **k: None)
    monkeypatch.setattr(notifications, "may_receive", lambda *a: True)
    monkeypatch.setattr(notifications, "load_notification_config", lambda: {"enabled": True, "push_enabled": False})
    monkeypatch.setattr(notifications, "_alert_history", {})
    sees = {("ana", "drive"), ("alex", "drive"), ("ana", "front_door")}
    monkeypatch.setattr(camera_access, "may_get_alert", lambda name, cam: (name, cam) in sees)
    sent, shared = [], []
    monkeypatch.setattr(notifications, "_send_ways", lambda cfg, name, *a: sent.append(name))
    monkeypatch.setattr(notifications, "_dispatch_shared", lambda *a, **k: shared.append(a) or {"dispatched": True})
    out = notifications.send_notification({**alert, "record": False})
    assert sorted(sent) == ["alex", "ana"] and shared == [] and out["dispatched"] is True
    sent.clear()
    notifications.send_notification(
        {**alert, "camera": "front_door", "dedup_key": "frigate:front_door:person", "record": False}
    )
    assert sent == ["ana"] and shared == []


def _person(client, auth_headers, name, role):
    made = client.post(
        "/api/users",
        headers=auth_headers,
        json={"username": name, "display_name": name.title(), "password": PW, "role_id": role},
    )
    assert made.status_code == 200, made.text
    tok = client.post("/api/auth/login", json={"username": name, "password": PW}).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def _helper():
    from backend import users_db
    from backend.services import helper_accounts

    row = helper_accounts.add("Den Mktncam", "24h", note="camera test", made_by="admin")["helper"]
    tok = users_db.create_user_session(row["id"], row["username"], ip="192.0.2.41")
    return row["username"], {"Authorization": f"Bearer {tok}"}


URLS = (
    "/api/cameras",
    "/api/cameras/events",
    "/api/cameras/live/front_door",
    "/api/cameras/live/drive",
    "/api/cameras/events/1765800000.1-ab/thumbnail",
    "/api/cameras/events/1765800100.2-cd/thumbnail",
    "/api/cameras/events/1765800000.1-ab/snapshot.jpg",
    "/api/cameras/events/1765800000.1-ab/clip.mp4",
    "/api/cameras/viewers",
)


def test_the_routes_refuse_an_unpicked_adult_a_kid_and_a_helper(client, auth_headers, frigate):
    r = client.get("/api/cameras", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json() == {
        "installed": True,
        "running": True,
        "cameras": ["drive", "front_door"],
        "problem": "",
        "admin": True,
    }
    r = client.get("/api/cameras/events?label=person", headers=auth_headers)
    assert [e["id"] for e in r.json()["events"]] == ["1765800000.1-ab"]
    for lbl in cams.LABELS:
        assert client.get(f"/api/cameras/events?label={lbl}", headers=auth_headers).status_code == 200
    assert client.get("/api/cameras/events?label=giraffe", headers=auth_headers).status_code == 422
    r = client.get("/api/cameras/live/front_door?h=240", headers=auth_headers)
    assert r.status_code == 200 and r.content == JPEG and r.headers["content-type"] == "image/jpeg"
    assert "no-store" in r.headers["cache-control"]
    assert client.get("/api/cameras/live/garden", headers=auth_headers).status_code == 404
    assert client.get("/api/cameras/live/drive", headers=auth_headers).status_code == 502
    r = client.get("/api/cameras/events/1765800000.1-ab/thumbnail", headers=auth_headers)
    assert r.status_code == 200 and r.content == JPEG

    adult = _person(client, auth_headers, "mktncamadult", "share_user")
    kid = _person(client, auth_headers, "mktncamkid", "kid")
    helper_name, helper = _helper()
    for who in (adult, kid, helper):
        for url in URLS:
            assert client.get(url, headers=who).status_code == 403, url
    assert client.get("/api/auth/me", headers=adult).json()["cameras"] is False

    got = client.get("/api/cameras/viewers", headers=auth_headers).json()
    assert got["cameras"] == ["drive", "front_door"]
    names = {p["username"]: p for p in got["people"]}
    assert helper_name not in names and names["mktncamkid"]["kid_or_guest"] is True
    assert names["mktncamadult"]["cameras"] == [] and names["admin"]["admin"] is True
    r = client.put("/api/cameras/viewers", headers=auth_headers, json={"picks": {"drive": [helper_name]}})
    assert r.status_code == 400
    r = client.put(
        "/api/cameras/viewers", headers=auth_headers, json={"picks": {"drive": ["mktncamadult", "mktncamkid"]}}
    )
    assert {p["username"]: p["cameras"] for p in r.json()["people"]}["mktncamadult"] == ["drive"]
    assert client.put("/api/cameras/viewers", headers=adult, json={"picks": {}}).status_code == 403
    for who in (adult, kid):  # picked for the drive camera only
        r = client.get("/api/cameras", headers=who)
        assert r.status_code == 200 and r.json()["cameras"] == ["drive"] and r.json()["admin"] is False
        assert [e["camera"] for e in client.get("/api/cameras/events", headers=who).json()["events"]] == ["drive"]
        assert client.get("/api/cameras/live/front_door", headers=who).status_code == 403
        assert client.get("/api/cameras/events?camera=front_door", headers=who).status_code == 404
        assert client.get("/api/cameras/events/1765800000.1-ab/thumbnail", headers=who).status_code == 404
        assert client.get("/api/cameras/events/1765800100.2-cd/thumbnail", headers=who).content == JPEG
        assert client.get("/api/cameras/viewers", headers=who).status_code == 403
    assert client.get("/api/auth/me", headers=adult).json()["cameras"] is True
    for url in URLS:
        assert client.get(url, headers=helper).status_code == 403, url
    assert cams.may_get_alert("mktncamadult", "drive") and not cams.may_get_alert("mktncamadult", "front_door")
    assert cams.may_get_alert("admin", "front_door") and not cams.may_get_alert(helper_name, "drive")
    assert not cams.may_get_alert("nobody-mktn", "drive")


def test_frigates_recordings_may_live_on_a_shared_folder():
    from backend.services.app_catalog import share_folder_choices
    from backend.services.catalog_templates import CURATED_APP_CATALOG

    app = next(a for a in CURATED_APP_CATALOG if a["id"] == "frigate")
    assert share_folder_choices(app) == [{"key": "media", "label": "Recordings", "target": "/media/frigate"}]


# --- the upgrade: camera alerts move from the shared channels to each administrator's own ---------


def _moved_lines():
    from backend.users_db import users_db_session

    with users_db_session(readonly=True) as conn:
        rows = conn.execute(
            "SELECT details_json FROM security_audit_log WHERE event_type = 'cameras.alerts_moved'"
        ).fetchall()
    return [r[0] for r in rows]


def _cameras_row(name):
    from backend.users_db import get_user_by_username

    prefs = (get_user_by_username(name) or {}).get("preferences") or {}
    return ((prefs.get("notif") or {}).get("apps") or {}).get("cameras")


@pytest.fixture
def upgrade(client, auth_headers, monkeypatch, tmp_path):
    from backend import users_db
    from backend.services import camera_alerts_move as mv

    monkeypatch.setattr(mv, "_marker", lambda: str(tmp_path / "notif_cameras_moved.json"))
    off = {"notif": {"apps": {"cameras": {"bell": False, "phone": False, "email": True}}}}
    for name, role in (("mktnmvadmin", "superadmin"), ("mktnmvadult", "share_user"), ("mktnmvgone", "superadmin")):
        if not users_db.get_user_by_username(name):
            _person(client, auth_headers, name, role)
        users_db.update_user_profile(users_db.get_user_by_username(name)["id"], preferences=off, status="active")
    users_db.update_user_profile(users_db.get_user_by_username("mktnmvgone")["id"], status="disabled")
    return mv


def test_camera_alerts_that_were_on_move_to_each_active_administrators_own_once(upgrade, monkeypatch):
    before = len(_moved_lines())
    monkeypatch.setattr(upgrade, "were_on", lambda: True)
    admins = upgrade.move_once()
    assert "mktnmvadmin" in admins and "admin" in admins
    assert "mktnmvadult" not in admins and "mktnmvgone" not in admins
    assert _cameras_row("mktnmvadmin") == {"bell": True, "phone": True, "email": True}
    assert _cameras_row("mktnmvadult") == {"bell": False, "phone": False, "email": True}  # never other people
    assert _cameras_row("mktnmvgone") == {"bell": False, "phone": False, "email": True}
    assert _cameras_row("admin") is None  # no saved choices: an administrator gets them by default
    lines = _moved_lines()
    assert len(lines) == before + 1 and "mktnmvadmin" in lines[-1]
    from backend.users_db import get_user_by_username

    off = {"notif": {"apps": {"cameras": {"bell": False, "phone": False}}}}
    from backend import users_db

    users_db.update_user_profile(get_user_by_username("mktnmvadmin")["id"], preferences=off)
    assert upgrade.move_once() == []  # runs once: a later choice of the administrator stays theirs
    assert _cameras_row("mktnmvadmin") == {"bell": False, "phone": False}
    assert len(_moved_lines()) == before + 1


def test_camera_alerts_that_were_off_change_nothing(upgrade, monkeypatch, tmp_path):
    before = len(_moved_lines())
    monkeypatch.setattr(upgrade, "were_on", lambda: False)
    assert upgrade.move_once() == []
    assert _cameras_row("mktnmvadmin") == {"bell": False, "phone": False, "email": True}
    assert len(_moved_lines()) == before
    assert (tmp_path / "notif_cameras_moved.json").exists()  # and it never runs again
    monkeypatch.setattr(upgrade, "were_on", lambda: True)
    assert upgrade.move_once() == []


def test_were_on_reads_frigates_switch_and_the_shared_channels(monkeypatch, tmp_path):
    import json as _json

    from backend import config
    from backend.services import camera_alerts_move as mv

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    assert mv.were_on() is False  # a fresh install
    (tmp_path / "frigate_events.json").write_text(_json.dumps({"enabled": True}))
    assert mv.were_on() is True  # the phones' pushes are on unless turned off
    (tmp_path / "notifications.json").write_text(_json.dumps({"enabled": False, "push_enabled": False}))
    assert mv.were_on() is False
    (tmp_path / "notifications.json").write_text(_json.dumps({"enabled": True, "push_enabled": False}))
    assert mv.were_on() is True
    (tmp_path / "frigate_events.json").write_text(_json.dumps({"enabled": False}))
    assert mv.were_on() is False
    seeded = {"notif": {"apps": {}, "seeded": True}}
    assert mv.cameras_row_on(seeded) is False and mv.cameras_row_on({}) is False


def test_a_camera_alert_pushes_only_to_phones_of_people_who_may_see_it(monkeypatch):
    from backend.services import notif_prefs, notifications, web_push

    subs = [{"user": n} for n in ("ana", "alex", "den", "sky")]
    monkeypatch.setattr(web_push, "subscriptions", lambda: subs)
    accounts = {
        "ana": {"role_id": "admin"},  # no choices: an administrator gets it
        "alex": {"role_id": "share_user", "preferences": {"notif": {"apps": {}}}},  # saved choices
        "den": {"role_id": "share_user"},  # may see it, but never chose: not pushed
        "sky": {"role_id": "admin"},  # may not see this camera (a test stand-in)
    }
    monkeypatch.setattr(notif_prefs, "user_of", lambda n: accounts.get(n))
    monkeypatch.setattr(camera_access, "may_get_alert", lambda n, cam: n != "sky")
    pushed = []
    monkeypatch.setattr(web_push, "notify", lambda *a, **k: pushed.append(k) or {"e1": 201})
    assert notifications._push_camera("Person on drive", "x", "info", "drive") == ["alex", "ana"]
    assert pushed[0]["users"] == ["alex", "ana"] and pushed[0]["kind"] == "camera"
    monkeypatch.setattr(web_push, "notify", lambda *a, **k: {"e1": 500})
    assert notifications._push_camera("Person on drive", "x", "info", "drive") == []
    monkeypatch.setattr(camera_access, "may_get_alert", lambda n, cam: False)
    assert notifications._push_camera("Person on drive", "x", "info", "drive") == []


def test_event_snapshot_and_clip_proxy_enforce_rbac_validation_and_headers(client, auth_headers, frigate, monkeypatch):
    # Admin can fetch HD snapshot and MP4 clip with proper security/cache headers
    snap = client.get("/api/cameras/events/1765800000.1-ab/snapshot.jpg", headers=auth_headers)
    assert snap.status_code == 200
    assert snap.content == JPEG
    assert snap.headers["content-type"] == "image/jpeg"
    assert snap.headers["x-content-type-options"] == "nosniff"
    assert snap.headers["cache-control"] == "private, max-age=300"

    clip = client.get("/api/cameras/events/1765800000.1-ab/clip.mp4", headers=auth_headers)
    assert clip.status_code == 200
    assert clip.content.startswith(b"\x00\x00\x00\x18ftypmp42")
    assert clip.headers["content-type"] == "video/mp4"
    assert clip.headers["x-content-type-options"] == "nosniff"
    assert clip.headers["cache-control"] == "private, max-age=300"

    # Invalid event_id patterns rejected with 404 (dot-segments also rejected in service layer)
    with pytest.raises(cams.NotFound):
        cams.snapshot("..")
    with pytest.raises(cams.NotFound):
        cams.open_clip("..")
    for bad in ("a" * 121, "bad$id", "a;b"):
        assert client.get(f"/api/cameras/events/{bad}/snapshot.jpg", headers=auth_headers).status_code == 404
        assert client.get(f"/api/cameras/events/{bad}/clip.mp4", headers=auth_headers).status_code == 404

    # Non-admin picked only for `drive` cannot fetch `front_door` snapshot or clip
    adult = _person(client, auth_headers, "mktncamclip", "share_user")
    r = client.put("/api/cameras/viewers", headers=auth_headers, json={"picks": {"drive": ["mktncamclip"]}})
    assert r.status_code == 200
    assert client.get("/api/cameras/events/1765800000.1-ab/snapshot.jpg", headers=adult).status_code == 404
    assert client.get("/api/cameras/events/1765800000.1-ab/clip.mp4", headers=adult).status_code == 404
    assert client.get("/api/cameras/events/1765800100.2-cd/snapshot.jpg", headers=adult).status_code == 200
    assert client.get("/api/cameras/events/1765800100.2-cd/clip.mp4", headers=adult).status_code == 200

    # Clip error paths: 404 clip, non-video content-type, oversized Content-Length, bounded streaming
    def err_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/events/ev-404":
            return httpx.Response(200, json={"id": "ev-404", "camera": "front_door"})
        if request.url.path == "/api/events/ev-404/clip.mp4":
            return httpx.Response(404)
        if request.url.path == "/api/events/ev-html":
            return httpx.Response(200, json={"id": "ev-html", "camera": "front_door"})
        if request.url.path == "/api/events/ev-html/clip.mp4":
            return httpx.Response(200, content=b"<html>nope</html>", headers={"content-type": "text/html"})
        if request.url.path == "/api/events/ev-big":
            return httpx.Response(200, json={"id": "ev-big", "camera": "front_door"})
        if request.url.path == "/api/events/ev-big/clip.mp4":
            return httpx.Response(
                200,
                content=b"0123456789abcdef",
                headers={"content-type": "video/mp4"},
            )
        if request.url.path == "/api/events/ev-stream":
            return httpx.Response(200, json={"id": "ev-stream", "camera": "front_door"})
        if request.url.path == "/api/events/ev-stream/clip.mp4":
            return httpx.Response(
                200,
                stream=httpx.ByteStream(b"0123456789abcdef"),
                headers={"content-type": "video/mp4"},
            )
        if request.url.path == "/api/events/ev-500":
            return httpx.Response(200, json={"id": "ev-500", "camera": "front_door"})
        if request.url.path == "/api/events/ev-500/clip.mp4":
            return httpx.Response(500)
        return frigate["fake"].handler(request)

    monkeypatch.setattr(cams, "TRANSPORT", httpx.MockTransport(err_handler))
    assert client.get("/api/cameras/events/ev-404/clip.mp4", headers=auth_headers).status_code == 404
    assert client.get("/api/cameras/events/ev-html/clip.mp4", headers=auth_headers).status_code == 502
    assert client.get("/api/cameras/events/ev-500/clip.mp4", headers=auth_headers).status_code == 502
    monkeypatch.setattr(cams, "MAX_CLIP", 8)
    assert client.get("/api/cameras/events/ev-big/clip.mp4", headers=auth_headers).status_code == 502
    bounded = client.get("/api/cameras/events/ev-stream/clip.mp4", headers=auth_headers)
    assert bounded.status_code == 200 and bounded.content == b"01234567"


def test_event_clip_relays_byte_ranges_and_ignores_invalid_range(client, auth_headers, frigate, monkeypatch):
    seen_ranges: list[str | None] = []

    def range_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/events/1765800000.1-ab/clip.mp4":
            rng = request.headers.get("range")
            seen_ranges.append(rng)
            if rng == "bytes=0-7":
                return httpx.Response(
                    206,
                    content=b"01234567",
                    headers={
                        "content-type": "video/mp4",
                        "content-range": "bytes 0-7/16",
                        "content-length": "8",
                    },
                )
            if rng == "bytes=999-1000":
                return httpx.Response(416, headers={"content-range": "bytes */16"})
            return httpx.Response(
                200,
                content=b"0123456789abcdef",
                headers={"content-type": "video/mp4", "content-length": "16"},
            )
        return frigate["fake"].handler(request)

    monkeypatch.setattr(cams, "TRANSPORT", httpx.MockTransport(range_handler))

    r206 = client.get(
        "/api/cameras/events/1765800000.1-ab/clip.mp4",
        headers={**auth_headers, "Range": "bytes=0-7"},
    )
    assert r206.status_code == 206
    assert r206.content == b"01234567"
    assert r206.headers["accept-ranges"] == "bytes"
    assert r206.headers["content-range"] == "bytes 0-7/16"
    assert r206.headers["cache-control"] == "private, max-age=300"

    r416 = client.get(
        "/api/cameras/events/1765800000.1-ab/clip.mp4",
        headers={**auth_headers, "Range": "bytes=999-1000"},
    )
    assert r416.status_code == 416
    assert r416.headers["content-range"] == "bytes */16"

    # Malformed or multi-range header is not forwarded
    r_bad = client.get(
        "/api/cameras/events/1765800000.1-ab/clip.mp4",
        headers={**auth_headers, "Range": "bytes=0-1, 2-3"},
    )
    assert r_bad.status_code == 200
    assert seen_ranges[-1] is None
