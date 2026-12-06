"""No test depends on the free space of the machine running it: the update's and the system copy's
free-space checks read it through boot_environments.free_bytes, which conftest stubs."""

import types

import pytest

from backend.services import boot_environments as be
from backend.services import native_update
from backend.services.boot_environments import free_bytes as real_free_bytes  # before conftest's stub


def test_the_reader_asks_the_file_system(monkeypatch):
    monkeypatch.setattr(be.shutil, "disk_usage", lambda place, **_kw: types.SimpleNamespace(free=7))
    assert real_free_bytes("/anywhere") == 7


def test_by_default_the_tests_see_plenty(monkeypatch):
    monkeypatch.setattr(native_update, "UPDATE_ROOM_BYTES", 4 * 10**9)
    monkeypatch.setattr(be.shutil, "disk_usage", lambda place, **_kw: pytest.fail("read the real disk"))
    assert be.free_bytes("/tmp") >= 4 * 10**9
    native_update._room_for_an_update("/tmp/no-such-prefix")  # not refused, whatever this machine has


def test_a_free_space_test_sets_its_own(monkeypatch):
    monkeypatch.setattr(native_update, "UPDATE_ROOM_BYTES", 4 * 10**9)
    monkeypatch.setattr(be, "free_bytes", lambda place, **_kw: 3 * 10**9)
    with pytest.raises(native_update.UpdateFailed, match="3.0 GB free"):
        native_update._room_for_an_update("/tmp/no-such-prefix")
