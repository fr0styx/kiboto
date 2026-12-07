"""OS10-SEC-15: send-me-files links count against the maker's quota in their home, and what arrives
in a private folder never reaches the household's event log."""

import pytest
from fastapi import HTTPException

from backend import places
from backend.api.files import upload_links
from backend.services import user_spaces


@pytest.fixture
def homes(tmp_path, monkeypatch):
    root = tmp_path / "pool" / "homes"
    (root / "bob" / "inbox").mkdir(parents=True)
    (tmp_path / "pool" / "Shared").mkdir()
    monkeypatch.setattr(places, "homes_root", lambda: str(root))
    monkeypatch.setattr(upload_links, "_ARRIVING", {})
    return tmp_path / "pool"


def test_a_file_past_the_makers_quota_is_refused_and_nothing_stays_held(homes, monkeypatch):
    seen = {"held": [], "released": []}

    def check(user, target, size, key=""):
        seen["held"].append((user, key))
        raise user_spaces.QuotaExceeded(10, 10, size)

    monkeypatch.setattr(user_spaces, "check_upload", check)
    monkeypatch.setattr(user_spaces, "release_upload", lambda user, key: seen["released"].append((user, key)))
    item = {"created_by": "bob", "max_upload_mb": 10}
    with (
        pytest.raises(HTTPException) as refused,
        upload_links.room("t1", item, 100, str(homes / "homes" / "bob" / "inbox")),
    ):
        pass
    assert refused.value.status_code == 413
    assert seen["held"] == seen["released"] and seen["held"][0][0] == "bob"
    assert upload_links._ARRIVING == {}


def test_a_file_within_the_quota_is_held_until_it_is_counted(homes, monkeypatch):
    held = {}
    monkeypatch.setattr(
        user_spaces, "check_upload", lambda user, target, size, key="": held.update({key: size}) or 1000
    )
    monkeypatch.setattr(user_spaces, "release_upload", lambda user, key: held.pop(key))
    with upload_links.room("t2", {"created_by": "bob"}, 100, str(homes / "homes" / "bob" / "inbox")):
        assert list(held.values()) == [100]
    assert held == {}


def test_what_arrives_in_a_private_folder_tells_only_the_maker(homes, monkeypatch):
    from backend import state
    from backend.services import notifications

    events, told = [], []
    monkeypatch.setattr(state, "add_event", lambda *a, **k: events.append(a))
    monkeypatch.setattr(notifications, "notify_person", lambda *a, **k: told.append(a))
    item = {"created_by": "bob", "label": "Inbox", "path": str(homes / "homes" / "bob" / "inbox")}
    upload_links.note(item, "tax-2026.pdf", 1234, "192.0.2.7")
    assert events == []
    assert told and told[0][0] == "bob" and "tax-2026" not in " ".join(map(str, told[0]))
    upload_links.note(
        {"created_by": "bob", "label": "Shared", "path": str(homes / "Shared")}, "scan.pdf", 9, "192.0.2.7"
    )
    assert events and "scan.pdf" in events[0][2]
