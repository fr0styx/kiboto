"""NFEAT-6: one family sign-in for the apps, Pocket ID run and filled by Kiboto."""

import io
import json
import urllib.error
from pathlib import Path

import pytest

from backend.services import family_signin as fs

NAME = "attic.example-tailnet.ts.net"
REMOTE = {
    "name": NAME,
    "https": True,
    "addresses": {
        "immich": f"https://{NAME}:8443/",
        "apps": [
            {"name": "nextcloud", "url": f"https://{NAME}:18080/"},
            {"name": "jellyfin", "url": f"http://{NAME}:8096/"},
        ],
    },
}
ME = {
    "Config": {"Image": "ghcr.io/fr0styx/kiboto:latest"},
    "HostConfig": {"NetworkMode": "kiboto_default"},
    "Mounts": [{"Destination": "", "Type": "bind", "Source": "/mnt/user/appdata/kiboto"}],
}


class FakePocketId:
    def __init__(self):
        self.users, self.groups, self.clients, self.calls = {}, {}, {}, []
        self.n = 0

    def _id(self):
        self.n += 1
        return f"id{self.n}"

    def __call__(self, req, timeout=10):
        method, url = req.get_method(), req.full_url
        path = url.split(f":{fs.PORT}", 1)[1].split("?")[0]
        body = json.loads(req.data) if req.data else None
        self.calls.append((method, path, body, req.get_header("X-api-key")))
        out = None
        if path == "/api/users" and method == "GET":
            out = {"data": list(self.users.values()), "pagination": {"totalPages": 1}}
        elif path == "/api/users" and method == "POST":
            uid = self._id()
            self.users[uid] = {**body, "id": uid}
            out = self.users[uid]
        elif path.startswith("/api/users/") and path.endswith("/one-time-access-token"):
            out = {"token": "Tok123abc"}
        elif path.startswith("/api/users/") and method == "PUT":
            uid = path.rsplit("/", 1)[1]
            self.users[uid] = {**body, "id": uid}
            out = self.users[uid]
        elif path == "/api/user-groups" and method == "GET":
            out = {"data": list(self.groups.values()), "pagination": {"totalPages": 1}}
        elif path == "/api/user-groups" and method == "POST":
            gid = self._id()
            self.groups[gid] = {**body, "id": gid, "members": []}
            out = self.groups[gid]
        elif path.endswith("/users") and path.startswith("/api/user-groups/"):
            self.groups[path.split("/")[3]]["members"] = body["userIds"]
            out = {}
        elif path.startswith("/api/oidc/clients/") and method == "GET":
            out = self.clients[path.split("/")[4]]
        elif path == "/api/oidc/clients" and method == "POST":
            cid = self._id()
            self.clients[cid] = {**body, "id": cid}
            out = self.clients[cid]
        elif path.endswith("/allowed-user-groups"):
            self.clients[path.split("/")[4]]["groups"] = body["userGroupIds"]
            out = {}
        elif path.endswith("/secrets"):
            out = {"secret": "s3cr3t-from-pocket-id"}
        elif path.startswith("/api/oidc/clients/") and method == "DELETE":
            self.clients.pop(path.rsplit("/", 1)[1], None)
        else:
            raise urllib.error.HTTPError(url, 404, "nope", {}, io.BytesIO(b'{"error":"not found"}'))

        class R(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        return R(b"" if out is None else json.dumps(out).encode())


@pytest.fixture
def env(tmp_path, monkeypatch):
    pid = FakePocketId()
    server = {
        "Names": ["/immich-server"],
        "Image": "ghcr.io/immich-app/immich-server:release",
        "State": "running",
        "Ports": [{"PrivatePort": 2283, "PublicPort": 32283, "Type": "tcp"}],
    }
    docker = {"calls": [], "containers": {}, "servers": [server]}

    def fake_docker(method, path, body=None):
        docker["calls"].append((method, path, body))
        if method == "GET" and path == "/containers/json":
            return 200, docker["servers"]
        name = fs.CONTAINER
        if method == "GET" and path == f"/containers/{name}/json":
            c = docker["containers"].get(name)
            return (200, c) if c else (404, None)
        if method == "POST" and path.startswith("/containers/create"):
            docker["containers"][name] = {
                "Config": {"Labels": body["Labels"]},
                "State": {"Running": False},
                "Spec": body,
            }
            return 201, {"Id": "x"}
        if method == "POST" and path.endswith("/start"):
            docker["containers"][name]["State"]["Running"] = True
            return 204, None
        if method == "DELETE":
            docker["containers"].pop(name, None)
            return 204, None
        return 204, None

    from backend.services import container_mutator, hw_helper_container, remote_access

    me = {**ME, "Mounts": [{**ME["Mounts"][0], "Destination": fs.DATA_DIR}]}
    monkeypatch.setattr(fs, "CONFIG_FILE", str(tmp_path / "family_signin.json"))
    monkeypatch.setattr(fs, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(fs, "_docker", fake_docker)
    monkeypatch.setattr(fs, "_self", lambda: me)
    monkeypatch.setattr(fs, "_remote", lambda: REMOTE)
    monkeypatch.setattr(fs, "_open", pid)
    monkeypatch.setattr(fs, "audit", lambda *a: None)
    monkeypatch.setattr(hw_helper_container, "host_data_dir", lambda m: "/mnt/user/appdata/kiboto")
    monkeypatch.setattr(
        container_mutator, "pull_container_image", lambda image, **k: docker["calls"].append(("PULL", image, None))
    )
    serve = {
        "TCP": {"8443": {"HTTPS": True}},
        "Web": {f"{NAME}:8443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:32283"}}}},
    }

    def serve_status(args, timeout):
        assert args == ["serve", "status", "--json"]
        return 0, json.dumps(serve)

    monkeypatch.setattr(remote_access.tailscale, "run_cli", serve_status)
    monkeypatch.setattr("backend.services.docker_client.request", fake_docker)
    monkeypatch.setattr("backend.hardware.network.read_ip", lambda: "192.0.2.1")
    published = []
    monkeypatch.setattr(remote_access, "publish", lambda *a, **k: published.append(True))
    users = [
        {
            "id": "u1",
            "username": "gran",
            "display_name": "Gran Smith",
            "email": "gran@example.com",
            "role_id": "user",
            "status": "active",
        },
        {"id": "u2", "username": "admin", "display_name": "", "role_id": "admin", "status": "active"},
        {"id": "u3", "username": "old", "display_name": "Old", "role_id": "user", "status": "disabled"},
    ]
    from backend import users_db

    monkeypatch.setattr(users_db, "list_users", lambda *a, **k: users)
    return {"serve": serve, "pid": pid, "docker": docker, "published": published, "users": users, "tmp": tmp_path}


