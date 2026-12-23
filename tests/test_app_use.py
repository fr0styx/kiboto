"""Who can see, open and look after each app (ADR 0010).

A new app is for administrators only until shared; each person's list holds only their apps; every
per-person route checks the level itself; "Only through Kiboto's sign-in" is off until turned on,
closes the app's ports with the firewall and sends its address to a gate at home; Kiboto's own
containers are never anyone's app and never closed off."""

from __future__ import annotations

import pytest

from backend.services import app_access as aa
from backend.services import app_access_store as store
from backend.services import app_gate, app_use, firewall, remote_access
from tests.app_access_fakes import Gates, gated, row

KID = {"id": "u-kid", "username": "kid", "scopes": ["files:read"], "groups": []}
PARTNER = {"id": "u-partner", "username": "partner", "scopes": ["files:read"], "groups": ["family"]}
ADMIN = {"id": "u-admin", "username": "admin", "scopes": ["*"], "groups": []}
OPERATOR = {"id": "u-op", "username": "op", "scopes": ["containers:*"], "groups": []}


@pytest.fixture
def box(tmp_path, monkeypatch):
    calls: list = []
    rows = [
        row("jellyfin", 8096),
        row("paperless", 8000),
        {**row("immich-server", 2283), "stack": "immich"},
        {**row("immich-db", 5432), "stack": "immich", "primary_port": None, "webui_url": ""},
        {**row("kiboto-id", 1411), "kiboto_own": True},
    ]
    gates = gated(monkeypatch, tmp_path, rows, calls)
    home = Gates(calls)
    home.ports = lambda: sorted(home.on)  # type: ignore[attr-defined]
    monkeypatch.setattr(app_gate, "HOME_GATES", home)
    monkeypatch.setattr(aa, "firewall_enforcing", lambda: True)
    monkeypatch.setattr(firewall, "keep_current", lambda: calls.append(["firewall_reload"]) or True)
    monkeypatch.setattr("backend.users_db.list_users", lambda: [{"id": u["id"]} for u in (KID, PARTNER)])
    monkeypatch.setattr("backend.services.people_groups.list_groups", lambda: {"family": ["partner"]})
    return {"rows": rows, "calls": calls, "gates": gates, "home": home}


def _share(name, who=None, look_after=None):
    store.share(name, who or {"mode": "admins"}, look_after or {}, False, None, "admin")


def _names(user, box):
    return [a["name"] for a in app_use.mine(user, box["rows"])]


# --- levels ----------------------------------------------------------------------------------------


def test_a_new_app_is_for_administrators_only_until_shared(box):
    assert _names(KID, box) == [] and _names(PARTNER, box) == []
    assert _names(ADMIN, box) == ["immich-server", "jellyfin", "paperless"]  # web pages, never Kiboto's own
    assert _names(OPERATOR, box) == _names(ADMIN, box)
    assert app_use.level(KID, store.record("jellyfin")) == "hidden"
    assert app_use.mine(ADMIN, box["rows"])[0]["can"] == ["open", "restart", "logs", "update"]


def test_open_shows_the_app_and_nothing_more(box):
    _share("jellyfin", {"mode": "some", "groups": ["family"]})
    mine = app_use.mine(PARTNER, box["rows"])
    assert [(a["name"], a["level"], a["can"]) for a in mine] == [("jellyfin", "open", ["open"])]
    assert mine[0]["url"] == "http://[HOST]:8096/" and "image" not in mine[0]
    assert _names(KID, box) == []
    for act in (lambda: app_use.restart(PARTNER, "jellyfin"), lambda: app_use.logs(PARTNER, "jellyfin")):
        with pytest.raises(app_use.NotYours):
            act()


def test_everyone_with_an_account_means_kids_too(box):
    _share("jellyfin", {"mode": "everyone"})
    assert _names(KID, box) == ["jellyfin"]


def test_a_public_link_is_offered_from_anywhere(box, monkeypatch):
    store.put("jellyfin", "public", {"mode": "everyone"}, "admin", funnel_port=10000)
    monkeypatch.setattr("backend.services.public_links._dns_lookup", lambda: "nas.example-tailnet.ts.net")
    entry = app_use.mine(KID, box["rows"])[0]
    assert entry["public_url"] == "https://nas.example-tailnet.ts.net:10000/" and entry["sign_in"] is True


def test_look_after_restarts_reads_logs_and_updates_only_that_app(box, monkeypatch):
    _share("immich-server", look_after={"people": ["u-kid"]})
    acted, started = [], []
    monkeypatch.setattr(
        "backend.hardware.docker_stats.container_action",
        lambda name, action: acted.append((name, action)) or {"success": name != "immich-db"},
    )
    monkeypatch.setattr(
        "backend.services.compose_synthesizer.get_container_logs_chunk",
        lambda name, tail: {"lines": [f"{name} {tail}"]},
    )
    monkeypatch.setattr(
        "backend.services.update_runs.start_update_all",
        lambda owner, only=None, kind="manual": started.append((owner, only)) or {"status": "started", "job_id": "j1"},
    )
    assert app_use.mine(KID, box["rows"])[0]["can"] == ["open", "restart", "logs", "update"]
    res = app_use.restart(KID, "immich-server")
    assert acted == [("immich-db", "restart"), ("immich-server", "restart")]
    assert res["restarted"] == ["immich-server"] and res["failed"] == ["immich-db"]
    assert app_use.logs(KID, "immich-server", tail=99999)["lines"] == [f"immich-server {app_use.LOG_LINES_MAX}"]
    assert app_use.update(KID, "immich-server")["job_id"] == "j1" and started == [("kid", ["immich"])]
    with pytest.raises(app_use.NotYours):
        app_use.restart(KID, "paperless")


