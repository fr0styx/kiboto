"""ADR 0028 F3: a friend's tunnel gets past Kiboto OS's Docker proxy. Its key and serve settings are in a
folder of its own in Kiboto's data, which the proxy holds as the host's; the root service signs a ticket
for exactly that locked-down tunnel (docker_proxy._kiboto_fed_tunnel) and for nothing more. Writing
files into a container stays refused (SEC-25), and the tunnel no longer asks for it."""

import json
import os

import pytest

from backend import config, fsutil
from backend import docker_proxy as dp
from backend.services import elevation_grants, fed_pairing, peer_link
from backend.services import fed_tunnel as tunnel

SHORT = "0a0b0c0d"
LOGIN = "https://home.example.org"
JOIN_KEY = "hskey-auth-" + "Q" * 40


@pytest.fixture
def data(tmp_path, monkeypatch):
    """Kiboto's data folder in a temp folder, protected as the real one is."""
    folder = tmp_path / "data"
    (folder / "federation" / "tunnel-files" / SHORT).mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(folder))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [], raising=False)
    monkeypatch.delenv("KIBOTO_DATA_HOST_PATHS", raising=False)
    monkeypatch.setattr(fsutil, "_PROTECTED", None)
    monkeypatch.setattr(tunnel, "FILES_DIR", str(folder / "federation" / "tunnel-files"))
    monkeypatch.setattr(tunnel.runtime, "in_container", lambda: False)
    monkeypatch.setattr(elevation_grants, "use", lambda digest, **_kw: "")
    monkeypatch.setattr(dp, "TICKET_KEY_PATH", str(tmp_path / "none" / "docker-ticket.key"))
    return folder


def good():
    return tunnel.create_body(SHORT, LOGIN)


def signed(body, short=SHORT):
    return dp.validate_elevation_payload(
        "POST", f"/containers/create?name=kiboto-fed-{short}", json.dumps(body).encode()
    )


def changed(**kw):
    body = good()
    for key, value in kw.items():
        if key in ("Image", "User", "Entrypoint"):
            body[key] = value
        elif key == "files":
            body["HostConfig"]["Mounts"][1].update(value)
        elif key == "state":
            body["HostConfig"]["Mounts"][0].update(value)
        else:
            body["HostConfig"][key] = value
    return body


def test_the_tunnel_is_signed_and_its_folder_is_why(data):
    body = good()
    assert dp.os_reasons("/containers/create", body) == [f"mount {data}/federation/tunnel-files/{SHORT}"]
    assert signed(body) == (True, "")
    assert tunnel.IMAGE == dp.FED_TUNNEL_IMAGE and "@sha256:" in tunnel.IMAGE
    # a friend's backup server's shape is not a tunnel's, nor the reverse
    assert dp._kiboto_fed_backup("/containers/create", body, ["x"]) is False


def test_only_the_locked_down_tunnel_is_signed(data):
    (data / "secret.key").write_text("k")
    files = data / "federation" / "tunnel-files"
    (files / "ffffffff").mkdir()
    os.symlink(str(data), str(files / "eeeeeeee"))  # a link leading out
    refused = [
        changed(Image="tailscale/tailscale:v1.106.6"),  # a tag alone could be moved
        changed(Image="alpine@sha256:" + "d" * 64),
        changed(Entrypoint=["sh", "-c"]),
        changed(User="kiboto"),
        changed(CapAdd=["NET_ADMIN"]),
        changed(CapDrop=[]),
        changed(Privileged=True),
        changed(ReadonlyRootfs=False),
        changed(NetworkMode="host"),
        changed(NetworkMode="bridge"),
        changed(NetworkMode="kiboto-fed-ffffffff"),  # another tunnel's network: not this folder's
        changed(NetworkMode="kiboto-fedbk"),
        changed(SecurityOpt=["no-new-privileges:true", "apparmor=unconfined"]),
        changed(Devices=[{"PathOnHost": "/dev/net/tun"}]),
        changed(VolumesFrom=["kiboto"]),
        changed(PidMode="host"),
        changed(Binds=[f"{data}:/data2"]),
        changed(files={"ReadOnly": False}),
        changed(files={"Target": "/elsewhere"}),
        changed(files={"Source": str(files)}),  # every tunnel's folder
        changed(files={"Source": str(files / "ffffffff")}),  # another tunnel's folder
        changed(files={"Source": str(files / "eeeeeeee")}),
        changed(files={"Source": str(data)}),  # the data folder itself
        changed(files={"Source": str(data / "secret.key")}),
        changed(files={"Source": f"{files}/../../secret.key"}),
        changed(files={"Source": f"{data}/federation/tunnel-filesx/{SHORT}"}),
        changed(files={"Source": f"{data}/federation/backup-keys/{SHORT}"}),
        changed(state={"Source": "kiboto-fed-ffffffff"}),  # another tunnel's sign-in
        changed(state={"VolumeOptions": {"DriverConfig": {"Options": {"o": "bind", "device": "/etc"}}}}),
    ]
    two = good()
    two["HostConfig"]["Mounts"].append({"Type": "bind", "Source": "/etc", "Target": "/host-etc", "ReadOnly": True})
    refused.append(two)
    second = good()
    second["HostConfig"]["Mounts"].append(dict(second["HostConfig"]["Mounts"][1]))
    refused.append(second)
    for body in refused:
        ok, why = signed(body)
        assert ok is False, body
        assert "host's root" in why or "whole network" in why
    # a shape that needs nothing of the host is still no tunnel helper; a body that is no create neither
    assert dp._kiboto_fed_tunnel("/containers/x/exec", good(), []) is False
    bad = good()
    bad["HostConfig"]["Mounts"] = "not a list"
    assert dp._kiboto_fed_tunnel("/containers/create", bad, []) is False


