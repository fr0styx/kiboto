"""D2: editing a VM keeps each extra disk's file; a renamed or unnamed disk never comes back empty."""

from backend.api.vms import kept_disks

OLD = [
    {"name": "", "size_gb": 50, "bus": "virtio", "path": "/mnt/storage/vms/vm-1/extra_disk_1.qcow2"},
    {"name": "media", "size_gb": 100, "bus": "virtio", "path": "/mnt/storage/vms/vm-1/media.qcow2", "format": "qcow2"},
]


def test_an_edit_keeps_each_disk_s_file_name_and_size():
    sent = [
        {"name": "", "size_gb": 50, "bus": "virtio", "path": OLD[0]["path"]},
        {"name": "renamed", "size_gb": 999, "bus": "virtio", "path": OLD[1]["path"]},
    ]
    out = kept_disks(OLD, sent)
    assert out[0] == OLD[0]
    assert out[1] == OLD[1]  # name and size stay: the file is the disk; size grows through resize


def test_a_disk_without_its_file_in_the_edit_is_known_by_its_name():
    out = kept_disks(OLD, [{"name": "media", "size_gb": 100, "bus": "virtio"}])
    assert out == [OLD[1]]


def test_new_and_removed_disks_and_a_new_bus():
    out = kept_disks(
        OLD, [{"name": "media", "bus": "virtio", "path": OLD[1]["path"]}, {"name": "backup", "size_gb": 20}]
    )
    assert out[0]["path"] == OLD[1]["path"] and out[1] == {"name": "backup", "size_gb": 20}
    assert len(out) == 2  # the unnamed disk was removed from the list (its file stays on disk)
    # a disk never started (no file yet, no name) is taken as sent
    assert kept_disks([{"name": "", "size_gb": 50}], [{"name": "", "size_gb": 60}]) == [{"name": "", "size_gb": 60}]
