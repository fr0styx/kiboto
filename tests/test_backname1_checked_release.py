"""Going back a version: the release that was checked is the one gone back to."""

import json
import os
import subprocess
import sys

import pytest

import backend
from backend.services import data_snapshot, release_floor
from backend.services import native_update as nu

NOW, KEPT, OLD = "2.1.6-1111111-20261220", "2.1.5-2222222-20261210", "2.1.2-3333333-20261120"
NEWER, OLDER = "20261220-101010-before-update", "20261210-101010-before-update"
NO_PASSWORD = release_floor.AdminWord("", "")


class Box:
    """Runs 2.1.6 with the floor at 2.1.4; 2.1.5 and 2.1.2 are kept, each with its copy of the data."""

    def __init__(self, folder):
        self.prefix, self.data = folder / "opt", folder / "data"
        for name in (NOW, KEPT, OLD):
            rel = self.prefix / "releases" / name
            (rel / "backend").mkdir(parents=True)
            (rel / "backend" / "__init__.py").write_text(f'__version__ = "{name.split("-")[0]}"\n')
            (rel / "venv").symlink_to(folder)
        (self.prefix / "current").symlink_to(self.prefix / "releases" / NOW)
        self.note(NEWER, from_release=KEPT)
        self.note(OLDER, from_release=OLD)
        self.ran, self.went, self.results = [], [], []

    def folder(self, sid):
        return self.data / "backups" / "pre-update" / sid

    def note(self, sid, **more):
        self.folder(sid).mkdir(parents=True, exist_ok=True)
        said = {"kind": "update", "created_at": 5.0, "files": ["users.db"], "left_out": [], **more}
        (self.folder(sid) / data_snapshot.MANIFEST).write_text(json.dumps(said))

    def run(self, cmd, timeout=60, **k):
        self.ran.append(cmd)
        return 0, ""

    def ask(self, sid, older_ok=NO_PASSWORD):
        nu._start_back_here(sid, str(self.data), 8082, str(self.prefix), self.run, older_ok=older_ok)
        return next(c for c in self.ran if c[0] == "systemd-run")

    def helper(self, cmd, monkeypatch):
        """What systemd would start: the command's environment and arguments."""
        for word in cmd:
            if word.startswith("--setenv="):
                monkeypatch.setenv(*word.removeprefix("--setenv=").split("=", 1))
        snapshot, data, port = cmd[cmd.index("back") + 1 :]
        return nu.back(snapshot, data, int(port), str(self.prefix), self.run)


@pytest.fixture
def box(tmp_path, monkeypatch):
    from backend.services import self_updater

    b = Box(tmp_path)
    monkeypatch.setattr(release_floor, "LOWEST_VERSION", "2.1.4")
    monkeypatch.setattr(backend, "__version__", "2.1.6")
    monkeypatch.delenv("KIBOTO_BACK_TO", raising=False)
    monkeypatch.setattr(self_updater, "write_update_result", lambda d, r, why="", **k: b.results.append((r, why)))
    monkeypatch.setattr(nu, "_stopped_for", lambda m, p, r, w: b.went.append(os.path.basename(m["to"])) or "reverted")
    return b


def test_going_back_goes_to_the_checked_release(box, monkeypatch):
    assert box.helper(box.ask(NEWER), monkeypatch) == "reverted"
    assert box.went == [KEPT] and box.results == []


def test_an_older_kept_release_only_with_the_password(box, monkeypatch):
    with pytest.raises(nu.UpdateFailed, match=release_floor.NEEDS_PASSWORD):
        box.ask(OLDER)
    assert box.ran == []
    assert box.helper(box.ask(OLDER, older_ok=True), monkeypatch) == "reverted" and box.went == [OLD]


def test_a_note_does_not_say_where_its_copy_lies(box, monkeypatch):
    box.note(NEWER, from_release=KEPT, path=str(box.folder(OLDER)), id=OLDER)
    listed = {s["id"]: s for s in data_snapshot.list_snapshots(str(box.data))}
    assert {sid: s["path"] for sid, s in listed.items()} == {
        NEWER: str(box.folder(NEWER)),
        OLDER: str(box.folder(OLDER)),
    }
    assert listed[NEWER]["from_release"] == KEPT and listed[OLDER]["from_release"] == OLD
    assert box.helper(box.ask(NEWER), monkeypatch) == "reverted" and box.went == [KEPT]


