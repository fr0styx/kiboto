"""B17: turning SMART tests off ended every VM snapshot schedule (they ran after that switch)."""

import re

from backend.services import scheduler


class OneRound:
    def __init__(self):
        self.rounds = 0

    def is_set(self):
        return self.rounds >= 1

    def wait(self, timeout=None):
        self.rounds += 1
        return False


def test_vm_snapshot_schedules_run_with_smart_tests_off(monkeypatch):
    for name in list(vars(scheduler)):
        if re.match(r"^_(run|maybe)_", name) and name != "_run_scheduled_tasks":
            monkeypatch.setattr(scheduler, name, lambda *a, **k: None)
    ran = []
    monkeypatch.setattr(scheduler, "_maybe_run_vm_snapshots", lambda now: ran.append(now))
    monkeypatch.setattr(scheduler, "until_next_look", lambda *a, **k: 0)
    monkeypatch.setattr(scheduler, "_SCHEDULER_STOP_EVENT", OneRound())
    monkeypatch.setattr(scheduler, "get_smart_schedule", lambda: {"enabled": False})
    monkeypatch.setattr("backend.services.snapshot_service.run_due", lambda now: [])
    monkeypatch.setattr("backend.services.offsite_backup.run_due", lambda now: [])
    gone = []  # the schedules of deleted shares are looked for once, at the first round
    monkeypatch.setattr("backend.services.snapshot_service.drop_gone_schedules", lambda: gone.append(1) or [])
    scheduler._run_scheduled_tasks()
    assert len(ran) == 1 and gone == [1]


def test_the_legacy_scrub_knows_kiboto_os_by_the_machine(monkeypatch):
    from backend import runtime

    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    assert scheduler._managed_host() is True


def test_a_snapshot_schedule_that_failed_is_alerted_and_a_late_one_is_not(monkeypatch):
    """B12: a failing schedule was shown on the Protection page only."""
    from backend.services import backup_watch, snapshot_service

    monkeypatch.setattr(
        snapshot_service,
        "list_schedules",
        lambda: [
            {"share": "photos", "last_result": "failed: no space left"},
            {"share": "docs", "last_result": "ok"},
            {"share": "music", "last_run": 0},  # late: its drives sleep
        ],
    )
    monkeypatch.setattr("backend.services.backup_engine.get_backup_jobs", lambda: [])
    monkeypatch.setattr("backend.services.offsite_backup.list_repos", lambda: [])
    monkeypatch.setattr("backend.services.replication_engine.overdue", lambda now: [])
    found = backup_watch.overdue_backups(now=1_000_000)
    assert found == [{"id": "photos", "name": "Snapshots of photos", "kind": "snapshot", "why": "its last run failed"}]


def test_a_new_drive_gets_the_sleep_timer_and_known_ones_are_left_alone(monkeypatch, tmp_path):
    """B15: a replaced or added drive never got the timer until the next restart; drives are told
    apart by serial, so a replacement that takes the old one's name is new too."""
    from backend import runtime
    from backend.services import drive_sleep

    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(drive_sleep, "STATE_FILE", str(tmp_path / "drive_sleep.json"))
    import json

    (tmp_path / "drive_sleep.json").write_text(json.dumps({"minutes": 30, "last": [], "seen": ["WD-A", "WD-B"]}))
    applied = []
    monkeypatch.setattr(drive_sleep, "at_start", lambda: applied.append(1) or [{"drive": "sdb", "state": "set"}])
    assert drive_sleep.cover_new({"sda": "WD-A", "sdb": "WD-B"}) == [] and applied == []
    # sdb was replaced: same name, another serial
    assert drive_sleep.cover_new({"sda": "WD-A", "sdb": "WD-NEW"}) == [{"drive": "sdb", "state": "set"}]
    assert applied == [1] and "WD-NEW" in drive_sleep.state()["seen"]
    assert drive_sleep.cover_new({"sda": "WD-A", "sdb": "WD-NEW"}) == []  # covered now
    assert "seen" not in drive_sleep.public_state()


def test_spinning_drives_are_told_apart_by_serial():
    import json

    from backend.hardware import drive_sleep as hw

    out = json.dumps(
        {
            "blockdevices": [
                {"name": "sda", "type": "disk", "rota": True, "tran": "sata", "serial": "WD-A"},
                {"name": "sdb", "type": "disk", "rota": "1", "tran": "sata", "serial": None},
                {"name": "sdc", "type": "disk", "rota": True, "tran": "usb", "serial": "USB-1"},
            ]
        }
    )
    assert hw.spinning_drive_ids(lambda cmd: (0, out)) == {"sda": "WD-A", "sdb": "sdb"}
    assert hw.spinning_drives(lambda cmd: (0, out)) == ["sda", "sdb"]
