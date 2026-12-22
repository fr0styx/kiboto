"""Headscale H1: Kiboto's own remote access server, off by default. The config it writes (golden),
the container it asks for, its own certificate through a fake ACME, the firewall's `headscale`
ports only while it is on, the local adapter's commands, and the routes."""

import base64
import datetime as dt
import json
import logging
import os
import re
import shutil
import subprocess

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from backend import docker_proxy
from backend.services import (
    acme_dns,
    ddns,
    elevation_password,
    exposure,
    firewall,
    headscale_api,
    headscale_config,
    headscale_server,
    headscale_state,
    nas_name,
)

GOLDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden")
NAME = "home.duckdns.org"
SECRET_KEY = "hskey-auth-0123456789abcdef0123456789abcdef"  # a made-up auth key: never logged


def _golden(name):
    with open(os.path.join(GOLDEN, name), encoding="utf-8") as f:
        return f.read()


# ------------------------------------------------------------------------------------- the config
def test_the_config_for_each_version_is_the_recorded_one():
    p = headscale_config.Params(NAME, "den")
    assert headscale_config.render("0.29", p) == _golden("headscale-0.29.yaml")
    assert headscale_config.render("0.30", p) == _golden("headscale-0.30.yaml")
    assert headscale_config.derp_file("0.30") == _golden("headscale-0.30-derp.yaml")
    assert headscale_config.derp_file("0.29") is None  # 0.29 reads no region scores


def test_the_config_keeps_what_the_owner_chose():
    text = headscale_config.render("0.29", headscale_config.Params("NAS.Example.com.", "Den"))
    assert 'server_url: "https://nas.example.com"' in text and 'base_domain: "den.internal"' in text
    assert "verify_clients: true" in text and "region_id: 999" in text and '"0.0.0.0:3478"' in text
    assert "- https://controlplane.tailscale.com/derpmap/default" in text  # Tailscale's relays, always
    assert "  expiry: 0\n" in text  # no forced re-login
    assert 'metrics_listen_addr: ""' in text and "8080" not in text and "9090" not in text
    assert "disable_check_updates: true" in text and "logtail:\n  enabled: false" in text
    assert "api_key" not in text and "acme" not in text and "tls_letsencrypt" not in text


@pytest.mark.parametrize(
    "host, nas",
    [("", "den"), ("localhost", "den"), ("-x.example.com", "den"), ("den.internal", "den"), (NAME, "bad name")],
)
def test_a_bad_name_is_refused(host, nas):
    with pytest.raises(headscale_config.ConfigRefused):
        headscale_config.render("0.29", headscale_config.Params(host, nas))


def test_an_unknown_version_and_an_unsafe_config_are_refused():
    with pytest.raises(headscale_config.ConfigRefused, match="0.31"):
        headscale_config.render("0.31", headscale_config.Params(NAME, "den"))
    good = headscale_config.render("0.29", headscale_config.Params(NAME, "den"))
    assert headscale_config.refused("0.29", good) == ""
    cases = {
        good.replace("tls_cert_path: /etc/headscale/tls/cert.pem\n", ""): "certificate",
        good.replace('metrics_listen_addr: ""', 'metrics_listen_addr: "127.0.0.1:9090"'): "metrics",
        good.replace('listen_addr: "0.0.0.0:443"', 'listen_addr: "0.0.0.0:8080"'): "port 443",
        good.replace("verify_clients: true", "verify_clients: false"): "this network's devices",
        good.replace("disable_check_updates: true", "disable_check_updates: false"): "update check",
        good + "acme_email: x@example.com\n": "acme_email",
        good + "grpc_allow_insecure: true\n": "grpc_allow_insecure",
        good + 'other_addr: "0.0.0.0:8080"\n': "8080",
    }
    for text, why in cases.items():
        assert why in headscale_config.refused("0.29", text)
    v30 = headscale_config.render("0.30", headscale_config.Params(NAME, "den"))
    assert headscale_config.refused("0.30", v30) == ""
    assert "certificate" in headscale_config.refused(
        "0.30", v30.replace("  key_path: /etc/headscale/tls/key.pem\n", "")
    )
    assert "update check" in headscale_config.refused(
        "0.30", v30.replace("check_updates: false", "check_updates: true")
    )


# ---------------------------------------------------------------------------- shared test machine
class FakeDocker:
    def __init__(self):
        self.exists, self.running, self.image, self.calls, self.images = False, False, "", [], set()

    def __call__(self, method, path, body=None, headers=None):
        self.calls.append((method, path, body, headers))
        if path == f"/containers/{headscale_server.CONTAINER}/json":
            if not self.exists:
                return 404, {}
            return 200, {"State": {"Running": self.running}, "Config": {"Image": self.image}}
        if path.startswith("/images/") and path.endswith("/json"):
            return (200, {}) if path[len("/images/") : -len("/json")] in self.images else (404, {})
        if path.startswith("/containers/create"):
            self.exists, self.image = True, body["Image"]
            return 201, {"Id": "abc"}
        if path.endswith("/start") or "/restart" in path:
            self.running = True
            return 204, {}
        if "/stop" in path:
            self.running = False
            return 204, {}
        if method == "DELETE":
            self.exists = self.running = False
            return 204, {}
        return 200, {}

    def made(self):
        return [c for c in self.calls if c[1].startswith("/containers/create")]