def test_it_needs_https_first(env, monkeypatch):
    monkeypatch.setattr(fs, "_remote", lambda: {**REMOTE, "https": False})
    with pytest.raises(fs.SignInError, match="Passkeys need https"):
        fs.enable()
    assert fs.status()["https_ready"] is False


def test_turning_it_on_starts_a_locked_down_container_and_fills_in_the_family(env):
    st = fs.enable("admin")
    spec = env["docker"]["containers"][fs.CONTAINER]["Spec"]
    env_vars = dict(v.split("=", 1) for v in spec["Env"])
    assert env_vars["APP_URL"] == f"https://{NAME}:11411" == st["url"]
    assert len(env_vars["ENCRYPTION_KEY"]) >= 32 and len(env_vars["STATIC_API_KEY"]) >= 32
    assert env_vars["ALLOW_USER_SIGNUPS"] == "disabled"
    assert spec["Image"].startswith("ghcr.io/pocket-id/pocket-id")
    assert spec["HostConfig"]["CapDrop"] == ["ALL"] and spec["HostConfig"]["NetworkMode"] == "kiboto_default"
    assert spec["HostConfig"]["PortBindings"] == {"1411/tcp": [{"HostPort": "1411"}]}
    assert spec["HostConfig"]["Binds"] == ["/mnt/user/appdata/kiboto/pocket-id:/app/data"]
    raw = Path(fs.CONFIG_FILE).read_text()
    assert env_vars["STATIC_API_KEY"] not in raw and env_vars["ENCRYPTION_KEY"] not in raw  # kept sealed
    assert env["published"] and st["running"] and st["people"] == 2
    assert all(c[3] == env_vars["STATIC_API_KEY"] for c in env["pid"].calls)  # Kiboto calls with its key
    assert env["pid"].calls[0][1] == "/api/users"


def test_the_people_follow_kiboto(env):
    fs.enable()
    pid = env["pid"]
    names = {u["username"]: u for u in pid.users.values()}
    assert set(names) == {"gran", "admin"}  # a turned-off Kiboto user gets no account
    assert (
        names["gran"]["firstName"] == "Gran"
        and names["gran"]["lastName"] == "Smith"
        and names["gran"]["email"] == "gran@example.com"
    )
    assert names["admin"]["isAdmin"] is True and names["gran"]["isAdmin"] is False
    group = next(iter(pid.groups.values()))
    assert group["name"] == fs.GROUP and sorted(group["members"]) == sorted(u["id"] for u in names.values())
    env["users"][0]["status"] = "disabled"
    fs.sync()
    assert pid.users[names["gran"]["id"]]["disabled"] is True
    del env["users"][1]
    fs.sync()
    assert pid.users[names["admin"]["id"]]["disabled"] is True  # removed in Kiboto: turned off there
    assert fs.status()["people"] == 0


@pytest.mark.parametrize("when", ["same_sync", "after_revocation", "failed_sync"])
def test_reusing_a_username_never_reassigns_a_pocket_identity(apps, monkeypatch, when):
    from backend.services import app_access_store

    fs.enable()
    app_access_store.share("immich-server", "everyone", {}, False, None)
    fs.connect_app("immich")
    data = fs.config()
    data.pop("identities", None)  # existing installations only recorded active accounts
    fs._save(data)
    old = data["users"]["u1"]
    former = apps["users"].pop(0)
    if when == "after_revocation":
        fs.sync()
    elif when == "failed_sync":
        real = fs.api

        def reject(method, path, body=None):
            if path == f"/api/users/{data['users']['u2']}":
                raise fs.SignInError("another account failed")
            return real(method, path, body)

        with monkeypatch.context() as m:
            m.setattr(fs, "api", reject)
            with pytest.raises(fs.SignInError, match="another account failed"):
                fs.sync()
    apps["users"].append({**former, "id": "replacement", "role_id": "admin"})
    fs.reconcile()
    assert apps["pid"].users[old]["disabled"]
    assert not apps["pid"].users[old]["isAdmin"]
    assert old not in _members(apps) and old not in apps["pid"].groups[data["group"]]["members"]
    assert "replacement" not in fs.config()["users"]
    assert fs.status()["sync_pending"]
    with pytest.raises(fs.SignInError, match="username"):
        fs.sign_in_link("replacement")
    assert not any(c[1].endswith("one-time-access-token") for c in apps["pid"].calls)
    apps["users"][-1]["username"] = "newname"
    fs.reconcile()
    assert fs.config()["users"]["replacement"] != old and apps["pid"].users[old]["disabled"]


@pytest.mark.parametrize("own_collision", [False, True])
def test_username_collision_cannot_delay_an_admin_demotion(apps, own_collision):
    apps["users"].append({"id": "owner", "username": "owner", "role_id": "admin", "status": "active"})
    fs.enable()
    fs.connect_app("immich")
    ids = fs.config()["users"]
    users = apps["users"]
    users[1]["role_id"] = "user"
    if own_collision:
        users[1]["username"] = "gran"  # the demotion itself must not try to rename the remote account
    else:
        users[0]["id"] = "replacement"  # a conflicting account earlier in the same sync
    for _ in range(2):
        fs.reconcile()
        assert fs.status()["sync_pending"]
        former = apps["pid"].users[ids["u2"]]
        assert not former["isAdmin"] and not former["disabled"] and former["username"] == "admin"
        assert _members(apps) == [ids["owner"]]
        assert apps["pid"].users[ids["owner"]]["isAdmin"]
    users[1 if own_collision else 0]["username"] = "different"
    fs.reconcile()
    assert not fs.status()["sync_pending"]
    assert not apps["pid"].users[ids["u2"]]["isAdmin"]


def test_failed_demotion_does_not_block_other_demotions(env, monkeypatch):
    env["users"][0]["role_id"] = "admin"
    fs.enable()
    ids = fs.config()["users"]
    for user in env["users"][:2]:
        user["role_id"] = "user"
    real = fs.api

    def reject(method, path, body=None):
        if path == f"/api/users/{ids['u1']}":
            raise fs.SignInError("first demotion refused")
        return real(method, path, body)

    with monkeypatch.context() as m:
        m.setattr(fs, "api", reject)
        with pytest.raises(fs.SignInError, match="first demotion refused"):
            fs.sync()
    assert fs.status()["sync_pending"]
    assert not env["pid"].users[ids["u2"]]["isAdmin"]
    fs.reconcile()
    assert not env["pid"].users[ids["u1"]]["isAdmin"]
    assert not fs.status()["sync_pending"]


