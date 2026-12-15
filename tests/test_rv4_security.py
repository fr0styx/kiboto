"""Security re-audit of 4 Dec: people's own cloud accounts kept by account id and removed with the
account (SE-1), cloud sign-ins kept per person (SE-3), "home network only" checks that do not
trust tunnels and proxies (SE-4), own cloud accounts kept away from this machine (SE-5), the face
model in a process of its own (SE-9) and Git fetches checked on every connection (SE-10)."""

import asyncio
import http.server
import json
import os
import pathlib
import sys
import threading
import time
import types

import pytest
from fastapi import HTTPException

import backend.config as config
from backend.auth import AuthenticatedPrincipal
from backend.services import console_shares, remote_meta, remote_mounts

# --- SE-1: own cloud accounts by account id ---------------------------------------------------------


@pytest.fixture()
def clouds(tmp_path, monkeypatch):
    """rclone's settings and cache in a folder of the test's own; accounts from a small table."""
    data = tmp_path / "data"
    (data / "rclone").mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(config, "REMOTES_PATH", str(tmp_path / "remotes"))
    monkeypatch.setattr(config, "RCLONE_CONFIG_FILE", str(data / "rclone" / "rclone.conf"))
    monkeypatch.setattr(config, "RCLONE_CACHE_DIR", str(data / "rclone" / "vfs_cache"))
    accounts = {"anna": "id-anna-1", "ben": "id-ben-1"}
    monkeypatch.setattr(remote_meta, "_accounts", lambda: dict(accounts))
    monkeypatch.setattr(remote_meta, "account_id", lambda owner: accounts.get(remote_meta.check_user(owner), ""))
    return types.SimpleNamespace(people=data / "rclone" / "people", cache=data / "rclone" / "vfs_cache", ids=accounts)


def _conf(path, name="gdrive", kind="drive"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"[{name}]\ntype = {kind}\ntoken = T\n")


def test_own_settings_are_named_by_account_id_and_a_new_account_with_the_name_finds_none(clouds):
    _conf(clouds.people / "id-anna-1.conf")
    assert remote_meta.person_conf("Anna") == str(clouds.people / "id-anna-1.conf")
    assert remote_meta.person_cache("anna") == str(clouds.cache / "people" / "id-anna-1")
    assert remote_meta.person_remotes("anna") == {"gdrive": "drive"}
    clouds.ids["anna"] = "id-anna-2"  # Anna's account deleted, a new one called anna made
    assert remote_meta.person_remotes("anna") == {}
    assert remote_meta.grants("anna", "share_user") == []
    del clouds.ids["anna"]
    with pytest.raises(ValueError):
        remote_meta.person_conf("anna")
    assert remote_meta.person_remotes("anna") == {}


def test_files_named_by_username_move_to_the_id_once_and_leftovers_go(clouds):
    _conf(clouds.people / "anna.conf")
    _conf(clouds.people / "gone.conf")  # an account deleted before this version
    (clouds.cache / "people" / "anna").mkdir(parents=True)
    (clouds.cache / "people" / "gone").mkdir(parents=True)
    _conf(clouds.people / "id-ben-1.conf", "box", "box")
    assert remote_meta.person_remotes("anna") == {"gdrive": "drive"}
    assert sorted(os.listdir(clouds.people)) == ["id-anna-1.conf", "id-ben-1.conf"]
    assert sorted(os.listdir(clouds.cache / "people")) == ["id-anna-1"]
    assert remote_meta.person_remotes("ben") == {"box": "box"}


def test_nothing_is_moved_or_deleted_while_no_account_can_be_read(clouds, monkeypatch):
    import sqlite3

    _conf(clouds.people / "anna.conf")

    def broken():
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(remote_meta, "_accounts", broken)
    remote_meta.person_remotes("anna")
    assert os.listdir(clouds.people) == ["anna.conf"]
    monkeypatch.setattr(remote_meta, "_accounts", lambda: {})  # no account at all: nothing goes either
    remote_meta.person_remotes("anna")
    assert os.listdir(clouds.people) == ["anna.conf"]
    monkeypatch.setattr(remote_meta, "_accounts", lambda: dict(clouds.ids))
    remote_meta.person_remotes("anna")  # tried again, and moved
    assert os.listdir(clouds.people) == ["id-anna-1.conf"]


