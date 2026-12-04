"""ADR 0012: one start order for apps and virtual machines, "wait until healthy", and an app that
started before what it waits for was ready restarted once, in turn."""

import asyncio
import types

import pytest

from backend.errors import SaidError
from backend.services import start_order as so

T0 = "2026-12-03T10:00:00.000000000Z"


def at(secs: float) -> str:
    whole = int(secs)
    return f"2026-12-03T10:{whole // 60:02d}:{whole % 60:02d}.{int((secs - whole) * 1e9):09d}Z"


BASE = so.ts(T0)


class FakeDocker:
    """Containers by id: project, state, StartedAt (seconds after T0), health."""

    def __init__(self, parts):
        self.parts = parts
        self.calls = []

    def __call__(self, method, path, body=None, headers=None):
        self.calls.append((method, path))
        if path == "/containers/json?all=1":
            rows = [
                {
                    "Id": cid,
                    "Names": [f"/{p['name']}"],
                    "State": p.get("state", "running"),
                    "Labels": {"com.docker.compose.project": p["app"], "com.docker.compose.service": p["name"]},
                }
                for cid, p in self.parts.items()
            ]
            return 200, rows
        if path.endswith("/restart?t=10"):
            cid = path.split("/")[2]
            self.parts[cid]["started"] = self.parts[cid].get("restart_to", 100.0)
            return 204, {}
        if path.endswith("/json"):
            p = self.parts[path.split("/")[2]]
            state = {"Running": p.get("state", "running") == "running", "StartedAt": at(p["started"])}
            if "health" in p:
                state["Health"] = {"Status": p["health"], "Log": p.get("log", [])}
            return 200, {"State": state}
        return 404, {}


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr("backend.hardware.docker_stats.is_kiboto_itself", lambda cid, name="": name == "kiboto")
    events = []
    monkeypatch.setattr("backend.state.add_event", lambda *a, **k: events.append(a))
    return events


def _order(*entries):
    so.save([dict(e) for e in entries], {"db", "web", "proxy", "kiboto"}, {"vm-1"})


def _walk(docker, now=BASE + 300, **kw):
    clock = types.SimpleNamespace(t=now)

    def sleep(s):
        clock.t += s

    return so.walk(docker, kw.pop("machines", None), clock=lambda: clock.t, sleep=sleep, **kw)


# ---------------------------------------------------------------- the list


def test_the_list_is_checked_when_kept():
    apps, vms = {"db", "web"}, {"vm-1"}
    assert so.clean([{"kind": "app", "name": "db"}], apps, vms) == [
        {"kind": "app", "name": "db", "wait": "healthy", "seconds": 0, "limit": 180}
    ]
    for bad, key in (
        ([{"kind": "app", "name": "nope"}], "start_order_unknown"),
        ([{"kind": "box", "name": "db"}], "start_order_kind"),
        ([{"kind": "app", "name": "db"}, {"kind": "app", "name": "db"}], "start_order_twice"),
        ([{"kind": "app", "name": "db", "wait": "forever"}], "start_order_wait"),
        ([{"kind": "app", "name": "db", "seconds": 601}], "start_order_range"),
        ([{"kind": "vm", "name": "vm-1", "limit": 5}], "start_order_range"),
        ([{"kind": "app", "name": "db"}] * 41, "start_order_long"),
    ):
        with pytest.raises(SaidError) as e:
            so.clean(bad, apps, vms)
        assert e.value.text["msg_key"] == f"srv.{key}"


def test_an_entry_whose_app_is_gone_may_stay():
    _order({"kind": "app", "name": "db"})
    assert so.save([{"kind": "app", "name": "db"}], set(), set())[0]["name"] == "db"


def test_saving_counts_what_runs_now_as_seen():
    docker = FakeDocker(
        {"d1": {"app": "db", "name": "db", "started": 0}, "w1": {"app": "web", "name": "web", "started": 1}}
    )
    so.save([{"kind": "app", "name": "db"}, {"kind": "app", "name": "web"}], {"db", "web"}, set(), docker)
    out = _walk(docker)
    assert out == {"restarted": [], "started": []}  # an order set today restarts nothing that ran before
    assert not [c for c in docker.calls if "restart" in c[1]]