def test_an_update_report_is_only_for_that_app(box, monkeypatch):
    _share("jellyfin", look_after={"people": ["u-kid"]})
    reports = {"j1": {"apps": [{"app": "jellyfin"}]}, "j2": {"apps": [{"app": "paperless"}]}}
    monkeypatch.setattr("backend.services.update_runs.report", reports.get)
    assert app_use.update_report(KID, "jellyfin", "j1") == reports["j1"]
    for job in ("j2", "gone"):
        with pytest.raises(app_use.NotYours):
            app_use.update_report(KID, "jellyfin", job)


def test_kibotos_own_containers_are_never_anyones_app(box):
    store.share("kiboto-id", {"mode": "everyone"}, {"people": ["u-kid"]}, False, None, "x")  # even a hand-made record
    assert "kiboto-id" not in _names(KID, box) and "kiboto-id" not in _names(ADMIN, box)
    with pytest.raises(app_use.NotYours):
        app_use.restart(KID, "kiboto-id")
    with pytest.raises(aa.AccessError) as e:
        aa.change("kiboto-id", "home", look_after={"people": ["u-kid"]})
    assert e.value.code == "kiboto_itself"
    assert aa.sign_in_only_refusal(box["rows"][-1], store.record("kiboto-id")).code == "kiboto_closed"
    store.share("kiboto-id", {"mode": "admins"}, {}, True, 47150, "x")
    assert [r["name"] for r in aa.sign_in_only_rules(box["rows"])] == []


def test_the_gate_lets_in_who_may_open_or_look_after(box):
    _share("jellyfin", {"mode": "some", "groups": ["family"]}, {"people": ["u-kid"]})
    who = aa.who("jellyfin")
    assert aa.may_open(PARTNER, who) and aa.may_open(KID, who) and aa.may_open(OPERATOR, who)
    assert not aa.may_open({"id": "u-other", "scopes": [], "groups": []}, who)


# --- changing it -----------------------------------------------------------------------------------


def test_sharing_is_kept_through_a_change_of_reach_and_logged(box):
    who = {"mode": "some", "groups": ["family"]}
    v = aa.change("jellyfin", "home", who, "admin", look_after={"people": ["u-kid"]})
    logged = [c for c in box["calls"] if isinstance(c, list) and c[:2] == ["audit", "app_access.share"]]
    assert v["look_after"] == {"people": ["u-kid"], "groups": []} and v["sign_in_only"] is False
    assert len(logged) == 1 and "u-kid" in logged[0][2] and logged[0][3] == "admin"
    aa.change("jellyfin", "private")
    rec = store.record("jellyfin")
    assert rec["who"]["groups"] == ["family"] and rec["look_after"]["people"] == ["u-kid"]


def test_only_people_and_groups_that_exist_can_look_after(box):
    for bad, code in (
        ({"people": ["u-gone"]}, "unknown_person"),
        ({"groups": ["office"]}, "unknown_group"),
        ("everyone", "bad_who"),
    ):
        with pytest.raises(aa.AccessError) as e:
            aa.change("jellyfin", "home", look_after=bad)
        assert e.value.code == code


def test_a_person_or_group_removed_leaves_every_list(box):
    _share("jellyfin", {"mode": "some", "people": ["u-kid"], "groups": ["family"]}, {"people": ["u-kid"]})
    _share("paperless", {"mode": "everyone"})
    assert store.without(person="u-kid") == 1
    assert store.without(group="family") == 1
    assert store.without(group="family") == 0
    rec = store.record("jellyfin")
    assert rec["who"]["people"] == [] and rec["who"]["groups"] == [] and rec["look_after"]["people"] == []
    with pytest.raises(ValueError):
        store.share("../x", {}, {}, False, None)


# --- "Only through Kiboto's sign-in" ------------------------------------------------------------------


def test_sign_in_only_is_off_and_needs_kibotos_firewall(box, monkeypatch):
    v = aa.view("jellyfin")
    assert v["sign_in_only"] is False and v["choices"]["sign_in_only"] == {"ok": True, "why": ""}
    monkeypatch.setattr(aa, "firewall_enforcing", lambda: False)
    assert aa.view("jellyfin")["choices"]["sign_in_only"] == {"ok": False, "why": "no_firewall"}
    with pytest.raises(aa.AccessError) as e:
        aa.change("jellyfin", "home", sign_in_only=True)
    assert e.value.code == "no_firewall" and box["home"].on == {}
    assert not store.record("jellyfin")["sign_in_only"]