class Adapter:
    def __init__(self, ok=True):
        self.ok = ok

    def ping(self):
        return self.ok


def _self_signed(name, days=90):
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(7)
        .not_valid_before(now)
        .not_valid_after(now + dt.timedelta(days=days))
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM)


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "headscale"
    monkeypatch.setattr(headscale_state, "HOME", str(home))
    monkeypatch.setattr(headscale_state, "STATE_FILE", str(home / "state.json"))
    monkeypatch.setattr(firewall, "STATE_FILE", str(tmp_path / "firewall.json"))
    monkeypatch.setattr(acme_dns, "TLS_DIR", str(tmp_path / "tls"))
    monkeypatch.setattr(acme_dns, "STATE_FILE", str(tmp_path / "tls" / "state.json"))
    docker = FakeDocker()
    monkeypatch.setattr(headscale_server, "_docker", docker)
    monkeypatch.setattr(headscale_server.runtime, "in_container", lambda: False)
    monkeypatch.setattr(ddns, "public_state", lambda: {"hostname": NAME, "token_set": True})
    monkeypatch.setattr(nas_name, "config", lambda: {"name": "den"})
    monkeypatch.setattr(elevation_password, "enforced", lambda: False)
    monkeypatch.setattr(headscale_server.headscale_api, "adapter", lambda minor, socket_path="": Adapter())
    pulls = []

    def pull(image, timeout=0):
        pulls.append(image)
        docker.images.add(image)
        return True

    from backend.services import container_mutator

    monkeypatch.setattr(container_mutator, "pull_container_image", pull)
    orders = []

    def order(names, staging, **kw):
        orders.append((list(names), staging))
        key = ec.generate_private_key(ec.SECP256R1()).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
        return _self_signed(names[0]), key, 2_000_000_000.0

    monkeypatch.setattr(acme_dns, "order", order)
    applied = []
    monkeypatch.setattr(firewall, "capability", lambda: (True, ""))
    monkeypatch.setattr(firewall, "apply", lambda st, run=None: applied.append(st))
    return {"docker": docker, "pulls": pulls, "orders": orders, "applied": applied, "home": home}


# ----------------------------------------------------------------------------------- the container
def test_the_container_is_pinned_and_asks_for_the_least(env):
    body = headscale_server.create_body()
    assert re.fullmatch(r"ghcr\.io/juanfont/headscale@sha256:[0-9a-f]{64}", body["Image"])
    assert headscale_server.IMAGE.endswith(headscale_server.DIGEST) and headscale_server.VERSION == "0.29.9"
    hc = body["HostConfig"]
    assert hc["NetworkMode"] == "host" and hc["CapDrop"] == ["ALL"] and hc["CapAdd"] == ["NET_BIND_SERVICE"]
    assert hc["ReadonlyRootfs"] is True and hc["SecurityOpt"] == ["no-new-privileges:true"]
    assert not hc.get("Privileged") and not hc.get("Devices") and not hc.get("PidMode")
    assert hc["Memory"] == 256 * 1024 * 1024 and hc["PidsLimit"] == 256
    assert body["Cmd"] == ["serve"] and "Env" not in body and "Entrypoint" not in body
    folders = headscale_server.folders()
    assert hc["Binds"] == [
        f"{folders['etc']}:/etc/headscale:ro",
        f"{folders['tls']}:/etc/headscale/tls:ro",
        f"{folders['lib']}:/var/lib/headscale",
        f"{folders['run']}:/var/run/headscale",
    ]
    assert not any("docker.sock" in b or b.startswith("/:") for b in hc["Binds"])
    assert body["User"] == f"0:{os.getgid()}"
    # what Kiboto's Docker guard sees in it: the host's network, nothing that is the host's root
    reasons = docker_proxy.elevated_reasons("/containers/create", body)
    assert "NetworkMode=host" in reasons
    assert not [r for r in reasons if r.startswith(("cap ", "privileged", "security-opt", "device"))]


def test_on_the_companion_the_folders_are_the_hosts(env, monkeypatch):
    monkeypatch.setattr(headscale_server.runtime, "in_container", lambda: True)
    monkeypatch.setattr(headscale_server.runtime, "own_container_refs", lambda: ("kiboto",))
    data = os.path.dirname(headscale_state.HOME)
    mounts = {"Mounts": [{"Destination": data, "Source": "/mnt/user/appdata/kiboto"}]}
    env["docker"].calls.clear()
    real = env["docker"]

    def docker(method, path, body=None, headers=None):
        if path == "/containers/kiboto/json":
            return 200, mounts
        return real(method, path, body, headers)

    monkeypatch.setattr(headscale_server, "_docker", docker)
    binds = headscale_server.create_body()["HostConfig"]["Binds"]
    assert binds[0] == "/mnt/user/appdata/kiboto/headscale/etc:/etc/headscale:ro"
    mounts["Mounts"] = []
    with pytest.raises(headscale_server.HeadscaleError) as e:
        headscale_server.create_body()
    assert e.value.code == "no_host_path"


