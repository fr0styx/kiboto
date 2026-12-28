"""ADR 0009: the app image scan's Trivy runs get past Kiboto's Docker proxy. Their binds are in
Kiboto's data folder, which the proxy holds as the host's; on Kiboto OS the root service signs a
ticket for exactly that locked-down run (docker_proxy._kiboto_trivy) and for nothing more, on the
Companion the elevated header lets it through. Each run is judged here as the real request: the
body app_scan_trivy.spec makes and the headers app_scan_trivy.run sends."""

import base64
import hashlib
import json
import os

import pytest

from backend import config, fsutil
from backend import docker_proxy as dp
from backend.services import app_scan_trivy as tv
from backend.services import elevation_grants, host_door, hw_helper_container, image_ref

A = "sha256:" + "a" * 64
PINNED = dp.TRIVY_IMAGE + "@sha256:" + "d" * 64


@pytest.fixture
def data(tmp_path, monkeypatch):
    """Kiboto's data folder in a temp folder, protected as the real one is."""
    folder = tmp_path / "data"
    (folder / "trivy").mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(folder))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [], raising=False)
    monkeypatch.delenv("KIBOTO_DATA_HOST_PATHS", raising=False)
    monkeypatch.setattr(fsutil, "_PROTECTED", None)  # found again for this folder, restored after
    monkeypatch.setattr(hw_helper_container, "DATA_DIR", str(folder))
    monkeypatch.setattr(tv, "DIR", str(folder / "trivy"))
    monkeypatch.setattr(tv.runtime, "native", lambda: True)
    monkeypatch.setattr(dp, "trivy_ref", lambda **_kw: PINNED)
    # Kiboto's own user on Kiboto OS, also when the tests run as root
    monkeypatch.setattr(tv, "_owner", lambda: "1000:1000")
    monkeypatch.setattr(elevation_grants, "use", lambda digest, **_kw: "")  # no admin allowed anything
    monkeypatch.setattr(dp, "TICKET_KEY_PATH", str(tmp_path / "none" / "docker-ticket.key"))
    assert any(str(folder.resolve()) == d for d in fsutil.protected_dirs())
    return folder


def through_proxy(path, body, headers, enforced):
    """(allowed, why, reasons) for one create as Docker's proxy judges it; on Kiboto OS the elevated
    header first gets a ticket from the root service, as docker_client does."""
    raw = json.dumps(body).encode()
    hdrs = {k.lower(): v for k, v in (headers or {}).items()}
    if enforced and hdrs.get(dp.ELEVATED_HEADER) == "1":
        digest = hashlib.sha256(raw).hexdigest()
        try:
            got = host_door._docker_elevation_ticket("POST", path, digest, base64.b64encode(raw).decode())
        except ValueError as e:
            return False, str(e), []
        hdrs[dp.ELEVATION_TICKET_HEADER] = got["ticket"]
    ok, why, reasons, _forward = dp.judge_request("POST", path, hdrs, raw, require_ticket=enforced)
    return ok, why, reasons


@pytest.fixture
def docker(monkeypatch):
    """A Docker that records each create with its headers and lets every run finish."""
    creates = []

    def request(method, path, body=None, timeout=15.0, headers=None, **_kw):
        if path.startswith("/containers/create"):
            creates.append((path, body, headers))
            return 201, {"Id": "f" * 64}
        if path.endswith("/start"):
            return 204, {}
        if path.endswith("/wait"):
            return 200, {"StatusCode": 0}
        if path.startswith("/containers/json"):
            return 200, []
        return 204, {}

    monkeypatch.setattr(tv.docker_client, "request", request)
    monkeypatch.setattr(tv, "DB_ROOM", {"db": 0, "java-db": 0})
    monkeypatch.setattr(tv, "SPARE", 0)
    monkeypatch.setattr(tv, "export", lambda image_id, dest, **_kw: open(dest, "wb").close())
    return creates


@pytest.mark.parametrize("enforced", [True, False], ids=["kiboto-os", "companion"])
def test_a_real_database_update_and_scan_pass_the_gate(data, docker, enforced):
    tv.update_db(java=True)
    tv.make_sbom(A)
    with pytest.raises(tv.TrivyError, match="no report"):
        tv.match(A)  # this Docker ran nothing, so Trivy wrote no report
    assert len(docker) == 4  # the database, the Java one, the package list, the match
    for path, body, headers in docker:
        assert all(b.startswith(f"{data}/trivy/") for b in body["HostConfig"]["Binds"])
        ok, why, reasons = through_proxy(path, body, headers, enforced)
        assert ok, why
        # the binds are what made it elevated, and nothing else
        assert reasons and all(r.startswith(f"bind {data}/trivy/") for r in reasons)


