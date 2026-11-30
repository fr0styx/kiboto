"""Drives Kiboto sets up are the kinds it offers, with no setting that runs a program; notification
tests are checked like saved addresses and follow no redirect."""

import pytest
from fastapi import HTTPException

from backend.services import rclone_engine as r


@pytest.mark.parametrize("kind", sorted(r.REMOTE_TYPES - {"crypt"}))
def test_the_offered_kinds_pass(kind):
    r.check_remote(kind, {"host": "nas.example", "user": "me"})


@pytest.mark.parametrize(
    "kind,params",
    [
        ("local", {}),
        ("alias", {"remote": "/"}),
        ("sftp", {"host": "x", "ssh": "sh -c 'id'"}),
        ("sftp", {"host": "x", "ssh_command": "evil"}),
        ("webdav", {"bearer_token_command": "cat /etc/shadow"}),
        ("crypt", {"remote": "/etc"}),
        ("crypt", {}),
        ("s3", {"endpoint": "a\nb"}),
    ],
)
def test_what_runs_programs_or_reaches_local_folders_is_refused(kind, params):
    with pytest.raises(ValueError):
        r.check_remote(kind, params)


def test_crypt_wraps_another_drive():
    r.check_remote("crypt", {"remote": "photos:vault", "password": "x"})


def test_the_engine_checks_before_it_writes_anything(tmp_path):
    eng = r.RcloneEngine.__new__(r.RcloneEngine)
    with pytest.raises(ValueError):
        eng.create_remote("evil", "local", {})
    with pytest.raises(ValueError):
        eng.test_remote_config("sftp", {"ssh": "id"})


def test_notification_tests_check_their_addresses():
    from backend.api import notifications as api

    with pytest.raises(HTTPException) as e:
        api._check_urls({"webhook_url": "http://127.0.0.1:8082/api/x"})
    assert e.value.status_code == 400
    with pytest.raises(HTTPException):
        api._check_urls({"apprise_urls": ["https://192.168.1.21/ok", "http://localhost/x"]})
    api._check_urls({"webhook_url": "https://192.168.1.20/abc", "ntfy_url": "https://ntfy.sh", "name": "x"})
    api._check_urls(None)


def test_no_redirects_are_followed():
    from backend.services import notifications

    notifications.close_notification_client()
    assert notifications.get_http_client().follow_redirects is False
