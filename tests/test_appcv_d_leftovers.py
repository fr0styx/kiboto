"""App Center leftovers (appcv-d), each off or as before until changed.

- Add a source…: another app catalog by its HTTPS address, administrators only, looked at before it
  is added; a signed one keeps its signer and later updates must be signed by the same one.
- Docker address range: a validated private range for the networks Kiboto makes from now on.
- Grace time on power loss: apps stop that many seconds into a real outage and start again after.
- Stop apps while backing up: a start that fails after the copy is an alert.
- What can be freed now: Docker's own records of images and build cache, never while the drive sleeps.
No test changes a live container: every Docker call is a stub."""

from __future__ import annotations

import datetime
import json
import os
import threading

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from backend.services import app_catalog, apps_disk, backup_apps, catalog_source_add, docker_range, ups_watchdog
from backend.services import app_center_prefs as prefs
from backend.users_db import create_user, get_user_by_username

CI = "https://token.actions.githubusercontent.com"
MAKER = "https://github.com/example/apps/.github/workflows/sign.yml@refs/heads/main"
TEMPLATES = {
    "title": "Den's apps",
    "templates": [
        {"title": "Notes", "name": "notes", "image": "example/notes:1.2"},
        {"title": "Wiki", "name": "wiki", "image": "example/wiki:3", "privileged": True, "network": "host"},
        {"title": "Broken", "image": "NOT AN IMAGE"},
        {"title": "Nothing"},
    ],
}
BUNDLE = {"mediaType": "application/vnd.dev.sigstore.bundle.v0.3+json"}


def _login(client, username, role_id, password="GoodPass123!"):
    if not get_user_by_username(username):
        create_user(username, username, password, role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def _cert(identity: str = MAKER, issuer: str = CI) -> x509.Certificate:
    """A signing certificate as Fulcio makes them: the identity in its names, the issuer in an extension."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "sigstore")])
    at = datetime.datetime(2026, 12, 1, tzinfo=datetime.UTC)
    return (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(at)
        .not_valid_after(at + datetime.timedelta(minutes=10))
        .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(identity)]), critical=False)
        .add_extension(
            x509.UnrecognizedExtension(x509.ObjectIdentifier("1.3.6.1.4.1.57264.1.1"), issuer.encode()), critical=False
        )
        .sign(key, hashes.SHA256())
    )


@pytest.fixture
def web(monkeypatch, tmp_path):
    """The catalog's server: {url: (status, body)}; the files Kiboto keeps go to a folder of the test."""
    pages: dict[str, tuple[int, bytes]] = {}
    monkeypatch.setattr(app_catalog, "CATALOG_SOURCES_FILE", str(tmp_path / "sources.json"))
    monkeypatch.setattr(app_catalog, "CATALOG_CACHE_DIR", str(tmp_path / "cache"))

    def fetch(url, **_kw):
        return (*pages.get(url, (404, b""))[:1], {}, pages.get(url, (404, b""))[1])

    monkeypatch.setattr("backend.services.safe_fetch.safe_fetch", fetch)
    return pages


@pytest.fixture
def signed_by(monkeypatch):
    """Who signed the file the bundle is checked for (None: the signature does not verify)."""
    who = {"cert": _cert()}

    def check(body, bundle, policy):
        if who["cert"] is None:
            raise ValueError("bad signature")
        policy.verify(who["cert"])

    monkeypatch.setattr(catalog_source_add, "_check", check)
    return who


# --- Add a source… -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    ["http://catalog.example/t.json", "ftp://catalog.example/t.json", "https://sam:pw@catalog.example/t.json", "x"],
)
def test_only_an_https_address_without_a_password(url):
    with pytest.raises(ValueError):
        catalog_source_add.https_url(url)


