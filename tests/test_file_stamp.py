"""A file that changed is seen as changed, also when its change time did not move.

On Debian 13's kernel (6.12) a file's change time moves only every few milliseconds: 2,000 quick
writes showed 18 different times, where a newer kernel shows 2,000. Caches that went by the time
alone then served the content from before the last save. Each test here saves twice and pins both
saves to the same time, which is what such a kernel does by itself."""

import json
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

from backend import api_tokens, fsutil
from backend.services import drive_notes, ip_block

T = 1_800_000_000_000_000_000  # one instant, in nanoseconds


def _same_instant(path):
    os.utime(path, ns=(T, T))


def test_a_stamp_tells_two_saves_at_one_instant_apart(tmp_path):
    path = str(tmp_path / "s.json")
    fsutil.atomic_write_json(path, {"n": 1})
    _same_instant(path)
    first = fsutil.file_stamp(path)
    fsutil.atomic_write_json(path, {"n": 2})  # same size, and then the same time
    _same_instant(path)
    second = fsutil.file_stamp(path)
    assert first[:2] == second[:2] and first != second  # only the file number differs
    with pytest.raises(OSError):
        fsutil.file_stamp(str(tmp_path / "missing.json"))


def test_the_json_cache_sees_a_change_made_outside_at_the_same_instant(tmp_path):
    path = str(tmp_path / "s.json")
    fsutil.atomic_write_json(path, {"n": 1})
    _same_instant(path)
    fsutil.clear_json_cache()
    assert fsutil.read_json_cached(path, max_age=0) == {"n": 1}
    other = tmp_path / "other.json"  # another process replaces the file, as the SFTP sidecar does
    other.write_text(json.dumps({"n": 2}))
    os.replace(other, path)
    _same_instant(path)
    assert fsutil.read_json_cached(path, max_age=0) == {"n": 2}


def test_the_cache_after_a_save_holds_the_files_real_stamp(tmp_path):
    path = str(tmp_path / "s.json")
    fsutil.atomic_write_json(path, {"n": 1})
    assert fsutil._JSON_CACHE[path][0] == fsutil.file_stamp(path)
    assert fsutil.read_json_cached(path, max_age=0) == {"n": 1}


def test_cache_keeps_hot_settings_and_counts_missing_paths(tmp_path, monkeypatch):
    fsutil.clear_json_cache()
    monkeypatch.setattr(fsutil, "_JSON_CACHE_MAX_PATHS", 2)
    hot, cold, missing = (str(tmp_path / name) for name in ("hot", "cold", "optional"))
    fsutil.atomic_write_json(hot, 1)
    fsutil.atomic_write_json(cold, 2)
    assert fsutil.read_json_cached(hot) == 1
    assert fsutil.read_json_cached(missing, "first") == "first"
    assert list(fsutil._JSON_CACHE) == [hot, missing]
    with monkeypatch.context() as m:
        m.setattr(fsutil, "file_stamp", lambda path: pytest.fail(f"unexpected stat of {path}"))
        assert fsutil.read_json_cached(missing, "second") == "second"
        assert fsutil.read_json_cached(hot) == 1
    fsutil.atomic_write_json(missing, 3)
    assert fsutil.read_json_cached(missing) == 3
    assert fsutil.read_json_cached(cold) == 2  # evicted, still on disk
    assert list(fsutil._JSON_CACHE) == [missing, cold]


def test_cache_counts_saved_bytes_once_and_forgets_oversize_replacements(tmp_path, monkeypatch):
    fsutil.clear_json_cache()
    monkeypatch.setattr(fsutil, "_JSON_CACHE_MAX_BYTES", 6)
    a, b = (str(tmp_path / name) for name in ("a", "b"))
    fsutil.atomic_write_json(a, 100)
    fsutil.atomic_write_json(b, 200)
    fsutil.atomic_write_json(a, 101)
    assert fsutil.read_json_cached(b, max_age=0) == 200
    assert fsutil._JSON_CACHE_BYTES == 6 and len(fsutil._JSON_CACHE) == 2
    fsutil.atomic_write_json(b, 2000)
    assert list(fsutil._JSON_CACHE) == [b]
    fsutil.atomic_write_json(b, "too large")
    assert fsutil.read_json_cached(b) == "too large"
    assert not fsutil._JSON_CACHE and fsutil._JSON_CACHE_BYTES == 0
    fsutil.atomic_write_json(b, 1)
    fsutil.clear_json_cache()
    assert fsutil._JSON_CACHE_BYTES == 0


