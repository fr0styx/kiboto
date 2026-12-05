"""B8: private folders get what shared folders have: their own Recycle Bin (File Explorer and SMB),
emptied by the daily sweep, and a ransomware guard file inside each one."""

import os

import pytest

from backend import config, places
from backend.services import recycle_bin as rb


@pytest.fixture
def storage(tmp_path, monkeypatch):
    root = tmp_path / "pool"
    (root / "homes" / "ana" / "docs").mkdir(parents=True)
    (root / "homes" / "ben").mkdir(parents=True)
    (root / "homes" / ".hidden").mkdir()
    (root / "photos").mkdir()
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(root)])
    monkeypatch.setattr(places, "homes_root", lambda: str(root / "homes"))
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    os.makedirs(tmp_path / "data", exist_ok=True)
    return root


def test_a_delete_inside_a_private_folder_goes_to_that_persons_bin(storage):
    real = os.path.realpath(storage)
    assert rb.bin_for(str(storage / "homes" / "ana" / "docs" / "a.txt")) == f"{real}/homes/ana/.RecycleBin"
    assert rb.bin_for(str(storage / "homes" / "ana" / "b.txt")) == f"{real}/homes/ana/.RecycleBin"
    assert rb.bin_for(str(storage / "homes" / "ana" / ".RecycleBin" / "files" / "x")) is None  # already in a bin
    assert rb.bin_for(str(storage / "photos" / "p.jpg")) == f"{real}/photos/.RecycleBin"  # shares as before


def test_each_persons_bin_is_listed_and_swept(storage, monkeypatch):
    for person in ("ana", "ben"):
        (storage / "homes" / person / ".RecycleBin" / "files").mkdir(parents=True)
    real = os.path.realpath(storage)
    assert sorted(rb.home_bins()) == [f"{real}/homes/ana/.RecycleBin", f"{real}/homes/ben/.RecycleBin"]
    monkeypatch.setattr(rb, "asleep", lambda b: False)  # all_bins asks first (OS9-FILESMEDIA-12)
    assert f"{real}/homes/ben/.RecycleBin" in rb.all_bins()
    emptied = []
    monkeypatch.setattr(rb, "auto_empty", lambda b: emptied.append(b) or 0)
    rb.sweep([str(storage / "photos")])
    assert f"{real}/homes/ana/.RecycleBin" in emptied and f"{real}/homes/ben/.RecycleBin" in emptied


def test_no_homes_folder_is_no_bins(tmp_path, monkeypatch):
    monkeypatch.setattr(places, "homes_root", lambda: str(tmp_path / "none"))
    assert rb.home_bins() == []


def test_the_guard_watches_inside_each_private_folder(storage, monkeypatch):
    from backend.services import ransomware_guard

    monkeypatch.setenv("POOL_PATH", str(storage))
    monkeypatch.setattr(
        "backend.services.samba_engine.get_samba_engine", lambda: type("E", (), {"list_shares": lambda self: []})()
    )
    roots = ransomware_guard.RansomwareGuard.protected_roots()
    assert str(storage / "homes" / "ana") in roots and str(storage / "homes" / "ben") in roots
    assert str(storage / "homes" / ".hidden") not in roots


def test_the_daily_sweep_lists_no_homes_folder_on_a_sleeping_drive(storage, monkeypatch):
    """B3-13: the homes folder was read before its drive was asked whether it sleeps."""
    (storage / "homes" / "ana" / ".RecycleBin").mkdir(parents=True)
    homes = os.path.realpath(storage / "homes")
    monkeypatch.setattr(rb, "asleep", lambda b: os.path.dirname(b) == homes)
    monkeypatch.setattr(rb, "home_bins", lambda: pytest.fail("the homes folder was listed"))
    monkeypatch.setattr(rb, "auto_empty", lambda b: 0)
    assert rb.sweep([]) == 0