def test_a_look_says_what_it_is_and_keeps_nothing(web):
    web["https://catalog.example/t.json"] = (200, json.dumps(TEMPLATES).encode())
    seen = catalog_source_add.inspect("https://catalog.example/t.json", app_catalog.normalize_templates)
    assert (seen["title"], seen["host"], seen["app_count"], seen["skipped"]) == ("Den's apps", "catalog.example", 2, 2)
    assert seen["sample"] == ["Notes", "Wiki"]
    assert (seen["signed"], seen["signer"]) == (False, None)
    assert not os.path.exists(app_catalog.CATALOG_SOURCES_FILE)


def test_nothing_the_file_asks_for_on_the_machine_is_taken():
    apps, skipped = app_catalog.normalize_templates("src", "Src", TEMPLATES)
    wiki = next(a for a in apps if a["name"] == "Wiki")
    assert skipped == 2 and "privileged" not in wiki and "network" not in wiki and wiki["trust"] == "community"


@pytest.mark.parametrize(
    "page,why",
    [((404, b""), "HTTP 404"), ((200, b"<html>"), "app catalog"), ((200, b'{"templates": []}'), "no app")],
)
def test_a_file_that_is_no_catalog_is_not_added(web, page, why):
    web["https://catalog.example/t.json"] = page
    with pytest.raises(ValueError, match=why):
        catalog_source_add.inspect("https://catalog.example/t.json", app_catalog.normalize_templates)


def test_a_signed_catalog_names_its_signer(web, signed_by):
    web["https://catalog.example/t.json"] = (200, json.dumps(TEMPLATES).encode())
    web["https://catalog.example/t.json.sigstore.json"] = (200, json.dumps(BUNDLE).encode())
    seen = catalog_source_add.inspect("https://catalog.example/t.json", app_catalog.normalize_templates)
    assert seen["signed"] and seen["signer"] == {"identity": MAKER, "issuer": CI}


def test_a_signature_that_does_not_verify_stops_the_add(web, signed_by):
    web["https://catalog.example/t.json"] = (200, json.dumps(TEMPLATES).encode())
    web["https://catalog.example/t.json.sigstore.json"] = (200, json.dumps(BUNDLE).encode())
    signed_by["cert"] = None
    with pytest.raises(ValueError, match="does not verify"):
        catalog_source_add.inspect("https://catalog.example/t.json", app_catalog.normalize_templates)
    signed_by["cert"] = _cert(issuer="https://issuer.example")  # an identity Kiboto can't name
    with pytest.raises(ValueError, match="does not verify"):
        catalog_source_add.inspect("https://catalog.example/t.json", app_catalog.normalize_templates)


def test_a_file_beside_it_that_is_no_bundle_is_no_signature(web):
    web["https://catalog.example/t.json"] = (200, json.dumps(TEMPLATES).encode())
    web["https://catalog.example/t.json.sigstore.json"] = (200, b'{"templates": []}')
    assert (
        catalog_source_add.inspect("https://catalog.example/t.json", app_catalog.normalize_templates)["signed"] is False
    )


def test_administrators_look_add_and_remove(client, auth_headers, web, signed_by):
    url = "https://catalog.example/t.json"
    web[url] = (200, json.dumps(TEMPLATES).encode())
    web[url + ".sigstore.json"] = (200, json.dumps(BUNDLE).encode())
    op = _login(client, "opsrc", "app_operator")
    assert client.post("/api/docker/catalog/sources/preview", json={"url": url}, headers=op).status_code == 403
    assert client.post("/api/docker/catalog/sources", json={"url": url}, headers=op).status_code == 403
    seen = client.post("/api/docker/catalog/sources/preview", json={"url": url}, headers=auth_headers)
    assert seen.status_code == 200 and seen.json()["signer"]["identity"] == MAKER and "data" not in seen.json()
    bad = client.post(
        "/api/docker/catalog/sources/preview", json={"url": "http://catalog.example/t.json"}, headers=auth_headers
    )
    assert bad.status_code == 400
    res = client.post("/api/docker/catalog/sources", json={"url": url}, headers=auth_headers)
    src = res.json()["source"]
    assert (src["name"], src["item_count"], src["added"], src["signer"]["issuer"]) == ("Den's apps", 2, True, CI)
    names = {a["name"] for a in app_catalog.get_all_catalog_apps() if a.get("source_id") == src["id"]}
    assert names == {"Notes", "Wiki"}
    assert client.post("/api/docker/catalog/sources", json={"url": url}, headers=auth_headers).status_code == 400
    assert client.delete(f"/api/docker/catalog/sources/{src['id']}", headers=op).status_code == 403
    assert client.delete(f"/api/docker/catalog/sources/{src['id']}", headers=auth_headers).status_code == 200
    assert not any(a.get("source_id") == src["id"] for a in app_catalog.get_all_catalog_apps())


