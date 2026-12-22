"""lxc-1: the light machines' routes. Administrators only; only where they can run (Kiboto OS, or a
Companion whose self-check passed) and only when turned on in Virtual Machines Settings, which is
off by default. Root's steps are replaced by a recorder here (lxc_machines._root)."""

import pytest

from backend import runtime
from backend.services import lxc_machines, lxc_options, lxc_probe, vm_household
from backend.users_db import create_user, create_user_session, get_user_by_username

HERE = {"here": True, "edition": "os", "why": "", "checks": []}


def _spec(**kw):
    base = {
        "name": "web-1",
        "distro": "debian",
        "release": "trixie",
        "serial": "20261218_05:24",
        "pool": "/mnt/tank",
        "cpus": 2,
        "memory_mb": 1024,
        "network": "nat",
        "shares": [],
        "nesting": False,
        "autostart": False,
    }
    base.update(kw)
    return base


class Root:
    """The door's stand-in: a list of containers and every step asked."""

    def __init__(self):
        self.made, self.asked = {}, []

    def __call__(self, op, here, **args):
        self.asked.append((op, args))
        if op == "lxc.list":
            return [dict(c) for c in self.made.values()]
        if op == "lxc.create":
            self.made[args["spec"]["name"]] = {**args["spec"], "pool": args["pool"], "state": "stopped", "ips": []}
            return {}
        name = args.get("name")
        if name not in self.made:
            raise LookupError(f"There is no light machine named {name}.")
        if op == "lxc.start":
            self.made[name].update(state="running", link="lxcbr0", ips=["10.0.3.12"])
        elif op == "lxc.stop":
            self.made[name]["state"] = "stopped"
        elif op in ("lxc.configure", "lxc.configure_admin"):
            if op == "lxc.configure_admin" and args["password"] != "admin":
                raise PermissionError("The password is not right.")
            self.made[name].update(args["changes"])
        elif op == "lxc.delete":
            self.made.pop(name)
            return {"deleted": True, "kept": "/mnt/tank/lxc/" + name if args["keep_disk"] else ""}
        return {}


@pytest.fixture
def lxc(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_household, "PATH", str(tmp_path / "vm_household.json"))
    monkeypatch.setattr(lxc_machines, "PATH", str(tmp_path / "lxc_machines.json"))
    monkeypatch.setattr(lxc_probe, "status", lambda **kw: dict(HERE))
    monkeypatch.setattr(runtime, "managed_host", lambda: True)  # Kiboto OS: the disk on a pool
    root = Root()
    monkeypatch.setattr(lxc_machines, "_root", root)
    monkeypatch.setattr(lxc_machines, "_spawn", lambda target: target())
    monkeypatch.setattr(lxc_machines, "pools", lambda: [{"pool": "tank", "path": "/mnt/tank", "space": None}])
    allowed = {"/mnt/tank/photos"}
    monkeypatch.setattr(lxc_machines, "may_use_for", lambda principal: allowed.__contains__)
    return root


def _on():
    vm_household.update({"containers": True})


def _person(role):
    name = f"lxc{role.replace('_', '')}"
    user = get_user_by_username(name) or create_user(name, name.title(), "GoodPass123!", role_id=role)
    token = create_user_session(user["id"], user["username"], ip="192.0.2.31", user_agent="Mozilla/5.0 Firefox/133.0")
    return {"Authorization": f"Bearer {token}"}


