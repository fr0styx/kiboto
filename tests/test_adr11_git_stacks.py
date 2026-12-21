"""ADR 0011: apps whose Compose file follows a Git repository (tell + Apply, apply by itself when
safe and healthy, a webhook from the home network only, the token sealed)."""

import ipaddress
import json
import os
import types

import pytest

from backend.errors import SaidError
from backend.services import docker_stacks, git_source, git_stacks

OLD = "services:\n  web:\n    image: nginx:1.26\n"
NEW = "services:\n  web:\n    image: nginx:1.27\n"


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _got(commit, compose=NEW, also=None):
    return {"commit": commit, "message": f"msg {commit}", "when": 1, "compose": compose, "also": also or {}}


@pytest.fixture
def repo(monkeypatch, tmp_path):
    """A fake repository and a fake app: what the server names, what a fetch returns, and what
    the app's details, preview and apply do."""
    state = {"remote": "r1", "got": _got("c1"), "fetches": 0, "details_reads": 0, "applied": [], "ok": True}
    state["details"] = {
        "location_type": "host_fs",
        "working_dir": str(tmp_path / "shop"),
        "compose_yaml": OLD,
        "containers": [{"id": "abc", "name": "shop-web-1"}],
    }
    os.makedirs(state["details"]["working_dir"])

    def fetch(url, ref, auth, path, also, work, private_ok=False):
        state["fetches"] += 1
        state["auth"] = auth
        state["private_ok"] = private_ok
        return dict(state["got"])

    def details(app):
        state["details_reads"] += 1
        return state["details"]

    def start(app, compose, env, elevated_ok, owner=None, reauth=None, on_done=None, **_kw):
        state["applied"].append(compose)
        res = {"ok": state["ok"], "error": "" if state["ok"] else "web stopped (exit code 1)."}
        if on_done:
            on_done(res)
        return {"status": "started", "job": "job:1", "steps": []}

    monkeypatch.setattr(git_source, "remote_ref", lambda url, ref, auth, private_ok=False: state["remote"])
    monkeypatch.setattr(git_source, "fetch", fetch)
    monkeypatch.setattr(git_source, "_ips", lambda host: [ipaddress.ip_address("140.82.112.3")])
    monkeypatch.setattr(docker_stacks, "get_stack_details", details)
    monkeypatch.setattr(
        docker_stacks,
        "preview_stack_apply",
        lambda app, compose, env: {
            "steps": [{"service": "web", "action": "replace", "why": ["image"]}],
            "elevated": [],
        },
    )
    monkeypatch.setattr(docker_stacks, "start_stack_apply", start)
    monkeypatch.setattr("backend.hardware.docker_stats.is_kiboto_itself", lambda cid, name="": False)
    monkeypatch.setattr("backend.state.add_event", lambda *a, **k: None)
    return state


def _connect(**over):
    body = {"url": "https://example.org/me/apps", "path": "shop/compose.yaml", "token": "Dummy-Other-77", **over}
    return git_stacks.connect("shop", body)


# ---------------------------------------------------------------- addresses and paths


@pytest.mark.parametrize(
    "url,key",
    [
        ("git@github.com:me/apps.git", "git_no_ssh"),
        ("ssh://git@host/apps", "git_no_ssh"),
        ("ftp://example.org/apps", "git_url_https"),
        ("https://me:secret@example.org/apps", "git_url_plain"),
        ("https://example.org/apps?x=1", "git_url_plain"),
        ("http://example.org/apps", "git_url_https"),
    ],
)
def test_addresses_that_are_refused(monkeypatch, url, key):
    monkeypatch.setattr(git_source, "_ips", lambda host: [ipaddress.ip_address("140.82.112.3")])
    with pytest.raises(SaidError) as e:
        git_source.check_url(url, False)
    assert e.value.text["msg_key"] == f"srv.{key}"