def test_off_by_default_and_nothing_is_made(env):
    st = headscale_server.status()
    assert st["state"] == "off" and st["enabled"] is False and st["outside"] is False
    assert st["ports"] == {"tcp": [443], "udp": [3478]} and st["version"] == "0.29.9"
    assert env["docker"].made() == [] and not env["home"].exists()


def test_turning_on_needs_a_dynamic_dns_name(env, monkeypatch):
    monkeypatch.setattr(ddns, "public_state", lambda: {"hostname": "", "token_set": False})
    with pytest.raises(headscale_server.HeadscaleError) as e:
        headscale_server.turn_on()
    assert e.value.code == "needs_name" and env["docker"].made() == [] and env["orders"] == []


def test_turning_on_makes_the_certificate_the_files_and_the_container(env):
    st = headscale_server.turn_on(staging=True, now=1_000_000.0)
    assert st["state"] == "running" and st["enabled"] is True and st["hostname"] == NAME
    assert env["orders"] == [([NAME], True)]  # exactly the name, its own order
    assert env["pulls"] == [headscale_server.IMAGE]
    (create,) = env["docker"].made()
    assert create[3] == {"X-Kiboto-Elevated": "1"} and create[2] == headscale_server.create_body()
    folders = headscale_server.folders()
    with open(os.path.join(folders["etc"], "config.yaml"), encoding="utf-8") as f:
        assert f.read() == _golden("headscale-0.29.yaml")
    with open(os.path.join(folders["etc"], "policy.hujson"), encoding="utf-8") as f:
        assert '"grants": []' in f.read()  # nothing reaches anything yet
    assert not os.path.exists(os.path.join(folders["etc"], "derp.yaml"))
    assert os.path.isdir(os.path.join(folders["etc"], "tls"))  # tls's mount point inside etc
    modes = {k: os.stat(p).st_mode & 0o777 for k, p in folders.items()}
    assert modes == {"etc": 0o750, "tls": 0o750, "lib": 0o770, "run": 0o770}
    # the folder above them is Kiboto's alone: the server gets its four through its mounts
    assert os.stat(headscale_state.HOME).st_mode & 0o777 == 0o700
    cert, key = headscale_server.cert_paths()
    assert os.stat(key).st_mode & 0o777 == 0o640 and os.stat(cert).st_mode & 0o777 == 0o640
    assert not os.path.exists(acme_dns.cert_paths()[1])  # the web page's key is not this one
    # a second turn on keeps the certificate and the container, and restarts it to read its files
    env["orders"].clear()
    env["docker"].calls.clear()
    headscale_server.turn_on(staging=True, now=1_000_100.0)
    assert env["orders"] == [] and env["docker"].made() == []
    assert any("/restart" in c[1] for c in env["docker"].calls)


def test_a_container_of_another_pinned_image_is_made_again(env):
    env["docker"].exists, env["docker"].running, env["docker"].image = (
        True,
        True,
        "ghcr.io/juanfont/headscale@sha256:" + "0" * 64,
    )
    headscale_server.turn_on(now=1.0)
    methods = [(m, p.split("?")[0]) for m, p, _b, _h in env["docker"].calls]
    assert ("DELETE", f"/containers/{headscale_server.CONTAINER}") in methods
    assert env["docker"].image == headscale_server.IMAGE


def test_kiboto_os_asks_for_the_password_before_anything_happens(env, monkeypatch):
    monkeypatch.setattr(elevation_password, "enforced", lambda: True)
    with pytest.raises(elevation_password.PasswordNeeded) as e:
        headscale_server.turn_on()
    assert "NetworkMode=host" in e.value.reasons
    assert env["orders"] == [] and env["pulls"] == [] and env["docker"].made() == []
    granted = []
    monkeypatch.setattr(
        elevation_password.door, "call", lambda op, **kw: granted.append((op, kw["digests"])) or {"granted": 1}
    )
    reauth = elevation_password.Reauth("u1", "pw")
    headscale_server.turn_on(reauth, now=1.0)
    (create,) = env["docker"].made()
    assert granted == [("docker.elevation_grant", [elevation_password.digest(create[2])])]


def test_a_failed_certificate_stops_before_the_container(env, monkeypatch):
    def refused(names, staging, **kw):
        raise RuntimeError("Let's Encrypt refused: rate limited")

    monkeypatch.setattr(acme_dns, "order", refused)
    with pytest.raises(headscale_server.HeadscaleError) as e:
        headscale_server.turn_on(now=1.0)
    assert e.value.code == "cert_failed" and "rate limited" in str(e.value)
    assert env["docker"].made() == [] and headscale_state.state()["enabled"] is False
    assert headscale_server.status()["cert"]["error"].endswith("rate limited")