def test_empty_does_nothing():
    docker = FakeDocker({})
    assert _walk(docker) == {"restarted": [], "started": []} and docker.calls == []


# ---------------------------------------------------------------- Docker's times


def test_docker_times():
    assert so.ts("2026-12-03T10:00:01.5Z") - BASE == pytest.approx(1.5)
    assert so.ts("2026-12-03T11:00:00+01:00") == BASE
    assert so.ts("0001-01-01T00:00:00Z") == 0.0 and so.ts("") == 0.0 and so.ts("soon") == 0.0


def test_when_a_ready_part_became_ready():
    healthy = {"wait": "healthy", "seconds": 0}

    def info(started, log=None, health=True):
        state = {"Running": True, "StartedAt": at(started)}
        if health:
            state["Health"] = {"Status": "healthy", "Log": log or []}
        return {"State": state}

    ok = lambda end: {"ExitCode": 0, "End": at(end)}  # noqa: E731
    bad = lambda end: {"ExitCode": 1, "End": at(end)}  # noqa: E731
    assert so.ready_since(info(0, [bad(10), bad(20), ok(30), ok(40)]), healthy) - BASE == pytest.approx(30)
    assert so.ready_since(info(0, [ok(12), ok(22)]), healthy) - BASE == pytest.approx(12)  # its first check
    assert so.ready_since(info(5, [ok(t) for t in (60, 70, 80, 90, 100)]), healthy) - BASE == pytest.approx(5)
    assert so.ready_since(info(5, health=False), healthy) - BASE == pytest.approx(5 + so.SETTLE_SECS)
    assert so.ready_since(info(5, health=False), {"wait": "seconds", "seconds": 30}) - BASE == pytest.approx(35)


# ---------------------------------------------------------------- the walk


def test_an_app_that_started_before_its_dependency_was_ready_is_restarted_once(_quiet):
    _order({"kind": "app", "name": "db"}, {"kind": "app", "name": "web"})
    log = [{"ExitCode": 1, "End": at(5)}, {"ExitCode": 0, "End": at(20)}]
    docker = FakeDocker(
        {
            "d1": {"app": "db", "name": "db", "started": 0, "health": "healthy", "log": log},
            "w1": {"app": "web", "name": "web", "started": 2},
        }
    )
    assert _walk(docker)["restarted"] == ["web"]
    assert ("POST", "/containers/w1/restart?t=10") in docker.calls
    assert ("POST", "/containers/d1/restart?t=10") not in docker.calls
    assert _quiet and _quiet[0][1] == "Apps restarted in their order" and "web" in _quiet[0][2]
    docker.calls.clear()
    assert _walk(docker)["restarted"] == []  # once: nothing started since
    assert not [c for c in docker.calls if "restart" in c[1]]


def test_an_app_that_started_after_its_dependency_was_ready_is_left_alone():
    _order({"kind": "app", "name": "db"}, {"kind": "app", "name": "web"})
    log = [{"ExitCode": 0, "End": at(3)}]
    docker = FakeDocker(
        {
            "d1": {"app": "db", "name": "db", "started": 0, "health": "healthy", "log": log},
            "w1": {"app": "web", "name": "web", "started": 30},
        }
    )
    assert _walk(docker)["restarted"] == []


def test_a_late_dependency_is_waited_for_then_the_early_ones_go_in_turn():
    _order({"kind": "app", "name": "db"}, {"kind": "app", "name": "web"}, {"kind": "app", "name": "proxy"})
    docker = FakeDocker(
        {
            "d1": {"app": "db", "name": "db", "started": 0, "health": "starting"},
            "w1": {"app": "web", "name": "web", "started": 1, "restart_to": 200},
            "p1": {"app": "proxy", "name": "proxy", "started": 1, "restart_to": 300},
        }
    )
    steps = {"n": 0}
    real = docker.__call__

    def turning_healthy(method, path, body=None, headers=None):
        steps["n"] += 1
        if steps["n"] > 6:
            docker.parts["d1"]["health"] = "healthy"
        return real(method, path, body, headers)

    out = so.walk(turning_healthy, clock=lambda: BASE + 150 + steps["n"], sleep=lambda s: None)
    assert out["restarted"] == ["web", "proxy"]
    restarts = [p for _m, p in docker.calls if "restart" in p]
    assert restarts == ["/containers/w1/restart?t=10", "/containers/p1/restart?t=10"]


