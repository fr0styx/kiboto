"""ADR 0010: the live stats carry the list of apps (names, images, ports) only to people who may see
the apps. A Family member or a storage/backup Viewer has the system view but not the apps: /stats and
its stream give them everything else, without the `docker` list."""

import asyncio
import json

from backend.api import stats as stats_api
from backend.auth import AuthenticatedPrincipal
from backend.users_db import create_user

APPS = [{"id": "c1", "name": "media-server", "image": "example/media:1", "ports": "8096"}]
FULL = {
    "name": "nas",
    "status": "-- OK",
    "ip": "192.0.2.10",
    "storage": {"used": "1TB", "total": "4TB", "pct": 25},
    "system": {"uptime_str": "2d", "uptime_sec": 172800, "hostname": "nas"},
    "docker": APPS,
    "docker_state": {"available": True},
    "uptime": "2d",
}


def _login(client, username, role_id, password="GoodPass123!"):
    create_user(username, username, password, role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_who_sees_the_apps():
    assert stats_api.sees_apps(AuthenticatedPrincipal(scopes=["*"]))
    assert stats_api.sees_apps(AuthenticatedPrincipal(scopes=["containers:read"]))
    assert stats_api.sees_apps(AuthenticatedPrincipal(scopes=["containers:manage"]))
    assert stats_api.sees_apps(AuthenticatedPrincipal(is_system=True))
    assert not stats_api.sees_apps(AuthenticatedPrincipal(scopes=["system:view", "shares:read"]))


def test_frames_lose_the_list_and_keep_the_rest():
    frame = f"data: {json.dumps(FULL)}\n\n"
    out = stats_api.noapps_payload(frame)
    assert out is not None
    body = json.loads(out[6:])
    assert "docker" not in body and body["ip"] == "192.0.2.10" and body["docker_state"] == {"available": True}
    assert stats_api.noapps_payload(frame) is out  # the same frame is parsed once
    plain = 'data: {"uptime": "3d"}\n\n'
    assert stats_api.noapps_payload(plain) is plain  # nothing to take out
    assert stats_api.noapps_payload('data: {"docker": []}\n\n') is None
    assert stats_api.noapps_payload('data: ["docker"]\n\n') is None
    assert stats_api.noapps_payload('data: {"docker": \n\n') is None
    assert stats_api.noapps_payload(": keepalive\n\n") == ": keepalive\n\n"


def test_stats_for_a_family_member_have_no_app_list(client, monkeypatch):
    monkeypatch.setattr(stats_api, "collect", lambda: dict(FULL))
    adult = client.get("/api/stats", headers=_login(client, "apps_adult", "share_user")).json()
    assert "docker" not in adult and adult["ip"] == "192.0.2.10"
    assert "media-server" not in json.dumps(adult)


def _first_frame(monkeypatch, principal):
    from backend.services.broadcaster import StatsBroadcaster

    class _Req:
        query_params: dict = {}
        headers: dict = {}
        cookies: dict = {}

        async def is_disconnected(self):
            return False

    monkeypatch.setattr(stats_api, "broadcaster", StatsBroadcaster())
    monkeypatch.setattr(stats_api.Z_STATE, "cached_stats", dict(FULL))
    monkeypatch.setattr(stats_api.Z_STATE, "shutting_down", False)

    async def run():
        resp = await stats_api.stats_stream(_Req(), principal)
        gen = resp.body_iterator
        try:
            return await gen.__anext__()
        finally:
            await gen.aclose()

    return json.loads(asyncio.run(run())[6:])


def test_the_stream_gives_the_list_only_to_app_readers(monkeypatch):
    adult = _first_frame(monkeypatch, AuthenticatedPrincipal(scopes=["system:view", "shares:read"]))
    assert "docker" not in adult and adult["ip"] == "192.0.2.10"
    admin = _first_frame(monkeypatch, AuthenticatedPrincipal(scopes=["*"]))
    assert admin["docker"] == APPS


def test_noapps_strips_docker_tel_too():
    tel_only = 'data: {"docker_tel": {"c1": {"cpu_pct": 4.2, "mem_used": 100}}}\n\n'
    assert stats_api.noapps_payload(tel_only) is None

    mixed = 'data: {"docker_tel": {"c1": {"cpu_pct": 4.2}}, "cpu": {"util": 12}}\n\n'
    out = stats_api.noapps_payload(mixed)
    assert out is not None
    body = json.loads(out[6:])
    assert "docker_tel" not in body and body == {"cpu": {"util": 12}}

    assert "docker_tel" not in stats_api.without_apps({"docker_tel": {"c1": {}}, "ip": "192.0.2.10"})


def test_the_stream_strips_docker_tel_for_non_app_readers(monkeypatch):
    from backend.services.broadcaster import StatsBroadcaster

    class _Req:
        query_params: dict = {"v": "2"}
        headers: dict = {}
        cookies: dict = {}

        async def is_disconnected(self):
            return False

    b = StatsBroadcaster()
    monkeypatch.setattr(stats_api, "broadcaster", b)
    monkeypatch.setattr(stats_api.Z_STATE, "cached_stats", dict(FULL))
    monkeypatch.setattr(stats_api.Z_STATE, "shutting_down", False)

    orig_subscribe = b.subscribe

    async def subscribe_with_tel(initial_data=None, version=1):
        q = await orig_subscribe(initial_data, version=version)
        await q.put('data: {"docker_tel": {"c1": {"cpu_pct": 9.1}}}\n\n')
        await q.put('data: {"docker_tel": {"c1": {"cpu_pct": 9.5}}, "cpu": {"util": 15}}\n\n')
        await q.put(None)
        return q

    monkeypatch.setattr(b, "subscribe", subscribe_with_tel)

    async def collect_frames(principal):
        resp = await stats_api.stats_stream(_Req(), principal)
        frames = []
        async for chunk in resp.body_iterator:
            frames.append(json.loads(chunk[6:]))
        return frames

    adult_frames = asyncio.run(collect_frames(AuthenticatedPrincipal(scopes=["system:view", "shares:read"])))
    assert len(adult_frames) == 2
    assert "docker" not in adult_frames[0] and "docker_tel" not in adult_frames[0]
    assert adult_frames[1] == {"cpu": {"util": 15}}

    admin_frames = asyncio.run(collect_frames(AuthenticatedPrincipal(scopes=["*"])))
    assert len(admin_frames) == 3
    assert admin_frames[1] == {"docker_tel": {"c1": {"cpu_pct": 9.1}}}