def test_states_while_on(env, monkeypatch):
    headscale_server.turn_on(now=1.0)
    monkeypatch.setattr(headscale_server.headscale_api, "adapter", lambda minor, socket_path="": Adapter(False))
    assert headscale_server.status()["state"] == "starting"
    env["docker"].running = False
    assert headscale_server.status()["state"] == "stopped" and headscale_server.public_now() is False
    env["docker"].exists = False
    assert headscale_server.status()["state"] == "missing"


def test_the_container_failing_is_said(env, monkeypatch):
    real = env["docker"]

    def no_create(method, path, body=None, headers=None):
        if path.startswith("/containers/create"):
            return 409, {"message": "name in use"}
        return real(method, path, body, headers)

    monkeypatch.setattr(headscale_server, "_docker", no_create)
    with pytest.raises(headscale_server.HeadscaleError, match="name in use"):
        headscale_server.turn_on(now=1.0)

    def no_start(method, path, body=None, headers=None):
        if path.endswith("/start"):
            return 500, {}
        return real(method, path, body, headers)

    monkeypatch.setattr(headscale_server, "_docker", no_start)
    with pytest.raises(headscale_server.HeadscaleError) as e:
        headscale_server.turn_on(now=1.0)
    assert e.value.code == "start_failed"

    def no_image(method, path, body=None, headers=None):
        if path.startswith("/images/"):
            return 404, {}
        return real(method, path, body, headers)

    real.exists = False
    monkeypatch.setattr(headscale_server, "_docker", no_image)
    with pytest.raises(headscale_server.HeadscaleError) as e:
        headscale_server.turn_on(now=1.0)
    assert e.value.code == "pull_failed"


def test_docker_away_is_said_not_raised_as_a_500(env, monkeypatch):
    from backend import docker_client

    def away(*a, **k):
        raise RuntimeError("Docker socket not reachable")

    monkeypatch.undo()  # the real _docker, over a docker_request that fails
    monkeypatch.setattr(docker_client, "docker_request", away)
    assert headscale_server.container() == {"exists": False, "running": False, "image": "", "version": ""}
    with pytest.raises(headscale_server.HeadscaleError) as e:
        headscale_server._docker("GET", "/x")
    assert e.value.code == "no_docker"


# ---------------------------------------------------------------------- the certificate (fake ACME)
def _unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class FakeAcme:
    """A directory, an account, one order for one name with a DNS check, then the chain."""

    D = "https://acme.test/dir"

    def __init__(self):
        self.csr_names = None
        self.posts = []

    def __call__(self, method, url, headers, body):
        h = {"replay-nonce": "n1"}
        if method == "GET":
            return 200, json.dumps({"newNonce": "u/nonce", "newAccount": "u/acct", "newOrder": "u/order"}), h
        if method == "HEAD":
            return 200, "", h
        req = json.loads(body)
        payload = json.loads(_unb64(req["payload"])) if req["payload"] else None
        self.posts.append((url, payload))
        if url.endswith("/acct"):
            return 201, "{}", {**h, "location": "u/acct/1"}
        if url.endswith("/order"):
            assert payload["identifiers"] == [{"type": "dns", "value": NAME}]
            return (
                201,
                json.dumps({"authorizations": ["u/authz/1"], "finalize": "u/fin"}),
                {**h, "location": "u/order/1"},
            )
        if url.endswith("/authz/1"):
            ch = {"type": "dns-01", "token": "tok", "url": "u/ch/1"}
            return 200, json.dumps({"status": "valid" if len(self.posts) > 4 else "pending", "challenges": [ch]}), h
        if url.endswith("/ch/1"):
            return 200, "{}", h
        if url.endswith("/fin"):
            csr = x509.load_der_x509_csr(_unb64(payload["csr"]))
            self.csr_names = csr.extensions.get_extension_for_class(
                x509.SubjectAlternativeName
            ).value.get_values_for_type(x509.DNSName)
            return 200, json.dumps({"status": "processing"}), h
        if url.endswith("/order/1"):
            return 200, json.dumps({"status": "valid", "certificate": "u/cert/1"}), h
        if url.endswith("/cert/1"):
            return 200, _self_signed(NAME).decode(), h
        return 404, "{}", h


def test_its_own_certificate_through_the_dns_check(tmp_path, monkeypatch):
    home = tmp_path / "headscale"
    monkeypatch.setattr(headscale_state, "HOME", str(home))
    monkeypatch.setattr(headscale_state, "STATE_FILE", str(home / "state.json"))
    monkeypatch.setattr(acme_dns, "TLS_DIR", str(tmp_path / "tls"))
    monkeypatch.setattr(acme_dns, "LE", FakeAcme.D)
    monkeypatch.setattr(ddns, "STATE_FILE", str(tmp_path / "ddns.json"))
    ddns.save(True, "duckdns", "home", "duck-token")
    fake = FakeAcme()
    txt = []

    def dns(method, url, headers, body):
        txt.append(url)
        return 200, "OK"

    why = headscale_server.issue_cert(NAME, False, 100.0, http3=fake, http=dns, sleep=lambda s: None)
    assert why == "" and fake.csr_names == [NAME]  # exactly the name, no wildcard
    assert "txt=" in txt[0] and "clear=true" in txt[-1]  # the record is set, then removed
    st = headscale_state.state()
    assert st["hostname"] == NAME and st["cert_not_after"] > 100.0 and st["cert_error"] == ""
    cert, key = headscale_server.cert_paths()
    with open(key, "rb") as f:
        assert serialization.load_pem_private_key(f.read(), None)
    assert {os.stat(p).st_mode & 0o777 for p in (cert, key)} == {0o640}  # the group's, no one else's
    assert not os.path.exists(os.path.join(str(tmp_path / "tls"), "key.pem"))  # the web page's key untouched
    # a failure is kept and said
    why = headscale_server.issue_cert(
        NAME, False, 200.0, http3=lambda *a: (503, "", {}), http=dns, sleep=lambda s: None
    )
    assert "could not be reached" in why and headscale_state.state()["cert_error"] == why