def test_the_header_alone_is_not_enough_on_kiboto_os_and_archives_stay_refused(data):
    body = json.dumps(good()).encode()
    elevated = {dp.ELEVATED_HEADER: "1"}
    assert dp.check_request("POST", "/containers/create", elevated, body, require_ticket=True)[0] is False
    assert dp.check_request("POST", "/containers/create", elevated, body, require_ticket=False)[0] is True
    target = f"/containers/kiboto-fed-{SHORT}/archive?path=/var/lib/tailscale"
    assert dp.check_request("PUT", target, elevated, b"tar", require_ticket=True)[:2] == (
        False,
        "writing files into a container needs confirmation",
    )


class OsProxy:
    """Docker behind Kiboto OS's proxy: a request is forwarded only when the proxy lets it through. An
    elevated create goes on only when the root service would sign its ticket (validate_elevation_payload)."""

    def __init__(self):
        self.containers: dict[str, dict] = {}
        self.refused: list[str] = []

    def _judged(self, method, path, body, headers):
        raw = json.dumps(body).encode() if body is not None else None
        if (headers or {}).get("X-Kiboto-Elevated") == "1":
            ok, why = dp.validate_elevation_payload(method, path, raw)
        else:
            ok, why, _reasons = dp.check_request(method, path, dict(headers or {}), raw, require_ticket=True)
        if not ok:
            self.refused.append(f"{method} {path}: {why}")
        return ok

    def request(self, method, path, body=None, headers=None, **_kw):
        if not self._judged(method, path, body, headers):
            return 403, {"message": "refused by the proxy"}
        if path.startswith("/images/"):
            return 200, {}
        if path == "/networks/kiboto-fed-" + SHORT:
            return 200, {"IPAM": {"Config": [{"Gateway": "172.30.0.1"}]}}
        if method == "POST" and path.startswith("/containers/create"):
            self.containers[path.split("name=")[1]] = {"body": body, "running": False}
            return 201, {"Id": "c1"}
        if method == "POST" and path.endswith("/start"):
            self.containers[path.split("/")[2]]["running"] = True
            return 204, {}
        if method == "GET" and path.startswith("/containers/json"):
            rows = [
                {"Labels": c["body"]["Labels"], "State": "running" if c["running"] else "exited"}
                for c in self.containers.values()
            ]
            return 200, rows
        return 204, {}

    def raw(self, method, path, body=None, timeout=15.0, headers=None):
        ok = self._judged(method, path, None, headers)
        return (200 if ok else 403), b""

    def execute(self, name, argv):
        if "status" in argv:
            return {"success": True, "exit_code": 0, "output": json.dumps({"BackendState": "Running", "Self": {}})}
        self.refused.append(f"exec {argv}")  # nothing else needs to run in the tunnel
        return {"success": False}


def test_every_request_the_tunnel_makes_passes_kiboto_os_proxy(data, tmp_path, monkeypatch):
    from backend import docker_client
    from backend.services import container_mutator, docker_range

    box = OsProxy()
    monkeypatch.setattr(docker_client, "docker_request", box.request)
    monkeypatch.setattr(docker_client, "raw_request", box.raw)
    monkeypatch.setattr(docker_client, "execute_in_container", box.execute)
    monkeypatch.setattr(docker_range, "with_range", lambda body, request: body)
    monkeypatch.setattr(container_mutator, "pull_container_image", lambda image, timeout: True)
    monkeypatch.setattr(peer_link, "SETTINGS_FILE", str(tmp_path / "federation.json"))
    monkeypatch.setattr(peer_link, "LINKS_FILE", str(tmp_path / "links.json"))
    monkeypatch.setattr(fed_pairing, "PAIRING_FILE", str(tmp_path / "pairing.json"))
    peer_link.set_switch(True)
    tunnel.start(SHORT, LOGIN, JOIN_KEY, sleep=lambda s: None)
    assert box.refused == []
    assert box.containers[f"kiboto-fed-{SHORT}"]["running"]
    # the folder the tunnel reads: the serve settings, readable by Kiboto's group alone; the key is gone
    own = data / "federation" / "tunnel-files" / SHORT
    assert sorted(p.name for p in own.iterdir()) == [tunnel.SERVE_FILE]
    assert (own / tunnel.SERVE_FILE).stat().st_mode & 0o777 == 0o640
