"""Drive Health on a Kiboto OS machine in a VM: its disks are virtio (vda, vdb). The disk details
answered, but the history (400), the timeline (the page asked for serial "N/A", 404) and the
copy-to-spare offer (422) refused them, and the model read "0x1af4 (24.0 GB)". Partitions (vda1) and
junk (vdaaa) are still refused, by the timeline too. A virtual machine's disk runs no self-tests: Drive
Health no longer asks for one."""

import pytest

from backend.hardware import disks
from backend.services import drive_check, spare_copy


def test_one_drive_name_for_drive_health_takes_virtio_disks_and_nothing_else():
    for name in ("sda", "sdab", "nvme0n1", "vda", "vdab", "xvda"):
        assert disks.DRIVE_NAME_RE.fullmatch(name), name
    for name in ("vda1", "vdaaa", "sda1", "nvme0n1p1", "vd", "../vda", "vda/x", "mmcblk0"):
        assert not disks.DRIVE_NAME_RE.fullmatch(name), name


def test_the_history_reads_a_virtio_disk_and_refuses_a_partition(client, auth_headers, monkeypatch):
    from backend import db

    seen = []
    monkeypatch.setattr(db, "get_smart_history_samples", lambda dev, days, bucket_secs, **_kw: seen.append(dev) or [])
    r = client.get("/api/drives/history?dev=vda&days=30", headers=auth_headers)
    assert r.status_code == 200 and r.json()["dev"] == "vda" and seen == ["vda"]
    for bad in ("vda1", "vdaaa"):
        assert client.get(f"/api/drives/history?dev={bad}", headers=auth_headers).status_code == 400


def test_the_timeline_of_a_virtio_disk_without_a_serial_goes_by_its_device(client, auth_headers, monkeypatch):
    import backend.drive_timeline as timeline

    asked = []
    monkeypatch.setattr("backend.hardware.disks.drive_serials_by_dev", lambda *_a, **_kw: {"vda": ""})
    monkeypatch.setattr(timeline, "build", lambda serial, dev, days, **_kw: asked.append((serial, dev)) or [])
    r = client.get("/api/drives/vda/timeline?days=90", headers=auth_headers)
    assert r.status_code == 200 and r.json()["dev"] == "vda" and asked == [("", "vda")]
    # a partition, a name cut short or too long: refused as the history refuses them, not read as a serial
    for bad in ("vdb1", "vda1", "vdaaa", "vd", "sda2", "nvme0n1p1", "xvdb3"):
        assert client.get(f"/api/drives/{bad}/timeline", headers=auth_headers).status_code == 400, bad
    assert asked == [("", "vda")]
    for serial in ("WD-WCC4N1234567", "S3Z9NB0K123456X", "Z1D2ABCD"):  # serial numbers still go
        assert client.get(f"/api/drives/{serial}/timeline", headers=auth_headers).status_code == 200, serial
    assert [a[0] for a in asked[1:]] == ["WD-WCC4N1234567", "S3Z9NB0K123456X", "Z1D2ABCD"]


def test_the_copy_to_spare_offer_answers_for_a_virtio_disk(client, auth_headers, monkeypatch, tmp_path):
    (tmp_path / "block" / "vda").mkdir(parents=True)
    monkeypatch.setattr(drive_check, "HOST_SYS", str(tmp_path))
    assert drive_check.kernel_name("vda") is None  # the drive checks keep to SATA/SAS and NVMe
    assert drive_check.kernel_name("vda", disks.DRIVE_NAME_RE) == "vda"
    monkeypatch.setattr(spare_copy, "_base", lambda name, **_kw: {"dev": name, "_record": {}})
    view = spare_copy.offer("vda")
    assert (view["dev"], view["offered"], view["why_not"]) == ("vda", False, "healthy")
    r = client.get("/api/drives/vda/copy-to-spare", headers=auth_headers)
    assert r.status_code == 200 and r.json()["why_not"] == "healthy"
    for bad in ("vda1", "vdaaa"):
        assert client.get(f"/api/drives/{bad}/copy-to-spare", headers=auth_headers).status_code == 422


