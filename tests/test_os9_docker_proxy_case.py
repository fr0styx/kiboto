"""OS9-SECURITY-1/2: the Docker proxy judges a body as Docker reads it (keys in any case, one name
once) and forwards the body it judged; volume creates are read and judged too; a container this
proxy created is judged again at its start on what Docker really holds. Through handle() itself."""

import asyncio
import json
import os
import shutil
import tempfile

import httpx
import pytest

from backend import docker_proxy as dp

CID = "ab" * 32


class _FakeDocker:
    """Answers a create with an id, an inspect with `inspect`, anything else with 200."""

    def __init__(self, inspect=None):
        self.requests = []
        self.inspect = inspect or {}

    async def handle(self, r, w):
        head = await r.readuntil(b"\r\n\r\n")
        lines = head.decode().split("\r\n")
        hdrs = {k.lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:] if ln)}
        body = await r.readexactly(int(hdrs.get("content-length", 0)))
        self.requests.append((lines[0], hdrs, body))
        if lines[0].startswith("GET /containers/") and "/json" in lines[0]:
            out = json.dumps(self.inspect).encode()
            w.write(b"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n" + out)
        else:
            status = b"201 Created" if "/create" in lines[0] else b"200 OK"
            out = json.dumps({"Id": CID, "Warnings": []}).encode() if b"/create" in head else b"{}"
            w.write(b"HTTP/1.1 %s\r\nContent-Length: %d\r\n\r\n%s" % (status, len(out), out))
        await w.drain()
        w.close()

    def bodies(self, word):
        return [json.loads(b) if b else None for line, _h, b in self.requests if word in line]


@pytest.fixture
def proxy(monkeypatch):
    """(send, fake docker): send(method, path, body=dict|bytes, headers) -> httpx.Response, through
    a real proxy server in front of a fake dockerd. Kiboto OS rules (tickets) unless told otherwise."""
    tmp = tempfile.mkdtemp(prefix="k9")
    monkeypatch.setenv("DATA_DIR", tmp)
    monkeypatch.setattr(dp, "_enforced", lambda require_ticket=None: True)
    monkeypatch.setattr(dp, "_GRANTED", {})
    fake = _FakeDocker()

    def send(method, path, body=None, headers=None):
        async def go():
            up, listen = os.path.join(tmp, "up.sock"), os.path.join(tmp, "p.sock")
            upstream = await asyncio.start_unix_server(fake.handle, path=up)
            server = await dp.serve(listen, up)
            try:
                transport = httpx.AsyncHTTPTransport(uds=listen)
                async with httpx.AsyncClient(transport=transport, base_url="http://docker") as c:
                    raw = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
                    hdrs = {"Content-Type": "application/json", **(headers or {})}
                    return await c.request(method, path, content=raw, headers=hdrs)
            finally:
                server.close()
                upstream.close()

        return asyncio.run(go())

    yield send, fake
    shutil.rmtree(tmp, ignore_errors=True)


@pytest.mark.parametrize(
    "body",
    [
        {"Image": "alpine", "HostConfig": {"privileged": True}},
        {"Image": "alpine", "HostConfig": {"binds": ["/:/host"]}},
        {"Image": "alpine", "HostConfig": {"PIDMODE": "host"}},
        {"Image": "alpine", "hostconfig": {"Privileged": True}},
        {"Image": "alpine", "HostConfig": {"Bindſ": ["/etc:/x"]}},  # a letter Go folds to s
        {"Image": "alpine", "HostConfig": {"mounts": [{"type": "bind", "source": "/"}]}},
        {"Image": "alpine", "HostConfig": {"Mounts": [{"Type": "bind", "SOURCE": "/var/run/docker.sock"}]}},
        {
            "Image": "alpine",
            "HostConfig": {
                "Mounts": [
                    {"Type": "volume", "volumeOptions": {"driverConfig": {"options": {"O": "bind", "Device": "/etc"}}}}
                ]
            },
        },
        {"Image": "alpine", "HostConfig": {"devices": [{"pathOnHost": "/dev/sda"}]}},
    ],
)
def test_a_create_with_keys_in_another_case_is_judged_and_refused(proxy, body):
    send, fake = proxy
    res = send("POST", "/v1.43/containers/create", body)
    assert res.status_code == 403 and "need confirmation" in res.json()["message"]
    assert fake.requests == []


