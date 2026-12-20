"""Re-audit 4 Dec 2026, Apps: what a safe update keeps and puts back (AV-1, AV-3, AV-17), one apply
of an app at a time (AV-7), who reads the apps (AV-8), sign-in-only over IPv6 (AV-11), Kiboto's
helpers on Docker's default bridge (AV-14, AV-20), the start order (AV-15), connecting two apps
(AV-18), a restore's apps step after a restart (AV-23), Git fetches (AV-24) and the install page's
list of powers (AV-25)."""

import asyncio
import ipaddress
import socket
import threading
import types

import pytest

from backend.services import (
    app_backup,
    app_data_guard,
    app_way_back,
    apps_place,
    docker_stacks,
    git_source,
    git_stacks,
    safe_update,
    tool_network,
)
from tests.test_adr11_git_stacks import _connect, _got, repo  # noqa: F401 (the fixture)

PROJECT = "com.docker.compose.project"
WORKING_DIR = "com.docker.compose.project.working_dir"


# ---------------------------------------------------------------- AV-1: only the app's own data


@pytest.fixture
def place(tmp_path, monkeypatch):
    """A pool with the apps' folder, a media share, a photo share and a Compose folder."""
    pool = tmp_path / "pool"
    dirs = types.SimpleNamespace(
        pool=pool,
        appdata=pool / "appdata",
        media=pool / "Media",
        library=pool / "Photos" / "library",
        stack=pool / "docker" / "immich",
        volume=tmp_path / "volumes" / "pgdata",
    )
    for d in (
        dirs.appdata / "jellyfin",
        dirs.media,
        dirs.library,
        dirs.stack / "pg",
        dirs.stack / "upload",
        dirs.volume,
    ):
        d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("backend.services.app_catalog.default_storage_root", lambda: str(dirs.appdata))
    monkeypatch.setattr(apps_place, "recorded", lambda: "")
    monkeypatch.setattr(app_backup, "POOL_PATH", str(pool))
    monkeypatch.setattr(app_backup, "volume_folder", lambda name: str(dirs.volume) if name == "pgdata" else "")
    # the configured shares: only these (and people's folders) are left as they are (R5-APPSVM-1)
    shares = {"Media": str(dirs.media), "Photos": str(pool / "Photos")}
    monkeypatch.setattr("backend.services.app_catalog.share_mounts", lambda: shares)
    monkeypatch.setattr("backend.places.homes_root", lambda: str(pool / "homes"))
    (dirs.stack / "compose.yaml").write_text("services: {}\n")
    return dirs


def _bind(src, dst):
    return {"Type": "bind", "Source": str(src), "Destination": dst, "RW": True}


def _jellyfin(place):
    return {
        "Id": "j1",
        "Name": "/jellyfin",
        "Config": {"Labels": {}},
        "Mounts": [_bind(place.appdata / "jellyfin", "/config"), _bind(place.media, "/media")],
    }


def _immich(place, name="immich-server", cid="s1", mounts=None, **labels_too):
    labels = {PROJECT: "immich", WORKING_DIR: str(place.stack), **labels_too}
    return {"Id": cid, "Name": f"/{name}", "Config": {"Labels": labels}, "Mounts": mounts or []}


def test_a_whole_share_is_never_copied_before_an_update(place):
    kept, skipped = app_backup.guard_folders([_jellyfin(place)])
    assert kept == [str(place.appdata / "jellyfin")]
    assert skipped == [{"source": str(place.media), "destination": "/media", "reason": "kept_as_is"}]


def test_a_folder_inside_a_share_stays_but_the_compose_folder_and_volumes_are_kept(place):
    server = _immich(
        place,
        mounts=[
            _bind(place.stack / "upload", "/upload"),
            _bind(place.library, "/photos"),
            {"Type": "volume", "Name": "pgdata", "Destination": "/var/lib/postgresql/data"},
        ],
    )
    kept, skipped = app_backup.guard_folders([server])
    assert kept == [str(place.stack / "upload"), str(place.volume)]
    assert [(s["source"], s["reason"]) for s in skipped] == [(str(place.library), "kept_as_is")]


def test_a_compose_folder_that_holds_the_pool_is_not_the_apps_data(place):
    """A Compose file kept at the pool's top would make every share "the app's folder"."""
    wide = {**_jellyfin(place), "Config": {"Labels": {WORKING_DIR: str(place.pool)}}}
    kept, _ = app_backup.guard_folders([wide])
    assert kept == [str(place.appdata / "jellyfin")]
    assert str(place.pool) not in app_backup.data_roots([wide])


def test_the_snapshot_covers_only_the_apps_folders_and_says_what_it_left(place, monkeypatch):
    taken = []

    def snap(app, folders):
        taken.append(folders)
        return {"kind": "snapshot", "snapshots": [{"name": "appdata@kb-update-jellyfin", "pool_id": "p", "rels": []}]}

    monkeypatch.setattr(app_data_guard, "snapshot_folders", snap)
    guard = app_data_guard.guard_data("jellyfin", [_jellyfin(place)])
    assert taken == [[str(place.appdata / "jellyfin")]]
    assert guard["names"] == ["jellyfin"] and guard["skipped"][0]["reason"] == "kept_as_is"