def test_original_user_keeps_their_identity_across_disable_and_rename(env):
    fs.enable()
    first = fs.config()["users"]["u1"]
    env["users"][0]["status"] = "disabled"
    fs.sync()
    assert "u1" not in fs.config()["users"]
    env["users"][0].update(status="active", username="renamed")
    fs.sync()
    assert fs.config()["users"]["u1"] == first
    assert env["pid"].users[first]["username"] == "renamed"
    assert not env["pid"].users[first]["disabled"]


def test_partial_creation_does_not_leave_a_reusable_identity(env, monkeypatch):
    real = fs.api

    def reject(method, path, body=None):
        if method == "POST" and path == "/api/users" and body["username"] == "admin":
            raise fs.SignInError("another account failed")
        return real(method, path, body)

    with monkeypatch.context() as m:
        m.setattr(fs, "api", reject)
        assert fs.enable()["sync_pending"]
    former = next(iter(env["pid"].users))
    env["users"][0]["id"] = "replacement"
    fs.reconcile()
    assert env["pid"].users[former]["disabled"]
    assert "replacement" not in fs.config()["users"]


def test_a_sign_in_link(env):
    with pytest.raises(fs.SignInError, match="Turn on"):
        fs.sign_in_link("u1")
    fs.enable()
    link = fs.sign_in_link("u1")
    assert link["url"] == f"https://{NAME}:11411/lc/Tok123abc"
    assert ("POST", f"/api/users/{fs.config()['users']['u1']}/one-time-access-token") in [
        (c[0], c[1]) for c in env["pid"].calls
    ]
    assert next(c[2] for c in env["pid"].calls if c[1].endswith("one-time-access-token")) == {"ttl": 86400}
    with pytest.raises(fs.SignInError, match="isn't an active"):
        fs.sign_in_link("u3")


def test_connecting_apps(env):
    fs.enable()
    assert fs.installed_apps() == {
        "immich": f"https://{NAME}:8443/",
        "nextcloud": f"https://{NAME}:18080/",
        "jellyfin": f"http://{NAME}:8096/",
    }
    with pytest.raises(fs.SignInError, match="no sign-in preset"):
        fs.connect_app("wordpress")
    with pytest.raises(fs.SignInError, match="isn't running"):
        fs.connect_app("paperless")
    with pytest.raises(fs.SignInError, match="HTTPS address"):
        fs.connect_app("jellyfin")
    r = fs.connect_app("immich", "admin")
    client = env["pid"].clients[r["client_id"]]
    assert client["callbackURLs"] == [
        f"https://{NAME}:8443/auth/login",
        f"https://{NAME}:8443/user-settings",
        "app.immich:///oauth-callback",
    ]
    # connected from now on: its own group, administrators only until the app is shared (ADR 0010)
    app_group = fs.config()["app_groups"]["immich"]
    assert client["isGroupRestricted"] is True and client["groups"] == [app_group]
    assert env["pid"].groups[app_group]["name"] == "kiboto-app-immich"
    assert env["pid"].groups[app_group]["members"] == [fs.config()["users"]["u2"]]  # the administrator
    assert r["client_secret"] == "s3cr3t-from-pocket-id" and r["issuer"] == f"https://{NAME}:11411"
    assert r["discovery"].endswith("/.well-known/openid-configuration") and "Immich" in r["where"]
    assert "s3cr3t" not in Path(fs.CONFIG_FILE).read_text()  # the secret is shown once, never kept
    again = fs.connect_app("immich")  # a new secret replaces the old client
    assert r["client_id"] not in env["pid"].clients and again["client_id"] in env["pid"].clients
    st = fs.status()
    assert {a["key"]: a["connected"] for a in st["apps"]} == {"immich": True, "nextcloud": False, "jellyfin": False}
    fs.disconnect_app("immich")
    assert env["pid"].clients == {}
    with pytest.raises(KeyError):
        fs.disconnect_app("immich")


def test_turning_off_keeps_the_data_and_on_again_reuses_the_keys(env):
    fs.enable()
    keys = (fs.config()["api_key"], fs.config()["enc_key"])
    fs.disable()
    assert fs.CONTAINER not in env["docker"]["containers"] and fs.status()["enabled"] is False
    fs.enable()
    assert (fs.config()["api_key"], fs.config()["enc_key"]) == keys
    pulls = [c for c in env["docker"]["calls"] if c[0] == "PULL"]
    fs.enable()  # nothing changed: no new container, no new download
    assert [c for c in env["docker"]["calls"] if c[0] == "PULL"] == pulls


def test_pocket_id_not_answering(env, monkeypatch):
    fs.enable()

    def down(req, timeout=10):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(fs, "_open", down)
    with pytest.raises(fs.SignInError, match="isn't answering yet"):
        fs.sync()


def test_reseal(env):
    assert fs.reseal() == 0
    fs.enable()
    assert fs.reseal() == 2


def test_the_routes(client, auth_headers, env):
    assert client.get("/api/family-signin", headers=auth_headers).json()["enabled"] is False
    assert client.post("/api/family-signin/users/u1/link", headers=auth_headers).status_code == 400
    assert client.post("/api/family-signin/apps/wordpress", headers=auth_headers).status_code == 404
    assert client.delete("/api/family-signin/apps/immich", headers=auth_headers).status_code == 404
    assert client.put("/api/family-signin", json={"enabled": True}, headers=auth_headers).json()["enabled"] is True
    assert client.post("/api/family-signin/sync", headers=auth_headers).json()["people"] == 2
    assert client.put("/api/family-signin", json={"enabled": False}, headers=auth_headers).json()["enabled"] is False


@pytest.mark.real_confirmations
def test_turning_on_and_connecting_are_confirmed(client, auth_headers, env):
    assert client.put("/api/family-signin", json={"enabled": True}, headers=auth_headers).status_code == 428
    assert client.post("/api/family-signin/apps/immich", headers=auth_headers).status_code == 428


# --- who may sign in to a connected app (ADR 0010) -----------------------------------------------


