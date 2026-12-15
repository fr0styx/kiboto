"""mkt-e: ready-made places for an off-site backup. Each preset fills in the technical settings, asks
only for the provider's account fields, is tried before anything is saved, and becomes a cloud remote
saved as Remote storage saves one (or a backup-server address). Nothing reaches a real provider here."""

import configparser
import logging
import re
import subprocess
import urllib.error

import pytest

from backend.hardware.pal.base import NetworkShare
from backend.services import offsite_presets as op
from backend.services import rclone_engine as re_mod
from backend.services import storage_analyzer

SECRET = "K005-very-secret-application-value"


@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.setattr(re_mod.config, "RCLONE_CONFIG_FILE", str(tmp_path / "rclone" / "rclone.conf"))
    monkeypatch.setattr(re_mod.config, "RCLONE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(re_mod.config, "REMOTES_PATH", str(tmp_path / "remotes"))
    monkeypatch.setattr(re_mod.config, "SECRET_KEY", "first-key")
    monkeypatch.setattr(re_mod.config, "SECRET_KEY_FILE", str(tmp_path / "secret.key"))
    e = re_mod.RcloneEngine()
    monkeypatch.setattr(e, "_get_rclone_bin", lambda: "/usr/bin/rclone")
    monkeypatch.setattr(re_mod, "_rclone_engine", e)
    calls = []
    answer = {"code": 0, "err": ""}

    def run(cmd, **kw):
        calls.append(list(cmd))
        if cmd[1] == "obscure":
            return subprocess.CompletedProcess(cmd, 0, "OBSC(" + (kw.get("input") or "") + ")\n", "")
        return subprocess.CompletedProcess(cmd, answer["code"], "", answer["err"])

    monkeypatch.setattr(re_mod.subprocess, "run", run)
    e.calls = calls
    e.answer = answer
    return e


def _conf(engine):
    cfg = configparser.RawConfigParser()
    cfg.read(engine.config_file)
    return cfg


B2 = {"key_id": "0051234567890ab0000000001", "app_key": SECRET, "bucket": "family-backup"}


def test_the_table_is_dated_and_lists_what_each_place_asks():
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", op.PRICES_CHECKED)
    listed = {p["id"]: p for p in op.presets()}
    assert set(listed) == {"b2", "wasabi", "r2", "aws", "hetzner_box", "s3_other", "kiboto"}
    assert [f["name"] for f in listed["b2"]["fields"]] == ["key_id", "app_key", "bucket"]
    assert {f["name"]: f["secret"] for f in listed["wasabi"]["fields"]}["secret_key"] is True
    assert "eu-central-1" in listed["wasabi"]["regions"] and listed["b2"]["regions"] == []
    assert listed["wasabi"]["price"] == {"currency": "USD", "per_gb": 0.00799, "min_gb": 1000}
    assert listed["hetzner_box"]["price"]["currency"] == "EUR" and listed["hetzner_box"]["price"]["tiers"][0] == [
        1,
        3.2,
    ]
    assert listed["s3_other"]["price"] is None and listed["kiboto"]["kind"] == "rest"
    # only kinds Kiboto already sets up: no new protocol
    assert {p["kind"] for p in listed.values()} <= re_mod.REMOTE_TYPES | {"rest"}


def test_fields_are_checked_and_nothing_else_is_kept():
    assert op.values("b2", {**B2, "type": "local", "bucket": " family-backup "}) == B2
    with pytest.raises(op.PresetError, match="bucket"):
        op.values("b2", {**B2, "bucket": "a/../b"})
    with pytest.raises(op.PresetError, match="key_id"):
        op.values("b2", {**B2, "key_id": ""})
    with pytest.raises(op.PresetError, match="regions"):
        op.values("wasabi", {"region": "mars-1", "access_key": "AKIA1", "secret_key": SECRET, "bucket": "abc"})
    with pytest.raises(KeyError):
        op.values("dropbox-ish", {})


def test_each_cloud_preset_fills_in_the_technical_settings():
    wasabi = {"region": "eu-central-2", "access_key": "AK12", "secret_key": SECRET, "bucket": "kb-copy"}
    kind, params, path = op.remote_settings("wasabi", wasabi)
    assert kind == "s3" and path == "kb-copy/kiboto-backup"
    assert params["provider"] == "Wasabi" and params["endpoint"] == "s3.eu-central-2.wasabisys.com"
    assert params["secret_access_key"] == SECRET
    r2 = {"account_id": "0123456789abcdef0123456789abcdef", "access_key": "AK12", "secret_key": SECRET, "bucket": "kb"}
    _, params, _ = op.remote_settings("r2", {**r2, "bucket": "kb1"})
    assert params["endpoint"] == "https://0123456789abcdef0123456789abcdef.r2.cloudflarestorage.com"
    assert params["region"] == "auto"
    _, params, _ = op.remote_settings("aws", {**wasabi, "region": "us-west-2"})
    assert params["region"] == "us-west-2" and "endpoint" not in params
    kind, params, path = op.remote_settings("hetzner_box", {"user": "u123456-sub2", "password": "pw with space"})
    assert kind == "sftp" and path == "kiboto-backup"
    assert params == {
        "host": "u123456-sub2.your-storagebox.de",
        "user": "u123456-sub2",
        "port": "23",
        "pass": "pw with space",
    }
    other = {
        "endpoint": "https://s3.example.net",
        "region": "",
        "access_key": "AK12",
        "secret_key": SECRET,
        "bucket": "bkp",
    }
    _, params, _ = op.remote_settings("s3_other", other)
    assert params["provider"] == "Other" and "region" not in params  # an empty region stays out
    assert op.remote_settings("b2", B2) == (
        "b2",
        {"account": B2["key_id"], "key": SECRET},
        "family-backup/kiboto-backup",
    )
    with pytest.raises(op.PresetError):
        op.remote_settings("kiboto", {"address": "192.168.1.20", "rest_user": "sam"})


@pytest.mark.parametrize(
    ("address", "location"),
    [
        ("192.168.1.20", "rest:http://192.168.1.20:8000/sam/"),
        ("friend-nas:9000", "rest:http://friend-nas:9000/sam/"),
        ("https://backup.example.org", "rest:https://backup.example.org:8000/sam/"),
        ("http://100.64.1.2:8000/", "rest:http://100.64.1.2:8000/sam/"),
    ],
)
def test_a_friends_kiboto_is_a_backup_server_address(address, location):
    assert op.rest_location({"address": address, "rest_user": "sam", "rest_password": "pw"}) == location


def test_plain_http_to_the_internet_is_refused():
    with pytest.raises(op.PresetError, match="outside your network"):
        op.rest_location({"address": "backup.example.org", "rest_user": "sam"})


class _Opener:
    def __init__(self, error=None):
        self.error = error
        self.seen = []

    def __call__(self, req, timeout=10):
        self.seen.append(req)
        if self.error:
            raise self.error
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _http(code):
    return urllib.error.HTTPError("http://x/config", code, "answer", {}, None)


@pytest.mark.parametrize(
    ("error", "ok", "said"),
    [
        (None, True, ""),
        (_http(404), True, ""),
        (_http(401), False, "refused the user name or password"),
        (_http(500), False, "answered 500"),
        (urllib.error.URLError("no route"), False, "could not reach"),
    ],
)
def test_a_backup_server_is_tried_with_its_sign_in(error, ok, said):
    opener = _Opener(error)
    got = op.try_place("kiboto", {"address": "10.0.0.9", "rest_user": "sam", "rest_password": "pw"}, opener)
    assert got["ok"] is ok and said in got["error"]
    req = opener.seen[0]
    assert req.full_url == "http://10.0.0.9:8000/sam/config" and req.get_method() == "HEAD"
    assert req.get_header("Authorization") == "Basic c2FtOnB3"


def test_a_backup_server_place_is_its_address(monkeypatch):
    monkeypatch.setattr(op, "try_place", lambda pid, given, opener=None: {"ok": True, "error": ""})
    got = op.connect("kiboto", {"address": "10.0.0.9", "rest_user": "sam", "rest_password": "pw"})
    assert got == {"location": "rest:http://10.0.0.9:8000/sam/", "remote": "", "lockable": False}


def test_a_cloud_place_is_tried_in_its_bucket_before_anything_is_saved(engine):
    assert op.try_place("b2", B2) == {"ok": True, "error": ""}
    lsf = next(c for c in engine.calls if c[1] == "lsf")
    assert lsf[2] == "_kiboto_test_temp:family-backup"  # a key limited to one bucket can still be tried
    assert not any(SECRET in " ".join(c) for c in engine.calls)  # never on a command line
    engine.answer.update(code=1, err="401 bad_auth_token")
    assert op.try_place("b2", B2) == {"ok": False, "error": "401 bad_auth_token"}
    with pytest.raises(op.PresetError, match="bad_auth_token"):
        op.connect("b2", B2)
    assert not _conf(engine).sections()  # nothing saved
    engine.answer.update(code=0, err="")
    op.try_place("hetzner_box", {"user": "u123456", "password": "pw"})
    assert [c for c in engine.calls if c[1] == "lsf"][-1][2] == "_kiboto_test_temp:"  # the account's own home


def test_connect_makes_a_new_remote_and_never_changes_one_there_is(engine, caplog):
    caplog.set_level(logging.DEBUG)
    engine.create_remote("backup-b2", "s3", {"provider": "AWS"})
    got = op.connect("b2", B2)
    assert got == {
        "location": "rclone:backup-b2-2:family-backup/kiboto-backup",
        "remote": "backup-b2-2",
        "lockable": True,
    }
    cfg = _conf(engine)
    assert dict(cfg.items("backup-b2")) == {"type": "s3", "provider": "AWS"}  # left as it was
    assert dict(cfg.items("backup-b2-2")) == {"type": "b2", "account": B2["key_id"], "key": SECRET}
    assert SECRET not in caplog.text
    got = op.connect("hetzner_box", {"user": "u123456", "password": "pw-secret"})
    assert got["location"] == "rclone:backup-hetzner-box:kiboto-backup" and got["lockable"] is False
    assert _conf(engine).get("backup-hetzner-box", "pass") == "OBSC(pw-secret)"  # obscured, as Remote storage does


def test_new_only_refuses_a_name_there_is(engine):
    engine.create_remote("mine", "b2", {"account": "a"})
    with pytest.raises(FileExistsError):
        engine.create_remote("mine", "b2", {"account": "b"}, new_only=True)
    assert _conf(engine).get("mine", "account") == "a"


def test_connect_gives_up_after_many_names(engine, monkeypatch):
    def taken(*a, **kw):
        raise FileExistsError("x")

    monkeypatch.setattr(engine, "create_remote", taken)
    with pytest.raises(op.PresetError, match="Too many"):
        op.connect("b2", B2)


def test_sizes_come_from_figures_already_there(monkeypatch, tmp_path):
    shares = [
        NetworkShare(name="photos", mountpoint="/mnt/user/photos", used_bytes=5_000, usage_is_own=True),
        NetworkShare(name="family", mountpoint="/mnt/pool/family", used_bytes=9_999),  # the pool's figure
        NetworkShare(name="isos", mountpoint="/mnt/pool/isos"),
        NetworkShare(name="bad/name", mountpoint="/mnt/pool/x"),
        NetworkShare(name="away", mountpoint=""),
    ]

    class Plat:
        def list_shares(self):
            return shares

    monkeypatch.setattr("backend.hardware.pal_storage.get_storage_platform", lambda *a, **k: Plat())
    counted = {"family": {"bytes": 1234}, "isos": None}

    def last(name):
        if "/" in name:
            raise ValueError("no")
        return counted.get(name)

    monkeypatch.setattr(storage_analyzer, "last_result", last)
    assert op.sizes() == {
        "/mnt/user/photos": 5_000,
        "/mnt/pool/family": 1234,
        "/mnt/pool/isos": None,
        "/mnt/pool/x": None,
    }


def test_api(client, auth_headers, monkeypatch):
    monkeypatch.setattr(op, "sizes", lambda: {"/mnt/user/photos": 10})
    got = client.get("/api/offsite/presets", headers=auth_headers).json()
    assert got["checked"] == op.PRICES_CHECKED and got["sizes"] == {"/mnt/user/photos": 10}
    assert len(got["presets"]) == len(op.PRESETS)
    monkeypatch.setattr(op, "try_place", lambda pid, given, opener=None: {"ok": False, "error": "no " + pid})
    res = client.post("/api/offsite/presets/b2/test", json={"fields": B2}, headers=auth_headers)
    assert res.status_code == 200 and res.json() == {"ok": False, "error": "no b2"}
    assert client.post("/api/offsite/presets/b2/connect", json={"fields": B2}, headers=auth_headers).status_code == 400
    monkeypatch.setattr(op, "try_place", lambda pid, given, opener=None: {"ok": True, "error": ""})
    monkeypatch.setattr(
        op,
        "connect",
        lambda pid, given: {"location": "rclone:backup-b2:b/kiboto-backup", "remote": "backup-b2", "lockable": True},
    )
    res = client.post("/api/offsite/presets/b2/connect", json={"fields": B2}, headers=auth_headers)
    assert res.status_code == 200 and SECRET not in res.text


def test_api_unknown_and_bad_fields(client, auth_headers):
    assert client.post("/api/offsite/presets/nope/test", json={"fields": {}}, headers=auth_headers).status_code == 404
    assert (
        client.post(
            "/api/offsite/presets/b2/test", json={"fields": {**B2, "bucket": "x"}}, headers=auth_headers
        ).status_code
        == 400
    )


def test_a_backup_manager_without_storage_rights_makes_no_remote(client, auth_headers, monkeypatch):
    import app as app_module
    from backend.auth import AuthenticatedPrincipal, get_current_principal

    den = AuthenticatedPrincipal(username="den", role_id="custom", scopes=["backup:manage"])
    app_module.app.dependency_overrides[get_current_principal] = lambda: den
    try:
        assert client.post("/api/offsite/presets/b2/connect", json={"fields": B2}).status_code == 403
        assert client.post("/api/offsite/presets/b2/test", json={"fields": B2}).status_code == 403
        assert client.get("/api/offsite/presets").status_code == 403  # the page keeps the form by hand
    finally:
        app_module.app.dependency_overrides.pop(get_current_principal, None)