def test_without_a_snapshot_the_archive_leaves_the_share_out(place, monkeypatch):
    info = _jellyfin(place)
    (place.media / "film.mkv").write_text("big")
    (place.appdata / "jellyfin" / "db.sqlite").write_text("small")
    monkeypatch.setattr(app_data_guard, "snapshot_folders", lambda app, folders: None)
    monkeypatch.setattr(app_backup, "_docker_request", lambda m, p, **k: (200, info) if m == "GET" else (204, {}))
    monkeypatch.setattr(app_backup, "get_app_backup_base_dir", lambda: str(place.pool / ".backups"))
    monkeypatch.setattr(app_backup, "APP_BACKUPS_REGISTRY_FILE", str(place.pool / "reg.json"))
    monkeypatch.setattr(app_backup, "_mark_paused", lambda kind, ident: False)
    guard = app_data_guard.guard_data("jellyfin", [info])
    rec = next(r for r in app_backup.get_app_backups_registry() if r["id"] == guard["backup_id"])
    assert [m["source"] for m in rec["mounts"]] == [str(place.appdata / "jellyfin")]
    assert guard["skipped"] == [{"source": str(place.media), "destination": "/media", "reason": "kept_as_is"}]
    # a backup a person asks for leaves the share out too, with the shares' own reason (ST-6)
    asked = app_backup.create_app_backup("jellyfin")
    assert [m["source"] for m in asked["mounts"]] == [str(place.appdata / "jellyfin")]
    assert [s["reason"] for s in asked["skipped"]] == ["shared_folder"]


# ---------------------------------------------------------------- AV-3: the whole app goes back


def test_an_update_of_one_part_keeps_and_puts_back_its_database_too(place, monkeypatch):
    waits = {"com.docker.compose.depends_on": "database:service_started:false"}
    server = _immich(place, mounts=[_bind(place.stack / "upload", "/upload")], **waits)
    db = _immich(place, "immich-db", "d1", [_bind(place.stack / "pg", "/var/lib/postgresql/data")])
    db["Config"]["Labels"]["com.docker.compose.service"] = "database"
    monkeypatch.setattr(app_data_guard, "_project_parts", lambda p: [server, db] if p == "immich" else [])
    monkeypatch.setattr(app_data_guard, "_file_depends", lambda project: {})
    monkeypatch.setattr("backend.hardware.docker_stats.is_kiboto_itself", lambda cid, name="": False)
    taken = []

    def snap(app, folders):
        taken.extend(folders)
        return {"kind": "snapshot", "snapshots": [{"name": "pool@kb-update-immich", "pool_id": "p", "rels": ["pg"]}]}

    monkeypatch.setattr(app_data_guard, "snapshot_folders", snap)
    guard = app_data_guard.guard_data("immich-server", [server])  # only the server has a new image
    assert str(place.stack / "pg") in taken and guard["names"] == ["immich-server", "immich-db"]

    from backend.services import snapshot_service

    calls = []
    monkeypatch.setattr(snapshot_service, "restore", lambda *a, **k: calls.append(("restore", a[1])))
    monkeypatch.setattr(app_data_guard, "inspect", lambda n: {"State": {"Running": True}})
    monkeypatch.setattr(app_data_guard, "_docker", lambda m, p: calls.append((m, p)) or (204, {}))
    assert app_data_guard.restore_data(guard, ["immich-server"]) is True
    assert calls == [
        ("POST", "/containers/immich-db/stop?t=10"),
        ("POST", "/containers/immich-server/stop?t=10"),
        ("restore", "pg"),
        ("POST", "/containers/immich-db/start"),  # the database is up before the server starts
        ("POST", "/containers/immich-server/start"),
    ]


def test_a_part_beside_kiboto_itself_keeps_only_its_own(place, monkeypatch):
    server = _immich(place, mounts=[_bind(place.stack / "upload", "/upload")])
    me = _immich(place, "kiboto", "k1", [_bind(place.stack / "pg", "/data")])
    monkeypatch.setattr(app_data_guard, "_project_parts", lambda p: [server, me])
    monkeypatch.setattr("backend.hardware.docker_stats.is_kiboto_itself", lambda cid, name="": name == "kiboto")
    assert app_data_guard.every_part("immich-server", [server]) == ("", [server])