@pytest.mark.parametrize(
    "setup, code",
    [
        (lambda b, m: m.setattr(aa, "on_host_network", lambda: False), "not_host_network"),
        (lambda b, m: b["rows"].__setitem__(0, {**b["rows"][0], "state": "exited"}), "not_running"),
        (lambda b, m: b["rows"].__setitem__(0, {**b["rows"][0], "ports": [], "primary_port": None}), "no_web_page"),
        (lambda b, m: m.setattr(aa, "probe", lambda port: None), "not_http"),
    ],
)
def test_sign_in_only_is_refused_where_it_cant_stand_in_front(box, monkeypatch, setup, code):
    setup(box, monkeypatch)
    with pytest.raises(aa.AccessError) as e:
        aa.change("jellyfin", "home", sign_in_only=True)
    assert e.value.code == code and box["home"].on == {}


def test_a_gate_that_cant_start_leaves_it_off(box, monkeypatch):
    def fail(gate):
        raise OSError("port in use")

    monkeypatch.setattr(box["home"], "ensure", fail)
    with pytest.raises(aa.AccessError) as e:
        aa.change("jellyfin", "home", sign_in_only=True)
    assert e.value.code == "gate_failed" and not store.record("jellyfin")["sign_in_only"]
    assert firewall.sign_in_only_apps() == []


def test_sign_in_only_starts_the_gate_then_closes_the_ports(box):
    v = aa.change("jellyfin", "home", sign_in_only=True)
    port = app_gate.HOME_GATE_PORTS[0]
    assert v["sign_in_only"] is True and v["gate_port"] == port and box["home"].on == {port: "jellyfin"}
    assert firewall.sign_in_only_apps() == [{"web": 8096, "gate": port, "ports": (8096,)}]
    rules = firewall.ruleset({"enabled": True, "outside": {}}, onlink=())
    assert f"tcp dport 8096 redirect to :{port}" in rules and "priority -101" in rules
    assert "ct original proto-dst { 8096 } drop  # only through Kiboto's sign-in" in rules
    ticked = firewall.ruleset({"enabled": True, "outside": {"apps": True}}, onlink=())
    assert f"tcp dport {{ {port} }} accept" in ticked and "proto-dst { 8096 } drop" in ticked
    assert "from outside\n" not in ticked.split("chain forward")[1]  # the outside rules stay off with apps ticked
    # a second app gets the next port; the first keeps its own
    assert aa.change("paperless", "home", sign_in_only=True)["gate_port"] == port + 1
    assert aa.change("jellyfin", "home", sign_in_only=True)["gate_port"] == port


def test_every_gate_port_in_use_is_said(box, monkeypatch):
    monkeypatch.setattr(app_gate, "HOME_GATE_PORTS", range(47120, 47121))
    aa.change("jellyfin", "home", sign_in_only=True)
    with pytest.raises(aa.AccessError) as e:
        aa.change("paperless", "home", sign_in_only=True)
    assert e.value.code == "no_free_gate_port"


def test_a_stopped_app_stays_closed(box):
    aa.change("jellyfin", "home", sign_in_only=True)
    box["rows"][0] = {**box["rows"][0], "state": "exited", "ports": []}  # Docker lists no ports for it now
    aa.sync_firewall()
    assert [a["ports"] for a in firewall.sign_in_only_apps()] == [(8096,)]


def test_the_firewall_reads_only_sound_rows(box, tmp_path):
    import json

    with open(firewall.APPS_HOME_FILE, "w") as f:
        json.dump({"ports": [], "sign_in_only": [{"web": 8096}, "x", {"web": 1, "gate": 2, "ports": [0, True, 3]}]}, f)
    assert firewall.sign_in_only_apps() == [{"web": 1, "gate": 2, "ports": (3,)}]


def _forward(rules):
    return rules.split("chain forward")[1].split("chain prerouting")[0]


def test_the_containers_own_addresses_are_closed_too(box, monkeypatch):
    box["rows"][0] = {**box["rows"][0], "full_id": "a" * 64}
    monkeypatch.setattr(aa, "_addresses_now", lambda: {"a" * 64: ["10.212.0.4", "fd00:db8::4"], "b" * 64: ["10.0.0.9"]})
    aa.change("jellyfin", "home", sign_in_only=True)
    (row,) = firewall.sign_in_only_apps()
    assert row["addresses"] == ("10.212.0.4", "fd00:db8::4")
    chain = _forward(firewall.ruleset({"enabled": True, "outside": {}}, onlink=()))
    v4 = 'iifname != { "docker0", "br-*" } ip daddr { 10.212.0.4 } drop  # only through Kiboto\'s sign-in'
    v6 = 'iifname != { "docker0", "br-*" } ip6 daddr { fd00:db8::4 } drop  # only through Kiboto\'s sign-in'
    assert v4 in chain and v6 in chain and "10.0.0.9" not in chain  # only the gated app's container
    assert chain.index("ct state established,related accept") < chain.index(v4)  # its own replies pass
    ticked = _forward(firewall.ruleset({"enabled": True, "outside": {"apps": True}}, onlink=()))
    assert v4 in ticked  # "apps from outside" opens the gate, never the container