@pytest.fixture
def apps(env, tmp_path, monkeypatch):
    """Immich installed as a Compose project; per-app access kept in this test's folder."""
    from backend.services import app_access, app_access_store

    rows = [
        {"name": "immich-server", "stack": "immich", "state": "running", "ports": [], "primary_port": 32283},
        {"name": "kiboto-id", "stack": None, "state": "running", "ports": [], "kiboto_own": True},
    ]
    monkeypatch.setattr(app_access_store, "STATE_FILE", str(tmp_path / "app_access.json"))
    monkeypatch.setattr(app_access, "_containers", lambda: rows)
    monkeypatch.setattr("backend.services.people_groups.list_groups", lambda: {"family": ["gran"]})
    return env


def _members(env, key="immich"):
    gid = fs.config()["app_groups"][key]
    return sorted(env["pid"].groups[gid]["members"])


def test_apps_connected_before_keep_letting_the_family_in(apps):
    fs.enable()
    cid = fs.connect_app("immich")["client_id"]
    data = fs.config()  # as an install connected it before this version: no record of who it lets in
    for k in ("modes", "modes_marked", "app_groups"):
        data.pop(k, None)
    fs._save(data)
    apps["pid"].clients[cid]["groups"] = [data["group"]]
    assert fs.mark_connected_apps() == ["immich"] and fs.config()["modes"] == {"immich": "family"}
    assert fs.mark_connected_apps() == ["immich"]  # once
    again = fs.connect_app("immich")  # a new secret keeps who it lets in
    assert apps["pid"].clients[again["client_id"]]["groups"] == [fs.config()["group"]]
    fs.sync()
    assert apps["pid"].clients[again["client_id"]]["groups"] == [fs.config()["group"]]
    assert {a["key"]: a["lets_in"] for a in fs.status()["apps"]}["immich"] == "family"


def test_nothing_connected_writes_nothing(apps):
    import os

    assert fs.mark_connected_apps() == [] and not os.path.exists(fs.CONFIG_FILE)


def test_apps_connected_now_follow_who_can_open_them(apps):
    from backend.services import app_access_store

    fs.enable()
    fs.connect_app("immich")
    pids = fs.config()["users"]
    assert fs.app_name("immich") == "immich-server" and fs.app_name("nextcloud") == ""
    assert _members(apps) == [pids["u2"]]
    app_access_store.share("immich-server", {"mode": "some", "groups": ["family"]}, {}, False, None)
    assert fs.follow_shared_app("immich-server") == ["immich"]
    assert _members(apps) == sorted([pids["u1"], pids["u2"]])
    assert fs.follow_shared_app("paperless") == []
    app_access_store.share("immich-server", {"mode": "admins"}, {"people": ["u1"]}, False, None)
    fs.sync()  # "Update people now" keeps them in step too
    assert _members(apps) == sorted([pids["u1"], pids["u2"]])  # looking after it lets them in as well
    app_access_store.share("immich-server", {"mode": "admins"}, {}, False, None)
    fs.sync()
    assert _members(apps) == [pids["u2"]]
    assert {a["key"]: a["lets_in"] for a in fs.status()["apps"]}["immich"] == "shared"
    fs.disconnect_app("immich")
    assert "immich" not in fs.config()["modes"]


def test_following_is_quiet_when_off_or_when_pocket_id_does_not_answer(apps, monkeypatch):
    assert fs.follow_shared_app("immich-server") == []  # family sign-in is off
    fs.enable()
    fs.connect_app("immich")

    def down(*a, **k):
        raise fs.SignInError("Pocket ID isn't answering yet")

    monkeypatch.setattr(fs, "api", down)
    assert fs.follow_shared_app("immich-server") == []  # logged, never claimed as completed

    assert fs.status()["sync_pending"] and fs.app_pending("immich-server")
    assert not fs.app_pending("other")
    fs.reconcile()
    assert fs.app_pending("immich-server")
    fs.disable()
    fs.reconcile()
    assert not fs.app_pending("immich-server")


def test_people_retry_uses_the_current_accounts_after_an_outage(apps, monkeypatch):
    from backend.services import scheduler

    def down(req, timeout=10):
        raise urllib.error.URLError("connection refused")

    with monkeypatch.context() as m:
        m.setattr(fs, "_open", down)
        assert fs.enable()["sync_pending"]
        assert fs.config()["people_pending"]
        fs.reconcile()
        assert fs.status()["sync_pending"]
    apps["users"][0]["status"] = "disabled"
    monkeypatch.setattr(scheduler, "on_its_own", lambda name, fn: fn())
    scheduler._run_family_signin()
    assert list(fs.config()["users"]) == ["u2"]
    assert not fs.status()["sync_pending"]
    apps["users"][1]["status"] = "disabled"  # a change just before a restart, before the hook ran
    fs.reconcile()
    assert fs.status()["people"] == 0


def test_group_membership_is_reconciled_without_rewriting_unchanged_apps(apps, monkeypatch):
    from backend.services import app_access_store

    fs.enable()
    app_access_store.share("immich-server", {"mode": "some", "groups": ["family"]}, {}, False, None)
    fs.connect_app("immich")
    pids = fs.config()["users"]
    assert _members(apps) == sorted(pids.values())
    monkeypatch.setattr("backend.services.people_groups.list_groups", lambda: {"family": []})
    assert fs.app_pending("immich-server") and fs.status()["sync_pending"]
    fs.reconcile()
    assert _members(apps) == [pids["u2"]]
    apps["pid"].calls.clear()
    fs.reconcile()
    assert not apps["pid"].calls


def test_partial_sync_retries_only_failed_clients_and_never_audits_success(apps, monkeypatch):
    fs.enable()
    cid = fs.connect_app("immich")["client_id"]
    fs.connect_app("nextcloud")
    events = []
    monkeypatch.setattr(fs, "audit", lambda event, *_: events.append(event))
    real = fs.api

    def fail_last(method, path, body=None):
        if path == f"/api/oidc/clients/{cid}/allowed-user-groups":
            raise fs.SignInError("private upstream error")
        return real(method, path, body)

    with monkeypatch.context() as m:
        m.setattr(fs, "api", fail_last)
        with pytest.raises(fs.SignInError, match="retry"):
            fs.sync()
        assert "family_signin.sync" not in events
        assert [a["key"] for a in fs.status()["apps"] if a["sync_pending"]] == ["immich"]
        assert "private upstream error" not in Path(fs.CONFIG_FILE).read_text()
    apps["pid"].calls.clear()
    fs.reconcile()
    assert [c[1] for c in apps["pid"].calls if c[0] == "PUT"] == [
        f"/api/user-groups/{fs.config()['app_groups']['immich']}/users",
        f"/api/oidc/clients/{cid}/allowed-user-groups",
    ]
    assert not fs.status()["sync_pending"]