def test_home_network_needs_a_yes_and_this_machine_never(monkeypatch):
    monkeypatch.setattr(git_source, "_ips", lambda host: [ipaddress.ip_address("192.168.1.20")])
    with pytest.raises(git_source.PrivateAddress):
        git_source.check_url("http://gitea.lan:3000/me/apps", False)
    assert git_source.check_url("http://gitea.lan:3000/me/apps", True) == "http://gitea.lan:3000/me/apps"
    for ip in ("127.0.0.1", "169.254.169.254"):
        monkeypatch.setattr(git_source, "_ips", lambda host, ip=ip: [ipaddress.ip_address(ip)])
        with pytest.raises(SaidError, match="this machine itself"):
            git_source.check_url("https://x.example/apps", True)


@pytest.mark.parametrize("path", ["../etc/passwd", "/abs.yml", "a/../b.yml", ".git/config", "a//b.yml", ""])
def test_paths_stay_in_the_repository(path):
    with pytest.raises(SaidError):
        git_source.compose_path(path)


def test_compose_path_needs_yaml_and_folders_may_end_in_a_slash():
    assert git_source.compose_path("./apps/shop/compose.yaml") == "apps/shop/compose.yaml"
    assert git_source.clean_path("config/", "folder") == "config"
    with pytest.raises(SaidError, match="yml or .yaml"):
        git_source.compose_path("apps/shop/README.md")


def test_the_server_names_a_branch_or_a_peeled_tag(monkeypatch):
    refs = {
        b"HEAD": b"aaa",
        b"refs/heads/main": b"aaa",
        b"refs/tags/v1": b"tagobj",
        b"refs/tags/v1^{}": b"bbb",
    }
    answer = {"refs": types.SimpleNamespace(refs=refs)}
    seen = {}

    def transport(url, **kw):
        seen.clear()
        seen.update(kw)
        return types.SimpleNamespace(get_refs=lambda path: answer["refs"]), "/r"

    fake = types.SimpleNamespace(get_transport_and_path=transport)
    monkeypatch.setattr(git_source, "_dulwich", lambda name: fake)
    assert git_source.remote_ref("https://x/r", "main", None) == "aaa"
    assert git_source.remote_ref("https://x/r", "v1", None) == "bbb"
    assert git_source.remote_ref("https://x/r", "", None) == "aaa"
    assert git_source.remote_ref("https://x/r", "nope", None) == ""
    answer["refs"] = refs  # an older dulwich answers with a dict
    git_source.remote_ref("https://x/r", "main", {"username": "", "token": "Dummy-Other-77"})
    assert seen["username"] == "git" and seen["password"] == "Dummy-Other-77"
    assert seen["pool_manager"].pool_classes_by_scheme["https"].ConnectionCls.__name__ == "Checked"


def test_without_dulwich_it_says_so(monkeypatch):
    monkeypatch.setattr(git_source, "available", lambda: False)
    with pytest.raises(SaidError) as e:
        git_source.remote_ref("https://x/r", "main", None)
    assert e.value.text["msg_key"] == "srv.git_not_here"


# ---------------------------------------------------------------- connect, look, apply


def test_connect_shows_the_file_and_plan_and_seals_the_token(repo):
    out = _connect()
    assert out["commit"] == "c1" and out["changed"] and out["plan"]["steps"][0]["action"] == "replace"
    assert "-    image: nginx:1.26" in out["diff"] and "+    image: nginx:1.27" in out["diff"]
    assert repo["applied"] == []  # nothing runs until Apply
    raw = _read(git_stacks.store_file())
    assert "Dummy-Other-77" not in raw and git_stacks.record("shop")["auth"]
    assert repo["auth"] == {"username": "", "token": "Dummy-Other-77"}  # unsealed only to talk to the server
    view = git_stacks.view("shop")
    assert view["has_token"] and "auth" not in view and view["pending"]["commit"] == "c1"
    assert view["poll"] == 0 and view["policy"] == "tell" and view["webhook"] is False  # all off by default


def test_a_look_that_finds_nothing_new_reads_no_pool_and_downloads_nothing(repo):
    _connect()
    git_stacks.apply("shop", "c1", False)
    reads, fetches = repo["details_reads"], repo["fetches"]
    out = git_stacks.check("shop")
    assert out == {"git": git_stacks.view("shop"), "changed": False, "commit": "c1"}
    assert repo["details_reads"] == reads and repo["fetches"] == fetches