def test_a_container_started_again_at_another_address_is_closed_there(box, monkeypatch):
    box["rows"][0] = {**box["rows"][0], "full_id": "a" * 64}
    now = {"a" * 64: ["10.212.0.4"]}
    monkeypatch.setattr(aa, "_addresses_now", lambda: now)
    aa.change("jellyfin", "home", sign_in_only=True)
    box["calls"].clear()
    now["a" * 64] = ["10.212.0.7"]
    assert aa.sync_firewall() is True and ["firewall_reload"] in box["calls"]
    assert firewall.sign_in_only_apps()[0]["addresses"] == ("10.212.0.7",)
    assert aa.sync_firewall() is False  # nothing changed: the rules are not loaded again


def test_docker_not_answering_keeps_the_addresses_closed_and_a_stopped_app_has_none(box, monkeypatch):
    box["rows"][0] = {**box["rows"][0], "full_id": "a" * 64}
    docker: dict = {"answer": {"a" * 64: ["10.212.0.4"]}}
    monkeypatch.setattr(aa, "_addresses_now", lambda: docker["answer"])
    aa.change("jellyfin", "home", sign_in_only=True)
    docker["answer"] = None  # Docker did not answer
    aa.sync_firewall()
    assert firewall.sign_in_only_apps()[0]["addresses"] == ("10.212.0.4",)
    docker["answer"] = {}  # it stopped: Docker gives it no address any more
    aa.sync_firewall()
    (row,) = firewall.sign_in_only_apps()
    assert "addresses" not in row and row["ports"] == (8096,)  # its ports stay closed


def test_the_addresses_are_read_from_dockers_list(monkeypatch):
    from backend import docker_client

    two = {"IPAddress": "172.20.0.2", "GlobalIPv6Address": "fd00::2"}
    rows = [
        {"Id": "a" * 64, "NetworkSettings": {"Networks": {"one": {"IPAddress": "10.212.0.4"}, "two": two}}},
        {"Id": "b" * 64, "NetworkSettings": {"Networks": {"host": {"IPAddress": ""}}}},
        "x",
    ]
    monkeypatch.setattr(docker_client, "request", lambda method, path, timeout=0: (200, rows))
    assert aa._addresses_now() == {"a" * 64: ["10.212.0.4", "172.20.0.2", "fd00::2"]}
    monkeypatch.setattr(docker_client, "request", lambda method, path, timeout=0: (500, {}))
    assert aa._addresses_now() is None

    def gone(method, path, timeout=0):
        raise docker_client.DockerUnavailable(503, "no socket", path)

    monkeypatch.setattr(docker_client, "request", gone)
    assert aa._addresses_now() is None


def test_only_plain_addresses_reach_the_rules(box):
    import json

    bad = ["127.0.0.1", "0.0.0.0", "224.0.0.1", "fe80::1", "10.1.2.3; flush ruleset", "::1", 5, "240.0.0.1"]
    with open(firewall.APPS_HOME_FILE, "w") as f:
        json.dump({"sign_in_only": [{"web": 1, "gate": 2, "ports": [3], "addresses": ["10.0.0.2", *bad]}]}, f)
    assert firewall.sign_in_only_apps()[0]["addresses"] == ("10.0.0.2",)
    with open(firewall.APPS_HOME_FILE, "w") as f:
        json.dump({"sign_in_only": [{"web": 1, "gate": 2, "ports": [3], "addresses": "10.0.0.2"}]}, f)
    assert "addresses" not in firewall.sign_in_only_apps()[0]
    assert " daddr {" not in firewall.ruleset({"enabled": True, "outside": {}}, onlink=())


def test_turning_it_off_opens_the_address_before_the_gate_stops(box):
    port = aa.change("jellyfin", "home", sign_in_only=True)["gate_port"]
    box["calls"].clear()
    v = aa.change("jellyfin", "home", sign_in_only=False)
    assert v["sign_in_only"] is False and v["gate_port"] is None
    assert firewall.sign_in_only_apps() == []
    order = [c[0] for c in box["calls"] if c and c[0] in ("firewall_reload", "gate_stop")]
    assert order[:2] == ["firewall_reload", "gate_stop"] and ("gate_stop", port) in box["calls"]


def test_after_a_restart_the_gate_at_home_starts_again_and_a_gone_app_lets_it_go(box):
    port = aa.change("jellyfin", "home", sign_in_only=True)["gate_port"]
    box["home"].on.clear()
    aa.reconcile()
    assert box["home"].on == {port: "jellyfin"}
    box["rows"].pop(0)
    aa.reconcile(now=1000.0)
    aa.reconcile(now=1000.0 + aa.MISSING_DROP_SECS + 1)
    assert box["home"].on == {} and not store.record("jellyfin")["sign_in_only"]


def test_a_gate_that_wont_start_again_is_logged_not_raised(box, monkeypatch):
    aa.change("jellyfin", "home", sign_in_only=True)

    def fail(gate):
        raise OSError("port in use")

    monkeypatch.setattr(box["home"], "ensure", fail)
    box["home"].on.clear()  # as after a restart of Kiboto
    aa.reconcile()  # no exception: the page says the gate is down
    assert "home_gate_down" in [p["code"] for p in aa.view("jellyfin")["problems"]]