def test_off_by_default_and_the_list_says_so(client, auth_headers, lxc):
    assert vm_household.read()["containers"] is False
    r = client.get("/api/containers", headers=auth_headers)
    assert r.status_code == 200 and r.json() == {
        "here": True,
        "on": False,
        "why": "",
        "edition": "os",
        "containers": [],
    }
    r = client.post("/api/containers", json=_spec(), headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "lxc_off"
    assert lxc.asked == []


def test_where_they_cant_run_every_step_says_not_here(client, auth_headers, lxc, monkeypatch):
    _on()
    monkeypatch.setattr(
        lxc_probe,
        "status",
        lambda **kw: {"here": False, "edition": "companion", "why": "companion_setup", "checks": []},
    )
    r = client.get("/api/containers", headers=auth_headers)
    assert r.status_code == 200 and r.json()["here"] is False and r.json()["why"] == "companion_setup"
    for method, url in (
        ("post", "/api/containers/web-1/start"),
        ("get", "/api/containers/choices"),
        ("delete", "/api/containers/web-1"),
    ):
        r = getattr(client, method)(url, headers=auth_headers)
        assert r.status_code == 404 and r.json()["error"] == "lxc_not_here"
    assert lxc.asked == []


@pytest.mark.parametrize("role", ["adult", "share_user", "kid", "storage_admin"])
def test_only_administrators(client, lxc, role):
    _on()
    h = _person(role)
    for method, url, body in (
        ("get", "/api/containers", None),
        ("get", "/api/containers/choices", None),
        ("post", "/api/containers", _spec()),
        ("patch", "/api/containers/web-1", {"cpus": 1}),
        ("post", "/api/containers/web-1/start", None),
        ("post", "/api/containers/web-1/stop", {"force": True}),
        ("post", "/api/containers/web-1/restart", None),
        ("delete", "/api/containers/web-1", None),
    ):
        kw = {"headers": h} if body is None else {"headers": h, "json": body}
        r = getattr(client, method)(url, **kw)
        assert r.status_code == 403, (method, url, r.status_code)
    assert lxc.asked == []


def test_the_household_switch_is_refused_where_they_cant_run(client, auth_headers, lxc, monkeypatch):
    monkeypatch.setattr(
        lxc_probe, "status", lambda **kw: {"here": False, "edition": "other", "why": "not_supported", "checks": []}
    )
    r = client.put("/api/vms/household", json={"containers": True}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "lxc_unavailable"
    assert vm_household.read()["containers"] is False


def test_the_household_page_says_whether_they_can_run(client, auth_headers, lxc, monkeypatch):
    checks = [{"id": "userns", "ok": False}]
    monkeypatch.setattr(
        lxc_probe,
        "status",
        lambda **kw: {"here": False, "edition": "companion", "why": "companion_setup", "checks": checks},
    )
    from backend.api import vm_household as house_api

    got = house_api._containers()
    assert got == {
        "containers_here": False,
        "containers_edition": "companion",
        "containers_why": "companion_setup",
        "containers_checks": checks,
    }
    monkeypatch.setattr(lxc_probe, "status", lambda **kw: dict(HERE))
    assert "containers_checks" not in house_api._containers()


def test_make_start_change_stop_and_delete(client, auth_headers, lxc):
    _on()
    shares = [{"path": "/mnt/tank/photos", "target": "photos", "read_only": True}]
    r = client.post("/api/containers", json=_spec(shares=shares), headers=auth_headers)
    assert r.status_code == 202, r.text
    assert r.json()["name"] == "web-1" and r.json()["created_by"] == "admin"
    ((op, args),) = [(o, a) for o, a in lxc.asked if o == "lxc.create"]
    assert op == "lxc.create" and args["pool"] == "/mnt/tank" and args["serial"] == "20261218_05:24"
    # the base choices, and keyctl off (no Docker inside): a new machine is made as Proxmox makes them
    assert set(args["spec"]) == {*lxc_machines.lxc_rules.SPEC_KEYS, "keyctl"} and args["spec"]["keyctl"] is False
    (c,) = client.get("/api/containers", headers=auth_headers).json()["containers"]
    assert c["state"] == "stopped" and c["network_view"]["mode"] == "nat" and c["error"] == ""
    r = client.post("/api/containers/web-1/start", headers=auth_headers)
    assert r.status_code == 200 and r.json()["state"] == "running" and r.json()["ips"] == ["10.0.3.12"]
    r = client.patch("/api/containers/web-1", json={"cpus": 4, "autostart": True}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["cpus"] == 4
    r = client.post("/api/containers/web-1/stop", json={"force": True}, headers=auth_headers)
    assert r.status_code == 200 and ("lxc.stop", {"name": "web-1", "force": True}) in lxc.asked
    r = client.delete("/api/containers/web-1?keep_disk=true", headers=auth_headers)
    assert r.status_code == 200 and r.json() == {"deleted": True, "kept": "/mnt/tank/lxc/web-1"}


def test_bad_choices_are_refused_before_root_is_asked(client, auth_headers, lxc):
    _on()
    for body, code in (
        (_spec(name="Web_1"), 422),
        (_spec(name="a\nb"), 422),
        (_spec(extra=1), 422),
        (_spec(shares=[{"path": "/mnt/tank/secret", "target": "s", "read_only": True}]), 400),  # not this person's
        (_spec(shares=[{"path": "/mnt/tank/photos\nlxc.idmap = u 0 0 1", "target": "p", "read_only": True}]), 400),
        (_spec(pool="/mnt/other"), 400),
        (_spec(distro="gentoo"), 400),
        (_spec(network="br0\nlxc.include = /etc/x"), 422),
        (_spec(serial="latest"), 400),
    ):
        r = client.post("/api/containers", json=body, headers=auth_headers)
        assert r.status_code == code, (body, r.text)
    assert [a for a, _ in lxc.asked if a != "lxc.list"] == []


def test_a_taken_name_and_a_missing_one(client, auth_headers, lxc):
    _on()
    assert client.post("/api/containers", json=_spec(), headers=auth_headers).status_code == 202
    r = client.post("/api/containers", json=_spec(), headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "lxc_name_taken"
    r = client.post("/api/containers/nope/start", headers=auth_headers)
    assert r.status_code == 404 and r.json()["error"] == "lxc_not_found"
    r = client.post("/api/containers/Bad_Name/start", headers=auth_headers)
    assert r.status_code == 400


def test_a_failed_make_is_shown_and_can_be_cleared(client, auth_headers, lxc, monkeypatch):
    _on()
    real = lxc.__call__

    def failing(op, here, **args):
        if op == "lxc.create":
            raise RuntimeError("lxc-create failed: no space")
        return real(op, here, **args)

    monkeypatch.setattr(lxc_machines, "_root", failing)
    assert client.post("/api/containers", json=_spec(), headers=auth_headers).status_code == 202
    (c,) = client.get("/api/containers", headers=auth_headers).json()["containers"]
    assert c["state"] == "failed" and "no space" in c["error"] and c["created_by"] == "admin"
    assert "stage" not in c and c["distro"] == "debian" and c["release"] == "trixie"  # its settings, to try again
    r = client.delete("/api/containers/web-1", headers=auth_headers)
    assert r.status_code == 200 and client.get("/api/containers", headers=auth_headers).json()["containers"] == []


def test_a_root_failure_is_said_plainly(client, auth_headers, lxc, monkeypatch):
    _on()
    client.post("/api/containers", json=_spec(), headers=auth_headers)

    def broken(op, here, **args):
        if op == "lxc.start":
            raise RuntimeError("lxc-start failed: no cgroup")
        return Root.__call__(lxc, op, here, **args)

    monkeypatch.setattr(lxc_machines, "_root", broken)
    r = client.post("/api/containers/web-1/start", headers=auth_headers)
    assert r.status_code == 502 and r.json()["error"] == "lxc_failed" and "cgroup" in r.json()["detail"]


def test_autostart_starts_only_those_set_and_minds_dont_start_any(lxc):
    _on()
    lxc.made["a"] = {"name": "a", "autostart": True, "state": "stopped"}
    lxc.made["b"] = {"name": "b", "autostart": False, "state": "stopped"}
    lxc_machines.autostart()
    assert [a["name"] for op, a in lxc.asked if op == "lxc.start"] == ["a"]
    lxc.asked.clear()
    lxc.made["a"]["state"] = "stopped"
    vm_household.update({"start_none": True})
    lxc_machines.autostart()
    assert not [op for op, _a in lxc.asked if op == "lxc.start"]


def test_autostart_does_nothing_while_off(lxc):
    lxc.made["a"] = {"name": "a", "autostart": True, "state": "stopped"}
    lxc_machines.autostart()
    assert lxc.asked == []


def test_a_door_lookup_is_a_lookup(monkeypatch):
    from backend import door

    def refused(op, here, **args):
        raise door.DoorError("There is no light machine named x.", "lookup")

    monkeypatch.setattr(door, "via", refused)
    with pytest.raises(LookupError):
        lxc_machines._root("lxc.start", None, name="x")


def test_the_choices_offer_only_folders_this_person_may_give(client, auth_headers, lxc, monkeypatch):
    _on()
    from backend.services import app_catalog, lxc_images, vm_host, vm_net

    monkeypatch.setattr(lxc_images, "cached_choices", lambda root, run: ([{"distro": "debian"}], ""))
    monkeypatch.setattr(vm_net, "networks", lambda: [{"id": "nat", "kind": "nat"}, {"id": "br0", "kind": "home"}])
    monkeypatch.setattr(vm_host, "host_threads", lambda: 8)
    monkeypatch.setattr(vm_host, "_get_host_memory_bytes", lambda: 16 * 1024**3)
    monkeypatch.setattr(
        app_catalog, "share_mounts", lambda: {"photos": "/mnt/tank/photos", "secret": "/mnt/tank/secret"}
    )
    r = client.get("/api/containers/choices", headers=auth_headers)
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["images"] == [{"distro": "debian"}] and got["images_error"] == ""
    assert got["shares"] == [{"path": "/mnt/tank/photos", "name": "photos"}]
    assert got["host_threads"] == 8 and got["memory_mb_max"] == 16384
    assert [n["id"] for n in got["networks"]] == ["nat", "br0"]
    assert got["pools"] == [{"pool": "tank", "path": "/mnt/tank", "space": None}]


def test_a_share_list_that_cant_be_read_offers_none(monkeypatch):
    from backend.services import app_catalog

    def broken():
        raise RuntimeError("no storage platform")

    monkeypatch.setattr(app_catalog, "share_mounts", broken)
    assert lxc_machines.shares(lambda p: True) == []


def test_where_the_disk_may_live(monkeypatch):
    from backend.services import place_space, standby_paths

    read = []

    def reading(path, asleep):
        read.append((path, asleep))
        return None if path == "/mnt/never" else {"free": 5 * 2**30, "total": 9 * 2**30, "at": 1.0, "asleep": asleep}

    monkeypatch.setattr(place_space, "reading", reading)
    monkeypatch.setattr(standby_paths, "asleep_by_words", lambda path: path == "/mnt/den")
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    (data,) = lxc_machines.pools()  # Companion: the data folder, with its free space
    assert data["pool"] == "data" and data["path"] == "" and data["space"]["free"] == 5 * 2**30
    assert read == [(lxc_machines.DATA_DIR, False)]
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    from backend.hardware.pal import pool_registry

    rows = [
        {"name": "tank", "mountpoint": "/mnt/tank"},
        {"name": "Den", "mountpoint": "/mnt/den"},
        {"name": "fresh", "mountpoint": "/mnt/never"},
        {"name": "gone", "mountpoint": "/mnt/gone", "ejected": True},
        {"name": "none", "mountpoint": ""},
    ]
    monkeypatch.setattr(pool_registry, "load", lambda: rows)
    read.clear()
    got = lxc_machines.pools()
    assert [(p["pool"], p["path"]) for p in got] == [
        ("tank", "/mnt/tank"),
        ("Den", "/mnt/den"),
        ("fresh", "/mnt/never"),
    ]
    # a sleeping pool is not woken: only its last reading is asked for; one never read has none
    assert read == [("/mnt/tank", False), ("/mnt/den", True), ("/mnt/never", False)]
    assert got[1]["space"]["asleep"] is True and got[2]["space"] is None


def test_a_light_machine_being_made_says_how_far_it_is(client, auth_headers, lxc, monkeypatch, tmp_path):
    from backend.services import lxc_host

    _on()
    monkeypatch.setattr(lxc_host, "lxcpath", lambda: str(tmp_path / "lxc"))
    monkeypatch.setattr(lxc_machines, "_spawn", lambda target: None)  # still being made
    assert client.post("/api/containers", json=_spec(), headers=auth_headers).status_code == 202
    (c,) = client.get("/api/containers", headers=auth_headers).json()["containers"]
    assert c["state"] == "creating" and c["stage"] == "download"
    (tmp_path / "lxc" / "web-1").mkdir(parents=True)  # every check passed: root made its folder
    (c,) = client.get("/api/containers", headers=auth_headers).json()["containers"]
    assert c["state"] == "creating" and c["stage"] == "unpack"


def test_a_folder_may_be_given_when_shared_and_open_to_the_person(monkeypatch):
    from backend.services import path_access, shared_folders

    monkeypatch.setattr(shared_folders, "in_a_shared_folder", lambda p: p.startswith("/mnt/tank/"))
    monkeypatch.setattr(path_access, "user_can_access_path", lambda p, who: p != "/mnt/tank/private")
    may = lxc_machines.may_use_for(object())
    assert may("/mnt/tank/photos") and not may("/mnt/tank/private") and not may("/etc")


# ---- lxcset-1: the further settings


def _made(lxc, **kw):
    lxc.made["web-1"] = {**_spec(**kw), "state": "stopped", "ips": []}


def test_every_setting_is_shown_with_its_default(client, auth_headers, lxc):
    _on()
    _made(lxc)
    (c,) = client.get("/api/containers", headers=auth_headers).json()["containers"]
    for key, value in lxc_options.DEFAULTS.items():
        assert c[key] == value, key
    assert c["notes"] == "" and c["tags"] == [] and c["disk_backing"] == "dir"


def test_settings_reach_root_checked_and_notes_stay_here(client, auth_headers, lxc):
    _on()
    _made(lxc)
    body = {
        "swap_mb": 512,
        "nics": [{"network": "nat", "name": "eth0"}, {"network": "br0", "name": "eth1", "vlan": 20}],
        "notes": "Runs the house's\nhome automation",
        "tags": ["home", "iot"],
    }
    r = client.patch("/api/containers/web-1", json=body, headers=auth_headers)
    assert r.status_code == 200, r.text
    (op, args) = [(o, a) for o, a in lxc.asked if o.startswith("lxc.configure")][-1]
    assert op == "lxc.configure" and "notes" not in args["changes"] and "tags" not in args["changes"]
    assert args["changes"]["nics"][1]["vlan"] == 20 and "current_password" not in args["changes"]
    got = r.json()
    assert got["notes"] == body["notes"] and got["tags"] == ["home", "iot"]
    lxc.asked.clear()
    r = client.patch("/api/containers/web-1", json={"notes": "only notes"}, headers=auth_headers)
    assert r.status_code == 200 and not [o for o, _a in lxc.asked if o.startswith("lxc.configure")]
    for bad, code in (
        ({"tags": ["Bad Tag"]}, 400),
        ({"notes": "x" * 8001}, 422),
        ({"hostname": "a b"}, 400),
        ({"nics": [{"network": "nat", "name": "eth0", "ip4": "magic"}]}, 422),
        ({"disks": [{"path": "/proc/x"}]}, 400),
        ({"mounts": ["ext4"]}, 422),
        ({"raw": "lxc.apparmor.profile = unconfined"}, 422),
    ):
        r = client.patch("/api/containers/web-1", json=bad, headers=auth_headers)
        assert r.status_code == code, (bad, r.text)
    r = client.patch("/api/containers/nope", json={"notes": "x"}, headers=auth_headers)
    assert r.status_code == 404


def test_privileged_and_devices_ask_the_password_and_are_logged(client, auth_headers, lxc, caplog):
    from backend.users_db import query_security_audit_logs

    _on()
    _made(lxc)
    asked = client.patch("/api/containers/web-1", json={"privileged": True}, headers=auth_headers)
    assert asked.status_code == 409 and asked.json()["error"] == "elevation_needs_password"
    assert asked.json()["reasons"] == ["privileged"] and not [o for o, _a in lxc.asked if "configure" in o]
    secret = "Wrong-Pass-4711"  # gitleaks:allow (a wrong password on purpose)
    body = {"devices": [{"path": "/dev/ttyUSB0"}], "current_password": secret}
    wrong = client.patch("/api/containers/web-1", json=body, headers=auth_headers)
    assert wrong.status_code == 403 and wrong.json()["error"] == "reauth_failed"
    assert not [o for o, _a in lxc.asked if "configure" in o]  # checked here first, root never asked
    ok = client.patch(
        "/api/containers/web-1", json={"privileged": True, "current_password": "admin"}, headers=auth_headers
    )
    assert ok.status_code == 200, ok.text
    ((op, args),) = [(o, a) for o, a in lxc.asked if "configure" in o]
    assert op == "lxc.configure_admin" and args["password"] == "admin" and args["changes"] == {"privileged": True}
    rows = [x for x in query_security_audit_logs(50) if x.get("event_type") == "lxc.settings.risky"]
    assert rows and rows[0]["status"] == "success" and "web-1" in str(rows[0].get("details"))
    assert secret not in caplog.text and secret not in str(rows) and "admin" not in str(rows[0].get("details"))
    # turning it off again, and a setting that is not risky, need no password
    assert client.patch("/api/containers/web-1", json={"privileged": False}, headers=auth_headers).status_code == 200


def test_root_refusing_the_password_is_logged_as_a_failure(client, auth_headers, lxc, monkeypatch):
    from backend.users_db import query_security_audit_logs

    _on()
    _made(lxc)
    real = Root.__call__

    def refusing(op, here, **args):
        if op == "lxc.configure_admin":
            raise PermissionError("The password is not right.")
        return real(lxc, op, here, **args)

    monkeypatch.setattr(lxc_machines, "_root", refusing)
    body = {"privileged": True, "current_password": "admin"}
    r = client.patch("/api/containers/web-1", json=body, headers=auth_headers)
    assert r.status_code == 403 and r.json()["error"] == "reauth_failed"
    rows = [x for x in query_security_audit_logs(50) if x.get("event_type") == "lxc.settings.risky"]
    assert rows[0]["status"] == "failure"


def test_a_protected_machine_is_not_deleted_here_either(client, auth_headers, lxc):
    _on()
    _made(lxc, protection=True)
    r = client.delete("/api/containers/web-1", headers=auth_headers)
    assert r.status_code == 400 and "protected" in r.json()["detail"]
    assert not [o for o, _a in lxc.asked if o == "lxc.delete"]


def test_autostart_follows_the_start_order_and_waits(lxc, monkeypatch):
    _on()
    waited = []
    monkeypatch.setattr(lxc_machines, "_wait", waited.append)
    for name, order, delay in (("c", 0, 0), ("b", 2, 0), ("a", 5, 30), ("d", 1, 10)):
        lxc.made[name] = {"name": name, "autostart": True, "state": "stopped", "start_order": order}
        lxc.made[name]["start_delay"] = delay
    lxc_machines.autostart()
    assert [a["name"] for op, a in lxc.asked if op == "lxc.start"] == ["d", "b", "a", "c"]
    assert waited == [10, 30]


def test_the_choices_offer_devices_and_say_where_privileged_can_be(client, auth_headers, lxc, monkeypatch):
    from backend.services import app_catalog, lxc_host, lxc_images, vm_host, vm_net

    _on()
    monkeypatch.setattr(lxc_images, "cached_choices", lambda root, run: ([], ""))
    monkeypatch.setattr(vm_net, "networks", lambda: [{"id": "nat", "kind": "nat"}])
    monkeypatch.setattr(vm_host, "host_threads", lambda: 8)
    monkeypatch.setattr(vm_host, "_get_host_memory_bytes", lambda: 16 * 1024**3)
    monkeypatch.setattr(app_catalog, "share_mounts", lambda: {})
    monkeypatch.setattr(lxc_host, "privileged_ok", lambda: False)
    monkeypatch.setattr(lxc_machines, "devices", lambda: [{"path": "/dev/ttyUSB0", "real": ""}])
    got = client.get("/api/containers/choices", headers=auth_headers).json()
    assert got["devices"] == [{"path": "/dev/ttyUSB0", "real": ""}] and got["privileged_ok"] is False
    assert got["devices_ok"] is True


def test_only_devices_from_the_allowed_list_are_offered(monkeypatch):
    import glob
    import stat as st

    paths = {"/dev/ttyUSB0": st.S_IFCHR, "/dev/dri/renderD128": st.S_IFCHR, "/dev/video0": st.S_IFREG}
    monkeypatch.setattr(glob, "glob", lambda pattern: [p for p in paths if glob.fnmatch.fnmatch(p, pattern)])

    class S:
        def __init__(self, mode):
            self.st_mode = mode

    monkeypatch.setattr(lxc_machines.os, "stat", lambda p: S(paths[p]))
    got = [d["path"] for d in lxc_machines.devices()]
    assert got == ["/dev/dri/renderD128", "/dev/ttyUSB0"]