def test_a_signed_source_takes_updates_only_from_the_same_signer(web, signed_by):
    url = "https://catalog.example/t.json"
    web[url] = (200, json.dumps(TEMPLATES).encode())
    web[url + ".sigstore.json"] = (200, json.dumps(BUNDLE).encode())
    src = app_catalog.add_catalog_source("", url)["source"]
    more = {"templates": [*TEMPLATES["templates"], {"title": "Board", "image": "example/board:1"}]}
    web[url] = (200, json.dumps(more).encode())
    signed_by["cert"] = _cert(identity="https://github.com/someone-else/apps/.github/workflows/x.yml@refs/heads/main")
    got = app_catalog.sync_catalog_source(src["id"])
    assert got["status"] == "error" and "does not verify" in got["error"] and got["item_count"] == 2
    del web[url + ".sigstore.json"]
    got = app_catalog.sync_catalog_source(src["id"])
    assert got["status"] == "error" and "no longer signed" in got["error"]
    web[url + ".sigstore.json"] = (200, json.dumps(BUNDLE).encode())
    signed_by["cert"] = _cert()
    assert app_catalog.sync_catalog_source(src["id"])["item_count"] == 3


# --- Docker address range --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,out",
    [
        ("", ""),
        (" 10.200.0.0/16 ", "10.200.0.0/16"),
        ("10.200.5.9/16", "10.200.0.0/16"),
        ("172.20.0.0/24", "172.20.0.0/24"),
    ],
)
def test_a_private_range_is_kept_in_its_plain_form(text, out):
    assert docker_range.checked(text, home=["192.168.1.0/24"], tailnet=[]) == out


@pytest.mark.parametrize(
    "text,why",
    [
        ("ten", "like"),
        ("8.8.0.0/16", "private"),
        ("fd00::/64", "private"),
        ("10.0.0.0/7", "private"),
        ("10.1.2.0/25", "/24"),
        ("192.168.0.0/16", "home network"),
    ],
)
def test_a_range_that_is_not_private_or_is_the_homes_is_refused(text, why):
    with pytest.raises(ValueError, match=why):
        docker_range.checked(text, home=["192.168.1.0/24", "not a network"], tailnet=[])


def test_a_network_reached_through_tailscale_is_refused():
    with pytest.raises(ValueError, match="Tailscale .10.50.0.0/24"):
        docker_range.checked("10.50.0.0/16", home=[], tailnet=["::/0", "x", "10.50.0.0/24"])


@pytest.fixture
def tailnet(monkeypatch):
    """Tailscale on this machine, with routes the NAS and another device offer."""
    from backend.hardware.net import tailscale

    doc = {
        "Self": {"PrimaryRoutes": ["192.168.1.0/24"]},
        "Peer": {"k": {"PrimaryRoutes": ["0.0.0.0/0", "10.60.0.0/24"]}, "j": {}},
    }
    state = {"info": {"exists": True, "running": True}, "out": (0, json.dumps(doc))}
    monkeypatch.setattr(tailscale, "container_info", lambda: state["info"])
    monkeypatch.setattr(tailscale, "installed", lambda: False)
    monkeypatch.setattr(tailscale, "run_cli", lambda args, timeout=10.0: state["out"])
    monkeypatch.setattr(tailscale, "detect_local_subnets", lambda fallback=True: ["10.200.3.0/24"])
    return state