def test_a_new_commit_is_shown_and_applied_only_as_seen(repo):
    _connect()
    git_stacks.apply("shop", "c1", False)
    repo["remote"], repo["got"] = "r2", _got("c2", NEW.replace("1.27", "1.28"))
    out = git_stacks.check("shop")
    assert out["changed"] and out["commit"] == "c2" and "+    image: nginx:1.28" in out["diff"]
    with pytest.raises(SaidError) as e:
        git_stacks.apply("shop", "c1", False)  # the person saw an older one
    assert e.value.text["msg_key"] == "srv.git_moved"
    git_stacks.apply("shop", "c2", False)
    rec = git_stacks.record("shop")
    assert rec["last_commit"] == "c2" and rec["pending"] is None and "1.28" in repo["applied"][-1]


def test_a_failed_apply_puts_the_extra_files_back(repo):
    folder = repo["details"]["working_dir"]
    os.makedirs(os.path.join(folder, "config"))
    with open(os.path.join(folder, "config", "app.conf"), "w") as f:
        f.write("old")
    repo["got"] = _got("c1", also={"config/app.conf": b"new", "config/extra.conf": b"x"})
    _connect(also=["config/"])
    repo["ok"] = False
    git_stacks.apply("shop", "c1", False)
    assert _read(os.path.join(folder, "config", "app.conf")) == "old"
    assert not os.path.exists(os.path.join(folder, "config", "extra.conf"))
    assert git_stacks.record("shop")["last_error"].startswith("web stopped")


def test_extra_files_never_go_through_a_link(repo, tmp_path):
    folder = repo["details"]["working_dir"]
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, os.path.join(folder, "config"))
    repo["got"] = _got("c1", also={"config/app.conf": b"new"})
    _connect(also=["config/"])
    with pytest.raises(SaidError, match="is a link"):
        git_stacks.apply("shop", "c1", False)
    assert not (outside / "app.conf").exists()


def test_dockhand_and_kiboto_itself_cannot_follow(repo, monkeypatch):
    repo["details"]["location_type"] = "dockhand"
    with pytest.raises(SaidError, match="Dockhand"):
        _connect()
    repo["details"]["location_type"] = "host_fs"
    monkeypatch.setattr("backend.hardware.docker_stats.is_kiboto_itself", lambda cid, name="": True)
    with pytest.raises(SaidError, match="Kiboto itself"):
        _connect()


def test_change_and_disconnect(repo):
    _connect()
    with pytest.raises(SaidError):
        git_stacks.change("shop", {"poll": 5})
    out = git_stacks.change("shop", {"poll": 60, "policy": "apply_safe", "webhook": True})
    assert out["git"]["poll"] == 60 and out["git"]["policy"] == "apply_safe" and out["hook_token"]
    assert out["hook_token"] not in _read(git_stacks.store_file())  # sealed
    assert git_stacks.hook_app(out["hook_token"]) == "shop" and git_stacks.hook_app("wrong") == ""
    assert "hook_token" not in git_stacks.change("shop", {"webhook": True})  # shown once
    git_stacks.change("shop", {"webhook": False})
    assert git_stacks.hook_app(out["hook_token"]) == ""
    git_stacks.disconnect("shop")
    assert not git_stacks.following("shop") and not os.path.exists(git_stacks.work_dir("shop"))


# ---------------------------------------------------------------- applying by itself


@pytest.mark.parametrize(
    "plan,new,why",
    [
        ({"steps": [{"service": "web", "action": "replace", "why": ["image x → y"]}], "elevated": []}, None, ""),
        ({"steps": [], "elevated": [{"service": "web", "reasons": ["privileged"]}]}, None, "machine itself"),
        ({"steps": [{"service": "db", "action": "remove"}], "elevated": []}, None, "removes a part"),
        ({"steps": [{"service": "web", "action": "replace", "why": ["folders"]}], "elevated": []}, None, "folders"),
        (
            {"steps": [{"service": "cache", "action": "new"}], "elevated": []},
            "services:\n  cache:\n    image: redis\n    volumes: ['./c:/data']\n",
            "adds a part with folders",
        ),
        ({"steps": [], "elevated": []}, "services: {}\n", "removes a volume"),
    ],
)
def test_what_may_be_applied_without_a_person(plan, new, why):
    old = OLD + "volumes:\n  data: {}\n"
    got = git_stacks.safe_to_apply(plan, old, old if new is None else new)
    assert (why in got) if why else got == ""


