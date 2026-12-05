"""OS9-FILESMEDIA-5: only the real homes folder counts as homes; one of that name elsewhere is an
ordinary folder."""

import pytest

from backend import places
from backend.services import rag_engine, share_access


@pytest.fixture
def layout(tmp_path, monkeypatch):
    real = tmp_path / "pool" / "homes"
    (real / "alice").mkdir(parents=True)
    fake = tmp_path / "pool" / "Private" / "homes"
    (fake / "alice").mkdir(parents=True)
    monkeypatch.setattr(places, "homes_root", lambda: str(real))
    monkeypatch.setattr(share_access, "grants_for", lambda _u: [])
    monkeypatch.setattr(share_access, "known_shares", lambda: [])
    return real, fake


def test_the_real_home_is_the_persons_own(layout):
    real, _fake = layout
    assert share_access.level_for("alice", str(real / "alice")) == "write"
    assert share_access.level_for("alice", str(real)) == "list"
    assert share_access.level_for("bob", str(real / "alice")) == "none"


def test_a_homes_folder_elsewhere_gives_nothing(layout):
    _real, fake = layout
    assert share_access.level_for("alice", str(fake / "alice")) == "none"
    assert share_access.level_for("alice", str(fake)) == "none"


def test_the_index_rule_follows_the_real_homes_folder_only(layout):
    real, fake = layout
    assert share_access.file_level("alice", f"{real}/alice/a.txt", []) == "write"
    assert share_access.file_level("alice", f"{fake}/alice/a.txt", []) == "none"
    assert share_access.file_level("alice", f"{real}/bob/a.txt", [], [str(real)]) == "none"


def test_kib_classifies_only_the_real_homes_folder_as_a_home(layout):
    real, fake = layout
    assert rag_engine.classify_path_rbac(f"{real}/alice/a.txt")[:2] == ("user_home", "alice")
    assert rag_engine.classify_path_rbac(str(real))[0] == "admin_boot"
    assert rag_engine.classify_path_rbac(f"{fake}/alice/a.txt")[0] == "public_share"


def test_unraid_homes_count_when_the_storage_is_unraid(monkeypatch, tmp_path):
    from backend import config

    monkeypatch.setattr(config, "POOL_PATH", "/mnt/user", raising=False)
    monkeypatch.setattr(places, "homes_root", lambda: "/mnt/disk9/homes")
    assert places.homes_roots(resolve=False) == ["/mnt/disk9/homes", "/mnt/user/homes"]
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path), raising=False)
    monkeypatch.setattr(places, "homes_root", lambda: str(tmp_path / "homes"))
    assert places.home_owner(f"{tmp_path}/homes/Ann/x") == "ann"
    assert places.home_owner(f"{tmp_path}/other") is None
