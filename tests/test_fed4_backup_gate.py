"""ADR 0028 F4: a friend's backup space's server gets past Kiboto OS's Docker proxy. Its password folder
is in Kiboto's data, which the proxy holds as the host's; the root service signs a ticket for exactly
that locked-down server (docker_proxy._kiboto_fed_backup) and for nothing more. Writing files into a
container stays refused (SEC-25)."""

import json
import os

import pytest

from backend import config, fsutil
from backend import docker_proxy as dp
from backend.services import elevation_grants
from backend.services import fed_backup_server as server

SHORT = "eeeeeeee"


@pytest.fixture
def data(tmp_path, monkeypatch):
    """Kiboto's data folder in a temp folder, protected as the real one is."""
    folder = tmp_path / "data"
    (folder / "federation" / "backup-keys" / SHORT).mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(folder))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [], raising=False)
    monkeypatch.delenv("KIBOTO_DATA_HOST_PATHS", raising=False)
    monkeypatch.setattr(fsutil, "_PROTECTED", None)
    monkeypatch.setattr(server, "KEYS_DIR", str(folder / "federation" / "backup-keys"))
    monkeypatch.setattr(server.runtime, "in_container", lambda: False)
    monkeypatch.setattr(elevation_grants, "use", lambda digest, **_kw: "")
    monkeypatch.setattr(dp, "TICKET_KEY_PATH", str(tmp_path / "none" / "docker-ticket.key"))
    return folder


def good(tmp_path, tidy=False):
    return server.create_body(SHORT, str(tmp_path / "pool" / f"kiboto-friend-{SHORT}"), 1024**3, tidy)


def signed(body):
    return dp.validate_elevation_payload(
        "POST", f"/containers/create?name={server.name(SHORT)}", json.dumps(body).encode()
    )


def changed(tmp_path, **kw):
    body = good(tmp_path)
    for key, value in kw.items():
        if key in ("Image", "User", "Entrypoint", "Cmd"):
            body[key] = value
        elif key == "keys":
            body["HostConfig"]["Mounts"][1].update(value)
        else:
            body["HostConfig"][key] = value
    return body


def test_the_server_is_signed_and_its_mount_is_why(data, tmp_path):
    for body in (good(tmp_path), good(tmp_path, tidy=True)):
        assert dp.os_reasons("/containers/create", body) == [f"mount {data}/federation/backup-keys/{SHORT}"]
        assert signed(body) == (True, "")
    assert server.IMAGE == dp.FED_BACKUP_IMAGE and "@sha256:" in server.IMAGE


def test_only_the_locked_down_server_is_signed(data, tmp_path):
    (data / "secret.key").write_text("k")
    os.symlink(str(data), str(data / "federation" / "backup-keys" / "ffffffff"))  # a link leading out
    keys = data / "federation" / "backup-keys"
    refused = [
        changed(tmp_path, Image="restic/rest-server:0.15.0"),  # a tag alone could be moved
        changed(tmp_path, Image="alpine@sha256:" + "d" * 64),
        changed(tmp_path, Entrypoint=["sh", "-c"]),
        changed(tmp_path, Cmd=["sh", "-c", "cat /etc/kiboto-rest/htpasswd"]),
        changed(tmp_path, User="kiboto"),
        changed(tmp_path, CapAdd=["DAC_OVERRIDE"]),
        changed(tmp_path, CapDrop=[]),
        changed(tmp_path, Privileged=True),
        changed(tmp_path, ReadonlyRootfs=False),
        changed(tmp_path, NetworkMode="host"),
        changed(tmp_path, NetworkMode="bridge"),
        changed(tmp_path, SecurityOpt=["no-new-privileges:true", "apparmor=unconfined"]),
        changed(tmp_path, Devices=[{"PathOnHost": "/dev/sda"}]),
        changed(tmp_path, VolumesFrom=["kiboto"]),
        changed(tmp_path, PidMode="host"),
        changed(tmp_path, Binds=[f"{data}:/data2"]),
        changed(tmp_path, keys={"ReadOnly": False}),
        changed(tmp_path, keys={"Target": "/elsewhere"}),
        changed(tmp_path, keys={"Source": str(keys)}),  # every account's folder
        changed(tmp_path, keys={"Source": str(data)}),  # the data folder itself
        changed(tmp_path, keys={"Source": str(data / "secret.key")}),
        changed(tmp_path, keys={"Source": f"{keys}/../../secret.key"}),
        changed(tmp_path, keys={"Source": f"{keys}/ffffffff/secret.key"}),
        changed(tmp_path, keys={"Source": f"{data}/federation/backup-keysx/{SHORT}"}),
    ]
    two = good(tmp_path)
    two["HostConfig"]["Mounts"].append({"Type": "bind", "Source": "/etc", "Target": "/host-etc", "ReadOnly": True})
    refused.append(two)
    second = good(tmp_path)
    second["HostConfig"]["Mounts"].append(dict(second["HostConfig"]["Mounts"][1]))
    refused.append(second)
    for body in refused:
        ok, why = signed(body)
        assert ok is False, body
        assert "host's root" in why or "whole network" in why


def test_the_header_alone_is_not_enough_on_kiboto_os_and_archives_stay_refused(data, tmp_path):
    body = json.dumps(good(tmp_path)).encode()
    elevated = {dp.ELEVATED_HEADER: "1"}
    assert dp.check_request("POST", "/containers/create", elevated, body, require_ticket=True)[0] is False
    assert dp.check_request("POST", "/containers/create", elevated, body, require_ticket=False)[0] is True
    target = f"/containers/{server.name(SHORT)}/archive?path={server.SECRETS}"
    assert dp.check_request("PUT", target, elevated, b"tar", require_ticket=True)[:2] == (
        False,
        "writing files into a container needs confirmation",
    )
