"""Current sharing decisions survive unattended recovery."""

import json

import pytest

from backend.services import data_health, data_snapshot


@pytest.mark.parametrize("kind", ["update", "startup", "revert"])
@pytest.mark.parametrize("current", [None, {}, {"new": {"uses": 1}}])
def test_recovery_keeps_current_sharing_state(tmp_path, kind, current):
    saved = tmp_path / "saved"
    saved.mkdir()
    record = tmp_path / "shared_links.json"
    (saved / record.name).write_text('{"old": {}}')
    (saved / "prefs.json").write_text("{}")
    (saved / data_snapshot.MANIFEST).write_text(json.dumps({"kind": kind, "files": [record.name, "prefs.json"]}))
    if current is not None:
        record.write_text(json.dumps(current))
    restored = data_snapshot.restore_snapshot(str(saved), str(tmp_path))
    assert restored == ["prefs.json"]
    assert (json.loads(record.read_text()) if record.exists() else None) == current


def test_new_update_copy_omits_the_live_register(tmp_path):
    record = tmp_path / "shared_links.json"
    record.write_text("{}")
    saved = data_snapshot.take_snapshot(str(tmp_path))
    assert record.name not in data_snapshot.list_snapshots(str(tmp_path))[0]["files"]
    assert not (tmp_path / saved / record.name).exists()


def test_settings_recovery_does_not_replay_an_old_grant(tmp_path):
    daily = tmp_path / data_health.DAILY_SUBDIR / "earlier"
    daily.mkdir(parents=True)
    record = tmp_path / "shared_links.json"
    (daily / record.name).write_text('{"old": {}}')
    assert not data_health.restore_json(str(record), str(tmp_path))
    assert not record.exists()