def test_the_page_says_when_it_is_not_enforced(box, monkeypatch):
    aa.change("jellyfin", "home", sign_in_only=True)
    monkeypatch.setattr(aa, "firewall_enforcing", lambda: False)
    monkeypatch.setattr(aa, "_firewall_view", lambda: {"enforcing": False, "apps_open": False})
    box["home"].on.clear()
    codes = [p["code"] for p in aa.view("jellyfin")["problems"]]
    assert "sign_in_only_not_enforced" in codes and "home_gate_down" in codes


def test_the_tailnet_goes_through_the_gate_too(box, monkeypatch):
    port = aa.change("jellyfin", "home", sign_in_only=True)["gate_port"]
    aa.change("jellyfin", "private")
    monkeypatch.setattr("backend.hardware.docker_stats.read_docker_containers", lambda: box["rows"])
    monkeypatch.setattr(remote_access, "_app_port", lambda: 8082)
    monkeypatch.setattr(remote_access, "immich_port", lambda: None)
    assert {"name": "jellyfin", "port": 8096, "local": port} in remote_access.web_apps()


def test_the_gate_at_home_keeps_its_cookie_plain_at_home_and_secure_through_https():
    class Req:
        def __init__(self, peer, proto=""):
            self.client = type("C", (), {"host": peer})()
            self.headers = {"x-forwarded-proto": proto} if proto else {}

    gate = app_gate.GateApp("jf", 47120, target=lambda: None, who=lambda: {}, hooks=None, home=True)  # type: ignore[arg-type]
    assert gate.scheme(Req("192.168.1.20")) == "http"
    assert gate.scheme(Req("192.168.1.20", "https")) == "http"  # only Tailscale on this machine may say so
    assert gate.scheme(Req("127.0.0.1", "https")) == "https"
    funnel = app_gate.GateApp("jf", 10000, target=lambda: None, who=lambda: {}, hooks=None)  # type: ignore[arg-type]
    assert funnel.scheme(Req("192.168.1.20")) == "https"


def test_a_home_gates_sign_in_cookie_is_not_secure_over_plain_http():
    hooks = app_gate.Hooks(
        sign_in=lambda f: {},
        session=lambda t: None,
        revoke=lambda t: None,
        may_open=lambda u, w: True,
        text=lambda k, d, p, lang: d,
    )
    gate = app_gate.GateApp("jf", 47120, target=lambda: None, who=lambda: {}, hooks=hooks, home=True)
    form = {"ip": "192.168.1.20", "mfa_token": "", "scheme": "http"}
    out = gate.after_sign_in({"status": "ok", "token": "t", "user": {"username": "kid"}}, "en", "/", form)
    cookie = out.headers["set-cookie"].lower()
    assert "kiboto_gate_47120=" in cookie and "secure" not in cookie
    out = gate.after_sign_in({"status": "ok", "token": "t", "user": {}}, "en", "/", {**form, "scheme": "https"})
    assert "secure" in out.headers["set-cookie"].lower()
    assert gate.upstream_headers({"host": "nas"}, "192.168.1.20", "http")[-2] == ("x-forwarded-proto", "http")


def test_home_gates_listen_on_every_address_on_their_own_port():
    # both address families: an app's web port reached over IPv6 is sent to its gate too
    assert app_gate.HOME_GATES.host == "::" and app_gate.HOME_GATES.port_of(47123) == 47123
    assert app_gate.GATES.host == "127.0.0.1" and app_gate.GATES.port_of(10000) == 47110
    assert app_gate.Gates().ports() == []


# --- the routes ------------------------------------------------------------------------------------


