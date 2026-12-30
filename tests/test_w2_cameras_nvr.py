"""Wave 2 Cameras NVR tests: RBAC WebRTC & WS live stream proxy, 24h day timeline, and per-camera alert snooze."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.api import cameras as cam_api
from backend.services import camera_access
from backend.services import cameras as cams

FAKE_OFFER = "v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\n"
FAKE_ANSWER = "v=0\r\no=- 2 2 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\n"
PW = "P@ssword123!"


def _box(state: str = "running") -> dict[str, Any]:
    return {
        "Id": "f1",
        "Names": ["/frigate"],
        "Image": "ghcr.io/blakeblackshear/frigate:stable",
        "State": state,
        "NetworkSettings": {"Networks": {"kiboto-app-frigate": {"IPAddress": "172.30.9.2"}}},
    }


class FakeFrigateNvr:
    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.webrtc_status = 200
        self.webrtc_body = FAKE_ANSWER
        self.events = [
            {
                "id": "1765800000.1-ab",
                "camera": "front_door",
                "label": "person",
                "start_time": 1765800000.0,  # 2025-12-15T12:00:00Z
                "end_time": 1765800025.0,
                "data": {"top_score": 0.92},
                "zones": ["porch"],
            },
            {
                "id": "1765700000.2-cd",
                "camera": "drive",
                "label": "car",
                "start_time": 1765700000.0,  # 2025-12-14
                "end_time": 1765700040.0,
                "data": {"top_score": 0.85},
            },
        ]

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path = request.url.path
        if path == "/api/config":
            return httpx.Response(200, json={"cameras": {"front_door": {}, "drive": {"enabled": True}}})
        if path == "/api/events":
            return httpx.Response(200, json=self.events)
        if path == "/api/go2rtc/api/webrtc":
            assert request.method == "POST"
            return httpx.Response(self.webrtc_status, text=self.webrtc_body)
        return httpx.Response(404)


@pytest.fixture
def nvr(monkeypatch, tmp_path):
    from backend import config, docker_client
    from backend.services import app_networks

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    fake = FakeFrigateNvr()
    monkeypatch.setattr(docker_client, "docker_request", lambda *a, **k: (200, [_box()]))
    monkeypatch.setattr(cams, "TRANSPORT", httpx.MockTransport(fake.handler))
    monkeypatch.setattr(app_networks, "_me", lambda: {"NetworkSettings": {"Networks": {"kiboto-app-frigate": {}}}})
    cams.clear_base_cache()
    monkeypatch.setitem(cams._FOUND, "at", -1e9)
    return fake


def _setup_users(client: TestClient, auth_headers: dict[str, str]) -> tuple[dict[str, str], dict[str, str], str]:
    made = client.post(
        "/api/users",
        headers=auth_headers,
        json={"username": "alex", "display_name": "Alex", "password": PW, "role_id": "share_user"},
    )
    assert made.status_code in (200, 409), made.text
    alex_login = client.post("/api/auth/login", json={"username": "alex", "password": PW})
    assert alex_login.status_code == 200, alex_login.text
    alex_tok = alex_login.json()["token"]
    admin_tok = auth_headers["Authorization"].split()[-1]
    return auth_headers, {"Authorization": f"Bearer {alex_tok}"}, admin_tok


def test_day_timeline_events_filters_to_utc_day_and_validates_date(nvr):
    rows = cams.events(day="2025-12-15")
    assert [r["id"] for r in rows] == ["1765800000.1-ab"]
    params = nvr.calls[-1].url.params
    assert params["limit"] == str(cams.TIMELINE_MAX)
    assert int(params["before"]) - int(params["after"]) == 86400

    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        cams.events(day="12-15-2025")
    with pytest.raises(ValueError, match="valid calendar date"):
        cams.events(day="2025-02-30")


def test_snooze_persists_with_picks_and_gates_may_get_alert(nvr, monkeypatch):
    people = {"alex": {"role_id": "share_user", "status": "active"}}
    monkeypatch.setattr(camera_access, "_users", lambda: people)
    monkeypatch.setattr(camera_access, "_audit", lambda *a: None)
    cams.set_picks({"drive": ["alex"]}, "admin")

    active = cams.set_snooze("alex", "drive", 1800, now=1000.0)
    assert active == {"drive": 2800.0}
    assert cams.is_snoozed("alex", "drive", now=1500.0) is True
    assert cams.is_snoozed("alex", "drive", now=2900.0) is False
    assert cams.is_snoozed("alex", "../bad", now=1500.0) is False

    # Updating picks must preserve active snoozes and vice-versa
    cams.set_picks({"drive": ["alex"], "front_door": ["alex"]}, "admin")
    assert cams.snoozes_for("alex", now=1500.0) == {"drive": 2800.0}

    # may_get_alert respects active snooze
    monkeypatch.setattr(
        "backend.users_db.get_user_by_username",
        lambda u: {"username": u, "role_id": "share_user", "status": "active"},
    )
    monkeypatch.setattr("backend.users_db.get_role", lambda r: {"scopes_json": '["shares:read"]'})
    cams.set_snooze("alex", "drive", 7200)
    assert camera_access.may_get_alert("alex", "drive") is False
    assert camera_access.may_get_alert("alex", "front_door") is True

    # Clearing snooze resumes alerts
    assert cams.set_snooze("alex", "drive", 0) == {}
    assert camera_access.may_get_alert("alex", "drive") is True

    with pytest.raises(ValueError):
        cams.set_snooze("", "drive", 60)
    with pytest.raises(ValueError):
        cams.set_snooze("alex", "../bad", 60)


def test_webrtc_offer_service_validation_and_error_hiding(nvr, monkeypatch):
    assert cams.webrtc_offer("front_door", FAKE_OFFER) == FAKE_ANSWER.strip()
    assert nvr.calls[-1].url.params["src"] == "front_door"

    with pytest.raises(cams.NotFound):
        cams.webrtc_offer("../etc", FAKE_OFFER)
    with pytest.raises(ValueError):
        cams.webrtc_offer("front_door", "not-an-sdp")

    nvr.webrtc_status = 404
    with pytest.raises(cams.NotFound):
        cams.webrtc_offer("front_door", FAKE_OFFER)

    nvr.webrtc_status = 500
    with pytest.raises(cams.CamerasError) as exc_info:
        cams.webrtc_offer("front_door", FAKE_OFFER)
    assert "172.30.9.2" not in str(exc_info.value) and "5000" not in str(exc_info.value)

    nvr.webrtc_status = 200
    nvr.webrtc_body = "invalid-answer"
    with pytest.raises(cams.CamerasError, match="invalid answer"):
        cams.webrtc_offer("front_door", FAKE_OFFER)

    monkeypatch.setattr(
        cams, "TRANSPORT", httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("down")))
    )
    with pytest.raises(cams.CamerasError) as exc_conn:
        cams.webrtc_offer("front_door", FAKE_OFFER)
    assert "172.30.9.2" not in str(exc_conn.value)


def test_cameras_nvr_http_routes_rbac_and_snooze(nvr, client: TestClient, auth_headers: dict[str, str]):
    admin_hdr, alex_hdr, _admin_tok = _setup_users(client, auth_headers)

    # Admin picks drive only for alex
    r_pick = client.put("/api/cameras/viewers", headers=admin_hdr, json={"picks": {"drive": ["alex"]}})
    assert r_pick.status_code == 200

    # Day timeline via HTTP
    r_day = client.get("/api/cameras/events?day=2025-12-15", headers=admin_hdr)
    assert r_day.status_code == 200
    assert [e["id"] for e in r_day.json()["events"]] == ["1765800000.1-ab"]
    assert client.get("/api/cameras/events?day=bad-date", headers=admin_hdr).status_code == 400

    # WebRTC RBAC: alex allowed on drive, 403 on front_door BEFORE contacting Frigate
    calls_before = len(nvr.calls)
    r_forbid = client.post("/api/cameras/live/front_door/webrtc", headers=alex_hdr, json={"sdp": FAKE_OFFER})
    assert r_forbid.status_code == 403
    assert len(nvr.calls) == calls_before

    r_ok = client.post("/api/cameras/live/drive/webrtc", headers=alex_hdr, json={"sdp": FAKE_OFFER})
    assert r_ok.status_code == 200
    assert r_ok.json()["sdp"] == FAKE_ANSWER.strip()

    assert (
        client.post("/api/cameras/live/bad..name!/webrtc", headers=admin_hdr, json={"sdp": FAKE_OFFER}).status_code
        == 404
    )

    # Snooze RBAC: alex can snooze drive, gets 403 on front_door, 400 on bad name
    assert client.get("/api/cameras/snooze", headers=alex_hdr).json() == {"snooze": {}}
    assert (
        client.put(
            "/api/cameras/snooze", headers=alex_hdr, json={"camera": "front_door", "duration": "30m"}
        ).status_code
        == 403
    )
    assert (
        client.put("/api/cameras/snooze", headers=admin_hdr, json={"camera": "../x", "duration": "30m"}).status_code
        == 400
    )

    for dur in ("30m", "2h", "tomorrow"):
        r_sn = client.put("/api/cameras/snooze", headers=alex_hdr, json={"camera": "drive", "duration": dur})
        assert r_sn.status_code == 200
        assert "drive" in r_sn.json()["snooze"]

    r_off = client.put("/api/cameras/snooze", headers=alex_hdr, json={"camera": "drive", "duration": "off"})
    assert r_off.status_code == 200
    assert r_off.json()["snooze"] == {}


def test_cameras_ws_proxy_rbac_and_bidirectional_relay(
    nvr, client: TestClient, auth_headers: dict[str, str], monkeypatch
):
    admin_hdr, alex_hdr, admin_tok = _setup_users(client, auth_headers)
    client.put("/api/cameras/viewers", headers=admin_hdr, json={"picks": {"drive": ["alex"]}})

    seen_urls: list[str] = []
    sent_to_upstream: list[Any] = []
    closed_upstream = {"flag": False}

    class FakeUpstream:
        def __init__(self) -> None:
            self._items: list[Any] = ['{"type":"mse","value":"video/mp4"}', b"\x00\x00\x00\x18ftyp"]

        async def send(self, payload: Any) -> None:
            sent_to_upstream.append(payload)

        def __aiter__(self):
            return self

        async def __anext__(self):
            if not self._items:
                await asyncio.sleep(0.05)
                raise StopAsyncIteration
            return self._items.pop(0)

    @asynccontextmanager
    async def fake_connect(url: str):
        seen_urls.append(url)
        try:
            yield FakeUpstream()
        finally:
            closed_upstream["flag"] = True

    monkeypatch.setattr(cam_api, "WS_CONNECT", fake_connect)
    monkeypatch.setattr(cam_api, "validate_websocket_origin", lambda *a, **k: True)

    from starlette.websockets import WebSocketDisconnect

    def _expect_close(url: str, **kw: Any) -> int:
        try:
            with client.websocket_connect(url, **kw) as ws:
                msg = ws.receive()
                assert msg["type"] == "websocket.close"
                return int(msg["code"])
        except WebSocketDisconnect as exc:
            return int(exc.code)

    # Clear any login cookie set by _setup_users before testing unauthenticated WS
    client.cookies.clear()
    # Unauthenticated WS is closed with 1008 without touching upstream
    assert _expect_close("/api/cameras/live/front_door/ws") == 1008
    assert seen_urls == []

    # Alex without access to front_door is closed with 1008 BEFORE connecting upstream
    alex_tok = alex_hdr["Authorization"].split()[-1]
    assert _expect_close("/api/cameras/live/front_door/ws", cookies={"kiboto_session": alex_tok}) == 1008
    assert seen_urls == []

    # Invalid camera name is rejected with 1008
    assert _expect_close("/api/cameras/live/bad!cam/ws", cookies={"kiboto_session": admin_tok}) == 1008
    assert seen_urls == []

    # Authorized admin gets bidirectional text + binary relay and upstream closes cleanly
    with client.websocket_connect("/api/cameras/live/front_door/ws", cookies={"kiboto_session": admin_tok}) as ws:
        ws.send_text('{"type":"mse"}')
        t_msg = ws.receive_text()
        b_msg = ws.receive_bytes()
        assert '"mse"' in t_msg
        assert b_msg.startswith(b"\x00\x00\x00\x18ftyp")
    assert len(seen_urls) == 1
    assert seen_urls[0] == "ws://172.30.9.2:5000/live/mse/api/ws?src=front_door"
    assert closed_upstream["flag"] is True


def test_cameras_ws_proxy_enforces_client_frame_limit_and_handles_upstream_ws_error(
    nvr, client: TestClient, auth_headers: dict[str, str], monkeypatch
):
    from starlette.websockets import WebSocketDisconnect
    from websockets.exceptions import WebSocketException

    _admin_hdr, _alex_hdr, admin_tok = _setup_users(client, auth_headers)
    monkeypatch.setattr(cam_api, "validate_websocket_origin", lambda *a, **k: True)

    class QuietUpstream:
        async def send(self, payload: Any) -> None:
            return None

        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.sleep(0.5)
            raise StopAsyncIteration

    @asynccontextmanager
    async def ok_connect(url: str):
        yield QuietUpstream()

    monkeypatch.setattr(cam_api, "WS_CONNECT", ok_connect)
    # Oversized client->upstream frame (> 64 KiB) closes with 1009
    with client.websocket_connect("/api/cameras/live/front_door/ws", cookies={"kiboto_session": admin_tok}) as ws:
        ws.send_text("x" * (cam_api.WS_CLIENT_MAX_BYTES + 16))
        try:
            msg = ws.receive()
            assert msg["type"] == "websocket.close"
            assert msg["code"] == 1009
        except WebSocketDisconnect as exc:
            assert exc.code == 1009

    # Upstream WebSocketException closes cleanly with 1011
    @asynccontextmanager
    async def boom_connect(url: str):
        raise WebSocketException("upstream drop")
        yield QuietUpstream()  # pragma: no cover

    monkeypatch.setattr(cam_api, "WS_CONNECT", boom_connect)
    try:
        with client.websocket_connect("/api/cameras/live/front_door/ws", cookies={"kiboto_session": admin_tok}) as ws:
            msg = ws.receive()
            assert msg["type"] == "websocket.close"
            assert msg["code"] == 1011
    except WebSocketDisconnect as exc:
        assert exc.code == 1011