def test_the_home_network_and_tailscales_routes_are_read_from_the_machine(tailnet):
    assert docker_range.tailscale_routes() == ["192.168.1.0/24", "10.60.0.0/24"]
    with pytest.raises(ValueError, match="10.200.3.0/24"):
        docker_range.checked("10.200.0.0/16")
    with pytest.raises(ValueError, match="10.60.0.0/24"):
        docker_range.checked("10.60.0.0/16")
    tailnet["out"] = (0, "not json")
    assert docker_range.tailscale_routes() == []
    tailnet["info"] = {"exists": True, "running": False}
    assert docker_range.tailscale_routes() == []


def test_new_networks_take_the_first_free_slice():
    used = [docker_range.ipaddress.ip_network("10.200.0.0/24"), docker_range.ipaddress.ip_network("10.200.2.0/23")]
    assert docker_range.free_subnet("10.200.0.0/22", used) == "10.200.1.0/24"
    assert docker_range.free_subnet("10.200.0.0/24", used) is None


def test_without_a_range_docker_picks_and_nothing_is_asked():
    calls: list = []
    body = {"Name": "n", "Driver": "bridge"}
    assert docker_range.with_range(body, lambda *a, **k: calls.append(a) or (200, [])) == body and calls == []


def test_with_a_range_a_new_network_gets_a_slice_of_it():
    prefs.save({"docker_range": "10.200.0.0/16"})
    nets = [{"IPAM": {"Config": [{"Subnet": "10.200.0.0/24"}, {"Subnet": "fd00::/64"}, {"Subnet": "x"}]}}, {}]
    got = docker_range.with_range({"Name": "n"}, lambda m, p, **k: (200, nets))
    assert got == {"Name": "n", "IPAM": {"Config": [{"Subnet": "10.200.1.0/24"}]}}
    own = {"Name": "n", "IPAM": {"Config": [{"Subnet": "172.30.0.0/24"}]}}
    assert docker_range.with_range(own, lambda m, p, **k: (200, nets)) == own  # one that names its own


def test_a_full_range_or_no_docker_leaves_the_pick_to_docker():
    prefs.save({"docker_range": "10.200.0.0/24"})
    full = [{"IPAM": {"Config": [{"Subnet": "10.200.0.0/24"}]}}]
    assert docker_range.with_range({"Name": "n"}, lambda m, p, **k: (200, full)) == {"Name": "n"}

    def down(*_a, **_k):
        raise RuntimeError("Docker socket not reachable")

    assert docker_range.with_range({"Name": "n"}, down) == {"Name": "n"}


def test_an_apps_own_network_is_made_in_the_range(monkeypatch):
    from backend import runtime
    from backend.services import app_networks, docker_client

    prefs.save({"docker_range": "10.200.0.0/16"})
    made: list = []

    def request(method, path, body=None, **_kw):
        if method == "POST":
            made.append(body)
            return 201, {}
        return (404, {}) if path.startswith("/networks/") else (200, [])

    monkeypatch.setattr(docker_client, "request", request)
    monkeypatch.setattr(app_networks, "_me", lambda: None)
    monkeypatch.setattr(runtime, "native", lambda: True)
    assert app_networks.private_network("notes")
    assert made[0]["IPAM"] == {"Config": [{"Subnet": "10.200.0.0/24"}]}