def test_renewal_is_once_a_day_when_30_days_are_left(env):
    headscale_server.turn_on(now=1_000_000.0)
    not_after = headscale_state.state()["cert_not_after"]
    env["orders"].clear()
    assert headscale_server.renew_if_due(now=1_000_000.0 + 3600) is False  # tried within the day
    assert headscale_server.renew_if_due(now=not_after - 60 * 86400) is False  # 60 days left
    env["docker"].calls.clear()
    assert headscale_server.renew_if_due(now=not_after - 10 * 86400) is True
    assert env["orders"] == [([NAME], False)]
    assert any("/restart" in c[1] for c in env["docker"].calls)  # 0.29 reads it at its start
    headscale_server.turn_off()
    assert headscale_server.renew_if_due(now=not_after - 5 * 86400) is False  # off: never asked


# ------------------------------------------------------------------------------------ the firewall
def test_the_firewall_opens_its_ports_only_while_it_is_on(env):
    ticked = {"enabled": True, "outside": {"headscale": True}}
    assert "# headscale, from outside" not in firewall.ruleset(ticked, onlink=())  # off
    headscale_server.turn_on(now=1.0)
    rules = firewall.ruleset(ticked, onlink=())
    assert "    tcp dport { 443 } accept  # headscale, from outside" in rules
    assert "    udp dport { 3478 } accept  # headscale, from outside" in rules
    assert "# headscale, from outside" not in firewall.ruleset({"enabled": True, "outside": {}}, onlink=())
    assert headscale_server.status()["outside"] is False  # turning it on opens nothing
    firewall.save(True, {"headscale": True})
    assert headscale_server.status()["outside"] is True
    env["applied"].clear()
    st = headscale_server.turn_off()
    assert st["outside"] is False and firewall.state()["outside"]["headscale"] is False
    assert env["applied"] and env["applied"][0]["outside"]["headscale"] is False  # closed first
    assert env["docker"].running is False and st["state"] == "off"
    assert headscale_state.state()["hostname"] == NAME  # kept for next time


def test_turning_off_a_server_that_never_ran_leaves_no_folder(env):
    """Off on a box where it was never on: nothing to record, so no empty folder of its own."""
    st = headscale_server.turn_off()
    assert st["state"] == "off" and not env["home"].exists()
    assert headscale_state.state()["enabled"] is False and not env["home"].exists()
    headscale_state.update(hostname=NAME)  # a real change is kept
    assert headscale_state.state()["hostname"] == NAME and env["home"].exists()


def test_turning_on_loads_a_kept_tick_again(env, monkeypatch):
    loads = []
    monkeypatch.setattr(firewall, "keep_current", lambda run=None: loads.append(1) or True)
    headscale_server.turn_on(now=1.0)
    assert loads == [1]

    def broken(run=None):
        raise RuntimeError("door away")

    monkeypatch.setattr(firewall, "keep_current", broken)
    headscale_server.turn_on(now=2.0)  # said in the log, the server is on anyway
    assert headscale_state.is_on()

    def refused(enabled, outside, **kw):
        raise ValueError("no")

    firewall.save(True, {"headscale": True})
    monkeypatch.setattr(firewall, "save", refused)
    headscale_server.turn_off()  # the tick stays but counts for nothing while off
    assert "# headscale" not in firewall.ruleset(firewall.state(), onlink=())


# ------------------------------------------------------------------------------------ the exposure
def test_the_exposure_summary_names_the_server():
    x = exposure.judge("NoState", False, [], False, set(), None, own_server=True)
    assert x["level"] == "public" and x["own_server"] is True and x["tone"] == "neutral"
    assert exposure.judge("NoState", False, [], False, set(), None)["own_server"] is False


def test_public_now_follows_the_server(env):
    assert headscale_server.public_now() is False
    headscale_server.turn_on(now=1.0)
    assert headscale_server.public_now() is True


# ------------------------------------------------------------------------------------- the adapter
class Run:
    def __init__(self, out="[]", code=0):
        self.out, self.code, self.argv = out, code, []

    def __call__(self, argv):
        self.argv.append(argv)
        return self.code, self.out


