"""Drive Health on a Kiboto OS machine in a VM: its disks are virtio (vda, vdb). The disk details
answered, but the history (400), the timeline (the page asked for serial "N/A", 404) and the
copy-to-spare offer (422) refused them, and the model read "0x1af4 (24.0 GB)". Partitions (vda1) and
junk (vdaaa) are still refused."""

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
    client.get("/api/drives/vda1/timeline", headers=auth_headers)
    assert asked[-1] == ("vda1", None)  # a partition is no device here: only a serial could be called so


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
        ("0x1af4", None, "Virtio block device (24.0 GB)"),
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