def test_a_stopped_app_and_kiboto_itself_are_never_restarted():
    _order({"kind": "app", "name": "db"}, {"kind": "app", "name": "web"}, {"kind": "app", "name": "kiboto"})
    log = [{"ExitCode": 1, "End": at(5)}, {"ExitCode": 0, "End": at(20)}]
    docker = FakeDocker(
        {
            "d1": {"app": "db", "name": "db", "started": 0, "health": "healthy", "log": log},
            "w1": {"app": "web", "name": "web", "started": 2, "state": "exited"},
            "k1": {"app": "kiboto", "name": "kiboto", "started": 1},
        }
    )
    assert _walk(docker)["restarted"] == []
    assert not [c for c in docker.calls if "restart" in c[1]]


def test_the_parts_of_an_app_restart_after_what_they_depend_on():
    parts = [
        {
            "id": "a",
            "name": "shop-web-1",
            "labels": {
                "com.docker.compose.service": "web",
                "com.docker.compose.depends_on": "db:service_healthy:false",
            },
        },
        {"id": "b", "name": "shop-db-1", "labels": {"com.docker.compose.service": "db"}},
    ]
    assert [p["id"] for p in so.in_part_order(parts)] == ["b", "a"]


class Machines(so.Machines):
    def __init__(self, running=(), wants=("vm-1",), agent_after=2):
        super().__init__()
        self.on, self.wants, self.agent_after, self.started, self.asked = set(running), set(wants), agent_after, [], 0

    def wants_start(self, vm_id):
        return vm_id in self.wants

    def running(self, vm_id):
        return vm_id in self.on

    def agent(self, vm_id):
        self.asked += 1
        return self.asked > self.agent_after

    def start(self, vm_id):
        self.started.append(vm_id)
        self.on.add(vm_id)
        return ""


def test_a_machine_starts_at_its_turn_after_kiboto_starts_and_an_app_after_it_waits():
    _order({"kind": "vm", "name": "vm-1"}, {"kind": "app", "name": "web"})
    docker = FakeDocker({"w1": {"app": "web", "name": "web", "started": 1}})
    machines = Machines()
    out = _walk(docker, machines=machines, boot=True)
    assert out["started"] == ["vm-1"] and machines.started == ["vm-1"] and machines.asked == 3
    assert out["restarted"] == ["web"]  # web started before the machine's agent answered


def test_machines_start_only_in_the_walk_after_kiboto_starts():
    _order({"kind": "vm", "name": "vm-1"})
    machines = Machines()
    assert _walk(FakeDocker({}), machines=machines)["started"] == [] and machines.started == []
    assert _walk(None, machines=Machines(running=["vm-1"]), boot=True)["started"] == []  # it runs already


def test_without_docker_the_machines_still_start_in_order():
    _order({"kind": "vm", "name": "vm-1"}, {"kind": "app", "name": "web"})
    machines = Machines(agent_after=0)
    assert _walk(None, machines=machines, boot=True) == {"restarted": [], "started": ["vm-1"]}


def test_autostart_leaves_the_machines_in_the_order_to_it():
    from backend.services import vm_qemu

    vms = [{"id": "vm-1", "autostart": True}, {"id": "vm-2", "autostart": True, "autostart_order": 2}]
    assert [v["id"] for v in vm_qemu.autostart_plan(vms, skip={"vm-1"})] == ["vm-2"]
    assert [v["id"] for v in vm_qemu.autostart_plan(vms)] == ["vm-1", "vm-2"]


