"""VM R1: the VM page's ten-second light list carries only state, address, network and numbers, and it
replaced the full records; Settings opened from such a record sent the machine's USB and PCI devices,
shared folders and extra disks back empty, and the save removed them. The page now reads the machine
fresh before Settings opens, and says how many of each list its form was drawn with (seen_counts): the
server refuses a save whose counts differ from what is stored, as a second line of defence."""

import os
import re

import pytest

from backend.api import vms as vms_api
from backend.auth import AuthenticatedPrincipal
from backend.errors import ApiError
from backend.services import vm_qemu, vm_view
from tests.vmr_helpers import rec

ADMIN = AuthenticatedPrincipal(username="sam", role_id="admin", scopes=["system:config", "vms:manage"])
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LISTS = ("usb_passthrough", "pci_passthrough", "host_shares", "secondary_disks")
EMPTY = {k: [] for k in LISTS}


@pytest.fixture
def stored(monkeypatch):
    """A stopped machine with one of each: a USB device, a PCI device, a shared folder, an extra disk."""
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, **_kw: False)
    vm = rec(
        "vm-r1",
        "den",
        usb_passthrough=[{"key": "id:1234:5678", "vendor_id": "1234", "product_id": "5678"}],
        pci_passthrough=[{"slot": "0000:03:00.0", "name": "GPU"}],
        host_shares=[{"host_path": "/srv/media", "mount_tag": "media", "driver": "virtiofs"}],
        secondary_disks=[{"name": "data", "size_gb": 50, "bus": "virtio", "path": "/srv/vms/data.qcow2"}],
    )
    vm_qemu._save_vms([vm])
    return vm


def _now():
    return next(v for v in vm_qemu.load_vms() if v["id"] == "vm-r1")


def test_a_form_drawn_without_the_lists_cannot_empty_them(stored):
    """What the old page sent after a light refresh: every list empty, from a record that had none."""
    req = vms_api.VmUpdateRequest(**EMPTY, firmware="seabios", seen_counts={k: 0 for k in LISTS})
    with pytest.raises(ApiError) as e:
        vms_api.update_vm("vm-r1", req, ADMIN)
    assert e.value.status_code == 409
    assert e.value.error == "vm_settings_changed"
    after = _now()
    for k in LISTS:
        assert after[k] == stored[k], k


def test_one_list_off_by_one_is_refused_too(stored):
    seen = {k: 1 for k in LISTS} | {"host_shares": 0}
    req = vms_api.VmUpdateRequest(host_shares=[], seen_counts=seen)
    with pytest.raises(ApiError):
        vms_api.update_vm("vm-r1", req, ADMIN)
    assert _now()["host_shares"] == stored["host_shares"]


def test_a_form_that_saw_them_removes_them_as_asked(stored):
    req = vms_api.VmUpdateRequest(**EMPTY, seen_counts={k: 1 for k in LISTS})
    vms_api.update_vm("vm-r1", req, ADMIN)
    after = _now()
    for k in LISTS:
        assert after[k] == [], k


def test_without_seen_counts_a_list_not_sent_is_kept_and_one_sent_empty_is_removed(stored):
    """Scripts and older pages: a key left out changes nothing (it always did), one sent empty is a
    deliberate removal."""
    vms_api.update_vm("vm-r1", vms_api.VmUpdateRequest(description="wiki"), ADMIN)
    after = _now()
    assert after["description"] == "wiki"
    for k in LISTS:
        assert after[k] == stored[k], k
    vms_api.update_vm("vm-r1", vms_api.VmUpdateRequest(usb_passthrough=[]), ADMIN)
    assert _now()["usb_passthrough"] == []
    assert _now()["host_shares"] == stored["host_shares"]


def test_a_list_not_sent_is_not_counted(stored):
    """seen_counts only checks the lists the save replaces."""
    req = vms_api.VmUpdateRequest(description="wiki", seen_counts={k: 0 for k in LISTS})
    vms_api.update_vm("vm-r1", req, ADMIN)
    assert _now()["description"] == "wiki"
    assert _now()["secondary_disks"] == stored["secondary_disks"]


def test_the_page_knows_every_field_of_the_light_list():
    """The page drops a light field the server leaves out; it must know them all (vm_view._LIGHT_KEYS)."""
    with open(os.path.join(ROOT, "frontend", "src", "components", "vm", "state.js"), encoding="utf-8") as f:
        src = f.read()
    block = re.search(r"LIGHT_FIELDS = \[(.*?)\]", src, re.S)
    assert block
    names = set(re.findall(r"'([a-z_]+)'", block.group(1)))
    assert set(vm_view._LIGHT_KEYS) | {"ip", "ip_address", "network", "stats", "held"} <= names
