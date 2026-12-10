"""B10 / SEC-20, SEC-28: SFTP accounts and SMB shares can never reach Kiboto's own data folder."""

import io
import json
import os

import pytest

from backend import config, fsutil
from backend.passwords import hash_password


@pytest.fixture
def pool(tmp_path, monkeypatch):
    pool = tmp_path / "pool"
    install = pool / "appdata" / "kiboto-toolkit"
    data = install / "data"
    data.mkdir(parents=True)
    (install / "docker-compose.yml").write_text("services: {}\n")
    (pool / "photos").mkdir()
    (pool / "appdata" / "immich").mkdir()
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(config, "POOL_PATH", str(pool))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(pool)])
    fsutil.reset_protected_dirs()
    yield {"pool": str(pool), "data": str(data), "install": str(install)}
    fsutil.reset_protected_dirs()


def test_serve_roots_never_include_the_data_folder(pool):
    p = pool["pool"]
    real = os.path.realpath
    assert fsutil.safe_serve_root(p, p) == real(p)  # the pool root: its serve command hides the app folders
    assert fsutil.safe_serve_root(os.path.join(p, "photos"), p) == real(os.path.join(p, "photos"))
    assert fsutil.safe_serve_root(os.path.join(p, "appdata", "immich"), p)  # another app's folder is fine
    for bad in (
        pool["data"],  # the data folder itself
        pool["install"],  # the install folder (compose file, .env)
        os.path.join(p, "appdata"),  # a folder that holds it
        os.path.join(p, "photos", "..", "appdata", "kiboto-toolkit", "data"),
        "/",
        "/etc",
        "",
    ):
        assert fsutil.safe_serve_root(bad, p) is None, bad


def test_an_sftp_account_cannot_be_given_the_data_folder(pool, monkeypatch, tmp_path):
    from backend.services import sftp_engine

    monkeypatch.setattr(sftp_engine, "SFTP_USERS_FILE", str(tmp_path / "users.json"))
    engine = sftp_engine.SftpEngine() if hasattr(sftp_engine, "SftpEngine") else sftp_engine.get_sftp_engine()
    for bad in (pool["data"], os.path.join(pool["pool"], "appdata"), "appdata/kiboto-toolkit"):
        with pytest.raises(ValueError, match="cannot be shared"):
            engine.add_user({"username": "mallory", "password": "x" * 12, "shares": [bad]})
    ok = engine.add_user({"username": "aunt", "password": "x" * 12, "shares": ["photos"]})
    assert ok["shares"] == ["photos"]


def _sign_in(monkeypatch, capsys, username, password):
    from backend.services import rclone_auth_proxy as proxy

    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"user": username, "pass": password})))
    with pytest.raises(SystemExit) as e:
        proxy.main()
    out = capsys.readouterr().out
    return e.value.code, (json.loads(out) if out else None)


def _store(pool, accounts):
    path = os.path.join(pool["data"], "sftp")
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, "users.json"), "w") as f:
        json.dump(accounts, f)


def test_an_account_already_pointing_at_the_data_folder_is_refused_at_sign_in(pool, monkeypatch, capsys):
    pw = hash_password("correct horse")
    _store(
        pool,
        [
            {"username": "mallory", "password": pw, "shares": [pool["data"]], "enabled": True},
            {"username": "wide", "password": pw, "shares": [os.path.join(pool["pool"], "appdata")], "enabled": True},
            {"username": "aunt", "password": pw, "shares": ["photos"], "enabled": True},
        ],
    )
    code, cfg = _sign_in(monkeypatch, capsys, "mallory", "correct horse")
    assert code == 1 and cfg is None
    code, cfg = _sign_in(monkeypatch, capsys, "wide", "correct horse")
    assert code == 1 and cfg is None
    code, cfg = _sign_in(monkeypatch, capsys, "aunt", "correct horse")
    assert code == 0 and cfg["_root"] == os.path.realpath(os.path.join(pool["pool"], "photos"))


