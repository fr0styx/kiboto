"""A revert takes a "before-revert" snapshot first; that take prunes the oldest snapshots and must not
prune the one the revert is about to put back (VM trial 31: the target's manifest was gone)."""

import json
import os

from backend.services import data_snapshot, native_update


def _old_snapshots(data_dir, n):
    root = data_snapshot.snapshot_root(str(data_dir))
    names = [f"2026120{i}-000000-before-update" for i in range(1, n + 1)]
    for name in names:
        os.makedirs(os.path.join(root, name))
        with open(os.path.join(root, name, data_snapshot.MANIFEST), "w") as f:
            json.dump({"label": "before-update"}, f)
    return root, names


def test_the_snapshot_a_revert_puts_back_survives_the_before_revert_take(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "settings.json").write_text("{}")
    root, names = _old_snapshots(data, data_snapshot.KEEP)
    target = os.path.join(root, names[0])  # the oldest: the one a plain take would prune
    native_update._in_the_owners_name(
        str(data), ["take", str(data), "before-revert", json.dumps({"kind": "revert"}), target]
    )
    assert os.path.isfile(os.path.join(target, data_snapshot.MANIFEST))
    assert len(os.listdir(root)) == data_snapshot.KEEP + 1


def test_without_one_to_keep_the_oldest_goes_as_before(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "settings.json").write_text("{}")
    root, names = _old_snapshots(data, data_snapshot.KEEP)
    native_update._in_the_owners_name(str(data), ["take", str(data), "before-update", "{}"])
    assert not os.path.exists(os.path.join(root, names[0]))
    assert len(os.listdir(root)) == data_snapshot.KEEP


def test_the_command_line_take_passes_the_one_to_keep(tmp_path, capsys):
    data = tmp_path / "data"
    data.mkdir()
    (data / "settings.json").write_text("{}")
    root, names = _old_snapshots(data, data_snapshot.KEEP)
    target = os.path.join(root, names[0])
    assert data_snapshot.main(["x", "take", str(data), "before-revert", "{}", target]) == 0
    assert os.path.isdir(target)
    assert data_snapshot.main(["x", "take", str(data), "a", "{}", target, "extra"]) == 2