def test_cache_drops_old_value_if_stamp_fails_after_save(tmp_path, monkeypatch):
    path = str(tmp_path / "settings.json")
    fsutil.atomic_write_json(path, 1)

    def unavailable(path):
        raise OSError

    with monkeypatch.context() as m:
        m.setattr(fsutil, "file_stamp", unavailable)
        fsutil.atomic_write_json(path, 2)
        assert path not in fsutil._JSON_CACHE
        assert fsutil.read_json_cached(path, "unavailable") == "unavailable"
    assert fsutil.read_json_cached(path) == 2


def test_concurrent_saves_leave_a_bounded_cache_matching_disk(tmp_path, monkeypatch):
    fsutil.clear_json_cache()
    monkeypatch.setattr(fsutil, "_JSON_CACHE_MAX_PATHS", 8)
    paths = [str(tmp_path / str(i)) for i in range(24)]

    def save(i):
        path = paths[i // 5]
        fsutil.atomic_write_json(path, i)
        fsutil.read_json_cached(path, max_age=0)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(save, range(120)))
    assert len(fsutil._JSON_CACHE) == 8
    assert sum(os.stat(path).st_size for path in fsutil._JSON_CACHE) == fsutil._JSON_CACHE_BYTES
    assert all(data == fsutil.read_json(path) for path, (_, data, _) in fsutil._JSON_CACHE.items())
    assert not set(paths).intersection(fsutil._JSON_LOCKS)


def test_drive_notes_removed_at_the_same_instant_are_gone(tmp_path, monkeypatch):
    path = tmp_path / "drive_notes.json"
    monkeypatch.setattr(drive_notes, "NOTES_FILE", str(path))
    monkeypatch.setattr(drive_notes, "_cache", {"key": None, "data": {}})
    real = fsutil.atomic_write_json

    def save_at_one_instant(p, data, **kw):
        real(p, data, **kw)
        _same_instant(p)

    monkeypatch.setattr(drive_notes, "atomic_write_json", save_at_one_instant)
    drive_notes.save("WD-ABC123", "2024-05-01", "2027-05-01", "bay 3")
    assert "WD-ABC123" in drive_notes.all_notes()
    drive_notes.save("WD-ABC123")  # all empty removes them
    assert drive_notes.all_notes() == {}


def test_the_block_list_is_read_again_after_a_change_at_the_same_instant(tmp_path, monkeypatch):
    store = tmp_path / "ip_blocks.json"
    monkeypatch.setattr(ip_block, "STORE", str(store))
    monkeypatch.setattr(ip_block, "_cache", {"loaded": False, "checked": 0.0, "mtime": None, "blocks": {}})
    monkeypatch.setattr(ip_block, "RECHECK_S", 0.0)
    store.write_text(json.dumps({"203.0.113.9": {"until": None}, "203.0.113.8": {"until": None}}))
    _same_instant(store)
    assert ip_block.is_blocked("203.0.113.9")
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"203.0.113.7": {"until": None}, "203.0.113.8": {"until": None}}))  # the same size
    os.replace(other, store)
    _same_instant(store)
    assert not ip_block.is_blocked("203.0.113.9") and ip_block.is_blocked("203.0.113.7")


def test_tokens_saved_twice_at_one_instant_are_the_later_ones(tmp_path, monkeypatch):
    path = tmp_path / "api_tokens.json"
    monkeypatch.setattr(api_tokens, "TOKENS_FILE", str(path))
    monkeypatch.setattr(api_tokens, "_TOKENS_CACHE", {})
    monkeypatch.setattr(api_tokens, "_tokens_file_mtime_ns", None)
    path.write_text(json.dumps({"a": {"name": "one", "hash": "x" * 64, "scopes": []}}))
    _same_instant(path)
    assert list(api_tokens.load_tokens()) == ["a"]
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"b": {"name": "two", "hash": "y" * 64, "scopes": []}}))
    os.replace(other, path)
    _same_instant(path)
    assert list(api_tokens.load_tokens()) == ["b"]