def test_access_routes_report_pending_until_the_latest_membership_is_applied(client, auth_headers, apps, monkeypatch):
    from backend.services import app_access, app_access_store

    fs.enable()
    fs.connect_app("immich")
    name = "immich-server"
    url = f"/api/docker/apps/{name}/access"
    monkeypatch.setattr(app_access, "view", lambda *a: {"name": name, "problems": []})

    def change(key, mode, who, *args):
        app_access_store.share(key, who, {}, False, None)
        return app_access.view(key)

    monkeypatch.setattr(app_access, "change", change)
    real = fs.api

    def fail_last(method, path, body=None):
        if path.endswith("/allowed-user-groups"):
            raise fs.SignInError("private upstream error")
        return real(method, path, body)

    with monkeypatch.context() as m:
        m.setattr(fs, "api", fail_last)
        put = client.put(url, headers=auth_headers, json={"mode": "home", "who": "everyone"})
        assert put.status_code == 200
        assert _members(apps) == sorted(fs.config()["users"].values())  # first PUT succeeded
        for reply in (put, client.get(url, headers=auth_headers)):
            assert reply.json()["pocket_id_pending"]
            assert [p["code"] for p in reply.json()["problems"]] == ["pocket_id_pending"]
            assert "private upstream error" not in reply.text
    app_access_store.share(name, {"mode": "admins"}, {}, False, None)  # undo before retry
    fs.reconcile()
    assert _members(apps) == [fs.config()["users"]["u2"]]
    assert not client.get(url, headers=auth_headers).json()["pocket_id_pending"]


def test_retry_rediscovers_a_replaced_group_and_disconnect_cancels_pending_work(apps, monkeypatch):
    fs.enable()
    cid = fs.connect_app("immich")["client_id"]
    old_group = fs.config()["app_groups"]["immich"]
    del apps["pid"].groups[old_group]

    def down(*args):
        raise fs.SignInError("group missing")

    with monkeypatch.context() as m:
        m.setattr(fs, "api", down)
        assert fs.follow_shared_app("immich-server") == []
    fs.reconcile()
    new_group = fs.config()["app_groups"]["immich"]
    assert new_group != old_group and apps["pid"].clients[cid]["groups"] == [new_group]
    with monkeypatch.context() as m:
        m.setattr(fs, "api", down)
        assert fs.follow_shared_app("immich-server") == []
    assert not fs.disconnect_app("immich")["sync_pending"]
    apps["pid"].calls.clear()
    fs.reconcile()
    assert not apps["pid"].calls


@pytest.mark.parametrize("already_gone", [True, False])
def test_disconnect_retries_the_old_id_until_deleted_or_confirmed_gone(apps, monkeypatch, already_gone):
    fs.enable()
    cid = fs.connect_app("immich")["client_id"]
    events = []
    monkeypatch.setattr(fs, "audit", lambda event, *_: events.append(event))
    pid = apps["pid"]

    def down(req, timeout=10):
        if req.get_method() == "DELETE":
            assert fs.config()["pending_deletes"] == {cid: "immich"}
            raise urllib.error.URLError("offline")
        return pid(req)

    with monkeypatch.context() as m:
        m.setattr(fs, "_open", down)
        st = fs.disconnect_app("immich")
        assert st["sync_pending"] and fs.app_pending("immich-server")
        assert next(a for a in st["apps"] if a["key"] == "immich")["revocation_pending"]
        assert "family_signin.disconnect" not in events
        fs.reconcile()
        assert cid in pid.clients and fs.status()["sync_pending"]
    new = fs.connect_app("immich")["client_id"]
    assert fs.app_pending("immich-server")

    def back(req, timeout=10):
        if req.get_method() == "DELETE" and already_gone:
            del pid.clients[cid]
            raise urllib.error.HTTPError(req.full_url, 404, "gone", {}, io.BytesIO(b""))
        return pid(req)

    monkeypatch.setattr(fs, "_open", back)
    fs.reconcile()
    assert not fs.status()["sync_pending"] and not fs.app_pending("immich-server")
    assert set(pid.clients) == {new}
    assert not fs.config()["pending_deletes"]
    fs.reconcile()  # no more DELETEs


def test_bad_account_does_not_block_revocations_or_allow_new_grants(apps, monkeypatch):
    from backend.services import app_access_store

    name = "immich-server"
    fs.enable()
    app_access_store.share(name, "everyone", {}, False, None)
    fs.connect_app("immich")
    pids = fs.config()["users"]
    assert _members(apps) == sorted(pids.values())
    apps["users"].append({"id": "u4", "username": "bad", "status": "active", "role_id": "user"})
    real = fs.api

    def reject(method, path, body=None):
        if method == "POST" and path == "/api/users":
            raise fs.SignInError("bad account")
        return real(method, path, body)

    monkeypatch.setattr(fs, "api", reject)
    fs.reconcile()
    assert fs.config()["people_pending"]
    app_access_store.share(name, "admins", {}, False, None)
    fs.follow_shared_app(name)
    assert _members(apps) == [pids["u2"]]
    app_access_store.share(name, "everyone", {}, False, None)
    assert not fs.follow_shared_app(name) and _members(apps) == [pids["u2"]]
    apps["users"][1]["status"] = "disabled"
    fs.reconcile()
    assert not _members(apps)
    assert apps["pid"].users[pids["u2"]]["disabled"]
    assert pids["u2"] not in apps["pid"].groups[fs.config()["group"]]["members"]
    assert fs.app_pending(name)
    monkeypatch.setattr(fs, "api", real)
    fs.reconcile()
    assert _members(apps) == sorted(fs.config()["users"].values())
    assert not fs.app_pending(name)


def test_share_edit_is_pending_before_its_hook_or_scheduler_runs(apps):
    from backend.services import app_access_store

    fs.enable()
    fs.connect_app("immich")
    app_access_store.share("immich-server", "everyone", {}, False, None)
    assert fs.app_pending("immich-server")
    assert fs.status()["sync_pending"]
    fs.reconcile()
    assert not fs.app_pending("immich-server")


def test_dedicated_immich_callback_uses_the_server_publishing_its_port(apps):
    from backend.services import app_access, app_access_store

    rows = app_access._containers()
    rows[0].update(name="photos", stack="pictures")
    rows.append({"name": "immich-test", "state": "exited"})
    apps["docker"]["servers"][0]["Names"] = ["/photos"]
    app_access_store.share("immich-test", "everyone", {}, False, None)
    fs.enable()
    assert fs.app_name("immich") == "photos"
    fs.connect_app("immich")
    admin = fs.config()["users"]["u2"]
    assert _members(apps) == [admin]
    assert fs.app_name("immich") == "photos"
    assert fs.follow_shared_app("immich-test") == []
    app_access_store.share("photos", "everyone", {}, False, None)
    assert fs.follow_shared_app("photos") == ["immich"]
    assert _members(apps) == sorted([admin, fs.config()["users"]["u1"]])