def test_the_project_is_listed_by_its_label(monkeypatch):
    seen = []
    monkeypatch.setattr(app_data_guard, "_docker", lambda m, p: seen.append(p) or (200, [{"Id": "a"}, {"Id": "b"}]))
    monkeypatch.setattr(app_data_guard, "inspect", lambda cid: {"Id": cid} if cid == "a" else {})
    assert app_data_guard._project_parts("immich") == [{"Id": "a"}]
    assert "com.docker.compose.project%3Dimmich" in seen[0]
    monkeypatch.setattr(app_data_guard, "_docker", lambda m, p: (500, None))
    assert app_data_guard._project_parts("immich") == []


# ---------------------------------------------------------------- AV-17: nothing is left behind


def test_a_second_update_removes_the_first_updates_old_containers(tmp_path, monkeypatch):
    from backend.services import container_mutator

    monkeypatch.setattr(app_way_back, "WAY_BACK_FILE", str(tmp_path / "wb.json"))
    dropped, deleted = [], []
    monkeypatch.setattr(app_data_guard, "drop_guard", lambda guard, pal=None: dropped.append(guard))

    def docker(method, path, **kw):
        if method == "DELETE":
            deleted.append(path)
        return 204, {}

    monkeypatch.setattr(container_mutator, "docker_request", docker)
    first = {"target_name": "kuma", "old_id": "old1", "new_id": "new1", "backup_name": "kuma.backup.1"}
    second = {"target_name": "kuma", "old_id": "new1", "new_id": "new2", "backup_name": "kuma.backup.2"}
    snap = {"kind": "snapshot", "snapshots": [{"name": "a@kb-update-kuma-1", "pool_id": "p"}]}
    app_way_back.remember_way_back("kuma", [first], now=1000.0, guard=snap)
    assert deleted == []
    app_way_back.remember_way_back("kuma", [second], now=2000.0)
    assert deleted == ["/containers/old1?v=false&force=true"] and dropped == [snap]
    assert app_way_back.way_back(now=2001.0)["kuma"]["parts"] == ["kuma"]


def test_an_update_that_failed_after_it_ran_drops_its_copy(monkeypatch):
    calls = []
    monkeypatch.setattr(safe_update, "touched", lambda name, before: True)
    monkeypatch.setattr(safe_update, "restore_data", lambda guard, names: calls.append("restore") or True)
    monkeypatch.setattr(app_data_guard, "drop_guard", lambda guard, pal=None: calls.append("drop"))
    monkeypatch.setattr(safe_update, "tell_rolled_back", lambda *a: None)
    assert safe_update.failed_after("kuma", ("old", "t0"), {"kind": "snapshot"}) is True
    assert calls == ["restore", "drop"]


# ---------------------------------------------------------------- AV-7: one apply of an app at a time


def test_a_look_while_another_acts_on_the_app_waits(repo):  # noqa: F811
    _connect(policy="apply_safe")
    git_stacks._IN_FLIGHT.add("shop")
    try:
        assert git_stacks.look_and_act("shop") == "busy"
    finally:
        git_stacks._IN_FLIGHT.discard("shop")
    docker_stacks.claim_apply("shop")  # a person's apply runs
    try:
        assert git_stacks.look_and_act("shop") == "busy"
    finally:
        docker_stacks.release_apply("shop")


def test_a_webhook_during_an_apply_by_itself_starts_no_second_one(repo, monkeypatch):  # noqa: F811
    seen = []

    def by_itself(app, commit):
        seen.append(git_stacks.look_and_act(app))  # the hook again, 60 s later
        seen.append(git_stacks.record(app)["told"])
        return {"outcome": "applied"}

    monkeypatch.setattr(git_stacks, "apply_by_itself", by_itself)
    _connect(policy="apply_safe")
    git_stacks.apply("shop", "c1", False)
    repo["remote"], repo["got"] = "r2", _got("c2")
    assert git_stacks.look_and_act("shop") == "applied"
    assert seen == ["busy", "c2"]  # taken care of before it started
    assert "shop" not in git_stacks._IN_FLIGHT


def test_a_persons_apply_first_leaves_the_commit_for_the_next_look(repo, monkeypatch):  # noqa: F811
    monkeypatch.setattr(git_stacks, "apply_by_itself", lambda app, commit: {"outcome": "busy"})
    _connect(policy="apply_safe")
    git_stacks.apply("shop", "c1", False)
    repo["remote"], repo["got"] = "r2", _got("c2")
    assert git_stacks.look_and_act("shop") == "busy"
    assert not git_stacks.record("shop").get("told")


def test_stop_following_during_a_look_is_not_undone(repo, monkeypatch):  # noqa: F811
    monkeypatch.setattr(git_stacks, "tell", lambda *a, **k: git_stacks._put("shop", None))
    _connect()
    git_stacks.apply("shop", "c1", False)
    repo["remote"], repo["got"] = "r2", _got("c2")
    assert git_stacks.look_and_act("shop") == "told"
    assert git_stacks.record("shop") is None  # the record read before the look never comes back


