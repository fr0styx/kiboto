"""ADR 0012 inside one app: the long form of depends_on is honoured when a file is applied
(service_healthy, service_completed_successfully, required: false)."""

import pytest

from backend.services import compose_apply as ca

FILE = """
services:
  db:
    image: postgres:16
    healthcheck: {test: "pg_isready", interval: 5s}
  migrate:
    image: shop:2
    command: migrate
    depends_on:
      db: {condition: service_healthy}
  web:
    image: shop:2
    depends_on:
      db: {condition: service_healthy}
      migrate: {condition: service_completed_successfully}
      cache: {condition: service_healthy, required: false}
  cache:
    image: redis:7
    healthcheck: {test: "redis-cli ping"}
"""


class Docker:
    """Each created container answers from a script of states, one per look."""

    def __init__(self, scripts):
        self.scripts = {k: list(v) for k, v in scripts.items()}
        self.made, self.events = {}, []

    def request(self, method, path, body=None, headers=None):
        if path.startswith(("/networks/", "/volumes/")) and method == "GET":
            return 200, {}
        if path.startswith("/containers/create"):
            name = path.split("name=")[1]
            self.made[f"id-{name}"] = name
            return 201, {"Id": f"id-{name}"}
        if path.endswith("/start"):
            self.events.append(("start", self.made.get(path.split("/")[2], path)))
            return 204, {}
        if method == "GET" and path.endswith("/json"):
            name = self.made[path.split("/")[2]]
            self.events.append(("look", name))
            script = self.scripts.get(name) or ["healthy"]
            state = script.pop(0) if len(script) > 1 else script[0]
            return 200, {"State": _state(state)}
        if method == "DELETE":
            self.events.append(("delete", path))
        return 204, {}

    def pull(self, image):
        return True, ""


def _state(word):
    if word.startswith("exited"):
        return {"Running": False, "Status": "exited", "ExitCode": int(word.split(":")[1])}
    if word == "running":
        return {"Running": True, "Status": "running"}
    return {"Running": True, "Status": "running", "Health": {"Status": word}}


def _apply(docker, limit=5.0):
    built = ca.build(FILE, "", "shop", "/mnt/apps/shop")
    return ca.apply_built(built, [], ca.Docker(docker.request, docker.pull), False, wait=lambda s: None, limit=limit)


def test_the_conditions_are_read():
    built = ca.build(FILE, "", "shop", "/x")
    web = next(s for s in built["services"] if s["name"] == "web")
    assert web["after"] == [
        {"service": "db", "condition": "service_healthy", "required": True},
        {"service": "migrate", "condition": "service_completed_successfully", "required": True},
        {"service": "cache", "condition": "service_healthy", "required": False},
    ]
    assert [s["name"] for s in built["services"] if s["oneshot"]] == ["migrate"]
    short = ca.build("services: {a: {image: x, depends_on: [b]}, b: {image: y}}", "", "p", "/x")
    assert short["services"][1]["after"] == [{"service": "b", "condition": "service_started", "required": True}]
    with pytest.raises(ca.ComposeError, match="condition 'service_ready'"):
        ca.build("services: {a: {image: x, depends_on: {b: {condition: service_ready}}}, b: {image: y}}", "", "p", "/x")


def test_each_part_starts_only_once_what_it_waits_for_is_there():
    docker = Docker(
        {
            "shop-db-1": ["starting", "starting", "healthy"],
            "shop-migrate-1": ["running", "exited:0"],
            "shop-cache-1": ["healthy"],
        }
    )
    res = _apply(docker)
    assert res["ok"], res
    starts = [e[1] for e in docker.events if e[0] == "start"]
    order = [e for e in docker.events if e[0] in ("start", "look")]
    first_healthy_look = max(
        i for i, e in enumerate(order) if e == ("look", "shop-db-1") and i < order.index(("start", "shop-migrate-1"))
    )
    assert first_healthy_look < order.index(("start", "shop-migrate-1"))  # migrate waited for db
    assert starts.index("shop-migrate-1") < starts.index("shop-web-1")
    looks_before_web = order[: order.index(("start", "shop-web-1"))]
    assert ("look", "shop-migrate-1") in looks_before_web  # web waited for migrate to finish


def test_a_dependency_that_never_gets_healthy_makes_the_apply_go_back():
    docker = Docker({"shop-db-1": ["starting"]})
    res = _apply(docker, limit=3.0)
    assert not res["ok"] and "waited for db, which did not become healthy in time" in res["error"]
    assert res["text"]["msg_key"] == "srv.apply_part_slow" and res["text"]["params"]["part"] == "db"
    assert any(e[0] == "delete" for e in docker.events)  # everything back as it was
    assert ("start", "shop-migrate-1") not in docker.events


def test_a_failed_one_shot_step_makes_the_apply_go_back():
    docker = Docker({"shop-migrate-1": ["exited:3"]})
    res = _apply(docker)
    assert not res["ok"] and "waited for migrate, which stopped (exit code 3)" in res["error"]
    assert ("start", "shop-web-1") not in docker.events


def test_a_dependency_that_is_not_required_never_holds_a_part_back():
    docker = Docker({"shop-migrate-1": ["exited:0"], "shop-cache-1": ["starting"] * 12 + ["healthy"]})
    res = _apply(docker, limit=3.0)
    assert res["ok"], res
    web = docker.events.index(("start", "shop-web-1"))
    cache_looks = [i for i, e in enumerate(docker.events) if e == ("look", "shop-cache-1")]
    assert cache_looks[-1] > web  # web started while cache was still on its way


def test_a_one_shot_part_that_exited_with_0_counts_as_done_after_the_apply():
    docker = Docker({"shop-migrate-1": ["exited:0"]})
    assert _apply(docker)["ok"]