def test_tell_policy_tells_once_per_commit(repo, monkeypatch):
    told = []
    monkeypatch.setattr(git_stacks, "tell", lambda app, commit, message, why="": told.append((commit, why)))
    _connect()
    git_stacks.apply("shop", "c1", False)
    repo["remote"], repo["got"] = "r2", _got("c2")
    assert git_stacks.look_and_act("shop") == "told"
    reads = repo["details_reads"]
    assert git_stacks.look_and_act("shop") == "same"
    assert told == [("c2", "")]
    assert repo["details_reads"] == reads  # a commit still waiting is not planned again: no pool read


def test_apply_safe_applies_a_safe_change_and_tells_about_an_unsafe_one(repo, monkeypatch):
    told, applied = [], []
    monkeypatch.setattr(git_stacks, "tell", lambda app, commit, message, why="": told.append((commit, why)))
    monkeypatch.setattr(
        git_stacks, "apply_by_itself", lambda app, commit: applied.append(commit) or {"outcome": "applied"}
    )
    _connect(policy="apply_safe")
    git_stacks.apply("shop", "c1", False)
    repo["remote"], repo["got"] = "r2", _got("c2")
    assert git_stacks.look_and_act("shop") == "applied" and applied == ["c2"]
    monkeypatch.setattr(
        docker_stacks,
        "preview_stack_apply",
        lambda app, compose, env: {"steps": [], "elevated": [{"service": "web", "reasons": ["privileged"]}]},
    )
    repo["remote"], repo["got"] = "r3", _got("c3")
    assert git_stacks.look_and_act("shop") == "told" and told == [("c3", "it asks for access to the machine itself")]


def test_apply_by_itself_goes_back_when_the_app_does_not_hold_up(repo, monkeypatch):
    from backend.services import app_data_guard, safe_update

    calls = []
    monkeypatch.setattr(safe_update, "inspect", lambda cid: {"Id": cid})
    monkeypatch.setattr(app_data_guard, "guard_data", lambda app, inspects, stack="", **_kw: {"kind": "snapshot"})
    monkeypatch.setattr(app_data_guard, "restore_data", lambda guard, names: calls.append(("restore", names)) or True)
    monkeypatch.setattr(app_data_guard, "drop_guard", lambda guard: calls.append(("drop",)))
    monkeypatch.setattr(safe_update, "wait_healthy", lambda cid, progress=None: (False, "its own health check fails"))
    monkeypatch.setattr(safe_update, "tell_rolled_back", lambda app, why, log: calls.append(("told", why)))
    _connect(policy="apply_safe")
    git_stacks.apply("shop", "c1", False)
    repo["remote"], repo["got"] = "r2", _got("c2", NEW.replace("1.27", "1.28"))
    git_stacks.check("shop")
    out = git_stacks.apply_by_itself("shop", "c2", wait=lambda s: True)
    assert out["outcome"] == "rolled_back" and "health check" in out["reason"]
    assert "1.28" in repo["applied"][-2] and "1.27" in repo["applied"][-1]  # the commit before came back
    assert ("restore", ["shop-web-1"]) in calls and ("told", "shop-web-1: its own health check fails") in calls
    rec = git_stacks.record("shop")
    assert rec["last_commit"] == "c1" and rec["told"] == "c2"  # not applied by itself again


def test_apply_by_itself_keeps_a_healthy_change(repo, monkeypatch):
    from backend.services import app_data_guard, safe_update

    dropped = []
    monkeypatch.setattr(safe_update, "inspect", lambda cid: {"Id": cid})
    monkeypatch.setattr(app_data_guard, "guard_data", lambda app, inspects, stack="", **_kw: {"kind": "none"})
    monkeypatch.setattr(app_data_guard, "drop_guard", lambda guard: dropped.append(guard))
    monkeypatch.setattr(safe_update, "wait_healthy", lambda cid, progress=None: (True, ""))
    _connect(policy="apply_safe")
    out = git_stacks.apply_by_itself("shop", "c1", wait=lambda s: True)
    assert out == {"ok": True, "outcome": "applied"} and dropped and git_stacks.record("shop")["last_commit"] == "c1"


