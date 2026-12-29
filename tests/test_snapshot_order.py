"""Changes to local time must not cost a recovery point."""

import json
from pathlib import Path

from backend.services import data_health
from backend.services import data_snapshot as ds


def test_backwards_date_and_clock_preserve_last_copies(tmp_path, monkeypatch):
    folder = str(tmp_path)
    snapshots = []
    for i in range(6):
        monkeypatch.setattr(ds.time, "strftime", lambda *args, i=i: f"20261229-1{9 - i}0200")
        monkeypatch.setattr(ds.time, "time", lambda i=i: 1000 - i)
        snapshots.append(ds.take_snapshot(folder, "update"))
    assert [s["path"] for s in ds.list_snapshots(folder)] == snapshots[-ds.KEEP :][::-1]
    assert Path(snapshots[-1]).exists()


def test_repeated_names_stable_and_protected(tmp_path, monkeypatch):
    monkeypatch.setattr(ds.time, "strftime", lambda *args: "20261229-070200")
    data = str(tmp_path)
    first = ds.take_snapshot(data, "z")
    stable = ds.take_snapshot(data, "s", extra={"stable": True})
    for _ in range(14):
        last = ds.take_snapshot(data, "a", protect=first, keep=2)
    copies = ds.list_snapshots(data)
    assert copies[0]["path"] == last
    assert len(copies) == 4
    assert Path(first).exists() and Path(stable).exists()


def test_incomplete_and_legacy_copies(tmp_path):
    data = str(tmp_path)
    root = Path(ds.snapshot_root(data))
    pending = root / "000"
    pending.mkdir(parents=True)
    for name in ("z", "y"):
        folder = root / name
        folder.mkdir()
        (folder / ds.MANIFEST).write_text(json.dumps({"sequence": "wrong"}))
    latest = ds.take_snapshot(data, keep=2)
    assert pending.is_dir()
    assert [s["path"] for s in ds.list_snapshots(data)] == [latest, str(root / "z")]


def test_a_future_timestamp_does_not_skip_the_next_backup(tmp_path, monkeypatch):
    data = str(tmp_path)
    ds.snapshot_if_build_changed(data, "old")
    ds.take_snapshot(data, extra={"to_build": "new"})
    monkeypatch.setattr(ds.time, "time", lambda: 100000)
    assert ds.snapshot_if_build_changed(data, "new")


def test_auto_repair_uses_the_last_complete_copy_across_both_folders(tmp_path, monkeypatch):
    data = str(tmp_path)
    pref = tmp_path / "prefs.json"
    pref.write_text('{"value":"first"}')
    monkeypatch.setattr(ds.time, "strftime", lambda *args: "20261229-150000")
    ds.take_snapshot(data, "update")
    pref.write_text('{"value":"second"}')
    monkeypatch.setattr(ds.time, "strftime", lambda *args: "20261229-080000")
    ds.take_snapshot(data, "daily", root=str(tmp_path / data_health.DAILY_SUBDIR))
    pref.unlink()
    assert data_health.restore_json(str(pref), data)
    assert json.loads(pref.read_text()) == {"value": "second"}


def test_repair_prefers_a_complete_legacy_copy_before_a_folder_without_a_manifest(tmp_path):
    data = str(tmp_path)
    older = Path(ds.snapshot_root(data)) / "20261229-080000"
    later = tmp_path / data_health.DAILY_SUBDIR / "20261229-090000"
    older.mkdir(parents=True)
    later.mkdir(parents=True)
    (older / ds.MANIFEST).write_text(json.dumps({"label": "legacy", "files": ["prefs.json"]}))
    (older / "prefs.json").write_text('{"value":"complete"}')
    (later / "prefs.json").write_text('{"value":"fallback"}')

    pref = tmp_path / "prefs.json"
    assert data_health.restore_json(str(pref), data)
    assert json.loads(pref.read_text()) == {"value": "complete"}

    pref.unlink()
    (older / "prefs.json").write_text("{bad")
    assert data_health.restore_json(str(pref), data)
    assert json.loads(pref.read_text()) == {"value": "fallback"}