def test_a_deleted_account_leaves_no_settings_cache_or_name_on_the_lists(clouds):
    _conf(clouds.people / "id-anna-1.conf")
    _conf(clouds.people / "anna.conf")
    (clouds.cache / "people" / "id-anna-1").mkdir(parents=True)

    def setup(d):
        d["kids_allowed"] = ["anna", "ben"]
        d["remotes"]["family"] = {
            "access": {"users": {"anna": "write", "ben": "read"}, "groups": {}, "default": "none"}
        }
        d["servers"]["nas2"] = {"kind": "nfs", "access": {"users": {"Anna": "read"}}}

    remote_meta.change(setup)
    remote_meta.forget_person("anna", "id-anna-1")
    assert os.listdir(clouds.people) == []
    assert not (clouds.cache / "people" / "id-anna-1").exists()
    data = remote_meta.load()
    assert data["kids_allowed"] == ["ben"]
    assert data["remotes"]["family"]["access"]["users"] == {"ben": "read"}
    assert data["servers"]["nas2"]["access"]["users"] == {}


def test_engines_are_kept_by_account_id_and_dropped_with_the_account(clouds):
    from backend.services import rclone_engine

    first = rclone_engine.person_engine("anna")
    assert first.config_file.endswith("id-anna-1.conf") and first.cache_dir.endswith(
        os.path.join("people", "id-anna-1")
    )
    assert rclone_engine.person_engine("anna") is first
    clouds.ids["anna"] = "id-anna-2"
    second = rclone_engine.person_engine("anna")
    assert second is not first and second.config_file.endswith("id-anna-2.conf")
    rclone_engine.drop_person_engine("anna")
    assert not [k for k in rclone_engine._PERSON_ENGINES if k.startswith("anna/")]
    assert rclone_engine.person_engine("ben", "id-ben-1").config_file.endswith("id-ben-1.conf")
    rclone_engine.drop_person_engine("ben")


def test_unknown_owners_have_no_settings_and_no_rclone_address(clouds):
    from backend.services import remote_guard

    path = os.path.join(remote_meta.remotes_root(), "people", "nobody", "gdrive", "a.txt")
    assert remote_guard.settings_of("nobody", "gdrive") == {}
    assert remote_guard.rclone_spec(path) is None
    _conf(clouds.people / "id-anna-1.conf")
    spec = remote_guard.rclone_spec(os.path.join(remote_meta.remotes_root(), "people", "anna", "gdrive", "a.txt"))
    assert spec == ("gdrive:a.txt", str(clouds.people / "id-anna-1.conf"))


def test_letting_go_of_a_person_unmounts_each_own_account_and_carries_on_when_busy(clouds, monkeypatch):
    _conf(clouds.people / "id-anna-1.conf")
    (clouds.people / "id-anna-1.conf").write_text("[gdrive]\ntype = drive\n[box]\ntype = box\n")
    tried = []

    class Engine:
        def unmount_remote(self, name):
            tried.append(name)
            if name == "box":
                raise RuntimeError("busy")
            return {"status": "unmounted"}

    monkeypatch.setattr(remote_mounts, "engine_for", lambda owner: Engine())
    remote_mounts._opened[("anna", "gdrive")] = time.monotonic()
    assert remote_mounts.let_go_of_person("anna") == ["box"]
    assert sorted(tried) == ["box", "gdrive"] and ("anna", "gdrive") not in remote_mounts._opened


