"""The Make permanent answers say each thing once: an account deleted and made again since is one
change (the copy's own account comes back), not both "made since, gone" and "deleted since, back";
and the promote answer says which copy was chosen instead of nothing."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from backend.auth import AuthenticatedPrincipal
from backend.services import boot_carry
from backend.services import boot_environments as be

# OS10-OS-5: the route asks a person's own sign-in and a confirmation; the tests call it as the
# page does once asked (conftest treats the confirmation as given)
_ASKED = {
    "request": SimpleNamespace(headers={}, url=SimpleNamespace(path="/x"), client=None),
    "principal": AuthenticatedPrincipal(user_id="u1", username="admin", role_id="admin"),
}

COPY = "@kiboto-pre-2.1.1-20261201-010203"


def _acc(i: str, name: str, pw: str = "h", role: str = "share_user") -> dict:
    return {"id": i, "username": name, "password_hash": pw, "role_id": role, "status": "active"}


def test_an_account_made_again_is_one_change():
    then = {"1": _acc("1", "sam"), "2": _acc("2", "ann"), "3": _acc("3", "old")}
    now = {"9": _acc("9", "sam"), "2": _acc("2", "ann", pw="new"), "4": _acc("4", "den")}
    assert boot_carry.changes(then, now) == {
        "added": ["den"],
        "removed": ["old"],
        "remade": ["sam"],
        "password": ["ann"],
        "role": [],
    }


def test_the_promote_answer_says_which_copy_was_chosen(monkeypatch):
    from backend import door, machine_key
    from backend.api.machine import StartOnceRequest, promote_boot_environment

    monkeypatch.setattr(machine_key, "active", lambda: True)
    monkeypatch.setattr(be, "running_from_copy", lambda: False)
    monkeypatch.setattr(be, "boot_environment_status", lambda **_kw: {"root_fs": "btrfs", "promote_pending": COPY})
    monkeypatch.setattr(door, "via", lambda op, fn, **kw: {"ok": True, "promote": COPY, "previous_saved_as": "@r"})
    res = asyncio.run(promote_boot_environment(StartOnceRequest(name=COPY), **_ASKED))
    assert res["promote"] == COPY and res["previous_saved_as"] == "@r"
    # an older root service did not say it: the copy asked for is the one chosen
    monkeypatch.setattr(door, "via", lambda op, fn, **kw: {"ok": True, "previous_saved_as": "@r"})
    assert asyncio.run(promote_boot_environment(StartOnceRequest(name=COPY), **_ASKED))["promote"] == COPY