def test_only_administrators_change_the_range_and_it_is_checked(client, auth_headers, monkeypatch):
    monkeypatch.setattr(docker_range, "home_subnets", lambda: ["192.168.1.0/24"])
    monkeypatch.setattr(docker_range, "tailscale_routes", lambda: [])
    op = _login(client, "oprange", "app_operator")
    res = client.put("/api/docker/app-center/settings", json={"docker_range": "10.200.0.0/16"}, headers=op)
    assert res.status_code == 403 and res.json()["error"] == "app_center_admins_only"
    res = client.put("/api/docker/app-center/settings", json={"docker_range": "192.168.0.0/16"}, headers=auth_headers)
    assert res.status_code == 400 and "home network" in res.json()["detail"]
    res = client.put("/api/docker/app-center/settings", json={"docker_range": "10.200.9.0/16"}, headers=auth_headers)
    assert res.status_code == 200 and res.json()["docker_range"] == "10.200.0.0/16"
    assert client.get("/api/docker/app-center/settings", headers=op).json()["docker_range"] == "10.200.0.0/16"
    res = client.put("/api/docker/app-center/settings", json={"docker_range": ""}, headers=auth_headers)
    assert res.json()["docker_range"] == ""


# --- Grace time on power loss ------------------------------------------------------------------------------


def test_the_grace_time_is_off_until_chosen(client, auth_headers):
    assert prefs.power_grace() == 0
    assert client.get("/api/docker/app-center/settings", headers=auth_headers).json()["power_grace"] == 0
    assert (
        client.put("/api/docker/app-center/settings", json={"power_grace": 45}, headers=auth_headers).status_code == 422
    )
    with pytest.raises(ValueError):
        prefs.save({"power_grace": True})
    res = client.put("/api/docker/app-center/settings", json={"power_grace": 120}, headers=auth_headers)
    assert res.json()["power_grace"] == 120 and prefs.power_grace() == 120


@pytest.fixture
def outage(monkeypatch, tmp_path):
    """A UPS on its battery; stopping and starting apps recorded, never done."""
    from backend.services import notifications

    rec: dict = {"stopped": [], "started": [], "told": []}
    monkeypatch.setattr("backend.services.box_restore_flag.FLAG_FILE", str(tmp_path / "restore.json"))
    monkeypatch.setattr("backend.services.backup_engine.DATA_DIR", str(tmp_path))
    monkeypatch.setattr(ups_watchdog, "_outage_start_ts", None)
    monkeypatch.setattr(ups_watchdog, "_failsafe_engaged", False)
    monkeypatch.setattr(ups_watchdog, "_host_shutdown_started", False)
    monkeypatch.setattr(ups_watchdog, "_simulation_active", False)
    monkeypatch.setattr(ups_watchdog, "_in_background", lambda fn: fn())
    monkeypatch.setattr(ups_watchdog, "_stopped_file", lambda: str(tmp_path / "stopped.json"))
    monkeypatch.setattr(ups_watchdog, "load_ups_config", lambda: {"container_shutdown_timeout_sec": 5})
    monkeypatch.setattr(ups_watchdog, "log_ups_event", lambda **_kw: None)
    monkeypatch.setattr(ups_watchdog, "add_event", lambda *a, **k: None)
    monkeypatch.setattr(ups_watchdog, "nut_clear_fsd", lambda: None)
    monkeypatch.setattr(ups_watchdog.ups_state, "shutdown_reason", lambda *a, **k: None)
    monkeypatch.setattr(notifications, "send_notification", lambda **k: rec["told"].append(k))

    def teardown(timeout_sec=30):
        rec["stopped"].append(timeout_sec)
        ups_watchdog._remember_stopped(["notes", "wiki"])
        return {"stopped": ["notes", "wiki"], "failed": [], "timed_out": []}

    monkeypatch.setattr(ups_watchdog, "graceful_docker_teardown", teardown)
    monkeypatch.setattr(
        "backend.hardware.docker_stats.container_action",
        lambda name, action: rec["started"].append(name) or {"success": True},
    )
    return rec


def _tick(status: str, at: float) -> None:
    ups_watchdog.check_ups_power_watchdog({"available": True, "status": status, "battery_charge_pct": 90}, at)


def test_without_a_grace_time_apps_run_on_until_the_safe_shutdown(outage):
    for at in (1000, 1010, 1400):
        _tick("OB", at)
    assert outage["stopped"] == []