@pytest.mark.parametrize(
    "change",
    [
        {"State": "exited"},
        {"Image": "ghcr.io/immich-app/immich-server-backup:release"},
        {"Ports": [{"PrivatePort": 2283, "PublicPort": 2283}]},
        {"Ports": [{"PrivatePort": 80, "PublicPort": 32283}]},
        {"Ports": [{"PrivatePort": 2283, "PublicPort": 32283, "Type": "udp"}]},
        {"Ports": [{"PrivatePort": 2283, "PublicPort": 32283, "IP": "192.0.2.10"}]},
        {"Names": []},
    ],
)
def test_unconfirmed_immich_owner_cannot_connect(apps, change):
    apps["docker"]["servers"][0].update(change)
    fs.enable()
    assert "immich" not in fs.installed_apps()
    assert fs.app_name("immich") == ""
    with pytest.raises(fs.SignInError):
        fs.connect_app("immich")
    assert not apps["pid"].clients


@pytest.mark.parametrize(
    "handlers",
    [
        None,
        {"/": {}},
        {"/": {"Proxy": "http://192.0.2.1:32283"}},
        {"/": {"Proxy": "http://127.0.0.1:32283/other"}},
        {"/": {"Proxy": "http://127.0.0.1:65536"}},
        {"/": {"Proxy": "http://127.0.0.1:32283"}, "/auth": {"Proxy": "http://127.0.0.1:2284"}},
    ],
)
def test_immich_needs_one_local_proxy_for_both_callbacks(apps, handlers):
    apps["serve"]["Web"][f"{NAME}:8443"]["Handlers"] = handlers
    fs.enable()
    with pytest.raises(fs.SignInError):
        fs.connect_app("immich")
    assert not apps["pid"].clients


def test_immich_matches_the_exact_https_listener_after_a_move(apps, monkeypatch):
    url = f"https://{NAME}:42283/"
    monkeypatch.setattr(fs, "_remote", lambda: {**REMOTE, "addresses": {"immich": url}})
    serve = apps["serve"]
    serve["TCP"]["42283"] = {"HTTPS": True}
    serve["Web"]["another.example:42283"] = serve["Web"][f"{NAME}:8443"]
    assert "immich" not in fs.installed_apps()
    serve["Web"][f"{NAME}:42283"] = serve["Web"][f"{NAME}:8443"]
    assert fs.installed_apps()["immich"] == url
    serve["TCP"]["42283"] = {"HTTP": True}
    assert "immich" not in fs.installed_apps()
    generic = {"apps": [{"name": "immich-server", "url": url}]}
    assert "immich" not in fs.installed_apps({"addresses": generic})


@pytest.mark.parametrize("legacy", [False, True])
def test_immich_callback_follows_serve_when_server_discovery_reverses(apps, legacy):
    from backend.services import app_access, app_access_store, remote_access

    servers = apps["docker"]["servers"]
    other = {**servers[0], "Names": ["/other"], "Ports": [{"PrivatePort": 2283, "PublicPort": 2284, "Type": "tcp"}]}
    servers.append(other)
    app_access._containers().append({"name": "other", "state": "running", "primary_port": 2284})
    fs.enable()
    if legacy:
        fs.connect_app("immich")
        data = fs.config()
        data.pop("app_names")
        fs._save(data)
    app_access_store.share("other", "everyone", {}, False, None)
    servers.reverse()
    # Discovery now returns the other server. The existing HTTPS listener still forwards to 32283.
    assert remote_access.immich_port() == 2284
    if legacy:
        fs.reconcile()
    else:
        fs.connect_app("immich")
    assert _members(apps) == [fs.config()["users"]["u2"]]
    assert fs.app_name("immich") == "immich-server"
    assert not fs.status()["sync_pending"]


@pytest.mark.parametrize("callbacks", [None, [], ["https://other.example/auth/login"], [None]])
def test_legacy_client_requires_matching_registered_callbacks(apps, callbacks):
    from backend.services import app_access_store

    fs.enable()
    cid = fs.connect_app("immich")["client_id"]
    data = fs.config()
    data.pop("app_names")
    fs._save(data)
    client = apps["pid"].clients[cid]
    original = client["callbackURLs"]
    client["callbackURLs"] = callbacks
    app_access_store.share("immich-server", "everyone", {}, False, None)
    fs.reconcile()
    assert fs.status()["sync_pending"] and fs.app_name("immich") == ""
    assert _members(apps) == [data["users"]["u2"]]
    client["callbackURLs"] = list(reversed(original))
    fs.reconcile()
    assert fs.app_name("immich") == "immich-server"
    assert data["users"]["u1"] in _members(apps)


def test_legacy_immich_client_waits_for_one_confirmed_server(apps):
    from backend.services import app_access_store

    fs.enable()
    cid = fs.connect_app("immich")["client_id"]
    data = fs.config()
    data.pop("app_names")
    fs._save(data)
    app_access_store.share("immich-server", "everyone", {}, False, None)
    servers = apps["docker"]["servers"]
    servers.append({**servers[0], "Names": ["/other"]})
    fs.reconcile()
    assert fs.status()["sync_pending"] and fs.app_name("immich") == ""
    assert _members(apps) == [data["users"]["u2"]]
    with pytest.raises(fs.SignInError):
        fs.connect_app("immich")
    assert cid in apps["pid"].clients
    servers[-1]["Ports"] = [{"PrivatePort": 80, "PublicPort": 32283, "Type": "tcp"}]
    fs.reconcile()
    assert fs.status()["sync_pending"] and _members(apps) == [data["users"]["u2"]]
    servers.pop()
    web = apps["serve"].pop("Web")
    fs.reconcile()
    assert fs.status()["sync_pending"] and _members(apps) == [data["users"]["u2"]]
    apps["serve"]["Web"] = web
    fs.reconcile()
    assert fs.app_name("immich") == "immich-server"
    assert data["users"]["u1"] in _members(apps)