@pytest.mark.parametrize(
    "raw",
    [
        b'{"Image":"alpine","HostConfig":{},"hostConfig":{"Privileged":true}}',
        b'{"Image":"alpine","HostConfig":{"Privileged":false,"privileged":true}}',
        b'{"Image":"alpine","HostConfig":{"Privileged":true},"HostConfig":{}}',
        b'{"Image":"alpine","Labels":{"a":"1","a":"2"}}',
        b'{"Image":"alpine","HostConfig":{"Mounts":[{"Type":"volume","type":"bind","Source":"/"}]}}',
    ],
)
def test_a_body_naming_one_setting_twice_is_refused(proxy, raw):
    send, fake = proxy
    res = send("POST", "/containers/create", raw)
    assert res.status_code == 403 and "twice" in res.json()["message"]
    assert fake.requests == []


def test_container_settings_outside_hostconfig_are_refused(proxy):
    send, fake = proxy
    res = send("POST", "/containers/create", {"Image": "alpine", "privileged": True, "Binds": ["/:/h"]})
    assert res.status_code == 403 and "HostConfig" in res.json()["message"]
    assert fake.requests == []


def test_an_exec_with_privileged_in_another_case_is_refused(proxy):
    send, fake = proxy
    res = send("POST", "/v1.43/containers/web/exec", {"Cmd": ["sh"], "privileged": True})
    assert res.status_code == 403 and "privileged exec" in res.json()["message"]
    assert fake.requests == []


def test_the_companion_refuses_the_same_without_its_confirmation(proxy, monkeypatch):
    send, fake = proxy
    monkeypatch.setattr(dp, "_enforced", lambda require_ticket=None: False)
    res = send("POST", "/containers/create", {"Image": "a", "HostConfig": {"capAdd": ["SYS_ADMIN"]}})
    assert res.status_code == 403 and "cap SYS_ADMIN" in res.json()["message"]
    ok = send(
        "POST",
        "/containers/create",
        {"Image": "a", "HostConfig": {"capAdd": ["SYS_ADMIN"]}},
        {"X-Kiboto-Elevated": "1"},
    )
    assert ok.status_code == 201
    assert fake.bodies("/containers/create") == [{"Image": "a", "HostConfig": {"CapAdd": ["SYS_ADMIN"]}}]


def test_a_normal_create_passes_unchanged(proxy):
    send, fake = proxy
    body = {
        "Image": "nginx:1.27",
        "Env": ["TZ=UTC"],
        "Labels": {"com.example.Role": "web", "com.example.role": "kept: labels are a map"},
        "HostConfig": {"Binds": ["appdata:/config"], "PortBindings": {"80/tcp": [{"HostPort": "8080"}]}},
        "NetworkingConfig": {"EndpointsConfig": {"bridge": {}}},
    }
    res = send("POST", "/v1.43/containers/create?name=web", body)
    assert res.status_code == 201
    line, hdrs, raw = fake.requests[0]
    assert line == "POST /v1.43/containers/create?name=web HTTP/1.1"
    assert json.loads(raw) == body and int(hdrs["content-length"]) == len(raw)


def test_a_ticket_is_checked_on_the_bytes_the_root_service_judged(proxy):
    send, fake = proxy
    raw = json.dumps({"Image": "a", "HostConfig": {"Devices": [{"PathOnHost": "/dev/sda"}]}}).encode()
    ticket = dp.mint_elevation_ticket("POST", "/containers/create", raw)
    res = send("POST", "/v1.43/containers/create", raw, {"X-Kiboto-Elevation-Ticket": ticket})
    assert res.status_code == 201
    assert "x-kiboto-elevation-ticket" not in fake.requests[0][1]
    assert dp._GRANTED[CID] == frozenset({"device /dev/sda"})