def test_the_apps_stop_when_the_grace_time_runs_out_and_start_when_the_power_is_back(outage):
    prefs.save({"power_grace": 30})
    _tick("OB", 1000)
    _tick("OB", 1020)
    assert outage["stopped"] == []
    _tick("OB", 1031)
    _tick("OB", 1040)  # once per outage
    assert outage["stopped"] == [5] and outage["told"][0]["text"]["params"] == {"secs": 30}
    _tick("OL", 1100)
    assert sorted(outage["started"]) == ["notes", "wiki"] and ups_watchdog._apps_stopped_early is False


def test_power_recovery_keeps_only_unconfirmed_starts_and_names_them(outage, monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(ups_watchdog, "add_event", lambda *args: events.append(args))
    path = tmp_path / "stopped.json"
    ups_watchdog._remember_stopped(["wiki", "mail", "notes", "photos", "wiki"])
    attempts = []
    running = set()

    def action(name, what):
        assert what == "start"
        attempts.append(name)
        if not running:
            if name == "mail":
                return {"success": False}
            if name == "notes":
                raise RuntimeError("Docker is starting")
            if name == "photos":
                return {}
        running.add(name)
        return {"success": True}

    monkeypatch.setattr("backend.hardware.docker_stats.container_action", action)
    _tick("OB", 1000)
    _tick("OL", 1010)
    _tick("OL", 1020)
    assert attempts == ["mail", "notes", "photos", "wiki"]
    assert json.loads(path.read_text())["apps"] == ["mail", "notes", "photos"]
    level, _, _, details = events[-1]
    assert level == "error" and details["msg_key"] == "ev.ups_apps_pending.msg"
    assert details["params"] == {"apps": "mail, notes, photos"}
    attempts.clear()
    assert ups_watchdog.restart_stopped_apps() == ["mail", "notes", "photos"]
    assert not path.exists()
    assert ups_watchdog.restart_stopped_apps() == []
    assert attempts == ["mail", "notes", "photos"]


def test_slow_starts_do_not_block_the_next_outage_or_copy_resume(outage, monkeypatch, tmp_path):
    entered, release = threading.Event(), threading.Event()
    workers = []
    attempts = []

    def background(fn):
        workers.append(threading.Thread(target=fn, daemon=True))
        workers[-1].start()

    def slow(name, action):
        attempts.append(name)
        entered.set()
        return {"success": release.wait(3)}

    monkeypatch.setattr(ups_watchdog, "_in_background", background)
    monkeypatch.setattr(ups_watchdog, "_copy_paused_by_failsafe", True)
    monkeypatch.setattr(ups_watchdog.Z_STATE, "copy_paused", True)
    monkeypatch.setattr("backend.hardware.docker_stats.container_action", slow)
    ups_watchdog._remember_stopped(["photos", "wiki"])
    _tick("OB", 1000)
    try:
        _tick("OL", 1001)
        assert len(workers) == 1 and entered.wait(2)
        assert not ups_watchdog.Z_STATE.copy_paused
        _tick("OB", 1002)
    finally:
        release.set()
        for worker in workers:
            worker.join(3)
            assert not worker.is_alive()
    assert attempts == ["photos"]
    assert json.loads((tmp_path / "stopped.json").read_text())["apps"] == ["wiki"]


def test_queued_restarts_wait_for_safe_power_and_unreserved_recovery(outage, monkeypatch, tmp_path):
    from backend.services import backup_engine, box_restore_flag

    pending = []
    monkeypatch.setattr(ups_watchdog, "_in_background", pending.append)
    ups_watchdog._remember_stopped(["wiki"])
    _tick("OB", 1000)
    _tick("OL", 1001)
    monkeypatch.setattr(ups_watchdog, "_host_shutdown_started", True)
    assert pending.pop()() == []
    monkeypatch.setattr(ups_watchdog, "_host_shutdown_started", False)
    with backup_engine.one_restore():
        assert ups_watchdog.restart_stopped_apps() == []
    box_restore_flag.write({"state": "files_pending"})
    assert ups_watchdog.restart_stopped_apps() == []
    assert not outage["started"]
    assert json.loads((tmp_path / "stopped.json").read_text())["apps"] == ["wiki"]
    box_restore_flag.remove()
    assert ups_watchdog.restart_stopped_apps() == ["wiki"]


def test_all_failed_starts_survive_a_drill_and_retry_after_a_real_outage(outage, monkeypatch, tmp_path):
    path = tmp_path / "stopped.json"
    ups_watchdog._remember_stopped(["wiki"])
    with monkeypatch.context() as m:
        m.setattr("backend.hardware.docker_stats.container_action", lambda *args: {"success": False})
        assert not ups_watchdog.restart_stopped_apps()
    assert json.loads(path.read_text())["apps"] == ["wiki"]
    with monkeypatch.context() as m:
        m.setattr(ups_watchdog, "is_simulation_active", lambda: True)
        _tick("OL", 1000)
    _tick("OL", 1010)
    assert path.exists() and not outage["started"]
    for at in (1020, 1040):
        _tick("OB", at)
        _tick("OL", at + 5)
    assert outage["started"] == ["wiki"]
    assert not path.exists()


def test_stops_recorded_during_a_restart_are_kept(outage, monkeypatch, tmp_path):
    ups_watchdog._remember_stopped(["photos", "wiki"])

    def action(name, what):
        if name == "wiki":
            ups_watchdog._remember_stopped(["notes", "wiki"])
        return {"success": True}

    with monkeypatch.context() as m:
        m.setattr("backend.hardware.docker_stats.container_action", action)
        assert ups_watchdog.restart_stopped_apps() == ["photos", "wiki"]
    saved = json.loads((tmp_path / "stopped.json").read_text())
    assert saved["apps"] == ["notes", "wiki"]
    assert sorted(saved["stopped_at"]) == saved["apps"]
    assert ups_watchdog.restart_stopped_apps() == ["notes", "wiki"]
    assert not (tmp_path / "stopped.json").exists()


def test_a_practice_run_never_stops_the_apps(outage, monkeypatch):
    prefs.save({"power_grace": 30})
    monkeypatch.setattr(ups_watchdog, "_simulation_active", True)
    monkeypatch.setattr(ups_watchdog, "_simulation_end_ts", 10**12)
    monkeypatch.setattr(ups_watchdog, "is_simulation_active", lambda: True)
    _tick("OL", 1000)
    _tick("OL", 1100)
    assert outage["stopped"] == []


def test_power_back_while_they_stop_starts_them_again(outage, monkeypatch):
    prefs.save({"power_grace": 30})
    monkeypatch.setattr(ups_watchdog, "_in_background", lambda fn: None)
    _tick("OB", 1000)
    _tick("OB", 1031)
    _tick("OL", 1032)  # nothing was stopped yet: nothing to start
    ups_watchdog._stop_apps_early(30)  # the stop finishes after the mains came back
    assert sorted(outage["started"]) == ["notes", "wiki"] and outage["told"] == []


def test_apps_stopped_early_are_kept_with_those_the_shutdown_stops(tmp_path, monkeypatch):
    monkeypatch.setattr(ups_watchdog, "_stopped_file", lambda: str(tmp_path / "stopped.json"))
    ups_watchdog._remember_stopped(["notes"])
    ups_watchdog._remember_stopped(["wiki"])
    ups_watchdog._remember_stopped([])
    with open(tmp_path / "stopped.json", encoding="utf-8") as f:
        assert json.load(f)["apps"] == ["notes", "wiki"]


# --- Stop apps while backing up ----------------------------------------------------------------------------


def test_an_app_that_does_not_start_after_the_copy_is_an_alert(monkeypatch, tmp_path):
    from backend.services import notifications

    told: list = []
    monkeypatch.setattr(notifications, "send_notification", lambda **k: told.append(k))
    monkeypatch.setattr(backup_apps, "SETTINGS_FILE", str(tmp_path / "backup_apps.json"))
    monkeypatch.setattr(backup_apps, "_root", lambda: "/srv/apps")
    monkeypatch.setattr(backup_apps, "_managed_host", lambda: True)
    backup_apps.set_stop("notes", True)
    rows = [
        {
            "Id": "c1",
            "State": "running",
            "Labels": {backup_apps._PROJECT: "notes", backup_apps._WORKDIR: "/srv/apps/notes"},
        }
    ]

    def request(method, path, **_kw):
        if method == "GET":
            return 200, rows
        return (204, None) if path.endswith("/stop?t=60") else (500, None)

    with backup_apps.stopped_for_backup(["/srv/apps"], request) as stopped:
        assert stopped == ["notes"]
    assert told[0]["level"] == "error" and told[0]["text"]["title_key"] == "alert.app_backup_start.title"


def test_app_center_shows_and_changes_who_stops_while_backing_up(client, auth_headers, monkeypatch, tmp_path):
    monkeypatch.setattr(backup_apps, "SETTINGS_FILE", str(tmp_path / "backup_apps.json"))
    monkeypatch.setattr(backup_apps, "_apps", lambda request=None: {"notes": {}, "wiki": {}})
    assert client.get("/api/docker/app-center/backup-stop", headers=auth_headers).json() == {
        "names": ["notes", "wiki"],
        "stop": [],
    }
    res = client.put("/api/docker/app-center/backup-stop/notes", json={"stop": True}, headers=auth_headers)
    assert res.json()["stop"] == ["notes"] and backup_apps.stop_list() == ["notes"]
    assert (
        client.put("/api/docker/app-center/backup-stop/a b", json={"stop": True}, headers=auth_headers).status_code
        == 400
    )


# --- What can be freed now ----------------------------------------------------------------------------------


def test_nothing_is_asked_while_the_apps_drive_sleeps(monkeypatch):
    from backend.services import container_mutator

    asked: list = []
    monkeypatch.setattr(apps_disk, "asleep", lambda: True)
    monkeypatch.setattr(container_mutator, "docker_request", lambda *a, **k: asked.append(a) or (200, {}))
    assert apps_disk.freeable() == {"asleep": True, "bytes": None} and asked == []


def test_only_dockers_own_records_of_images_and_build_cache_are_read(client, auth_headers, monkeypatch):
    from backend.services import container_mutator

    asked: list = []
    answers = {
        "/system/df?type=image": {
            "LayersSize": 5000,
            "Images": [
                {"Size": 3000, "SharedSize": 1000, "Containers": 1},
                {"Size": 2500, "SharedSize": 1000, "Containers": 0},
            ],
        },
        "/system/df?type=build-cache": {"BuildCache": [{"Size": 700, "InUse": False}, {"Size": 300, "InUse": True}]},
    }
    monkeypatch.setattr(apps_disk, "asleep", lambda: False)
    monkeypatch.setattr(container_mutator, "docker_request", lambda m, p, **k: asked.append(p) or (200, answers[p]))
    got = client.get("/api/docker/app-center/space", headers=auth_headers).json()
    assert got == {"asleep": False, "freeable_bytes": 3000 + 700}
    assert asked == ["/system/df?type=image", "/system/df?type=build-cache"]  # never the volumes


def test_every_image_in_use_frees_nothing_and_no_answer_says_so(monkeypatch):
    from backend.services import container_mutator

    assert apps_disk.unused_image_bytes({"Images": [{"Size": 10, "Containers": 2}]}) == 0
    monkeypatch.setattr(apps_disk, "asleep", lambda: False)
    monkeypatch.setattr(container_mutator, "docker_request", lambda *a, **k: (500, {}))
    assert apps_disk.freeable() == {"asleep": False, "bytes": None}

    def down(*_a, **_k):
        raise RuntimeError("Docker socket not reachable")

    monkeypatch.setattr(container_mutator, "docker_request", down)
    assert apps_disk.freeable()["bytes"] is None