def test_shared_client_stays_with_the_install_that_owns_its_callback(apps, monkeypatch):
    from backend.services import app_access, app_access_store

    rows = app_access._containers()
    home = {"name": "nextcloud-home", "url": f"https://{NAME}:18111/"}
    other = {"name": "nextcloud", "url": f"https://{NAME}:18080/"}
    addresses = [home]
    monkeypatch.setattr(fs, "_remote", lambda: {**REMOTE, "addresses": {"apps": addresses}})
    rows.append({"name": home["name"]})
    fs.enable()
    cid = fs.connect_app("nextcloud")["client_id"]
    assert apps["pid"].clients[cid]["launchURL"] == home["url"]
    admin = fs.config()["users"]["u2"]
    assert _members(apps, "nextcloud") == [admin]

    rows.insert(0, {"name": other["name"]})
    addresses.insert(0, other)
    app_access_store.share("nextcloud", {"mode": "some", "people": ["u1"]}, {}, False, None)
    fs.reconcile()
    assert _members(apps, "nextcloud") == [admin]
    assert fs.follow_shared_app("nextcloud") == []
    assert fs.installed_apps()["nextcloud"] == home["url"]
    assert fs.app_name("nextcloud") == home["name"]
    app_access_store.share("nextcloud-home", {"mode": "some", "people": ["u1"]}, {}, False, None)
    assert fs.app_pending(home["name"]) and not fs.app_pending(other["name"])
    fs.sync()
    assert _members(apps, "nextcloud") == sorted([admin, fs.config()["users"]["u1"]])

    rows.pop()
    addresses.remove(home)
    app_access_store.share("nextcloud-home", {"mode": "admins"}, {}, False, None)
    fs.reconcile()
    assert _members(apps, "nextcloud") == [admin]
    with pytest.raises(fs.SignInError):
        fs.connect_app("nextcloud")
    assert cid in apps["pid"].clients
    fs.disconnect_app("nextcloud")
    assert fs.connect_app("nextcloud")["client_id"] != cid


def test_no_automatic_choice_between_two_installs_of_a_preset(apps, monkeypatch):
    from backend.services import app_access, app_access_store

    installs = [{"name": f"nextcloud-{n}", "url": f"https://{NAME}:1808{n}/"} for n in (1, 2)]
    app_access._containers().extend(installs)
    monkeypatch.setattr(fs, "_remote", lambda: {**REMOTE, "addresses": {"apps": installs}})
    fs.enable()
    with pytest.raises(fs.SignInError):
        fs.connect_app("nextcloud")
    assert not apps["pid"].clients
    # Older clients have no stored app name. Never import either install's grants by guessing.
    other = installs.pop()
    fs.connect_app("nextcloud")
    data = fs.config()
    data.pop("app_names", None)
    fs._save(data)
    installs.append(other)
    app_access_store.share("nextcloud-1", {"mode": "some", "people": ["u1"]}, {}, False, None)
    fs.reconcile()
    assert data["users"]["u1"] not in _members(apps, "nextcloud")
    assert fs.status()["sync_pending"]

    # A single URL still has to agree with the client's original launch address.
    original = installs.pop(0)
    fs.reconcile()
    assert fs.status()["sync_pending"] and fs.app_name("nextcloud") == ""
    installs[:] = [original]
    fs.reconcile()
    assert not fs.status()["sync_pending"]
    assert fs.config()["app_names"]["nextcloud"] == original["name"]
    assert data["users"]["u1"] in _members(apps, "nextcloud")


def test_pending_revocation_cannot_share_its_group_with_another_install(apps, monkeypatch):
    fs.enable()
    cid = fs.connect_app("nextcloud")["client_id"]

    def offline(*a, **kw):
        raise urllib.error.URLError("offline")

    with monkeypatch.context() as m:
        m.setattr(fs, "_open", offline)
        fs.disconnect_app("nextcloud")
    other = {"name": "nextcloud-other", "url": f"https://{NAME}:18111/"}
    monkeypatch.setattr(fs, "_remote", lambda: {**REMOTE, "addresses": {"apps": [other]}})
    with pytest.raises(fs.SignInError):
        fs.connect_app("nextcloud")
    assert set(apps["pid"].clients) == {cid}
    fs.reconcile()
    assert fs.connect_app("nextcloud")["client_id"] != cid


def _stub_access_routes(monkeypatch):
    from backend.services import app_access, app_access_store

    monkeypatch.setattr(app_access, "view", lambda target, *a: {"name": target, "problems": []})

    def change(target, mode, who, *args):
        app_access_store.share(target, who, {}, False, None)
        return app_access.view(target)

    monkeypatch.setattr(app_access, "change", change)


def test_legacy_shared_client_binds_and_revokes_on_access_put_before_reconcile(client, auth_headers, apps, monkeypatch):
    from backend.services import app_access_store

    fs.enable()
    app_access_store.share("immich-server", "everyone", {}, False, None)
    fs.connect_app("immich")
    pids = fs.config()["users"]
    assert _members(apps) == sorted(pids.values())
    data = fs.config()
    data.pop("app_names", None)
    data.pop("synced_members", None)
    fs._save(data)
    _stub_access_routes(monkeypatch)

    before = client.get("/api/docker/apps/immich-server/access", headers=auth_headers)
    assert before.status_code == 200 and before.json()["pocket_id_pending"]
    assert [p["code"] for p in before.json()["problems"]] == ["pocket_id_pending"]
    unrelated = client.get("/api/docker/apps/other/access", headers=auth_headers)
    assert unrelated.status_code == 200 and not unrelated.json()["pocket_id_pending"]
    assert unrelated.json()["problems"] == []

    put = client.put(
        "/api/docker/apps/immich-server/access", headers=auth_headers, json={"mode": "home", "who": "admins"}
    )
    assert put.status_code == 200
    assert not put.json()["pocket_id_pending"] and put.json()["problems"] == []
    assert fs.config()["app_names"]["immich"] == "immich-server"
    assert _members(apps) == [pids["u2"]]