def test_polling_only_looks_at_apps_that_are_due(repo, monkeypatch):
    looked = []
    monkeypatch.setattr(git_stacks, "look_and_act", lambda app: looked.append(app) or "same")
    _connect()
    assert git_stacks.poll_once() == {}  # polling is off by default
    git_stacks.change("shop", {"poll": 15})
    rec = git_stacks.record("shop")
    assert git_stacks.poll_once(rec["last_check"] + 60) == {}
    assert git_stacks.poll_once(rec["last_check"] + 15 * 60) == {"shop": "same"}


def test_the_webhook_looks_at_most_every_thirty_seconds(monkeypatch):
    ran = []
    git_stacks._LAST_HOOK.clear()
    assert git_stacks.hook("shop", run=lambda fn, app: ran.append(app))
    assert not git_stacks.hook("shop", run=lambda fn, app: ran.append(app))
    assert ran == ["shop"]


# ---------------------------------------------------------------- routes


def _req(peer, headers=None):
    return types.SimpleNamespace(client=types.SimpleNamespace(host=peer), headers=headers or {})


@pytest.mark.parametrize(
    "peer,headers,ok",
    [
        ("192.168.1.30", {}, True),
        ("10.0.0.5", {}, True),
        ("100.101.102.103", {}, True),  # the tailnet
        ("172.17.0.2", {}, True),  # a Gitea app on the same machine
        ("8.8.8.8", {}, False),
        ("127.0.0.1", {"cf-ray": "x"}, False),  # a tunnel
        ("127.0.0.1", {"tailscale-funnel-request": "?1"}, False),
        ("192.168.1.30", {"x-forwarded-for": "8.8.8.8"}, False),  # forwarded by someone not trusted
        ("testclient", {}, False),
    ],
)
def test_the_webhook_answers_the_home_network_only(peer, headers, ok, monkeypatch):
    from backend.api import app_git

    monkeypatch.setattr(app_git, "is_ip_in_trusted_proxies", lambda ip: False)
    assert app_git.from_home(_req(peer, headers)) is ok


def test_the_webhook_route_needs_no_session_and_a_known_secret(client, monkeypatch):
    from backend.api import app_git
    from backend.auth import is_public_path

    assert is_public_path("/api/v1/docker/git-hook/abc") and is_public_path("/api/docker/git-hook/abc")
    monkeypatch.setattr(app_git, "from_home", lambda request: True)
    monkeypatch.setattr(git_stacks, "hook_app", lambda token: "shop" if token == "known-one" else "")
    monkeypatch.setattr(git_stacks, "hook", lambda app: True)
    assert client.post("/api/v1/docker/git-hook/unknown").status_code == 404
    r = client.post("/api/v1/docker/git-hook/known-one")
    assert r.status_code == 202 and r.json() == {"ok": True, "looking": True}
    monkeypatch.setattr(app_git, "from_home", lambda request: False)
    assert client.post("/api/v1/docker/git-hook/known-one").status_code == 403