def good_spec(data):
    return tv.spec(["sbom", "/in/x.cdx.json"], [f"{data}/trivy/cache:/cache", f"{data}/trivy/sbom:/in:ro"], False)


def changed(data, **hc):
    body = good_spec(data)
    for key, value in hc.items():
        if key in ("Image", "User", "Entrypoint"):
            body[key] = value
        else:
            body["HostConfig"][key] = value
    return body


def signed(body):
    return dp.validate_elevation_payload("POST", "/containers/create?name=kiboto-trivy-1a2b", json.dumps(body).encode())


def test_only_the_locked_down_trivy_run_is_signed(data, tmp_path):
    assert signed(good_spec(data)) == (True, "")
    assert signed(tv.spec(["image"], [f"{data}/trivy/cache:/cache"], True)) == (True, "")  # the download
    (data / "secret.key").write_text("k")
    os.symlink(str(data), str(data / "trivy" / "out"))  # a link left in the scan's folder leading out
    refused = [
        changed(data, Image=dp.TRIVY_IMAGE),  # a tag alone could be moved to another image
        changed(data, Image="alpine@sha256:" + "d" * 64),
        changed(data, Image=dp.TRIVY_IMAGE + "@sha256:" + "e" * 64),
        changed(data, Entrypoint=["sh", "-c"]),
        changed(data, User="0:0"),
        changed(data, User="1000:0"),
        changed(data, User="kiboto"),
        changed(data, CapAdd=["CHOWN"]),
        changed(data, CapDrop=[]),
        changed(data, Privileged=True),
        changed(data, ReadonlyRootfs=False),
        changed(data, NetworkMode="host"),
        changed(data, NetworkMode="container:kiboto"),
        changed(data, SecurityOpt=["no-new-privileges:true", "apparmor=unconfined"]),
        changed(data, Devices=[{"PathOnHost": "/dev/dri"}]),
        changed(data, Mounts=[{"Type": "bind", "Source": f"{data}/trivy/cache", "Target": "/c"}]),
        changed(data, VolumesFrom=["kiboto"]),
        changed(data, PidMode="host"),
        changed(data, Binds=[f"{data}:/data"]),  # the data folder itself
        changed(data, Binds=[f"{data}/secret.key:/k"]),  # a sibling of the scan's folder
        changed(data, Binds=[f"{data}/trivy/../secret.key:/k"]),
        changed(data, Binds=[f"{data}/trivy/out/secret.key:/k"]),
        changed(data, Binds=[f"{data}/trivy/cache:/cache", "/etc:/etc"]),
        changed(data, Binds=[f"{data}/trivyx:/x"]),
        changed(data, Binds=[f"{data}/trivy/cache:/cache", "a-volume:/v"]),
        changed(data, Binds=[f"{data}/trivy/cache\x00:/cache"]),  # a name no folder can have
    ]
    for body in refused:
        ok, why = signed(body)
        assert ok is False, body
        assert "host's root" in why or "whole network" in why


def test_without_a_recorded_digest_nothing_is_signed(data, monkeypatch):
    body = good_spec(data)
    monkeypatch.setattr(dp, "trivy_ref", lambda **_kw: dp.TRIVY_IMAGE)
    assert signed(body)[0] is False


def test_the_proxy_reads_the_same_recorded_digest_as_the_scanner(tmp_path, monkeypatch):
    assert tv.IMAGE == dp.TRIVY_IMAGE
    assert dp.trivy_ref() == image_ref.pinned(dp.TRIVY_IMAGE)  # the file this version ships
    digests = tmp_path / "catalog_digests.json"
    monkeypatch.setattr(dp, "DIGESTS_FILE", str(digests))
    assert dp.trivy_ref() == dp.TRIVY_IMAGE  # no file: no digest
    digests.write_text(json.dumps({dp.TRIVY_IMAGE: "sha256:" + "1" * 64}))
    assert dp.trivy_ref() == image_ref.with_digest(dp.TRIVY_IMAGE, "sha256:" + "1" * 64)
    assert tv.image_ref() == dp.trivy_ref()
    digests.write_text(json.dumps({dp.TRIVY_IMAGE: "latest"}))
    assert dp.trivy_ref() == dp.TRIVY_IMAGE


def test_the_header_alone_is_not_enough_on_kiboto_os(data):
    body = json.dumps(good_spec(data)).encode()
    elevated = {dp.ELEVATED_HEADER: "1"}
    assert dp.check_request("POST", "/containers/create", elevated, body, require_ticket=True)[0] is False
    assert dp.check_request("POST", "/containers/create", {}, body, require_ticket=False)[0] is False
    assert dp.check_request("POST", "/containers/create", elevated, body, require_ticket=False)[0] is True