@pytest.mark.parametrize(
    ("vendor", "model", "shown"),
    [
        ("0x1af4", None, "Virtual disk (24.0 GB)"),
        ("SanDisk", "Ultra", "SanDisk Ultra (24.0 GB)"),
        ("0x1234", None, "0x1234 (24.0 GB)"),  # an id Kiboto has no name for stays as it is
    ],
)
def test_a_virtio_disk_has_a_readable_model(monkeypatch, tmp_path, vendor, model, shown):
    blk = tmp_path / "block" / "vda"
    (blk / "device").mkdir(parents=True)
    (blk / "device" / "vendor").write_text(vendor + "\n")
    if model:
        (blk / "device" / "model").write_text(model + "\n")
    (blk / "size").write_text(str(24 * 1024**3 // 512))
    monkeypatch.setattr(disks, "HOST_SYS", str(tmp_path))
    fb = disks._sysfs_removable_fallback("vda")
    assert fb is not None and fb[0] == shown


def test_a_virtual_disk_is_not_asked_for_a_self_test(monkeypatch):
    """The finding "No self-test lately" offered "Run a long test" on a disk that has none."""
    from backend import drive_health

    plain = {"protocol": "ata", "attributes": {}, "failing_attributes": []}
    assert "no_recent_test" in [f["code"] for f in drive_health.findings_for(plain, tests=[], now=1e9)]
    virtual = {**plain, "no_self_test": True}
    assert "no_recent_test" not in [f["code"] for f in drive_health.findings_for(virtual, tests=[], now=1e9)]


def test_drive_health_marks_a_virtual_disk_as_one_without_self_tests(monkeypatch):
    import time

    from backend.api import drives

    sample = {"ts": time.time(), "temp": 30.0}
    monkeypatch.setattr(disks, "get_smart_history_samples", lambda dev: [sample])
    monkeypatch.setattr(disks, "get_smart_test_history", lambda dev, n: [])
    monkeypatch.setattr(disks, "virtual_disk", lambda name, *_a, **_kw: name.startswith("vd"))
    vda = disks.drive_health_for("vda", None)
    assert vda["no_self_test"] is True and "no_recent_test" not in [f["code"] for f in vda["findings"]]
    sda = disks.drive_health_for("sda", None)
    assert "no_self_test" not in sda and "no_recent_test" in [f["code"] for f in sda["findings"]]
    row = drives._summary({"dev": "vda"}, {"drive_health": vda})
    assert row["no_self_test"] is True
    assert "no_self_test" not in drives._summary({"dev": "sda"}, {"drive_health": sda})


def test_a_virtio_disk_shows_its_serial_and_says_it_is_virtual(monkeypatch, tmp_path):
    """Drive Health said serial "N/A" and "USB Mass Storage / Flash Media" for a virtual disk that has a serial."""
    blk = tmp_path / "block" / "vdb"
    (blk / "device").mkdir(parents=True)
    (blk / "device" / "vendor").write_text("0x1af4\n")
    (blk / "serial").write_text("KBISODATA1\n")
    (blk / "size").write_text(str(8 * 1024**3 // 512))
    monkeypatch.setattr(disks, "HOST_SYS", str(tmp_path))
    model, serial, _hours, _health, raw = disks._sysfs_removable_fallback("vdb")
    assert (model, serial) == ("Virtual disk (8.0 GB)", "KBISODATA1")
    assert "(Virtual disk)" in raw and "Flash Media" not in raw and "host machine" in raw


def test_a_usb_stick_without_a_serial_still_says_so(monkeypatch, tmp_path):
    blk = tmp_path / "block" / "sdz"
    (blk / "device").mkdir(parents=True)
    (blk / "device" / "vendor").write_text("SanDisk\n")
    (blk / "device" / "model").write_text("Ultra\n")
    (blk / "removable").write_text("1\n")
    (blk / "size").write_text(str(8 * 1024**3 // 512))
    monkeypatch.setattr(disks, "HOST_SYS", str(tmp_path))
    _model, serial, _hours, _health, raw = disks._sysfs_removable_fallback("sdz")
    assert serial == "N/A (Removable Media)" and "USB Mass Storage / Flash Media" in raw
