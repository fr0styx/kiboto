"""OS10-APPSVM-10 (a): attaching an extra disk, a disc image or a shared folder to a machine checks the
person's own folder access, the same per-person checks File Explorer uses, so machine-management
rights (vms:manage) never reach around them. The machines' folder and the installer folders stay
machine management's own; what a machine had already is not checked again."""

import os

import pytest
from fastapi import HTTPException

from backend.auth import AuthenticatedPrincipal
from backend.services import path_access, share_access, vm_qemu, vm_store
from tests.vmr_helpers import rec

VMS_ONLY = AuthenticatedPrincipal(username="sam", role_id="vm_keeper", scopes=["vms:manage"])


@pytest.fixture
def storage(tmp_path, monkeypatch):
    """A storage root with sam's home, another person's home and a share sam may only read."""
    root = tmp_path / "storage"
    for d in ("homes/sam", "homes/alex", "media"):
        (root / d).mkdir(parents=True)
    for f in ("homes/sam/mine.qcow2", "homes/alex/theirs.qcow2", "media/film.iso", "media/disk.qcow2"):
        (root / f).write_text("x")
    real = os.path.realpath(root)

    def level_for(user, path):
        if path.startswith(os.path.join(real, "homes", user)):
            return "write"
        return "read" if path.startswith(os.path.join(real, "media")) else "none"

    monkeypatch.setattr(share_access, "level_for", level_for)
    monkeypatch.setattr(path_access, "ALLOWED_BROWSE_ROOTS", [real])
    return real


def _p(root, rel):
    return os.path.join(root, rel)


def test_an_extra_disk_needs_write_access(storage):
    with pytest.raises(HTTPException) as e:
        vm_store.attach_access(VMS_ONLY, [{"path": _p(storage, "media/disk.qcow2")}])
    assert e.value.status_code == 403 and e.value.detail.startswith("Secondary disk 1: ")
    vm_store.attach_access(VMS_ONLY, [{"path": _p(storage, "homes/sam/mine.qcow2")}])


def test_another_persons_home_is_refused(storage):
    with pytest.raises(HTTPException) as e:
        vm_store.attach_access(VMS_ONLY, [{}, {"path": _p(storage, "homes/alex/theirs.qcow2")}])
    assert "Secondary disk 2" in e.value.detail and "another user" in e.value.detail


def test_a_disc_image_needs_read_access_only(storage):
    vm_store.attach_access(VMS_ONLY, reads=[("The ISO", _p(storage, "media/film.iso")), ("The driver disc", None)])
    with pytest.raises(HTTPException) as e:
        vm_store.attach_access(VMS_ONLY, reads=[("The ISO", _p(storage, "homes/alex/theirs.qcow2"))])
    assert e.value.detail.startswith("The ISO: ")


def test_a_shared_folder_needs_write_access_when_shared_read_write(storage):
    vm_store.attach_access(VMS_ONLY, shares=[{"host_path": _p(storage, "media"), "mode": "ro"}])
    with pytest.raises(HTTPException) as e:
        vm_store.attach_access(VMS_ONLY, shares=["bad", {"host_path": _p(storage, "media")}])
    assert e.value.detail.startswith("Host share 2: ") and "read-only" in e.value.detail


def test_the_machines_and_installer_folders_are_machine_managements_own(storage, monkeypatch):
    from backend.services import pool_places

    monkeypatch.setattr(pool_places, "iso_dir", lambda data_dir: _p(storage, "media"))
    vm_store.attach_access(VMS_ONLY, [{"path": vm_store.vm_file("vm-own1", "extra-0.qcow2")}])
    vm_store.attach_access(VMS_ONLY, reads=[("The ISO", _p(storage, "media/film.iso"))])
    vm_store.attach_access(VMS_ONLY, [{"path": _p(storage, "media/disk.qcow2")}])  # the installer folder now


def test_what_the_machine_had_is_not_checked_again(storage):
    had = rec(
        "vm-had1", "had1", iso_path=_p(storage, "homes/alex/theirs.qcow2"),
        secondary_disks=[{"path": _p(storage, "media/disk.qcow2")}],
        host_shares=[{"host_path": _p(storage, "media"), "mode": "ro"}, {"host_path": "/x", "mode": "rw"}, "bad"],
    )  # fmt: skip
    vm_store.attach_access(
        VMS_ONLY,
        had["secondary_disks"],
        [("The ISO", had["iso_path"])],
        [{"host_path": _p(storage, "media"), "mode": "ro"}],
        had=had,
    )
    with pytest.raises(HTTPException):  # read-only before, read-write now: asked again
        vm_store.attach_access(VMS_ONLY, shares=[{"host_path": _p(storage, "media"), "mode": "rw"}], had=had)


def test_an_admin_attaches_as_before(storage):
    admin = AuthenticatedPrincipal(username="root", role_id="superadmin", scopes=["*"], is_admin=True)
    vm_store.attach_access(admin, [{"path": _p(storage, "media/disk.qcow2")}])


def test_an_api_token_limited_to_folders_stays_in_them(storage):
    token = AuthenticatedPrincipal(username="root", scopes=["*"], is_api_token=True, folders=[_p(storage, "homes/sam")])
    with pytest.raises(HTTPException) as e:
        vm_store.attach_access(token, reads=[("The file", _p(storage, "media/film.iso"))])
    assert "limited to other folders" in e.value.detail


def test_editing_a_machine_checks_new_attachments(storage, monkeypatch):
    from backend.api import vms as vms_api

    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, **_kw: False)
    vm = rec("vm-edit1", "edit1")
    vm_qemu._save_vms([vm])
    req = vms_api.VmUpdateRequest(iso_path=_p(storage, "homes/alex/theirs.qcow2"))
    with pytest.raises(HTTPException) as e:
        vms_api.update_vm("vm-edit1", req, VMS_ONLY)
    assert e.value.status_code == 403
    assert next(v for v in vm_qemu.load_vms() if v["id"] == "vm-edit1")["iso_path"] is None


def test_making_a_machine_checks_its_attachments(storage):
    from backend.api import vms as vms_api

    req = vms_api.VmCreateRequest(name="made1", iso_path=_p(storage, "homes/alex/theirs.qcow2"))
    with pytest.raises(HTTPException) as e:
        vms_api.create_vm(req, VMS_ONLY)
    assert e.value.status_code == 403 and e.value.detail.startswith("The ISO: ")


async def test_importing_checks_the_file(storage):
    from backend.api import vms_more

    req = vms_more.VmImportRequest(path=_p(storage, "homes/alex/theirs.qcow2"))
    with pytest.raises(HTTPException) as e:
        await vms_more.import_vm(req, VMS_ONLY)
    assert e.value.status_code == 403 and e.value.detail.startswith("The file: ")