def test_judge_elevation_reads_keys_as_docker_does():
    raw = json.dumps({"Image": "a", "HostConfig": {"privileged": True, "binds": ["/:/h"]}}).encode()
    ok, _why, needs = dp.judge_elevation("POST", "/v1.43/containers/create", raw)
    assert ok and "privileged" in needs and "bind /" in needs
    twice = b'{"Image":"a","HostConfig":{},"hostconfig":{}}'
    assert dp.judge_elevation("POST", "/containers/create", twice)[:2] == (
        False,
        "the request body names one setting twice",
    )
    assert dp.validate_elevation_payload("POST", "/containers/c/exec", b'{"PRIVILEGED":true}')[0] is False


@pytest.mark.parametrize(
    "raw,why",
    [
        (b"[1]", "not a JSON object"),
        (b"{nope", "not JSON"),
        (b'{"Image":"a","Memory":NaN}', "not JSON"),
        (b'{"Image":"a","HostConfig":[1]}', "must be an object"),
        (b'{"Image":"a","HostConfig":{"Mounts":{"Type":"bind"}}}', "must be a list"),
        (b'{"x":' * 100000 + b"1" + b"}" * 100000, "nested too deeply"),
    ],
)
def test_canonical_body_refuses_what_it_cannot_judge(raw, why):
    with pytest.raises(dp.BodyRefused, match=why):
        dp.canonical_body("/containers/create", raw)


def test_volume_create_bodies_are_read_and_judged(proxy):
    send, fake = proxy
    bind = {"Name": "x", "Driver": "local", "DriverOpts": {"type": "none", "o": "bind", "device": "/etc"}}
    res = send("POST", "/v1.43/volumes/create", bind)
    assert res.status_code == 403 and "volume bind /etc" in res.json()["message"]
    cased = {"Name": "x", "driveropts": {"type": "none", "O": "bind", "Device": "/"}}
    assert send("POST", "/volumes/create", cased).status_code == 403
    assert fake.requests == []
    plain = {"Name": "media-cache", "Labels": {"app": "x"}}
    assert send("POST", "/v1.43/volumes/create", plain).status_code == 201
    assert fake.bodies("/volumes/create") == [plain]


def test_an_update_body_is_judged_and_forwarded_as_judged(proxy):
    send, fake = proxy
    res = send("POST", "/containers/web/update", {"devices": [{"pathOnHost": "/dev/sda"}]})
    assert res.status_code == 403 and "device /dev/sda" in res.json()["message"]
    assert send("POST", "/containers/web/update", {"memory": 268435456}).status_code == 200
    assert fake.bodies("/update") == [{"memory": 268435456}]


def test_a_start_is_refused_when_docker_holds_more_than_the_create_was_allowed(proxy):
    send, fake = proxy
    assert send("POST", "/containers/create?name=web", {"Image": "nginx"}).status_code == 201
    assert dp._GRANTED[CID] == frozenset()
    fake.inspect = {"Id": CID, "Config": {"Image": "nginx"}, "HostConfig": {"Privileged": True, "Binds": None}}
    for action in ("start", "restart"):
        res = send("POST", f"/v1.43/containers/web/{action}")
        assert res.status_code == 403 and "never allowed: privileged" in res.json()["message"]
    assert not any("/start" in line or "/restart" in line for line, _h, _b in fake.requests)


def test_a_start_within_what_was_allowed_goes_through(proxy):
    send, fake = proxy
    dp._grant(CID, ["device /dev/sda", "NetworkMode=container:vpn"])
    fake.inspect = {
        "Id": CID,
        "HostConfig": {
            "Devices": [{"PathOnHost": "/dev/sda"}],
            "NetworkMode": "container:" + "cd" * 32,  # Docker keeps the other container by its id
            "CgroupnsMode": "host",  # Docker's own default on cgroup v1
        },
    }
    assert send("POST", "/containers/web/start").status_code == 200
    # a container this proxy did not create was judged when it was: unchanged
    fake.inspect = {"Id": "ef" * 32, "HostConfig": {"Privileged": True}}
    assert send("POST", "/containers/old/start").status_code == 200


def test_the_grant_table_keeps_the_newest(monkeypatch):
    monkeypatch.setattr(dp, "_GRANTED", {})
    monkeypatch.setattr(dp, "_GRANTED_MAX", 2)
    for n in range(3):
        dp._grant(f"{n}" * 64, [])
    assert list(dp._GRANTED) == ["1" * 64, "2" * 64]