def test_an_apply_by_itself_that_meets_a_running_apply_puts_nothing_back(repo, monkeypatch):  # noqa: F811
    calls = []
    monkeypatch.setattr(safe_update, "inspect", lambda cid: {"Id": cid})
    monkeypatch.setattr(app_data_guard, "guard_data", lambda app, inspects, stack="", **_kw: {"kind": "snapshot"})
    monkeypatch.setattr(app_data_guard, "restore_data", lambda guard, names: calls.append("restore"))
    monkeypatch.setattr(app_data_guard, "drop_guard", lambda guard: calls.append("drop"))

    def running(*a, **k):
        raise docker_stacks.ApplyRunning("An apply of shop is running.", "apply_running", app="shop")

    monkeypatch.setattr(docker_stacks, "start_stack_apply", running)
    _connect(policy="apply_safe")
    git_stacks.check("shop")
    assert git_stacks.apply_by_itself("shop", "c1", wait=lambda s: True) == {"ok": False, "outcome": "busy"}
    assert calls == ["drop"]


def test_a_second_apply_of_the_same_app_is_refused_until_the_first_ends(monkeypatch):
    started = []
    monkeypatch.setattr(docker_stacks, "_start_stack_apply", lambda *a: started.append(a[0]) or {"status": "started"})
    assert docker_stacks.start_stack_apply("shop", "x", None, False) == {"status": "started"}
    assert docker_stacks.applying("shop")
    with pytest.raises(docker_stacks.ApplyRunning) as e:
        docker_stacks.start_stack_apply("shop", "x", None, False)
    assert e.value.text["msg_key"] == "srv.apply_running"
    assert docker_stacks.start_stack_apply("other", "x", None, False) == {"status": "started"}
    docker_stacks.release_apply("shop")
    docker_stacks.release_apply("other")

    def refused(*a):
        raise ValueError("The file asks for host-level access; confirm it first.")

    monkeypatch.setattr(docker_stacks, "_start_stack_apply", refused)
    with pytest.raises(ValueError):
        docker_stacks.start_stack_apply("shop", "x", None, False)
    assert not docker_stacks.applying("shop")  # refused before the job: free again


def test_the_apply_job_frees_the_app_before_it_ends(monkeypatch, tmp_path):
    from backend.services import compose_apply
    from backend.services.jobs import job_manager

    monkeypatch.setattr(
        docker_stacks,
        "_apply_inputs",
        lambda *a: {"built": {"services": []}, "current": {}, "compose": "x", "env": "", "had_file": False},
    )
    monkeypatch.setattr(compose_apply, "plan", lambda *a: {"steps": [], "elevated": []})
    monkeypatch.setattr("backend.services.elevation_password.allow", lambda made, reauth: None)
    monkeypatch.setattr(docker_stacks, "save_stack_config", lambda *a: {"success": True})
    monkeypatch.setattr(compose_apply, "apply_built", lambda *a, **k: {"ok": True})
    monkeypatch.setattr("backend.state.add_event", lambda *a, **k: None)
    free_at_end = []
    done = threading.Event()
    real = job_manager.finish

    def finish(jid, status="done", error=None, **kw):
        free_at_end.append(docker_stacks.applying("shop"))
        real(jid, status, error, **kw)

    monkeypatch.setattr(job_manager, "finish", finish)
    docker_stacks.start_stack_apply("shop", "x", None, False, on_done=lambda res: done.set())
    assert done.wait(5) and free_at_end == [False]


