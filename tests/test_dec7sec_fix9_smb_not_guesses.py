"""SMB sign-ins refused for the account's state are not password guesses.

A mapped drive reconnecting after a person's sign-in hours sends their right password again and
again, and Samba answers NT_STATUS_ACCOUNT_DISABLED: each one went into the account's budget of
guesses and the address's block-list, so the person's own computer could lock them out and be
blocked. Only a wrong password counts toward the account; refusals for the account's state count
toward neither, and all of them still show in the sign-in history."""

import json
import secrets

import pytest

from backend.services import ip_block, login_lockout, smb_signins
from backend.users_db import create_user

GOOD = "GoodPass123!"


def _line(user, status, ip="192.0.2.50"):
    return json.dumps(
        {"Authentication": {"status": status, "remoteAddress": f"ipv4:{ip}:51234", "clientAccount": user}}
    )


@pytest.fixture
def smb_log(tmp_path, monkeypatch):
    smb_signins._reset_for_tests()
    ip_block._reset_for_tests()
    seen = {"ip": [], "events": []}
    monkeypatch.setattr(ip_block, "record_auth_failure", lambda ip, service: seen["ip"].append(ip) and False)
    monkeypatch.setattr("backend.users_db.log_security_event", lambda *a, **k: seen["events"].append((a, k)))
    path = tmp_path / "auth.json"
    path.write_text("")
    smb_signins.check_once(str(path))  # the start: the end of the file is noted
    seen["path"] = str(path)
    yield seen
    smb_signins._reset_for_tests()
    ip_block._reset_for_tests()


def _person():
    name = f"kid{secrets.token_hex(3)}"
    create_user(name, name, GOOD, role_id="share_user")
    return name


def _add(path, *lines):
    with open(path, "a", encoding="utf-8") as f:
        f.write("".join(line + "\n" for line in lines))


def _count(name):
    try:
        with open(login_lockout._path(), encoding="utf-8") as f:
            return (json.load(f).get(login_lockout.account_key(name)) or {}).get("count") or 0
    except FileNotFoundError:  # nothing was ever counted in this worker
        return 0


@pytest.mark.parametrize("status", sorted(smb_signins.NOT_A_GUESS))
def test_a_refusal_for_the_accounts_state_counts_nowhere(smb_log, status):
    name = _person()
    _add(smb_log["path"], *[_line(name, status) for _ in range(19)])
    assert smb_signins.check_once(smb_log["path"]) == 19
    assert _count(name) == 0 and smb_log["ip"] == []
    history = [k for a, k in smb_log["events"] if a and a[0] == "smb.login.failure"]
    assert len(history) == 1 and history[0]["details"]["count"] == 19  # still in the history


@pytest.mark.parametrize("status", sorted(smb_signins.GUESSED_WRONG))
def test_a_wrong_password_counts_toward_the_account_and_the_address(smb_log, status):
    name = _person()
    _add(smb_log["path"], _line(name, status), _line(name, status))
    smb_signins.check_once(smb_log["path"])
    assert _count(name) == 2 and smb_log["ip"] == ["192.0.2.50", "192.0.2.50"]


def test_an_unknown_name_still_counts_toward_the_address_only(smb_log):
    typed = f"nobody{secrets.token_hex(3)}"
    _add(smb_log["path"], _line(typed, "NT_STATUS_NO_SUCH_USER"))
    smb_signins.check_once(smb_log["path"])
    assert smb_log["ip"] == ["192.0.2.50"] and _count(typed) == 0


def test_an_accounts_other_failure_is_not_a_wrong_password(smb_log):
    name = _person()
    _add(smb_log["path"], _line(name, "NT_STATUS_NO_SUCH_USER"))  # Samba did not know the account
    smb_signins.check_once(smb_log["path"])
    assert _count(name) == 0 and smb_log["ip"] == ["192.0.2.50"]