def test_routes(client, auth_headers, repo):
    base = "/api/docker/apps/shop/git"
    assert client.get(base, headers=auth_headers).json()["git"] is None
    r = client.post(base, json={"url": "https://example.org/me/apps", "path": "compose.yaml"}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["commit"] == "c1"
    r = client.post(f"{base}/apply", json={"commit": "c1-old-one"}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "git_moved"
    r = client.post(f"{base}/apply", json={"commit": "c1"}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["job"] == "job:1" and r.json()["commit"] == "c1"
    assert client.post(f"{base}/check", headers=auth_headers).json()["changed"] is False
    r = client.put(base, json={"webhook": True}, headers=auth_headers)
    assert r.json()["hook_path"].startswith("/api/v1/docker/git-hook/")
    assert client.delete(base, headers=auth_headers).json() == {"ok": True}
    assert client.delete(base, headers=auth_headers).status_code == 404


def test_a_private_address_is_asked_about(client, auth_headers, repo, monkeypatch):
    monkeypatch.setattr(git_source, "_ips", lambda host: [ipaddress.ip_address("192.168.1.20")])
    body = {"url": "https://gitea.lan/me/apps"}
    r = client.post("/api/docker/apps/shop/git", json=body, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "git_url_private"
    r = client.post("/api/docker/apps/shop/git", json={**body, "private_ok": True}, headers=auth_headers)
    assert r.status_code == 200 and repo["private_ok"] is True  # and each connection may stay on it


def test_the_editor_keeps_a_followed_file(repo):
    from backend.api.docker import StackSaveRequest, _git_keeps_file

    req = StackSaveRequest(compose_yaml="services: {evil: {image: x}}", env_content="A=1")
    _git_keeps_file("shop", req)
    assert req.compose_yaml == "services: {evil: {image: x}}"  # not following: as sent
    _connect()
    _git_keeps_file("shop", req)
    assert req.compose_yaml == OLD and req.env_content == "A=1"  # following: the .env only


# ---------------------------------------------------------------- with the real dulwich (CI has it)


def test_reading_a_real_repository(tmp_path, monkeypatch):
    pytest.importorskip("dulwich")
    monkeypatch.setenv("LOGNAME", "tester")  # the set-up clone below signs its ref log too
    from dulwich import porcelain
    from dulwich.repo import Repo

    src = tmp_path / "src"
    src.mkdir()
    Repo.init(str(src))
    (src / "apps" / "shop" / "config").mkdir(parents=True)
    (src / "apps" / "shop" / "compose.yaml").write_text(NEW)
    (src / "apps" / "shop" / "config" / "app.conf").write_text("x=1\n")
    (src / "apps" / "shop" / ".env.example").write_text("TZ=UTC\n")
    os.symlink("/etc/passwd", src / "apps" / "shop" / "config" / "link")
    porcelain.add(str(src), paths=[str(p) for p in (src / "apps").rglob("*")])
    porcelain.commit(str(src), message=b"first version", author=b"A <a@example.org>", committer=b"A <a@example.org>")
    bare = tmp_path / "bare"
    porcelain.clone(str(src), str(bare), bare=True, checkout=False).close()  # a local copy: no depth
    got = git_source.read(str(bare), "apps/shop/compose.yaml", ["config"])
    assert got["compose"] == NEW and got["message"] == "first version" and len(got["commit"]) == 40
    assert got["also"] == {"config/app.conf": b"x=1\n"}  # the link is left out
    assert got["env_example"] == "TZ=UTC\n"
    with pytest.raises(SaidError, match="not a plain file"):
        git_source.read(str(bare), "apps/shop/config/link", [])
    json.dumps({k: v for k, v in got.items() if k != "also"})


def test_a_copy_needs_no_user_name_and_finds_a_branch_or_a_tag(tmp_path, monkeypatch):
    """A container run as a bare numeric user has no name; the copy signs its ref changes with its own."""
    pytest.importorskip("dulwich")
    from dulwich import porcelain
    from dulwich.repo import Repo

    src = tmp_path / "src"
    src.mkdir()
    Repo.init(str(src))
    (src / "compose.yaml").write_text(NEW)
    porcelain.add(str(src), paths=[str(src / "compose.yaml")])
    who = b"A <a@example.org>"
    first = porcelain.commit(str(src), message=b"first version", author=who, committer=who)
    porcelain.tag_create(str(src), b"v1", author=who, message=b"one", annotated=True)
    for name in ("LOGNAME", "USER", "LNAME", "USERNAME"):
        monkeypatch.delenv(name, raising=False)
    for i, ref in enumerate(["", "master", "v1"]):
        into = tmp_path / f"copy{i}"
        git_source._clone(str(src), ref, None, str(into))
        assert git_source.read(str(into), "compose.yaml", [])["commit"] == first.decode()
    with pytest.raises(SaidError, match="could not be read"):
        git_source._clone(str(src), "no-such-branch", None, str(tmp_path / "copy9"))
