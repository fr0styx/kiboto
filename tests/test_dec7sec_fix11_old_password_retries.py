"""Two-factor on, or the first passkey, replaces a person's SMB password and ends their open
sessions; their mapped drive then keeps trying the old password, and each wrong password counted as
a guess: within half a minute the person was locked out and the address of their computer blocked
for an hour, which shuts out everyone on that computer (VM trial 33). Tries from the computers whose
sessions were ended, for that account, are kept in the history but counted nowhere, for a while."""

import pytest

from backend.services import smb_sessions, smb_signins
from tests.test_dec7sec_fix9_smb_not_guesses import _add, _count, _line, _person, smb_log  # noqa: F401

WRONG = "NT_STATUS_WRONG_PASSWORD"


def _history(seen):
    return [k for a, k in seen["events"] if a and a[0] == "smb.login.failure"]


def test_the_persons_own_computer_retrying_counts_nowhere(smb_log):  # noqa: F811
    name = _person()
    smb_signins.expect_retries(name, ["192.0.2.50"])
    _add(smb_log["path"], *[_line(name, WRONG) for _ in range(30)])
    assert smb_signins.check_once(smb_log["path"]) == 30
    assert _count(name) == 0 and smb_log["ip"] == []
    assert _history(smb_log)[0]["details"]["count"] == 30  # still in the history


def test_another_address_guessing_that_account_still_counts(smb_log):  # noqa: F811
    name = _person()
    smb_signins.expect_retries(name, ["192.0.2.50"])
    _add(smb_log["path"], _line(name, WRONG, ip="198.51.100.9"), _line(name, WRONG, ip="198.51.100.9"))
    smb_signins.check_once(smb_log["path"])
    assert _count(name) == 2 and smb_log["ip"] == ["198.51.100.9", "198.51.100.9"]


def test_another_account_from_that_computer_still_counts(smb_log):  # noqa: F811
    name, other = _person(), _person()
    smb_signins.expect_retries(name, ["192.0.2.50"])
    _add(smb_log["path"], _line(other, WRONG))
    smb_signins.check_once(smb_log["path"])
    assert _count(other) == 1 and smb_log["ip"] == ["192.0.2.50"]


def test_the_allowance_ends_after_quiet_time_and_after_a_day_at_most(monkeypatch):
    smb_signins._reset_for_tests()
    smb_signins.expect_retries("sam", ["ipv4:192.0.2.50:445"], now=1000.0)
    wrong = {"user": "DEN\\sam", "ip": "192.0.2.50", "status": WRONG}
    assert smb_signins._an_expected_retry(wrong, 1000.0 + 500)  # each try moves it on
    assert smb_signins._an_expected_retry(wrong, 1000.0 + 1000)
    assert not smb_signins._an_expected_retry(wrong, 1000.0 + 1000 + smb_signins.RETRY_GRACE_S + 1)
    smb_signins.expect_retries("sam", ["192.0.2.50"], now=0.0)
    for t in range(0, smb_signins.RETRY_CAP_S, 300):  # a drive that never stops trying
        assert smb_signins._an_expected_retry(wrong, float(t))
    assert not smb_signins._an_expected_retry(wrong, smb_signins.RETRY_CAP_S + 1.0)
    smb_signins._reset_for_tests()


def test_a_refusal_for_the_accounts_state_is_not_a_retry():
    smb_signins._reset_for_tests()
    smb_signins.expect_retries("sam", ["192.0.2.50"], now=0.0)
    assert not smb_signins._an_expected_retry(
        {"user": "sam", "ip": "192.0.2.50", "status": "NT_STATUS_ACCOUNT_DISABLED"}, 1.0
    )
    smb_signins._reset_for_tests()


@pytest.mark.parametrize("replaced", [True, False])
def test_closing_sessions_notes_their_computers_only_when_the_password_was_replaced(monkeypatch, replaced):
    noted = []
    monkeypatch.setattr(
        smb_sessions,
        "list_sessions",
        lambda: {
            "supported": True,
            "sessions": [
                {"pid": 11, "username": "DEN\\sam", "client_ip": "192.0.2.50"},
                {"pid": 12, "username": "other", "client_ip": "192.0.2.60"},
            ],
        },
    )
    monkeypatch.setattr(smb_sessions, "disconnect_session", lambda pid: True)
    monkeypatch.setattr(smb_signins, "expect_retries", lambda name, addrs: noted.append((name, addrs)))
    assert smb_sessions.close_person("sam", password_replaced=replaced) == 1
    assert noted == ([("sam", ["192.0.2.50"])] if replaced else [])