def _login(client, username, role_id):
    from backend.users_db import create_user

    user = create_user(username, username, "GoodPass123!", role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": "GoodPass123!"})
    assert res.status_code == 200, res.text
    return str(user["id"]), {"Authorization": f"Bearer {res.json()['token']}"}


def test_a_kid_sees_only_what_was_shared_and_the_routes_check_the_level(client, box):
    kid_id, kid = _login(client, "appuse_kid", "kid")
    assert client.get("/api/apps/mine", headers=kid).json() == {"apps": []}
    _share("jellyfin", {"mode": "some", "people": [kid_id]})
    got = client.get("/api/apps/mine", headers=kid)
    assert got.status_code == 200 and [a["name"] for a in got.json()["apps"]] == ["jellyfin"]
    for method, path in (("post", "restart"), ("get", "logs"), ("post", "update"), ("get", "update/j1")):
        res = getattr(client, method)(f"/api/apps/jellyfin/{path}", headers=kid)
        assert res.status_code == 404 and res.json()["error"] == "app_use_not_found", path
    assert client.post("/api/apps/paperless/restart", headers=kid).status_code == 404
    assert client.post("/api/apps/..bad/restart", headers=kid).status_code == 400
    assert client.get("/api/apps/jellyfin/update/bad!id", headers=kid).status_code == 400
    assert client.get("/api/docker/containers", headers=kid).status_code == 403  # the Apps window stays closed
    assert client.put("/api/docker/apps/jellyfin/access", json={"mode": "home"}, headers=kid).status_code == 403


def test_a_person_who_looks_after_it_uses_the_routes(client, box, monkeypatch):
    kid_id, kid = _login(client, "appuse_carer", "kid")
    _share("jellyfin", look_after={"people": [kid_id]})
    monkeypatch.setattr("backend.hardware.docker_stats.container_action", lambda n, a: {"success": True})
    monkeypatch.setattr("backend.services.compose_synthesizer.get_container_logs_chunk", lambda n, t: {"lines": ["up"]})
    monkeypatch.setattr(
        "backend.services.update_runs.start_update_all",
        lambda owner, only=None, kind="manual": {"status": "started", "job_id": "j9"},
    )
    monkeypatch.setattr(
        "backend.services.update_runs.report", lambda j: {"finished": True, "apps": [{"app": "jellyfin"}]}
    )
    res = client.post("/api/apps/jellyfin/restart", headers=kid)
    assert res.status_code == 200 and res.json()["restarted"] == ["jellyfin"]
    assert client.get("/api/apps/jellyfin/logs", headers=kid).json()["lines"] == ["up"]
    assert client.post("/api/apps/jellyfin/update", headers=kid).json()["job_id"] == "j9"
    assert client.get("/api/apps/jellyfin/update/j9", headers=kid).json()["finished"] is True


def test_an_api_token_without_app_rights_has_no_apps_of_its_own():
    from backend.api import app_use as route
    from backend.auth import AuthenticatedPrincipal
    from backend.errors import ApiError

    token = AuthenticatedPrincipal(user_id="u", username="u", scopes=["files:read"], is_api_token=True)
    with pytest.raises(ApiError) as e:
        route._person(token)
    assert e.value.status_code == 403
    admin_token = AuthenticatedPrincipal(user_id="u", username="u", scopes=["containers:manage"], is_api_token=True)
    assert route._person(admin_token)["username"] == "u"


def test_the_access_route_sets_who_looks_after_it(client, auth_headers, box):
    res = client.put(
        "/api/docker/apps/jellyfin/access",
        json={"mode": "home", "who": {"mode": "everyone"}, "look_after": {"people": ["u-kid"]}},
        headers=auth_headers,
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["who"]["mode"] == "everyone" and body["look_after"]["people"] == ["u-kid"]
    assert body["sign_in_only"] is False


def test_removing_a_group_takes_it_off_the_apps(box, monkeypatch):
    from backend.services import share_access

    _share("jellyfin", {"mode": "some", "groups": ["family"]})
    monkeypatch.setattr("backend.services.people_groups.delete_group", lambda name: True)
    monkeypatch.setattr(share_access, "load_config", lambda: {"shares": {}})
    assert share_access.remove_group("family") is True
    assert store.record("jellyfin")["who"]["groups"] == []


def test_a_change_of_sharing_reaches_family_sign_in(client, auth_headers, box, monkeypatch):
    from backend.services import family_signin

    followed = []
    monkeypatch.setattr(family_signin, "follow_shared_app", followed.append)
    put = lambda body: client.put("/api/docker/apps/jellyfin/access", json=body, headers=auth_headers)  # noqa: E731
    assert put({"mode": "home", "who": {"mode": "everyone"}}).status_code == 200
    assert put({"mode": "home"}).status_code == 200  # only its reach: nothing to follow
    assert followed == ["jellyfin"]


def test_allowed_people_are_administrators_and_those_it_is_shared_with(box, monkeypatch):
    users = [
        {"id": "u-kid", "username": "kid", "role_id": "kid", "status": "active"},
        {"id": "u-partner", "username": "partner", "role_id": "user", "status": "active"},
        {"id": "u-admin", "username": "admin", "role_id": "admin", "status": "active"},
        {"id": "u-gone", "username": "gone", "role_id": "user", "status": "disabled"},
    ]
    monkeypatch.setattr("backend.users_db.list_users", lambda: users)
    monkeypatch.setattr("backend.users_db.get_user_by_id", lambda uid: None)
    assert app_use.allowed_people("jellyfin") == ["u-admin"]
    _share("jellyfin", {"mode": "some", "groups": ["family"]}, {"people": ["u-kid"]})
    assert app_use.allowed_people("jellyfin") == ["u-admin", "u-kid", "u-partner"]
    assert app_use.allowed_people("") == ["u-admin"]  # an app Kiboto can't find: administrators only


# --- the Start menu (stage 3) -------------------------------------------------------------------


def test_show_in_start_is_on_until_an_administrator_turns_it_off(box):
    _share("jellyfin", {"mode": "everyone"})
    assert [a["in_start"] for a in app_use.mine(KID, box["rows"])] == [True]
    store.set_in_start("jellyfin", False, "admin")
    assert [a["in_start"] for a in app_use.mine(KID, box["rows"])] == [False]
    assert {a["name"]: a["in_start"] for a in app_use.mine(ADMIN, box["rows"])}["jellyfin"] is False
    assert store.record("jellyfin")["who"]["mode"] == "everyone"  # who may open it did not change
    store.set_in_start("jellyfin", True, "admin")
    assert "in_start" not in store._read()["apps"]["jellyfin"] and store.in_start(store.record("jellyfin"))
    store.set_in_start("paperless", False)  # an app never shared gets a record of its own
    assert store.record("paperless")["mode"] == "home" and not store.in_start(store.record("paperless"))
    with pytest.raises(ValueError):
        store.set_in_start("..bad", False)


def test_a_stopped_app_says_whom_to_ask_to_start_it(box, monkeypatch):
    people = [
        {"id": "u-kid", "username": "kid", "display_name": "Sam", "role_id": "kid", "status": "active"},
        {"id": "u-partner", "username": "partner", "display_name": "Alex", "role_id": "user", "status": "active"},
        {"id": "u-admin", "username": "admin", "display_name": "", "role_id": "superadmin", "status": "active"},
        {"id": "u-old", "username": "old", "display_name": "Old", "role_id": "superadmin", "status": "disabled"},
    ]
    monkeypatch.setattr("backend.users_db.list_users", lambda: people)
    _share("jellyfin", {"mode": "everyone"})
    assert app_use.mine(KID, box["rows"])[0]["ask"] == []  # running: nothing to ask
    box["rows"][0] = {**box["rows"][0], "state": "exited"}
    assert app_use.mine(KID, box["rows"])[0]["ask"] == ["admin"]  # nobody looks after it: the administrators
    _share("jellyfin", {"mode": "everyone"}, {"groups": ["family"]})
    assert app_use.mine(KID, box["rows"])[0]["ask"] == ["Alex"]
    _share("jellyfin", {"mode": "everyone"}, {"people": ["u-kid"]})
    entry = app_use.mine(KID, box["rows"])[0]
    assert entry["level"] == "look_after" and entry["ask"] == []  # they may start it themselves
    assert app_use.mine(PARTNER, box["rows"])[0]["ask"] == ["Sam"]


def test_the_start_route_is_for_administrators(client, auth_headers, box):
    _kid_id, kid = _login(client, "appuse_start_kid", "kid")
    assert client.put("/api/docker/apps/jellyfin/start", json={"show": False}, headers=kid).status_code == 403
    res = client.put("/api/docker/apps/jellyfin/start", json={"show": False}, headers=auth_headers)
    assert res.status_code == 200 and res.json() == {"name": "jellyfin", "in_start": False}
    assert store.in_start(store.record("jellyfin")) is False
    assert client.put("/api/docker/apps/..bad/start", json={"show": True}, headers=auth_headers).status_code == 400


# --- a stack's web apps, never a kept copy (ui-start-stacks, ui-kept-copies) --------------------


@pytest.fixture
def stack(box, monkeypatch):
    """Immich as Compose runs it: its server (the catalog's image and its only page), its machine
    learning part, its database and cache, and an old server an update kept."""
    from backend.services import app_logos

    monkeypatch.setattr(
        app_logos, "_index", lambda: {"ghcr.io/immich-app/immich-server": {"logo": "", "category": "", "tags": []}}
    )
    parts = [
        {**row("immich_server", 2283, "ghcr.io/immich-app/immich-server:release"), "stack": "immich"},
        {  # its own port stays inside the stack: no page of its own
            **row("immich_machine_learning", 3003, "ghcr.io/immich-app/immich-machine-learning"),
            "stack": "immich",
            "ports": [],
            "primary_port": None,
            "webui_url": "",
        },
        {**row("immich_postgres", 5432, "tensorchord/pgvecto-rs"), "stack": "immich"},
        {**row("immich_redis", 6379, "redis"), "stack": "immich"},
        {
            **row("immich_server.backup.1800000000", 2283, "ghcr.io/immich-app/immich-server"),
            "stack": "immich",
            "state": "created",
        },
        row("jellyfin.backup.1800000000", 8096, state="exited"),
    ]
    box["rows"][:] = [r for r in box["rows"] if r.get("stack") != "immich"] + parts
    return box


def test_immich_is_one_entry_only_its_server_has_a_page(stack):
    mine = app_use.mine(ADMIN, stack["rows"])
    assert [a["name"] for a in mine] == ["immich_server", "jellyfin", "paperless"]
    assert mine[0]["url"] == "http://[HOST]:2283/" and mine[0]["stack"] == "immich"


@pytest.fixture
def arr(box):
    """Three web apps in one Compose stack with their database: Start lists the three."""
    parts = [
        {**row("sonarr", 8989, "lscr.io/linuxserver/sonarr"), "stack": "downloads"},
        {**row("radarr", 7878, "lscr.io/linuxserver/radarr"), "stack": "downloads"},
        {**row("prowlarr", 9696, "lscr.io/linuxserver/prowlarr"), "stack": "downloads"},
        {**row("downloads-db-1", 5432, "postgres"), "stack": "downloads"},
    ]
    box["rows"][:] = [r for r in box["rows"] if r.get("stack") != "downloads"] + parts
    return box


def test_each_web_app_in_a_stack_is_an_entry_its_database_none(arr, monkeypatch):
    from backend.services import app_logos

    monkeypatch.setattr(app_logos, "_index", lambda: {})
    mine = {a["name"]: a for a in app_use.mine(ADMIN, arr["rows"])}
    assert {"sonarr", "radarr", "prowlarr"} <= set(mine) and "downloads-db-1" not in mine
    # several in one stack: each by its own name, never the stack's
    assert [mine[n]["label"] for n in ("prowlarr", "radarr", "sonarr")] == ["Prowlarr", "Radarr", "Sonarr"]
    assert mine["radarr"]["url"] == "http://[HOST]:7878/" and mine["radarr"]["stack"] == "downloads"
    # given only the database, a person sees all three web apps at that level
    _share("downloads-db-1", {"mode": "some", "groups": ["family"]}, {"groups": ["family"]})
    shown = [(a["name"], a["level"]) for a in app_use.mine(PARTNER, arr["rows"])]
    assert shown == [("prowlarr", "look_after"), ("radarr", "look_after"), ("sonarr", "look_after")]
    assert _names(KID, arr) == []
    # one taken out of Start is out alone; the stack taken out takes all three
    store.set_in_start("radarr", False, "admin")
    shown_in = {a["name"]: a["in_start"] for a in app_use.mine(ADMIN, arr["rows"])}
    assert [shown_in[n] for n in ("prowlarr", "radarr", "sonarr")] == [True, False, True]
    store.set_in_start("downloads", False, "admin")
    out = {a["name"]: a["in_start"] for a in app_use.mine(ADMIN, arr["rows"])}
    assert [out[n] for n in ("prowlarr", "radarr", "sonarr")] == [False, False, False]


def test_an_entry_shows_the_catalog_app_s_name_else_the_stack_s_or_its_own(stack, monkeypatch):
    """Start shows a name a person knows (ui-start-stacks): the catalog app's for its image, else the
    stack's (when it is the stack's only entry) or the container's in title case; the entry's key
    stays the container's name."""
    from backend.services import app_logos

    found = {"ghcr.io/immich-app/immich-server": {"name": "Immich", "logo": "", "category": "", "tags": []}}
    monkeypatch.setattr(app_logos, "_index", lambda: found)
    mine = {a["name"]: a["label"] for a in app_use.mine(ADMIN, stack["rows"])}
    assert mine == {"immich_server": "Immich", "jellyfin": "Jellyfin", "paperless": "Paperless"}
    found.clear()  # not a catalog app: the stack's name, its only entry
    assert app_use.mine(ADMIN, stack["rows"])[0]["label"] == "Immich"
    assert app_use._label({"name": "home-assistant_2-1"}, "") == "Home Assistant 2"
    alone = {"name": "web-1", "stack": "my_media-stack", "_stack_alone": True}
    assert app_use._label(alone, "") == "My Media Stack"
    assert app_use._label({**alone, "_stack_alone": False}, "") == "Web"
    assert app_use._label({"name": "--"}, "") == "--"


def test_an_update_s_kept_copy_is_never_an_app(stack):
    _share("jellyfin.backup.1800000000", {"mode": "everyone"})  # even with a record of its own
    assert "jellyfin.backup.1800000000" not in _names(ADMIN, stack) + _names(KID, stack)
    with pytest.raises(app_use.NotYours):
        app_use.logo(ADMIN, "immich_server.backup.1800000000", stack["rows"])
    with pytest.raises(app_use.NotYours):
        app_use.need(ADMIN, "jellyfin.backup.1800000000", "open")


def test_a_person_given_any_part_of_a_stack_sees_the_stack(stack, monkeypatch):
    _share("immich_machine_learning", {"mode": "some", "groups": ["family"]}, {"groups": ["family"]})
    mine = app_use.mine(PARTNER, stack["rows"])
    assert [(a["name"], a["level"]) for a in mine] == [("immich_server", "look_after")]
    assert _names(KID, stack) == []
    restarted = []
    monkeypatch.setattr(
        "backend.hardware.docker_stats.container_action", lambda n, a: restarted.append(n) or {"success": True}
    )
    app_use.restart(PARTNER, "immich_server")  # the entry's own routes let them in
    assert restarted == ["immich_machine_learning", "immich_postgres", "immich_redis", "immich_server"]
    with pytest.raises(app_use.NotYours):
        app_use.restart(KID, "immich_server")


def test_a_stack_taken_out_of_start_stays_out(stack):
    store.set_in_start("immich_server", False, "admin")
    assert {a["name"]: a["in_start"] for a in app_use.mine(ADMIN, stack["rows"])}["immich_server"] is False
    store.set_in_start("immich_server", True, "admin")
    store.set_in_start("immich", False, "admin")  # the Apps window's row for the whole stack
    assert {a["name"]: a["in_start"] for a in app_use.mine(ADMIN, stack["rows"])}["immich_server"] is False


def test_a_stack_with_no_page_is_one_entry_its_main_part(stack, monkeypatch):
    from backend.services import app_logos

    # nothing in the stack has a page: one entry, the catalog's image, out of Start as its parts were
    monkeypatch.setattr(
        app_logos, "_index", lambda: {"tensorchord/pgvecto-rs": {"logo": "", "category": "", "tags": []}}
    )
    rows = [
        {**r, "ports": [], "primary_port": None, "webui_url": ""} if r.get("stack") == "immich" else r
        for r in stack["rows"]
    ]
    _share("immich_redis", {"mode": "everyone"})
    entry = {a["name"]: a for a in app_use.mine(ADMIN, rows)}["immich_postgres"]
    assert entry["url"] == "" and entry["in_start"] is True
    assert [a["name"] for a in app_use.mine(ADMIN, rows) if a["stack"] == "immich"] == ["immich_postgres"]
    store.set_in_start("immich_redis", False, "admin")
    assert {a["name"]: a for a in app_use.mine(ADMIN, rows)}["immich_postgres"]["in_start"] is False
