"""Kiboto OS: deleting a person with an open SMB session left their machine account (userdel refuses
while their smbd runs) and logged "unfinished: machine_account" (VM trial 32). The account is now
removed again once their sessions are ended."""

from backend import runtime
from backend.services import person_delete, person_sessions, samba_host


def _setup(monkeypatch, left_after):
    """left_after: how many removals it takes before the account is gone (None: never)."""
    calls = {"ended": 0, "removed": 0, "slept": 0}
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(person_sessions, "end_smb", lambda u: calls.__setitem__("ended", calls["ended"] + 1) or 1)

    def remove(name):
        calls["removed"] += 1
        return True

    monkeypatch.setattr(samba_host, "remove", remove)
    monkeypatch.setattr(samba_host, "account_left", lambda name: left_after is None or calls["removed"] < left_after)
    return calls


def test_the_account_goes_once_the_sessions_are_ended(monkeypatch):
    calls = _setup(monkeypatch, left_after=2)
    slept = []
    assert person_delete.finish_account("dt32m", sleep=slept.append) is True
    assert calls["ended"] == 2 and calls["removed"] == 2 and slept == [1.0]


def test_nothing_is_done_when_the_account_is_already_gone(monkeypatch):
    calls = _setup(monkeypatch, left_after=0)
    assert person_delete.finish_account("dt32n", sleep=lambda s: None) is True
    assert calls == {"ended": 0, "removed": 0, "slept": 0}


def test_it_gives_up_after_a_few_tries_and_says_so(monkeypatch):
    calls = _setup(monkeypatch, left_after=None)
    assert person_delete.finish_account("dt32m", tries=3, sleep=lambda s: None) is False
    assert calls["removed"] == 3
    assert person_delete.unfinished("dt32m", {}) == ["machine_account"]


def test_not_on_a_machine_kiboto_does_not_manage(monkeypatch):
    calls = _setup(monkeypatch, left_after=None)
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    assert person_delete.finish_account("dt32m") is True
    assert calls["removed"] == 0


def test_let_go_still_ends_smb_and_restarts_file_sign_ins(monkeypatch):
    from backend.services import file_sign_ins, smb_sessions

    ended = []
    monkeypatch.setattr(
        smb_sessions,
        "list_sessions",
        lambda: {"sessions": [{"pid": 7, "username": "dt32m"}, {"pid": 8, "username": "other"}]},
    )
    monkeypatch.setattr(smb_sessions, "disconnect_session", ended.append)
    monkeypatch.setattr(file_sign_ins, "again", lambda: ["sftp"])
    assert person_sessions.let_go("dt32m") == {"smb": 1, "restarted": ["sftp"]}
    assert ended == [7]