def test_the_routes_answer_409_while_an_apply_runs(client, auth_headers, monkeypatch):
    monkeypatch.setattr(docker_stacks, "preview_stack_apply", lambda n, c, e=None: {"steps": [], "elevated": []})

    def running(*a, **_kw):
        raise docker_stacks.ApplyRunning("An apply of shop is running.", "apply_running", app="shop")

    monkeypatch.setattr(docker_stacks, "start_stack_apply", running)
    body = {"compose_yaml": "services: {}\n", "env_content": ""}
    r = client.post("/api/docker/stacks/shop/apply", json=body, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "apply_running"


# ---------------------------------------------------------------- AV-8: who reads the apps


def _login(client, username, role_id):
    from backend.users_db import create_user

    create_user(username, username, "GoodPass123!", role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": "GoodPass123!"})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


@pytest.mark.parametrize(
    "path",
    [
        "/api/docker/containers",
        "/api/docker/containers/web/details",
        "/api/docker/updates/status",
        "/api/docker/updates/policies",
        "/api/docker/updates/jobs/job:1",
        "/api/docker/apps/web/notes",
        "/api/docker/apps/web/git",
        "/api/docker/scan",
        "/api/docker/networks/topology",
        "/api/docker/apps/space",
        "/api/docker/system/df",
        "/api/docker/check_port?port=8080",
        "/api/start-order",
    ],
)
def test_a_family_member_reads_no_app_that_is_not_theirs(client, path):
    member = _login(client, f"fam_{abs(hash(path)) % 10**8}", "share_user")
    assert client.get(path, headers=member).status_code == 403


def test_widgets_get_counts_and_no_names(client, auth_headers, monkeypatch):
    from backend.api import docker as docker_routes

    rows = [{"name": "jellyfin", "state": "running"}, {"name": "hidden-app", "state": "exited"}]
    monkeypatch.setattr(docker_routes, "_resolve_read_docker_containers", lambda: lambda: rows)
    monkeypatch.setattr(
        "backend.hardware.docker_stats.docker_state", lambda: {"available": True, "answering": True, "as_of": 1}
    )
    member = _login(client, "fam_widget", "share_user")
    for headers in (member, auth_headers):
        got = client.get("/api/docker/summary", headers=headers)
        assert got.status_code == 200
        assert got.json() == {"available": True, "answering": True, "total": 2, "running": 1, "stopped": 1}
    assert "hidden-app" not in client.get("/api/docker/summary", headers=member).text


# ---------------------------------------------------------------- AV-11: sign-in only over IPv6


def test_the_closed_ports_are_dropped_where_dockers_own_proxy_ends_too(monkeypatch):
    from backend.services import firewall

    monkeypatch.setattr(firewall, "sign_in_only_apps", lambda: [{"web": 8096, "gate": 47123, "ports": (8096, 8920)}])
    rules = firewall.ruleset({"enabled": True, "outside": {}}, onlink=())
    chain = rules.split("chain input")[1].split("chain forward")[0]
    drop = "meta l4proto { tcp, udp } th dport { 8096, 8920 } drop"
    assert drop in chain  # both families: an inet table rule without ip or ip6
    assert chain.index(drop) < chain.index("the home network")  # before home is let in
    assert chain.index('iif "lo" accept') < chain.index(drop)  # the gate itself reaches the app on loopback
    monkeypatch.setattr(firewall, "sign_in_only_apps", lambda: [])
    assert "th dport" not in firewall.ruleset({"enabled": True, "outside": {}}, onlink=())


def test_a_home_gate_answers_ipv4_and_ipv6(monkeypatch):
    from backend.services import app_gate

    sock = app_gate._listen("::", 0)
    try:
        port = sock.getsockname()[1]
        with socket.create_connection(("127.0.0.1", port), timeout=2):  # an IPv4 visitor
            pass
        if sock.family == socket.AF_INET6:
            assert sock.getsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY) == 0
    finally:
        sock.close()
    assert app_gate.client_ip({}, "::ffff:192.168.1.20") == "192.168.1.20"
    assert app_gate.client_ip({"x-forwarded-for": "203.0.113.9"}, "::ffff:127.0.0.1") == "203.0.113.9"
    assert app_gate.client_ip({}, "fd00::5") == "fd00::5"


def test_without_ipv6_the_gate_listens_on_ipv4(monkeypatch):
    from backend.services import app_gate

    real = app_gate._bound

    def no_v6(family, host, port):
        if family == socket.AF_INET6:
            raise OSError(97, "Address family not supported by protocol")
        return real(family, host, port)

    monkeypatch.setattr(app_gate, "_bound", no_v6)
    sock = app_gate._listen("::", 0)
    try:
        assert sock.family == socket.AF_INET and sock.getsockname()[0] == "0.0.0.0"
    finally:
        sock.close()
    busy = OSError(48, "in use")
    busy.errno = __import__("errno").EADDRINUSE

    def in_use(family, host, port):
        raise busy

    monkeypatch.setattr(app_gate, "_bound", in_use)
    with pytest.raises(OSError):
        app_gate._listen("::", 1)


# ---------------------------------------------------------------- AV-14 / AV-20: Kiboto's helpers


class FakeDocker:
    def __init__(self, nets=None, ip="172.30.0.2", answer=200):
        self.calls, self.nets, self.ip, self.answer = [], dict(nets or {}), ip, answer

    def __call__(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "GET" and path.startswith("/networks/"):
            return (200, {}) if path.split("/")[2] in self.nets else (404, None)
        if path == "/networks/create":
            self.nets[body["Name"]] = True
            return self.answer, {}
        if path.endswith("/connect"):
            return self.answer, {}
        if method == "GET" and path.endswith("/json"):
            return 200, {"NetworkSettings": {"Networks": {tool_network.NETWORK: {"IPAddress": self.ip}}}}
        return 404, None


BRIDGE = {"Id": "me", "HostConfig": {"NetworkMode": "bridge"}, "NetworkSettings": {"Networks": {"bridge": {}}}}


def test_where_a_helper_is_reached():
    docker = FakeDocker()
    assert tool_network.network_for(BRIDGE) == "kiboto-tools"
    assert tool_network.network_for({"HostConfig": {"NetworkMode": "kiboto_default"}}) == "kiboto_default"
    assert tool_network.network_for({"HostConfig": {"NetworkMode": "host"}}) == ""
    assert tool_network.network_for({}) == ""  # Kiboto runs on the machine itself
    assert tool_network.address(BRIDGE, "kiboto-guacd", 4822, docker) == ("172.30.0.2", 4822)
    assert tool_network.address({"HostConfig": {"NetworkMode": "net1"}}, "kiboto-guacd", 4822, docker) == (
        "kiboto-guacd",
        4822,
    )
    assert tool_network.address({}, "kiboto-guacd", 4822, docker) == ("127.0.0.1", 4822)


def test_on_the_default_bridge_kiboto_joins_a_network_with_its_helper():
    docker = FakeDocker()
    tool_network.ensure_joined(BRIDGE, docker)
    made = [c for c in docker.calls if c[1] == "/networks/create"]
    assert made and made[0][2]["Name"] == "kiboto-tools" and made[0][2]["Labels"]
    assert ("POST", "/networks/kiboto-tools/connect", {"Container": "me"}) in docker.calls
    joined = {**BRIDGE, "NetworkSettings": {"Networks": {"bridge": {}, "kiboto-tools": {}}}}
    again = FakeDocker(nets={"kiboto-tools": True})
    tool_network.ensure_joined(joined, again)
    assert [c[0] for c in again.calls] == ["GET"]  # there already: nothing made, nothing joined
    with pytest.raises(RuntimeError):
        tool_network.ensure_joined(BRIDGE, FakeDocker(answer=500))
    host = FakeDocker()
    tool_network.ensure_joined({"HostConfig": {"NetworkMode": "host"}}, host)
    assert host.calls == []


def test_guacd_on_the_default_bridge_joins_kibotos_network_and_running_means_reachable(monkeypatch, tmp_path):
    from backend.services import container_mutator, vm_desktop, vm_spice

    monkeypatch.setattr(vm_spice.config, "DATA_DIR", str(tmp_path))

    want = vm_desktop.desired(BRIDGE)
    assert want["HostConfig"]["NetworkMode"] == "kiboto-tools" and "PortBindings" not in want["HostConfig"]
    assert vm_desktop.IMAGE == "guacamole/guacd:1.6.0"  # the vendored browser client's release
    docker = FakeDocker()
    monkeypatch.setattr(vm_desktop, "_self", lambda: BRIDGE)
    monkeypatch.setattr(vm_desktop, "_docker", docker)
    monkeypatch.setattr(container_mutator, "pull_container_image", lambda image, **k: None)
    with pytest.raises(vm_desktop.DesktopError):  # the fake answers 404 to the create
        vm_desktop.turn(True, "admin")
    paths = [c[1] for c in docker.calls]
    assert paths.index("/networks/kiboto-tools/connect") < paths.index("/containers/create?name=kiboto-guacd")

    monkeypatch.setattr(vm_desktop, "_docker", lambda m, p, body=None: (200, {"State": {"Running": True}}))
    monkeypatch.setattr(vm_desktop, "address", lambda me=None: ("172.30.0.2", 4822))
    monkeypatch.setattr(tool_network, "reachable", lambda where, timeout=1.5: False)
    st = vm_desktop.status()
    assert st["enabled"] and st["running"] is False and st["reachable"] is False
    monkeypatch.setattr(tool_network, "reachable", lambda where, timeout=1.5: True)
    assert vm_desktop.status()["running"] is True


def test_clamd_joins_the_same_network_on_the_default_bridge(monkeypatch):
    from backend.services import container_mutator, hw_helper_container
    from backend.services import malware_scan as ms

    monkeypatch.setattr(hw_helper_container, "host_data_dir", lambda me: "/mnt/user/appdata/kiboto")
    docker = FakeDocker()
    monkeypatch.setattr(ms, "_self", lambda: BRIDGE)
    monkeypatch.setattr(ms, "_docker", docker)
    monkeypatch.setattr(container_mutator, "pull_container_image", lambda image, **k: None)
    with pytest.raises(ms.ScanError):
        ms._ensure_container()
    paths = [c[1] for c in docker.calls]
    assert paths.index("/networks/kiboto-tools/connect") < paths.index("/containers/create?name=kiboto-clamav")
    assert ms.address(BRIDGE) == ("172.30.0.2", ms.PORT)


def test_reachable_opens_a_real_connection():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    try:
        assert tool_network.reachable(("127.0.0.1", port)) is True
    finally:
        server.close()
    assert tool_network.reachable(("127.0.0.1", port), timeout=0.5) is False


def test_the_release_script_pins_kibotos_helpers():
    import importlib.util
    import pathlib

    from backend.services import malware_scan, vm_desktop

    root = pathlib.Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("pin_catalog_images", root / "scripts" / "pin_catalog_images.py")
    pin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pin)
    assert {vm_desktop.IMAGE, malware_scan.IMAGE} <= set(pin.catalog_images())


# ---------------------------------------------------------------- AV-15: the start order


@pytest.fixture
def order(monkeypatch):
    from backend.services import start_order as so

    so.save([{"kind": "app", "name": "web"}, {"kind": "vm", "name": "vm-1"}], {"web"}, {"vm-1"})
    monkeypatch.setattr(so, "_BOOT", {"done": False})
    return so


class Machines:
    def __init__(self):
        self.on, self.started = set(), []

    def wants_start(self, vm_id):
        return True

    def running(self, vm_id):
        return vm_id in self.on

    def agent(self, vm_id):
        return True

    def start(self, vm_id):
        self.started.append(vm_id)
        self.on.add(vm_id)
        return ""


def test_docker_failing_in_the_boot_walk_still_starts_the_listed_machines(order):
    def flapping(method, path, body=None, headers=None):
        raise OSError("connection reset by peer")

    machines = Machines()
    out = order.walk(flapping, machines, boot=True, clock=lambda: 1000.0, sleep=lambda s: None)
    assert out["started"] == ["vm-1"] and machines.started == ["vm-1"]


def test_one_entry_failing_never_stops_the_ones_below(order, monkeypatch):
    rows = [{"Id": "w1", "Names": ["/web"], "State": "running", "Labels": {PROJECT: "web"}}]

    def docker(method, path, body=None, headers=None):
        if path.startswith("/containers/json"):
            return 200, rows
        raise ValueError("Expecting value: line 1 column 1 (char 0)")  # a half answer while Docker settles

    machines = Machines()
    out = order.walk(docker, machines, boot=True, clock=lambda: 1000.0, sleep=lambda s: None)
    assert out["started"] == ["vm-1"]


def test_an_app_whose_turn_fails_lets_the_machine_below_start(order, monkeypatch):
    rows = [{"Id": "w1", "Names": ["/web"], "State": "running", "Labels": {PROJECT: "web"}}]

    def docker(method, path, body=None, headers=None):
        if path.startswith("/containers/json"):
            return 200, rows
        return 200, {"State": {"Running": True, "StartedAt": "2026-12-04T10:00:00.000000000Z"}}

    def reset(*a, **k):
        raise OSError("connection reset by peer")

    monkeypatch.setattr(order, "_wait_app", reset)
    machines = Machines()
    out = order.walk(docker, machines, boot=True, clock=lambda: 1000.0, sleep=lambda s: None)
    assert out["started"] == ["vm-1"]


def test_a_restarted_watcher_does_not_start_stopped_machines_again(order, monkeypatch):
    boots = []
    monkeypatch.setattr(order, "walk", lambda request, machines, boot=False: boots.append(boot))
    monkeypatch.setattr(order, "_docker_or_none", lambda sleep, waited=0.0: None)
    rounds = []

    def sleep(s):
        rounds.append(s)
        raise SystemExit  # the thread dies after one walk

    for _ in range(2):  # the supervisor starts the thread again
        with pytest.raises(SystemExit):
            order.keep_watching(sleep=sleep)
    assert boots == [True, False]


def test_a_crash_in_the_watcher_is_caught_and_the_boot_walk_counts_as_done(order, monkeypatch):
    import sqlite3

    def broken(*a, **k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(order, "walk", broken)
    monkeypatch.setattr(order, "_docker_or_none", lambda sleep, waited=0.0: None)

    def sleep(s):
        raise SystemExit

    with pytest.raises(SystemExit):
        order.keep_watching(sleep=sleep)
    assert order._BOOT["done"] is True


def test_moving_an_app_around_a_machine_needs_no_right_to_manage_machines(order, monkeypatch):
    from fastapi import HTTPException

    from backend.api import start_order as route
    from backend.auth import AuthenticatedPrincipal
    from backend.services import docker_stacks as ds
    from backend.services import vm_qemu

    monkeypatch.setattr(ds, "list_all_stacks", lambda: [{"name": "web"}, {"name": "db"}])
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: [{"id": "vm-1", "name": "HA"}])
    monkeypatch.setattr("backend.services.container_mutator.docker_request", lambda *a, **k: (200, []))
    apps_only = AuthenticatedPrincipal(username="p", scopes=["containers:manage"])
    E = route.OrderEntry
    # web moved below the machine, db added on top: the machine's index changes, its order does not
    body = route.OrderBody(entries=[E(kind="app", name="db"), E(kind="vm", name="vm-1"), E(kind="app", name="web")])
    assert [e["name"] for e in asyncio.run(route.put_start_order(body, apps_only))["entries"]] == ["db", "vm-1", "web"]
    slower = route.OrderBody(entries=[E(kind="app", name="db"), E(kind="vm", name="vm-1", limit=900)])
    with pytest.raises(HTTPException) as e:  # how the machine waits is the machines' right
        asyncio.run(route.put_start_order(slower, apps_only))
    assert e.value.status_code == 403


# ---------------------------------------------------------------- AV-23: a restore's apps step


def test_an_apps_step_cut_short_by_a_restart_offers_to_start_the_rest(monkeypatch, tmp_path):
    from backend.services import box_restore_apps, box_restore_flag

    monkeypatch.setattr(box_restore_flag, "FLAG_FILE", str(tmp_path / "box_restore.json"))
    box_restore_flag.write({"state": "apps_running", "run": "an-earlier-run", "location": "/x"})
    assert box_restore_flag.holds_apps() is True  # the apps still wait for the restore
    data = box_restore_flag.read()
    assert data["state"] == "apps_pending" and data["interrupted_at"] > 0
    # a job of this run is left alone
    box_restore_flag.write({"state": "apps_running", "run": box_restore_flag.RUN, "location": "/x"})
    assert box_restore_flag.settle_stale() is False and box_restore_flag.read()["state"] == "apps_running"
    # the page sees it settled too
    box_restore_flag.write({"state": "apps_running", "location": "/x"})  # written before runs were noted
    monkeypatch.setattr("backend.services.offsite_backup.list_repos", lambda: [])
    assert box_restore_apps.state()["state"] == "apps_pending"


def test_the_apps_step_notes_its_run(monkeypatch, tmp_path):
    from backend.services import box_restore_apps, box_restore_flag
    from backend.services import offsite_backup as ob

    monkeypatch.setattr(box_restore_flag, "FLAG_FILE", str(tmp_path / "box_restore.json"))
    box_restore_flag.write({"state": "apps_pending", "location": "/x"})
    monkeypatch.setattr(
        box_restore_apps, "version_apps", lambda r, s: {"found": True, "files_id": "a" * 64, "apps": [{"name": "web"}]}
    )
    monkeypatch.setattr(ob, "get_repo", lambda r: {"location": "/x"})
    later = []
    monkeypatch.setattr(box_restore_apps, "_run_later", lambda fn: later.append(fn))
    box_restore_apps.start_apps("r1", "latest", ["web"])
    assert box_restore_flag.read()["run"] == box_restore_flag.RUN
    assert box_restore_flag.settle_stale() is False
    monkeypatch.setattr(box_restore_apps, "restore_one", lambda *_: {"status": "started"})
    later.pop()()  # finish the queued job and release its restore reservation


# ---------------------------------------------------------------- AV-24: Git fetches
# (redirects and the address each connection reaches are covered in test_rv4_security.py, SE-10)


class Response:
    def __init__(self, chunks):
        self.chunks = list(chunks)

    def read(self, amt=None, **kw):
        return self.chunks.pop(0) if self.chunks else b""


def test_a_fetch_stops_at_the_size_limit_as_the_bytes_arrive(monkeypatch):
    pytest.importorskip("urllib3")
    monkeypatch.setattr(git_source, "MAX_REPO_BYTES", 1000)
    manager = git_source._pool(False)
    read = manager._counted(Response([b"x" * 600, b"x" * 600]).read)
    assert len(read(600)) == 600
    with pytest.raises(git_source.TooBig) as e:  # stopped as it arrives, not after the whole download
        read(600)
    assert e.value.text["msg_key"] == "srv.git_too_big"
    assert git_source._pool(False).got == 0  # each fetch counts from nothing


def test_too_big_is_said_as_it_is_not_as_no_answer(monkeypatch):
    class Client:
        def get_refs(self, path):
            raise git_source.TooBig("The repository is larger than 50 MB; Kiboto reads smaller ones.", "git_too_big")

    monkeypatch.setattr(git_source, "_client", lambda url, auth, private_ok: (Client(), "/me/apps"))
    with pytest.raises(git_source.TooBig) as e:
        git_source.remote_ref("https://example.org/me/apps", "", None)
    assert e.value.text["msg_key"] == "srv.git_too_big"


# ---------------------------------------------------------------- AV-25: the install page's powers


def _keys(app):
    from backend.services import catalog_trust

    return [p["key"] for p in catalog_trust.privileges(app)]


@pytest.mark.parametrize(
    "app",
    [
        {"pid": "host"},
        {"ipc_mode": "host"},
        {"cap_add": ["SYS_PTRACE"]},
        {"cap_add": ["SYS_MODULE"]},
        {"cap_add": ["DAC_READ_SEARCH"]},
        {"security_opt": ["apparmor:unconfined"]},
        {"security_opt": ["seccomp=unconfined"]},
        {"cgroupns": "host"},
        {"kernel_modules": ["wireguard"]},
        {"stack_services": {"agent": {"pid": "host"}}},
    ],
)
def test_the_install_page_names_every_power_the_elevation_check_knows(app):
    assert "privileged" in _keys(app)


def test_the_install_page_keeps_what_it_said_before():
    assert _keys({"cap_add": ["NET_ADMIN"]}) == ["net_admin"]
    assert _keys({"network_mode": "host"}) == ["host_network"]
    assert _keys({"devices": ["/dev/dri"]}) == ["devices"]
    assert _keys({"volumes": {"/var/run/docker.sock": "/var/run/docker.sock"}}) == ["docker_socket"]
    assert _keys({"image": "nginx"}) == []
