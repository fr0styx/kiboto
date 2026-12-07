"""Service files are written whole beside their place and renamed over it: a part an earlier write
left (kiboto-firewall.service.new) is removed, a failed write leaves none, and the web process
without root leaves them to the update's helper instead of failing at start."""

from __future__ import annotations

import pytest

from backend.services import native_update as nu

UNIT = "[Unit]\nDescription=Kiboto firewall\n"


class Runs:
    def __init__(self):
        self.cmds = []

    def __call__(self, cmd, timeout=60, cwd=None, env=None, **_kw):
        self.cmds.append(cmd)
        return 0, ""


@pytest.fixture
def rel(tmp_path):
    rel = tmp_path / "rel"
    (rel / "packaging").mkdir(parents=True)
    (rel / "packaging" / "kiboto-firewall.service").write_text(UNIT)
    return rel


def test_a_part_left_by_a_cut_off_write_is_removed_and_the_file_written(tmp_path, rel):
    units = tmp_path / "units"
    units.mkdir()
    (units / "kiboto-firewall.service.new").write_text("[Unit]\nDescr")  # half of one
    run = Runs()
    assert nu.ensure_units(str(rel), run, str(units), door_current=lambda: True) == ["kiboto-firewall.service"]
    assert (units / "kiboto-firewall.service").read_text() == UNIT
    assert not (units / "kiboto-firewall.service.new").exists()
    assert ["systemctl", "daemon-reload"] in run.cmds


def test_a_part_beside_a_file_already_right_is_removed(tmp_path, rel):
    units = tmp_path / "units"
    units.mkdir()
    (units / "kiboto-firewall.service").write_text(UNIT)
    (units / "kiboto-firewall.service.new").write_text("old")
    run = Runs()
    assert nu.ensure_units(str(rel), run, str(units), door_current=lambda: True) == []
    assert not (units / "kiboto-firewall.service.new").exists() and run.cmds == []


def test_a_failed_write_leaves_no_part(tmp_path, rel, monkeypatch):
    units = tmp_path / "units"
    units.mkdir()
    (units / "kiboto-firewall.service").write_text("[Unit]\nDescription=old\n")

    def full(src, dst):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(nu.os, "replace", full)
    with pytest.raises(OSError, match="No space"):
        nu.ensure_units(str(rel), Runs(), str(units), door_current=lambda: True)
    assert sorted(p.name for p in units.iterdir()) == ["kiboto-firewall.service"]
    assert (units / "kiboto-firewall.service").read_text() == "[Unit]\nDescription=old\n"


def test_without_root_the_files_wait_for_the_update(tmp_path, rel, monkeypatch, caplog):
    units = tmp_path / "units"
    units.mkdir()
    (units / "kiboto-firewall.service").write_text("[Unit]\nDescription=old\n")
    (units / "kiboto-firewall.service.new").write_text("root's")  # root's part: not this process's to remove
    monkeypatch.setattr(nu, "_may_write", lambda folder: False)
    run = Runs()
    caplog.set_level("INFO", logger="Kiboto")
    assert nu.ensure_units(str(rel), run, str(units), door_current=lambda: True) == []
    assert (units / "kiboto-firewall.service").read_text() == "[Unit]\nDescription=old\n"
    assert (units / "kiboto-firewall.service.new").read_text() == "root's"
    assert run.cmds == [] and "root puts in place at the next update: kiboto-firewall.service" in caplog.text


def test_a_file_this_process_can_not_read_is_left_alone(tmp_path, rel):
    units = tmp_path / "units"
    (units / "kiboto-firewall.service").mkdir(parents=True)  # not a file it can read
    run = Runs()
    assert nu.ensure_units(str(rel), run, str(units), door_current=lambda: True) == []
    assert run.cmds == []


def test_the_check_asks_whether_the_folder_may_be_written(tmp_path):
    assert nu._may_write(str(tmp_path)) is True
    assert nu._may_write(str(tmp_path / "missing")) is False