def test_main_autostart_skips_the_ordered_machines(monkeypatch):
    import backend.api.vms as vms_api
    import backend.main as main
    from backend.services import vm_host, vm_qemu

    vm_qemu._save_vms(
        [
            {"id": "vm-1", "name": "a", "state": "stopped", "autostart": True},
            {"id": "vm-2", "name": "b", "state": "stopped", "autostart": True},
        ]
    )
    _order({"kind": "vm", "name": "vm-1"})
    started = []
    monkeypatch.setattr("time.sleep", lambda s: None)
    monkeypatch.setattr(vm_qemu, "adopt_running", lambda: [])
    monkeypatch.setattr(vms_api, "_start_qemu", lambda vm, port: started.append(vm["id"]) or (True, None))
    monkeypatch.setattr(vm_host, "start_refusal", lambda *a, **k: "")
    main.autostart_vms()
    assert started == ["vm-2"]
    assert main.start_vm_in_turn("vm-1") == "" and started == ["vm-2", "vm-1"]
    assert main.start_vm_in_turn("vm-9") == "no such machine"


def test_keep_watching_with_an_empty_list_only_sleeps(monkeypatch):
    slept = []

    def sleep(s):
        slept.append(s)
        if len(slept) > 2:
            raise SystemExit

    monkeypatch.setattr(so, "_docker_or_none", lambda *a: pytest.fail("Docker was asked"))
    with pytest.raises(SystemExit):
        so.keep_watching(sleep=sleep)
    assert slept == [so.TICK_SECS] * 3


# ---------------------------------------------------------------- routes


def test_routes(client, auth_headers, monkeypatch):
    from backend.services import docker_stacks, vm_qemu

    monkeypatch.setattr(docker_stacks, "list_all_stacks", lambda: [{"name": "db"}, {"name": "web"}])
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: [{"id": "vm-1", "name": "Home Assistant"}])
    monkeypatch.setattr("backend.services.container_mutator.docker_request", FakeDocker({}))
    got = client.get("/api/start-order", headers=auth_headers).json()
    assert got == {"entries": [], "apps": ["db", "web"], "vms": [{"id": "vm-1", "name": "Home Assistant"}]}
    body = {
        "entries": [{"kind": "vm", "name": "vm-1"}, {"kind": "app", "name": "web", "wait": "seconds", "seconds": 20}]
    }
    r = client.put("/api/start-order", json=body, headers=auth_headers)
    assert r.status_code == 200 and [e["name"] for e in r.json()["entries"]] == ["vm-1", "web"]
    r = client.put("/api/start-order", json={"entries": [{"kind": "app", "name": "nope"}]}, headers=auth_headers)
    assert r.status_code == 400 and r.json()["error"] == "start_order_unknown"


def test_moving_a_machine_needs_the_right_to_manage_machines(monkeypatch):
    from fastapi import HTTPException

    from backend.api import start_order as route
    from backend.auth import AuthenticatedPrincipal
    from backend.services import docker_stacks, vm_qemu

    monkeypatch.setattr(docker_stacks, "list_all_stacks", lambda: [{"name": "web"}])
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: [{"id": "vm-1", "name": "HA"}])
    monkeypatch.setattr("backend.services.container_mutator.docker_request", FakeDocker({}))
    apps_only = AuthenticatedPrincipal(username="p", scopes=["containers:manage"])
    body = route.OrderBody(entries=[route.OrderEntry(kind="vm", name="vm-1")])
    with pytest.raises(HTTPException) as e:
        asyncio.run(route.put_start_order(body, apps_only))
    assert e.value.status_code == 403
    both = AuthenticatedPrincipal(username="p", scopes=["containers:manage", "vms:manage"])
    assert asyncio.run(route.put_start_order(body, both))["entries"][0]["name"] == "vm-1"
    apps = route.OrderBody(entries=[route.OrderEntry(kind="vm", name="vm-1"), route.OrderEntry(kind="app", name="web")])
    assert len(asyncio.run(route.put_start_order(apps, apps_only))["entries"]) == 2  # the machine did not move