def test_several_shares_are_combined_and_the_data_folder_left_out(pool, monkeypatch, capsys):
    """C3-6: a folder of links to the shares showed empty, as rclone's local backend skips links."""
    (Path := __import__("pathlib").Path)(pool["pool"], "music").mkdir()
    Path(pool["pool"], "My Films").mkdir()
    pw = hash_password("correct horse")
    shares = ["photos", "music", "My Films", pool["data"]]
    _store(pool, [{"username": "aunt", "password": pw, "shares": shares, "enabled": True}])
    code, cfg = _sign_in(monkeypatch, capsys, "aunt", "correct horse")
    assert code == 0 and cfg["type"] == "combine" and cfg["_root"] == ""
    parts = cfg["upstreams"].split('" "')
    names = sorted(p.strip('"').split("=", 1)[0] for p in parts)
    assert names == ["My Films", "music", "photos"]  # the data folder was dropped
    assert all(not p.strip('"').split("=", 1)[1].startswith(os.path.realpath(pool["data"])) for p in parts)


def test_combine_upstreams_leave_out_what_they_cannot_name(tmp_path):
    from backend.services.rclone_auth_proxy import combine_upstreams

    for name in ("a", 'q"x', "b"):
        (tmp_path / name).mkdir()
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "a").mkdir()
    got = combine_upstreams(
        [
            str(tmp_path / "a"),
            str(tmp_path / 'q"x'),
            str(tmp_path / "other" / "a"),
            str(tmp_path / "b"),
            str(tmp_path / "none"),
        ]
    )
    assert got == f'"a={tmp_path}/a" "b={tmp_path}/b"'
    assert combine_upstreams([]) == ""


def test_smb_shares_cannot_be_the_data_folder_and_hide_it_when_they_hold_it(pool):
    from backend.services import samba_engine

    with pytest.raises(ValueError, match="own data folder"):
        samba_engine.validate_share_path(pool["data"])
    with pytest.raises(ValueError, match="own data folder"):
        samba_engine.validate_share_path(pool["install"])
    assert samba_engine.validate_share_path(os.path.join(pool["pool"], "photos"))
    # a share of the whole pool hides the install folder (and with it the data folder)
    assert samba_engine.protected_veto_names(pool["pool"]) == ["kiboto-toolkit"]
    assert samba_engine.protected_veto_names(os.path.join(pool["pool"], "photos")) == []


def test_a_read_only_account_reads_its_folder_and_writes_nothing(pool, monkeypatch, capsys):
    """rclone's proxy has no "_read_only": true refused the sign-in, text was ignored (writable)."""
    from pathlib import Path

    Path(pool["pool"], "music").mkdir()
    pw = hash_password("correct horse")
    photos = os.path.join(pool["pool"], "photos")
    _store(pool, [{"username": "aunt", "password": pw, "shares": ["photos"], "read_only": True, "enabled": True}])
    code, cfg = _sign_in(monkeypatch, capsys, "aunt", "correct horse")
    real = os.path.realpath(photos)
    assert code == 0 and cfg["type"] == "union" and cfg["_root"] == "/"
    assert cfg["upstreams"] in (f'"{photos}:ro" "{photos}:ro"', f'"{real}:ro" "{real}:ro"')
    _store(
        pool, [{"username": "aunt", "password": pw, "shares": ["photos", "music"], "read_only": True, "enabled": True}]
    )
    code, cfg = _sign_in(monkeypatch, capsys, "aunt", "correct horse")
    assert code == 1 and cfg is None  # several folders can't be made read-only: refused, never writable


def test_an_account_whose_folders_cannot_be_combined_is_refused(pool, monkeypatch, capsys):
    from backend.services import rclone_auth_proxy as proxy

    (__import__("pathlib").Path)(pool["pool"], "music").mkdir()
    pw = hash_password("correct horse")
    _store(pool, [{"username": "aunt", "password": pw, "shares": ["photos", "music"], "enabled": True}])
    monkeypatch.setattr(proxy, "combine_upstreams", lambda shares: "")
    code, cfg = _sign_in(monkeypatch, capsys, "aunt", "correct horse")
    assert code == 1 and cfg is None