@pytest.mark.parametrize("name", [OLD, "", "gone-1"])
def test_a_note_that_names_another_release_by_then_stops_going_back(box, monkeypatch, name):
    cmd = box.ask(NEWER)
    box.note(NEWER, from_release=name)
    assert box.helper(cmd, monkeypatch) == "not_reverted"
    assert box.went == [] and [r for r, _ in box.results] == ["not_reverted"]
    assert not [c for c in box.ran if c[:2] == ["systemctl", "stop"]]  # Kiboto was never stopped


def test_the_copies_are_read_once_for_the_check_and_what_follows(box, monkeypatch):
    real, reads = data_snapshot.list_snapshots, []

    def listed(data_dir):
        reads.append(data_dir)
        return real(data_dir)

    monkeypatch.setattr(data_snapshot, "list_snapshots", listed)
    box.ask(NEWER)
    assert len(reads) == 1


def test_an_older_helper_gets_the_checked_name_and_takes_no_notice(box, tmp_path):
    """The arguments are the ones every earlier helper knows: the name is in the environment alone."""
    cmd = box.ask(NEWER)
    assert f"--setenv=KIBOTO_BACK_TO={KEPT}" in cmd and cmd.index("back") == len(cmd) - 4
    assert not [word for word in cmd[cmd.index("-m") :] if KEPT in word]
    # an earlier version's own reading of its arguments
    old = tmp_path / "old.py"
    old.write_text("import sys\na = sys.argv\nassert len(a) == 5 and a[1] == 'back'\nprint(a[2], a[3], int(a[4]))\n")
    env = dict(w.removeprefix("--setenv=").split("=", 1) for w in cmd if w.startswith("--setenv="))
    said = subprocess.run(
        [sys.executable, str(old), *cmd[cmd.index("back") :]], env=env, capture_output=True, text=True
    )
    assert said.stdout.split() == [str(box.folder(NEWER)), str(box.data), "8082"]


def test_a_helper_asked_by_an_older_kiboto_goes_by_the_note(box):
    assert nu.back(str(box.folder(NEWER)), str(box.data), 8082, str(box.prefix), box.run) == "reverted"
    assert box.went == [KEPT]


def test_an_older_versions_helper_runs_only_when_it_knows_the_check(box):
    rel = box.prefix / "releases" / KEPT
    (rel / "venv").unlink()
    (rel / "venv" / "bin").mkdir(parents=True)
    (rel / "venv" / "bin" / "python").write_text("")
    (rel / "venv" / "bin" / "python").chmod(0o755)
    services = rel / "backend" / "services"
    services.mkdir()
    (services / "data_snapshot.py").write_text("protect=protect signin_carry records_carry")
    before = 'def _root_for_older\n"back-latest"\n"recovery_pending"\n'
    here = f"--working-directory={os.path.realpath(box.prefix / 'current')}"
    (services / "native_update.py").write_text(before)
    assert here in box.ask(NEWER)
    nu._let_go(nu._take_over(str(box.prefix)))
    box.ran.clear()
    (services / "native_update.py").write_text(before + 'CHECKED_RELEASE = "KIBOTO_BACK_TO"\n')
    assert f"--working-directory={os.path.realpath(rel)}" in box.ask(NEWER)


def test_a_note_gives_only_the_fields_it_should_have(box):
    odd = {"created_at": "soon", "stable": "yes", "label": 7, "files": "all", "to": ["x"], "from_build": {}, "more": 1}
    box.note(NEWER, from_release=KEPT, **odd)
    first, second = data_snapshot.list_snapshots(str(box.data))
    assert first == {
        "id": NEWER,
        "path": str(box.folder(NEWER)),
        "kind": "update",
        "from_release": KEPT,
        "left_out": [],
    }
    assert second["created_at"] == 5.0 and second["files"] == ["users.db"]
    for at in (float("nan"), float("inf"), -1, True, 10**400):
        box.note(NEWER, created_at=at)
        assert "created_at" not in data_snapshot.list_snapshots(str(box.data))[0]
    (box.folder(NEWER) / data_snapshot.MANIFEST).write_text("[" * 200_000)
    assert [s["id"] for s in data_snapshot.list_snapshots(str(box.data))] == [OLDER]


def test_what_a_copy_writes_in_its_note_is_what_the_list_gives(tmp_path):
    """A field added to the notes is added to the list too."""
    data = tmp_path / "data"
    data.mkdir()
    extra = {k: "x" for k in data_snapshot._NOTED_TEXT} | {"stable": True}
    path = data_snapshot.take_snapshot(str(data), label="x", extra=extra)
    with open(os.path.join(path, data_snapshot.MANIFEST), encoding="utf-8") as f:
        said = json.load(f)
    assert data_snapshot.list_snapshots(str(data)) == [{**said, "id": os.path.basename(path), "path": path}]