def test_legacy_shared_client_reports_pending_while_pocket_id_offline(client, auth_headers, apps, monkeypatch):
    from backend.services import app_access_store

    fs.enable()
    app_access_store.share("immich-server", "everyone", {}, False, None)
    fs.connect_app("immich")
    pids = fs.config()["users"]
    data = fs.config()
    data.pop("app_names", None)
    data.pop("synced_members", None)
    fs._save(data)
    _stub_access_routes(monkeypatch)

    def offline(*a, **kw):
        raise urllib.error.URLError("offline")

    with monkeypatch.context() as m:
        m.setattr(fs, "_open", offline)
        for reply in (
            client.get("/api/docker/apps/immich-server/access", headers=auth_headers),
            client.put(
                "/api/docker/apps/immich-server/access", headers=auth_headers, json={"mode": "home", "who": "admins"}
            ),
        ):
            assert reply.status_code == 200 and reply.json()["pocket_id_pending"]
            assert [p["code"] for p in reply.json()["problems"]] == ["pocket_id_pending"]
        assert not client.get("/api/docker/apps/other/access", headers=auth_headers).json()["pocket_id_pending"]

        fs.reconcile()
        fs.reconcile()
        assert "immich" not in fs.config().get("app_names", {})
        for reply in (
            client.get("/api/docker/apps/immich-server/access", headers=auth_headers),
            client.put(
                "/api/docker/apps/immich-server/access", headers=auth_headers, json={"mode": "home", "who": "admins"}
            ),
        ):
            assert reply.status_code == 200 and reply.json()["pocket_id_pending"]
            assert [p["code"] for p in reply.json()["problems"]] == ["pocket_id_pending"]

    fs.reconcile()
    assert _members(apps) == [pids["u2"]]
    after = client.get("/api/docker/apps/immich-server/access", headers=auth_headers)
    assert after.status_code == 200 and not after.json()["pocket_id_pending"] and after.json()["problems"] == []


def test_unconfirmed_legacy_shared_client_fails_closed_on_access_put_before_reconcile(
    client, auth_headers, apps, monkeypatch
):
    from backend.services import app_access, app_access_store

    fs.enable()
    app_access_store.share("immich-server", "everyone", {}, False, None)
    cid = fs.connect_app("immich")["client_id"]
    pids = fs.config()["users"]
    assert _members(apps) == sorted(pids.values())
    data = fs.config()
    data.pop("app_names", None)
    data.pop("synced_members", None)
    fs._save(data)
    apps["pid"].clients[cid]["callbackURLs"] = ["https://other.example/auth/login"]
    _stub_access_routes(monkeypatch)

    put = client.put(
        "/api/docker/apps/immich-server/access", headers=auth_headers, json={"mode": "home", "who": "everyone"}
    )
    assert put.status_code == 200
    assert _members(apps) == [pids["u2"]]
    assert "immich" not in fs.config().get("app_names", {})
    for reply in (put, client.get("/api/docker/apps/immich-server/access", headers=auth_headers)):
        assert reply.json()["pocket_id_pending"]
        assert [p["code"] for p in reply.json()["problems"]] == ["pocket_id_pending"]

    installs = [{"name": f"nextcloud-{n}", "url": f"https://{NAME}:1808{n}/"} for n in (1, 2)]
    app_access._containers().extend(installs)
    monkeypatch.setattr(fs, "_remote", lambda: {**REMOTE, "addresses": {"apps": installs}})
    second = installs.pop()
    app_access_store.share("nextcloud-1", {"mode": "some", "people": ["u1"]}, {}, False, None)
    fs.connect_app("nextcloud")
    assert _members(apps, "nextcloud") == sorted(pids.values())
    data = fs.config()
    data.get("app_names", {}).pop("nextcloud", None)
    data.get("synced_members", {}).pop("nextcloud", None)
    fs._save(data)
    installs.append(second)

    put_nc = client.put(
        "/api/docker/apps/nextcloud-1/access",
        headers=auth_headers,
        json={"mode": "home", "who": {"mode": "some", "people": ["u1"]}},
    )
    assert put_nc.status_code == 200
    assert _members(apps, "nextcloud") == [pids["u2"]]
    assert "nextcloud" not in fs.config().get("app_names", {})
    for reply in (
        put_nc,
        client.get("/api/docker/apps/nextcloud-1/access", headers=auth_headers),
        client.get("/api/docker/apps/nextcloud-2/access", headers=auth_headers),
    ):
        assert reply.json()["pocket_id_pending"]
        assert [p["code"] for p in reply.json()["problems"]] == ["pocket_id_pending"]
    assert not client.get("/api/docker/apps/other/access", headers=auth_headers).json()["pocket_id_pending"]


@pytest.mark.parametrize("legacy_mode", [fs.SHARED, fs.FAMILY])
def test_unnamed_pending_delete_flags_candidate_without_bleeding(client, auth_headers, apps, monkeypatch, legacy_mode):
    from backend.services import app_access

    fs.enable()
    cid = fs.connect_app("immich")["client_id"]
    data = fs.config()
    data.pop("app_names", None)
    data["modes"]["immich"] = legacy_mode
    fs._save(data)
    _stub_access_routes(monkeypatch)

    def offline(*a, **kw):
        raise urllib.error.URLError("offline")

    with monkeypatch.context() as m:
        m.setattr(fs, "_open", offline)
        fs.disconnect_app("immich")
        assert fs.config()["pending_names"][cid] == ""
        assert fs.app_pending("immich-server")
        reply = client.get("/api/docker/apps/immich-server/access", headers=auth_headers)
        assert reply.status_code == 200 and reply.json()["pocket_id_pending"]
        assert [p["code"] for p in reply.json()["problems"]] == ["pocket_id_pending"]
        for unrelated in ("nextcloud", "other", "kiboto-id", ""):
            assert not fs.app_pending(unrelated)

        apps["docker"]["servers"][0]["Names"] = ["/photos"]
        assert fs.app_pending("photos")
        apps["docker"]["servers"].clear()
        app_access._containers().append(
            {"name": "photos-stopped", "stack": "pictures", "image": "ghcr.io/immich-app/immich-server:release"}
        )
        app_access._containers().append({"name": "web", "stack": "immich", "primary_port": 32283})
        assert fs.app_pending("photos-stopped") and fs.app_pending("web")

    fs.reconcile()
    assert not fs.app_pending("immich-server")
    assert not client.get("/api/docker/apps/immich-server/access", headers=auth_headers).json()["pocket_id_pending"]


def test_bound_pending_delete_stays_isolated_to_its_container(apps, monkeypatch):
    home = {"name": "nextcloud-home", "url": f"https://{NAME}:18111/"}
    monkeypatch.setattr(fs, "_remote", lambda: {**REMOTE, "addresses": {"apps": [home]}})
    fs.enable()
    fs.connect_app("nextcloud")

    def offline(*a, **kw):
        raise urllib.error.URLError("offline")

    with monkeypatch.context() as m:
        m.setattr(fs, "_open", offline)
        fs.disconnect_app("nextcloud")
        assert fs.app_pending("nextcloud-home")
        assert not fs.app_pending("nextcloud-other")
        assert not fs.app_pending("immich-server")