def test_deleting_an_account_and_making_one_with_its_name_finds_no_cloud_accounts(
    client, auth_headers, tmp_path, monkeypatch
):
    """The whole path: a person's own Google Drive, their account deleted, a new account with the
    same name: no account listed, no settings file, nothing mounted for them."""
    import secrets

    from backend.api import remotes as remotes_api
    from backend.users_db import create_user, get_user_by_username

    data = tmp_path / "rc"
    monkeypatch.setattr(config, "RCLONE_CONFIG_FILE", str(data / "rclone.conf"))
    monkeypatch.setattr(config, "RCLONE_CACHE_DIR", str(data / "vfs_cache"))
    monkeypatch.setattr(config, "REMOTES_PATH", str(tmp_path / "remotes"))
    unmounted = []
    monkeypatch.setattr(
        remote_mounts,
        "engine_for",
        lambda owner: types.SimpleNamespace(
            unmount_remote=lambda name: unmounted.append((owner, name)) or {"status": "unmounted"}
        ),
    )
    name = f"se1_{secrets.token_hex(3)}"
    create_user(name, "Anna", "GoodPass123!")
    old = get_user_by_username(name)
    conf = remote_meta.person_conf(name)
    assert conf.endswith(f"{old['id']}.conf")
    _conf(pathlib.Path(conf))
    os.makedirs(remote_meta.person_cache(name))
    remote_meta.change(lambda d: d.update(kids_allowed=[name]))
    remotes_api._ACTIVE_OAUTH_SESSIONS["zos_se1"] = {"owner": name, "token": "T", "started_at": time.time()}
    assert remote_meta.person_remotes(name) == {"gdrive": "drive"}

    r = client.delete(f"/api/users/{old['id']}", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert unmounted == [(name, "gdrive")]
    assert not os.path.exists(conf) and os.listdir(data / "vfs_cache" / "people") == []
    assert name not in remote_meta.load()["kids_allowed"] and "zos_se1" not in remotes_api._ACTIVE_OAUTH_SESSIONS

    create_user(name, "Someone else", "GoodPass123!")
    assert get_user_by_username(name)["id"] != old["id"]
    assert remote_meta.person_remotes(name) == {}
    assert remote_meta.grants(name, "share_user") == []


# --- SE-3: cloud sign-ins per person ----------------------------------------------------------------


class Proc:
    def __init__(self, running=True):
        self.running, self.killed = running, False

    def poll(self):
        return None if self.running and not self.killed else 0

    def kill(self):
        self.killed = True


@pytest.fixture()
def sign_ins(monkeypatch):
    from backend.api import remotes as remotes_api

    remotes_api._ACTIVE_OAUTH_SESSIONS.clear()
    killed_all = []
    monkeypatch.setattr(remotes_api.subprocess, "run", lambda cmd, **kw: killed_all.append(cmd))

    async def no_wait(s):
        return None

    monkeypatch.setattr(remotes_api.asyncio, "sleep", no_wait)
    started = []

    async def fake_start(req, owner):
        proc = Proc()
        remotes_api._ACTIVE_OAUTH_SESSIONS[f"zos_{len(started)}"] = {
            "proc": proc,
            "started_at": time.time(),
            **({"owner": owner} if owner else {}),
        }
        started.append(owner)
        return {"session_id": f"zos_{len(started) - 1}"}

    real = remotes_api._start_session

    async def start(req, owner, admin=None):
        await remotes_api._free_auth_port(owner, not owner if admin is None else admin)
        return await fake_start(req, owner)

    monkeypatch.setattr(remotes_api, "_start_session", start)
    yield types.SimpleNamespace(api=remotes_api, killed_all=killed_all, started=started, real=real)
    remotes_api._ACTIVE_OAUTH_SESSIONS.clear()


def _start(api, owner):
    return asyncio.run(api.start_session_for(api.OAuthStartRequest(provider_type="drive"), owner))


def test_a_second_persons_sign_in_waits_and_never_ends_the_first(sign_ins):
    api = sign_ins.api
    _start(api, "alex")
    alex = api._ACTIVE_OAUTH_SESSIONS["zos_0"]
    with pytest.raises(HTTPException) as e:
        _start(api, "bea")
    assert e.value.status_code == 409 and "Another cloud sign-in" in e.value.detail
    assert not alex["proc"].killed and "zos_0" in api._ACTIVE_OAUTH_SESSIONS
    assert "minute" in e.value.detail and int(e.value.headers["Retry-After"]) > 0  # how long until it is free
    assert sign_ins.started == ["alex"] and len(sign_ins.killed_all) == 1  # only before alex's, when none ran


def test_starting_again_ends_only_ones_own_earlier_sign_in(sign_ins):
    api = sign_ins.api
    _start(api, "alex")
    first = api._ACTIVE_OAUTH_SESSIONS["zos_0"]["proc"]
    _start(api, "alex")
    assert first.killed and "zos_0" not in api._ACTIVE_OAUTH_SESSIONS and "zos_1" in api._ACTIVE_OAUTH_SESSIONS


def test_a_finished_sign_in_waiting_for_its_save_survives_anothers_start(sign_ins):
    api = sign_ins.api
    api._ACTIVE_OAUTH_SESSIONS["zos_done"] = {
        "proc": Proc(running=False),
        "owner": "alex",
        "token": "T",
        "completed": True,
        "started_at": time.time(),
    }
    _start(api, "bea")
    assert api._ACTIVE_OAUTH_SESSIONS["zos_done"]["token"] == "T" and sign_ins.started == ["bea"]
    assert sign_ins.killed_all == [["pkill", "-9", "-f", "rclone authorize"]]  # nothing of Kiboto's ran


def test_sign_ins_end_after_ten_minutes_and_with_their_account(sign_ins):
    api = sign_ins.api
    old = Proc()
    api._ACTIVE_OAUTH_SESSIONS["zos_old"] = {"proc": old, "owner": "alex", "started_at": time.time() - 3600}
    api._ACTIVE_OAUTH_SESSIONS["zos_bea"] = {"proc": Proc(), "owner": "bea", "started_at": time.time()}
    api._cleanup_old_oauth_sessions()
    assert old.killed and list(api._ACTIVE_OAUTH_SESSIONS) == ["zos_bea"]
    api.drop_sign_ins_of("Bea")
    assert api._ACTIVE_OAUTH_SESSIONS == {}


def test_one_start_at_a_time(sign_ins):
    api = sign_ins.api
    assert api._STARTING.acquire(blocking=False)
    try:
        with pytest.raises(HTTPException) as e:
            _start(api, "alex")
        assert e.value.status_code == 409
    finally:
        api._STARTING.release()


def test_own_sign_ins_carry_their_owner_and_are_rate_limited(sign_ins, monkeypatch):
    from backend.api import cloud_folders as api

    monkeypatch.setattr(remote_meta, "may_connect_own", lambda user, role: True)
    who = AuthenticatedPrincipal(username="Alex", role_id="share_user", scopes=["shares:user_write"])
    res = asyncio.run(api.oauth_start(api.CloudOAuthStart(provider_type="drive"), who))
    assert sign_ins.api._ACTIVE_OAUTH_SESSIONS[res["session_id"]]["owner"] == "alex"
    route = next(r for r in api.router.routes if getattr(r, "path", "") == "/cloud/mine/oauth/start")
    limits = [getattr(d.call, "rate_limit", None) for d in route.dependant.dependencies]
    assert (6, 600) in limits


# --- SE-4: home network only, not through a tunnel or a proxy --------------------------------------


@pytest.mark.parametrize(
    "ip,headers,peer,home",
    [
        ("192.168.1.5", {}, "192.168.1.5", True),
        ("172.18.0.4", {"cf-ray": "8abc-AMS"}, "172.18.0.4", False),  # cloudflared in a container
        ("172.18.0.4", {"cf-connecting-ip": "203.0.113.9"}, "172.18.0.4", False),
        ("172.18.0.4", {"x-forwarded-for": "203.0.113.9"}, "172.18.0.4", False),  # a proxy we do not trust
        ("172.18.0.4", {"forwarded": "for=203.0.113.9"}, "172.18.0.4", False),
        ("172.18.0.4", {"x-real-ip": "203.0.113.9"}, "172.18.0.4", False),
        ("100.101.102.103", {"x-forwarded-for": "100.101.102.103"}, "127.0.0.1", True),  # Tailscale Serve
        ("8.8.8.8", {"x-forwarded-for": "8.8.8.8"}, "127.0.0.1", False),
        ("100.101.102.103", {"tailscale-funnel-request": "?1"}, "127.0.0.1", False),
        ("192.168.1.5", {"X-Forwarded-For": "192.168.1.5"}, "", False),  # no peer given: outside
    ],
)
def test_home_network_checks_never_trust_a_tunnel_or_an_unknown_proxy(ip, headers, peer, home):
    assert console_shares.from_home(ip, headers, peer) is home


def _request(peer, headers):
    from starlette.datastructures import Headers

    return types.SimpleNamespace(client=types.SimpleNamespace(host=peer), headers=Headers(headers))


def test_every_home_check_uses_the_same_rule(monkeypatch):
    from backend.api import watch_together

    behind = _request("172.18.0.4", {"cf-ray": "8abc-AMS"})
    assert console_shares.request_from_home(behind) is False
    assert watch_together._home(behind) is False
    lan = _request("192.168.1.5", {})
    assert console_shares.request_from_home(lan) is True and watch_together._home(lan) is True
    assert console_shares.request_from_home(_request("172.18.0.4", {"x-forwarded-for": "8.8.8.8"})) is False


def test_console_links_refuse_a_visitor_through_a_tunnel(client, monkeypatch):
    from backend.api import console_share as api

    monkeypatch.setattr(console_shares, "allowed", lambda: True)
    monkeypatch.setattr(api, "_ip", lambda request: "192.168.1.9")  # a home address, as a tunnel's is
    same = {"origin": "http://testserver"}
    r = client.post("/console-share/open", json={"token": "zcs_x"}, headers={**same, "cf-ray": "8abc-AMS"})
    assert r.status_code == 403 and r.json()["why"] == "outside"
    r = client.post("/console-share/open", json={"token": "zcs_x"}, headers={**same, "x-forwarded-for": "8.8.8.8"})
    assert r.json()["why"] == "outside"  # the test client is no trusted proxy
    assert client.post("/console-share/open", json={"token": "zcs_x"}, headers=same).json().get("why") != "outside"


# --- SE-5: own cloud accounts never point at this machine --------------------------------------------


@pytest.fixture()
def lookups(monkeypatch):
    import ipaddress

    from backend.services import ssrf_guard

    table = {
        "dav.example.org": ["93.184.216.34"],
        "nas.lan": ["192.168.1.20"],
        "sneaky.example.org": ["127.0.0.1"],
        "meta.example.org": ["169.254.169.254"],
    }
    monkeypatch.setattr(
        ssrf_guard, "_resolve_host_ips", lambda host: [ipaddress.ip_address(a) for a in table.get(host, [])]
    )
    monkeypatch.setattr(ssrf_guard, "own_addresses", lambda run=None: {"192.168.1.10", "fd00::10"})
    # this machine's bridges, Docker networks and host are stubbed: never the test machine's own
    monkeypatch.setattr(ssrf_guard, "_ip_links", lambda run=None: [])
    monkeypatch.setattr(ssrf_guard, "_docker_networks", lambda: [])
    monkeypatch.setattr(ssrf_guard, "_host_addresses", lambda run=None: set())
    return table


@pytest.mark.parametrize(
    "params",
    [
        {"url": "http://127.0.0.1:8080/dav"},
        {"url": "http://localhost:5005"},
        {"url": "https://app.localhost/"},
        {"endpoint": "localhost:9000"},
        {"endpoint": "http://[::1]:9000"},
        {"host": "::ffff:127.0.0.1"},
        {"host": "169.254.169.254"},
        {"host": "fe80::1"},
        {"url": "http://0.0.0.0:80"},
        {"token_url": "http://127.0.0.1:9/token"},
        {"auth_url": "http://meta.example.org/"},
        {"url": "https://sneaky.example.org/dav"},  # a name that points here
        {"host": "192.168.1.10"},  # this machine's own home-network address
        {"url": "http://[fd00::10]:8080/"},
        {"url": "https://no-such-host.invalid/"},
    ],
)
def test_own_accounts_refuse_this_machine_link_local_and_metadata(lookups, params):
    from backend.services import rclone_engine

    with pytest.raises(ValueError):
        rclone_engine.check_away_from_here({"vendor": "other", **params})


def test_own_accounts_may_use_the_internet_and_the_home_network(lookups):
    from backend.services import rclone_engine

    rclone_engine.check_away_from_here({"url": "https://dav.example.org/remote.php/dav", "user": "anna"})
    rclone_engine.check_away_from_here({"host": "nas.lan", "user": "anna"})
    rclone_engine.check_away_from_here({"endpoint": "192.168.1.30:9000", "region": "us-east-1"})
    rclone_engine.check_away_from_here({"token": '{"access_token": "x"}', "pass": "127.0.0.1"})  # not servers


def test_a_persons_own_account_is_checked_and_an_admins_is_not(lookups, monkeypatch, tmp_path):
    from backend.api import cloud_folders as api
    from backend.services import rclone_engine

    monkeypatch.setattr(remote_meta, "may_connect_own", lambda user, role: True)
    monkeypatch.setattr(remote_meta, "account_id", lambda owner: "id-" + owner)
    monkeypatch.setattr(config, "RCLONE_CONFIG_FILE", str(tmp_path / "rclone.conf"))
    made = []
    monkeypatch.setattr(
        rclone_engine.RcloneEngine, "create_remote", lambda self, n, t, p, **_kw: made.append((self.owner, n)) or {}
    )
    req = api.CloudMineRequest(name="dav", type="webdav", parameters={"url": "http://127.0.0.1:5005/"})
    kid = AuthenticatedPrincipal(username="sam", role_id="kid", scopes=["shares:user_write"])
    with pytest.raises(HTTPException) as e:
        asyncio.run(api.connect_mine(req, kid))
    assert e.value.status_code == 400 and "this machine" in e.value.detail and made == []
    root = AuthenticatedPrincipal(username="root", role_id="superadmin", scopes=["*"], is_admin=True)
    asyncio.run(api.connect_mine(req, root))
    assert made == [("root", "dav")]


def test_own_addresses_are_read_from_ip(monkeypatch):
    from backend.services import ssrf_guard

    out = json.dumps([{"addr_info": [{"local": "192.168.1.10"}, {"local": "fe80::1%eth0"}]}, {"ifname": "lo"}])
    seen = ssrf_guard.own_addresses(run=lambda *a, **k: types.SimpleNamespace(returncode=0, stdout=out))
    assert seen == {"192.168.1.10", "fe80::1"}

    def missing(*a, **k):
        raise FileNotFoundError("ip")

    assert ssrf_guard.own_addresses(run=missing) == set()


# --- SE-9: the face model in a process of its own ----------------------------------------------------


def test_the_reader_answers_line_by_line_and_refuses_what_is_not_a_picture():
    from backend.services import face_reader

    class Fake:
        def faces(self, image):
            if image == b"boom":
                raise RuntimeError("broken")
            if image == b"bad":
                raise ValueError("not a picture")
            return [{"box": [0.1, 0.2, 0.3, 0.4], "score": 0.9, "vector": [0.5] * 4}]

    import base64

    def line(data):
        return json.dumps({"image": base64.b64encode(data).decode()})

    assert face_reader.answer(Fake(), line(b"ok"))["faces"][0]["score"] == 0.9
    assert face_reader.answer(Fake(), line(b"bad"))["error"] == "value"
    assert face_reader.answer(Fake(), line(b"boom"))["error"] == "runtime"
    assert face_reader.answer(Fake(), '{"image": "***"}')["error"] == "value"
    assert face_reader.answer(Fake(), "not json")["error"] == "value"
    assert face_reader.answer(Fake(), "x" * (face_reader.MAX_LINE + 1))["error"] == "value"


def test_the_reader_says_when_the_model_cannot_load(tmp_path):
    import io

    from backend.services import face_reader

    out = io.StringIO()
    before = list(sys.path)
    empty = tmp_path / "site"
    empty.mkdir()
    (empty / "cv2.py").write_text("raise ImportError('libGL.so.1: cannot open shared object file')\n")
    try:
        assert face_reader.main(["r", str(empty), "det", "rec"], io.StringIO(""), out) == 2
    finally:
        sys.path[:] = before
        sys.modules.pop("cv2", None)
    assert json.loads(out.getvalue()) == {"error": "load", "detail": "libGL.so.1: cannot open shared object file"}


def test_a_model_that_cannot_start_in_its_process_is_said(tmp_path):
    from backend.services import face_yunet

    site = tmp_path / "site"
    site.mkdir()
    (site / "cv2.py").write_text("raise ImportError('no OpenCV here')\n")
    with pytest.raises(RuntimeError, match="no OpenCV here"):
        face_yunet.YuNetSFace(str(tmp_path / "det.onnx"), str(tmp_path / "rec.onnx"), str(site))


def test_a_reader_that_stops_answering_is_ended(tmp_path, monkeypatch):
    from backend.services import face_yunet

    script = tmp_path / "slow_reader.py"
    script.write_text(
        "import sys, time\nprint('{\"ready\": true}', flush=True)\nsys.stdin.readline()\ntime.sleep(60)\n"
    )
    monkeypatch.setattr(face_yunet, "READER", str(script))
    monkeypatch.setattr(face_yunet, "READ_SECS", 0.5)
    model = face_yunet.YuNetSFace(str(tmp_path / "d"), str(tmp_path / "r"), "")
    with pytest.raises(RuntimeError, match="did not answer"):
        model.faces(b"photo")
    assert not model.alive()


def test_the_worker_ends_the_reader_when_it_is_done(monkeypatch):
    from backend.services import face_fetch, face_model, face_yunet, photo_faces

    closed = []

    class Model:
        name, threshold = face_yunet.NAME, 0.4

        def faces(self, image):
            return []

        def close(self):
            closed.append(1)

    model = Model()
    monkeypatch.setattr(photo_faces, "settings", lambda: {"enabled": True, "kids_allowed": []})
    monkeypatch.setattr(photo_faces, "run_batch", lambda m, limit=16, **_kw: 0)
    face_model.register(model)
    try:
        photo_faces._RUN["faces"] = threading.current_thread()
        photo_faces._worker("faces")
    finally:
        face_model.register(None)
    assert closed == [1] and face_model.current() is None and "faces" not in photo_faces._RUN
    face_fetch.unload()  # nothing registered: nothing to do
    assert closed == [1]


# --- SE-10: Git fetches checked on every connection, no redirects --------------------------------------


@pytest.mark.parametrize(
    "ip,private_ok,ok",
    [
        ("140.82.112.3", False, True),
        ("192.168.1.20", False, False),
        ("192.168.1.20", True, True),
        ("127.0.0.1", True, False),
        ("::1", True, False),
        ("::ffff:127.0.0.1", True, False),
        ("169.254.169.254", True, False),
        ("fe80::1%eth0", True, False),
        ("", True, False),
    ],
)
def test_a_git_connection_may_stay_only_on_an_allowed_address(ip, private_ok, ok):
    from backend.services import git_source

    assert git_source.address_allowed(ip, private_ok) is ok


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/moved"):
            self.send_response(302)
            self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = b"hello"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return None


@pytest.fixture()
def local_server():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_a_name_that_now_points_at_this_machine_is_refused_at_the_connection(local_server):
    import urllib3

    from backend.services import git_source

    manager = git_source._pool(private_ok=True)
    with pytest.raises(urllib3.exceptions.HTTPError) as e:
        manager.request("GET", local_server + "/info/refs", retries=False)
    assert "does not read from" in str(e.value)


def test_redirects_are_not_followed(local_server, monkeypatch):
    from backend.services import git_source

    monkeypatch.setattr(git_source, "address_allowed", lambda ip, private_ok: True)  # the test server is local
    manager = git_source._pool(private_ok=False)
    assert manager.request("GET", local_server + "/ok").status == 200
    r = manager.request("GET", local_server + "/moved/info/refs")
    assert r.status == 302  # handed back as it is: never followed to the address it names


def test_dulwich_gets_the_checked_pool_and_no_git_settings(monkeypatch):
    from backend.services import git_source

    seen = {}

    def transport(url, **kw):
        seen.update(kw, url=url)
        return "client", "/me/apps"

    monkeypatch.setattr(git_source, "_dulwich", lambda name: types.SimpleNamespace(get_transport_and_path=transport))
    assert git_source._client("https://git.example.org/me/apps", None, False) == ("client", "/me/apps")
    assert "config" not in seen and seen["url"] == "https://git.example.org/me/apps"
    assert seen["pool_manager"].pool_classes_by_scheme["http"].ConnectionCls.__name__ == "Checked"


def test_a_redirected_repository_is_refused_through_dulwich(local_server, monkeypatch):
    pytest.importorskip("dulwich")
    from backend.errors import SaidError
    from backend.services import git_source

    monkeypatch.setattr(git_source, "address_allowed", lambda ip, private_ok: True)
    with pytest.raises(SaidError) as e:
        git_source.remote_ref(local_server + "/moved", "main", None)
    assert e.value.text["msg_key"] == "srv.git_no_answer" and "302" in str(e.value)
    monkeypatch.setattr(git_source, "address_allowed", lambda ip, private_ok: False)
    with pytest.raises(SaidError, match="does not read from"):
        git_source.remote_ref(local_server + "/repo", "main", None)


def test_a_real_fetch_over_http_goes_through_the_checked_pool(tmp_path, monkeypatch):
    """dulwich's own smart HTTP server on this machine: refused as it is (loopback), read once the
    address rule is opened for the test."""
    pytest.importorskip("dulwich")
    from dulwich import porcelain
    from dulwich.repo import Repo
    from dulwich.server import DictBackend
    from dulwich.web import WSGIRequestHandlerLogger, WSGIServerLogger, make_server, make_wsgi_chain

    from backend.errors import SaidError
    from backend.services import git_source

    src = tmp_path / "src"
    src.mkdir()
    Repo.init(str(src))
    (src / "compose.yaml").write_text("services: {}\n")
    porcelain.add(str(src), paths=[str(src / "compose.yaml")])
    who = b"A <a@example.org>"
    commit = porcelain.commit(str(src), message=b"one", author=who, committer=who).decode()
    server = make_server(
        "127.0.0.1",
        0,
        make_wsgi_chain(DictBackend({"/": Repo(str(src))})),
        handler_class=WSGIRequestHandlerLogger,
        server_class=WSGIServerLogger,
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/"
    try:
        with pytest.raises(SaidError, match="could not be read"):
            git_source.remote_ref(url, "", None)
        monkeypatch.setattr(git_source, "address_allowed", lambda ip, private_ok: True)
        assert git_source.remote_ref(url, "master", None) == commit
        got = git_source.fetch(url, "master", None, "compose.yaml", [], str(tmp_path / "work"))
        assert got["commit"] == commit and got["compose"] == "services: {}\n"
    finally:
        server.shutdown()
        server.server_close()