def test_the_029_commands(caplog):
    run = Run(json.dumps([{"id": 3, "name": "kb-1", "display_name": "Sam"}]))
    api = headscale_api.Exec029(run)
    assert api.users() == [{"id": "3", "name": "kb-1", "display_name": "Sam"}] and api.ping() is True
    run.out = json.dumps({"id": 4, "name": "kb-2"})
    assert api.create_user("kb-2", "  Den  ")["id"] == "4"
    run.out = json.dumps({"id": 9, "key": SECRET_KEY, "expiration": {"seconds": 1700}})
    with caplog.at_level(logging.DEBUG):
        key = api.create_key(user_id="3", minutes=15)
        tagged = api.create_key(tags=["tag:nas"], minutes=10)
    assert key == {"id": "9", "key": SECRET_KEY, "expires": 1700.0} and tagged["key"] == SECRET_KEY
    assert SECRET_KEY not in caplog.text
    run.out = "{}"
    api.expire_key("9")
    api.expire_node("12")
    api.delete_node("12")
    run.out = json.dumps({"id": 12, "name": "iphone", "given_name": "sams-iphone", "user": {"id": 3, "name": "kb-1"}})
    assert api.register("AbCdEf123456", "kb-1")["name"] == "sams-iphone"
    run.out = ""
    assert api.check_policy("/etc/headscale/policy.next.hujson") == ""
    assert run.argv == [
        ["headscale", "users", "list", "-o", "json"],
        ["headscale", "users", "list", "-o", "json"],
        ["headscale", "users", "create", "kb-2", "--display-name", "Den", "-o", "json"],
        ["headscale", "preauthkeys", "create", "--expiration", "15m", "--user", "3", "-o", "json"],
        ["headscale", "preauthkeys", "create", "--expiration", "10m", "--tags", "tag:nas", "-o", "json"],
        ["headscale", "preauthkeys", "expire", "--id", "9", "-o", "json"],
        ["headscale", "nodes", "expire", "--identifier", "12", "-o", "json"],
        ["headscale", "nodes", "delete", "--identifier", "12", "--force", "-o", "json"],
        ["headscale", "auth", "register", "--auth-id", "AbCdEf123456", "--user", "kb-1", "-o", "json"],
        [
            "headscale",
            "policy",
            "check",
            "--bypass-grpc-and-access-database-directly",
            "-f",
            "/etc/headscale/policy.next.hujson",
        ],
    ]
    assert not any(SECRET_KEY in " ".join(a) for a in run.argv)  # Kiboto sends no secret at all


def test_029_nodes_and_their_names():
    raw = {
        "id": 12,
        "name": "iphone",
        "given_name": "sams-iphone",
        "user": {"id": 3, "name": "kb-1"},
        "ip_addresses": ["100.64.0.2", "fd7a:115c:a1e0::2"],
        "online": True,
        "last_seen": {"seconds": 1700000000, "nanos": 5},
        "tags": ["tag:nas"],
    }
    api = headscale_api.Exec029(Run("warning: config\n" + json.dumps([raw])))
    (n,) = api.nodes()
    assert n == {
        "id": "12",
        "name": "sams-iphone",
        "hostname": "iphone",
        "user": "kb-1",
        "user_id": "3",
        "tags": ["tag:nas"],
        "ips": ["100.64.0.2", "fd7a:115c:a1e0::2"],
        "online": True,
        "last_seen": 1700000000.0,
        "expiry": 0.0,
        "announced": [],
        "approved": [],
    }


@pytest.mark.parametrize(
    "call",
    [
        lambda a: a.create_user("-rf"),
        lambda a: a.create_user("Kb 1"),
        lambda a: a.create_user("kb-1", "-x"),
        lambda a: a.create_key(user_id="--all"),
        lambda a: a.create_key(tags=["nas"]),
        lambda a: a.create_key(),
        lambda a: a.create_key(user_id="3", minutes=0),
        lambda a: a.create_key(user_id="3", minutes=24 * 60 + 1),
        lambda a: a.delete_node("1; reboot"),
        lambda a: a.register("short", "kb-1"),
        lambda a: a.check_policy("/etc/passwd"),
    ],
)
def test_bad_values_never_reach_the_command(call):
    run = Run()
    with pytest.raises(ValueError):
        call(headscale_api.Exec029(run))
    assert run.argv == []


def test_029_failures_are_said_without_a_key():
    api = headscale_api.Exec029(Run("Error: user not found", code=1))
    with pytest.raises(headscale_api.HeadscaleApiError, match="user not found"):
        api.users()
    assert api.ping() is False
    with pytest.raises(headscale_api.HeadscaleApiError) as e:
        api.create_key(user_id="3")
    assert "user not found" not in str(e.value)  # a key command's output is never repeated
    with pytest.raises(headscale_api.HeadscaleApiError, match="could not be read"):
        headscale_api.Exec029(Run("not json")).users()
    with pytest.raises(headscale_api.HeadscaleApiError, match="made no key"):
        headscale_api.Exec029(Run("{}")).create_key(user_id="3")
    assert headscale_api.Exec029(Run("bad policy", code=1)).check_policy("/etc/headscale/p.hujson") == "bad policy"


