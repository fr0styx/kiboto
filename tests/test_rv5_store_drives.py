"""R5-SECSTORE-6: a SAS drive Kiboto watched before it kept a first count is not reset to "keep an eye
on it" at the upgrade (its base comes from the stored history), and a drive being copied to a spare is
judged by all its errors. R5-SECSTORE-9: the new-drive check runs its full safety check on the first
span and then now and then, a cheap one in between."""

import pytest

from backend import drive_baseline
from backend.hardware import disks
from backend.services import spare_copy
from tests.test_drive_burn_in import box  # noqa: F401 (the fixture)
from tests.test_drive_sas_nvme_logs import DAY, NOW, _sectors, sas_with


@pytest.fixture
def kept(tmp_path, monkeypatch):
    monkeypatch.setattr(drive_baseline, "BASELINE_FILE", str(tmp_path / "baseline.json"))
    monkeypatch.setattr(spare_copy, "STATE_FILE", str(tmp_path / "spare_copy.json"))
    monkeypatch.setattr(drive_baseline, "SPARE_COPY_FILE", spare_copy.STATE_FILE)
    return tmp_path


HISTORY = [
    {"ts": NOW - 30 * DAY, "offline_uncorrectable": 3},
    {"ts": NOW - 10 * DAY, "offline_uncorrectable": 3},
    {"ts": NOW - 2 * DAY, "offline_uncorrectable": 6},
]


def test_the_seed_is_the_oldest_total_and_when_it_last_rose():
    assert drive_baseline.history_seed(HISTORY) == (3, NOW - 2 * DAY)
    assert drive_baseline.history_seed([{"ts": 1, "offline_uncorrectable": 4}]) == (4, None)
    assert drive_baseline.history_seed([]) is None and drive_baseline.history_seed([{"ts": 1}]) is None


def test_a_drive_whose_errors_grew_before_the_upgrade_still_needs_replacing(kept):
    live = sas_with(read=5, verify=1)  # six now; the history held three a month ago
    disks._note_sas_media(live, ("SAS-7",), HISTORY)
    assert live["sas_media"] == {"base": 3, "count": 6, "grew_at": int(NOW - 2 * DAY)}
    f = _sectors(live)["unreadable_sectors"]
    assert f["severity"] == "now" and f["params"] == {"n": 3}
    # without a history (a drive Kiboto never saw before) the first reading is the base, as before
    fresh = sas_with(read=5, verify=1)
    disks._note_sas_media(fresh, ("SAS-8",), [])
    assert fresh["sas_media"] == {"base": 6, "count": 6, "grew_at": None}
    assert list(_sectors(fresh)) == ["sas_uncorrected_old"]


def test_the_seed_never_counts_fewer_errors_as_new(kept):
    # the total holds write errors too: a base above the read and verify count now is the count now
    live = sas_with(read=1, verify=0)
    disks._note_sas_media(live, ("SAS-6",), [{"ts": NOW - DAY, "offline_uncorrectable": 9}])
    assert live["sas_media"] == {"base": 1, "count": 1, "grew_at": None}
    # a kept base is never moved by the history again
    disks._note_sas_media(sas_with(read=2, verify=0), ("SAS-6",), [{"ts": 1, "offline_uncorrectable": 0}])
    assert drive_baseline.sas_media("SAS-6", None)["base"] == 1


def test_a_drive_being_copied_to_a_spare_is_judged_by_all_its_errors(kept):
    from backend.fsutil import atomic_write_json

    copy = {"failing": "SAS-9", "spare": "SPARE-1", "state": "running", "started": NOW - 3600}
    atomic_write_json(spare_copy.STATE_FILE, {"copies": {"pool1": copy}})
    live = sas_with(read=2, verify=1)
    disks._note_sas_media(live, ("SAS-9",), [])
    assert "sas_media" not in live  # the usual rule: every error counts
    assert _sectors(live)["unreadable_sectors"]["params"] == {"n": 3}
    spare = sas_with(read=2, verify=1)
    disks._note_sas_media(spare, ("SPARE-1",), [])  # the spare itself is judged as usual
    assert spare["sas_media"]["base"] == 3


# ---- R5-SECSTORE-9: the full check now and then, a cheap one in between ----


def test_the_full_check_runs_on_the_first_span_and_then_every_few_minutes(box, monkeypatch):  # noqa: F811
    from backend.services import drive_write_pass as wp

    full, clock = [], [1000.0]
    real = wp.check
    monkeypatch.setattr(wp, "check", lambda dev, confirm, probe=True: full.append(dev) or real(dev, confirm, probe))
    monkeypatch.setattr(wp.time, "monotonic", lambda: clock[0])
    mib = 1024**2
    for start in range(0, 16 * mib, 4 * mib):
        assert wp.span("sdc", start, 4 * mib, "write", "SER9")["errors"] == 0
    assert full == ["sdc"]  # the first span only
    clock[0] += wp.FULL_EVERY_SECS
    wp.span("sdc", 4 * mib, 4 * mib, "verify", "SER9")
    assert full == ["sdc", "sdc"]


def test_the_cheap_check_still_refuses_another_drive_a_mount_or_a_holder(box):  # noqa: F811
    from backend.services import drive_write_pass as wp

    mib = 1024**2
    wp.span("sdc", 0, 4 * mib, "write", "SER9")
    box.idents["sdc"]["serial"] = "SOMEONE-ELSE"
    with pytest.raises(ValueError):
        wp.span("sdc", 4 * mib, 4 * mib, "write", "SER9")
    box.idents["sdc"]["serial"] = "SER9"
    wp.span("sdc", 0, 4 * mib, "write", "SER9")
    (box.sys / "sdc" / "holders" / "dm-0").mkdir()
    with pytest.raises(ValueError) as e:
        wp.span("sdc", 4 * mib, 4 * mib, "write", "SER9")
    assert wp.refusal_key(e.value) == "in_use_held"
    (box.sys / "sdc" / "holders" / "dm-0").rmdir()
    wp.span("sdc", 0, 4 * mib, "write", "SER9")
    (box.tmp / "proc" / "1" / "mounts").write_text("/dev/sdc /mnt/x ext4 rw 0 0\n")
    with pytest.raises(ValueError) as e:
        wp.span("sdc", 4 * mib, 4 * mib, "write", "SER9")
    assert wp.refusal_key(e.value) == "in_use_mounted"