def test_the_exec_reaches_the_container(monkeypatch):
    from backend import docker_client

    seen = []

    def exec_in(name, argv):
        seen.append((name, argv))
        return {"success": True, "exit_code": 0, "output": "[]"}

    monkeypatch.setattr(docker_client, "execute_in_container", exec_in)
    assert headscale_api.Exec029().users() == []
    assert seen == [("kiboto-headscale", ["headscale", "users", "list", "-o", "json"])]
    monkeypatch.setattr(docker_client, "execute_in_container", lambda n, a: {"success": False, "error": "x"})
    assert headscale_api.Exec029().ping() is False
    assert isinstance(headscale_api.adapter("0.29"), headscale_api.Exec029)
    assert isinstance(headscale_api.adapter("0.30", "/x.sock"), headscale_api.Socket030)
    with pytest.raises(ValueError):
        headscale_api.adapter("0.28")


class Calls:
    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, method, path, body):
        self.calls.append((method, path, body))
        return self.answers.pop(0)


def test_the_030_calls_on_the_socket():
    calls = Calls(
        [
            (200, {"users": [{"id": "3", "name": "kb-1", "displayName": "Sam"}], "nextPageToken": "p2"}),
            (200, {"users": [{"id": "4", "name": "kb-2"}]}),
            (201, {"user": {"id": "5", "name": "kb-3"}}),
            (201, {"authKey": {"id": "9", "key": SECRET_KEY, "expiry": "2026-12-20T10:15:00Z"}}),
            (
                200,
                {
                    "nodes": [
                        {
                            "id": "12",
                            "name": "sams-iphone",
                            "hostname": "iphone",
                            "lastSeen": "2026-12-20T10:00:00Z",
                            "owner": {"user": {"id": "3", "name": "kb-1"}},
                        }
                    ]
                },
            ),
            (204, None),
            (204, None),
            (204, None),
            (201, {"node": {"id": "13", "name": "tv", "hostname": "tv"}}),
            (200, {"status": "pass"}),
        ]
    )
    api = headscale_api.Socket030("/x.sock", call=calls)
    assert [u["name"] for u in api.users()] == ["kb-1", "kb-2"]
    assert api.create_user("kb-3", "Den")["id"] == "5"
    key = api.create_key(user_id="3", minutes=15)
    assert key["key"] == SECRET_KEY and key["expires"] > 0
    (n,) = api.nodes()
    assert n["name"] == "sams-iphone" and n["hostname"] == "iphone" and n["user"] == "kb-1" and n["last_seen"] > 0
    api.expire_key("9")
    api.expire_node("12")
    api.delete_node("12")
    assert api.register("AbCdEf123456", "3")["id"] == "13"
    assert api.ping() is True
    paths = [(m, p) for m, p, _b in calls.calls]
    assert paths == [
        ("GET", "/users"),
        ("GET", "/users?pageToken=p2"),
        ("POST", "/users"),
        ("POST", "/auth-keys"),
        ("GET", "/nodes"),
        ("DELETE", "/auth-keys/9"),
        ("POST", "/nodes/12/expire"),
        ("DELETE", "/nodes/12"),
        ("POST", "/auth-requests/AbCdEf123456/register"),
        ("GET", "/health"),
    ]
    body = calls.calls[3][2]
    assert body["userId"] == "3" and body["reusable"] is False and body["ephemeral"] is False and body["expiry"]
    assert calls.calls[2][2] == {"name": "kb-3", "displayName": "Den"}


def test_030_failures():
    api = headscale_api.Socket030(
        "/x.sock", call=Calls([(409, {"detail": "name_taken"}), (0, None), (500, {"detail": SECRET_KEY})])
    )
    with pytest.raises(headscale_api.HeadscaleApiError, match="name_taken"):
        api.create_user("kb-1")
    with pytest.raises(headscale_api.HeadscaleApiError, match="not running"):
        api.users()
    with pytest.raises(headscale_api.HeadscaleApiError) as e:
        api.create_key(tags=["tag:nas"])
    assert SECRET_KEY not in str(e.value)
    assert headscale_api.Socket030("/x.sock", call=Calls([(503, None)])).ping() is False
    with pytest.raises(ValueError):
        headscale_api.Socket030("/x.sock", call=Calls([])).create_key()


def test_the_socket_is_spoken_to_over_http(tmp_path):
    import socket
    import tempfile
    import threading

    short = tempfile.mkdtemp(prefix="kbhs", dir="/tmp")  # a unix socket's path is short (macOS: 104)
    path = os.path.join(short, "hs.sock")
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    srv.listen(1)
    got = []

    def serve():
        conn, _ = srv.accept()
        got.append(conn.recv(65536).decode())
        body = b'{"users": []}'
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body))
        conn.close()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    assert headscale_api.Socket030(path).users() == []
    t.join(5)
    srv.close()
    shutil.rmtree(short, ignore_errors=True)
    assert got[0].startswith("GET /api/headscale/v0/users HTTP/1.1")
    assert "authorization" not in got[0].lower()  # no key: the socket is the way in
    assert headscale_api.Socket030(str(tmp_path / "none.sock")).ping() is False


# -------------------------------------------------------------------------------------- the routes
def test_routes_turn_it_on_and_off(client, auth_headers, monkeypatch):
    seen = []
    monkeypatch.setattr(headscale_server, "status", lambda: {"state": "off", "hostname": NAME})
    assert client.get("/api/network/headscale", headers=auth_headers).json() == {"state": "off", "hostname": NAME}
    r = client.post("/api/network/headscale/on", json={}, headers=auth_headers)
    assert r.status_code == 400 and r.json()["error"] == "terms_not_accepted" and r.json()["terms"] == acme_dns.TERMS

    def on(reauth=None, staging=False, **_kw):
        seen.append(staging)
        return {"state": "running"}

    monkeypatch.setattr(headscale_server, "turn_on", on)
    r = client.post("/api/network/headscale/on", json={"accept_terms": True, "staging": True}, headers=auth_headers)
    assert r.status_code == 200 and r.json() == {"state": "running"} and seen == [True]

    def fails(reauth=None, staging=False, **_kw):
        raise headscale_server.HeadscaleError("Set up Dynamic DNS first", "needs_name")

    monkeypatch.setattr(headscale_server, "turn_on", fails)
    r = client.post("/api/network/headscale/on", json={"accept_terms": True}, headers=auth_headers)
    assert r.status_code == 400 and r.json()["error"] == "needs_name"

    def asks(reauth=None, staging=False, **_kw):
        raise elevation_password.PasswordNeeded(["NetworkMode=host"])

    monkeypatch.setattr(headscale_server, "turn_on", asks)
    r = client.post("/api/network/headscale/on", json={"accept_terms": True}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == elevation_password.ERROR
    monkeypatch.setattr(headscale_server, "turn_off", lambda: {"state": "off"})
    assert client.post("/api/network/headscale/off", headers=auth_headers).json() == {"state": "off"}


@pytest.mark.real_confirmations
def test_turning_it_on_asks_first(client, auth_headers, monkeypatch):
    monkeypatch.setattr(headscale_server, "turn_on", lambda reauth=None, staging=False, **_kw: {"state": "running"})
    r = client.post("/api/network/headscale/on", json={"accept_terms": True}, headers=auth_headers)
    assert r.status_code == 428 and r.json()["action"] == "network.headscale_on"
    tok = client.post(
        "/api/confirmations",
        json={"action": "network.headscale_on", "target": "kiboto-headscale"},
        headers=auth_headers,
    ).json()["token"]
    r = client.post(
        "/api/network/headscale/on", json={"accept_terms": True}, headers=auth_headers | {"x-confirm-token": tok}
    )
    assert r.status_code == 200


def test_viewers_see_the_state_only(monkeypatch):
    import asyncio

    from backend.api import network as api

    monkeypatch.setattr(headscale_server, "status", lambda: {"state": "running", "hostname": NAME})
    monkeypatch.setattr(api, "_may_change", lambda p: False)
    assert asyncio.run(api.get_headscale(principal=object())) == {"state": "running"}


def test_the_renewal_loop_step_never_raises(monkeypatch):
    import asyncio

    from backend.api import https

    def boom(now):
        raise RuntimeError("no")

    monkeypatch.setattr(headscale_server, "renew_if_due", boom)
    asyncio.run(https.renew_headscale())  # logged, not raised


# ---------------------------------------------------------------- the real image (when Docker is here)
def _docker_has_image() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        res = subprocess.run(
            ["docker", "image", "inspect", headscale_server.IMAGE], capture_output=True, timeout=20, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return res.returncode == 0


@pytest.mark.skipif(not _docker_has_image(), reason="needs Docker with the pinned Headscale image already pulled")
def test_the_pinned_image_reads_the_config(tmp_path):
    """The real pinned Headscale reads Kiboto's config, policy and certificate (`headscale configtest`)."""
    etc, tls, lib = tmp_path / "etc", tmp_path / "tls", tmp_path / "lib"
    for d in (etc, tls, lib):
        d.mkdir()
    (etc / "tls").mkdir()
    (etc / "config.yaml").write_text(headscale_config.render("0.29", headscale_config.Params(NAME, "den")))
    (etc / "policy.hujson").write_text(headscale_config.POLICY_NOBODY)
    key = ec.generate_private_key(ec.SECP256R1())
    (tls / "key.pem").write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    (tls / "cert.pem").write_bytes(_self_signed(NAME))
    for p in (etc, tls, lib, etc / "tls"):
        os.chmod(p, 0o777)
    res = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--read-only",
            "--tmpfs",
            "/tmp",
            "--tmpfs",
            "/var/run/headscale",
            "-v",
            f"{etc}:/etc/headscale:ro",
            "-v",
            f"{tls}:/etc/headscale/tls:ro",
            "-v",
            f"{lib}:/var/lib/headscale",
            headscale_server.IMAGE,
            "configtest",
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
