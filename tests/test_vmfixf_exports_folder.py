"""vmfixf: deleting the last export from the ISO library left an empty isos/exports folder behind.
Only that folder goes, only when empty, and only directly in an installer folder."""

import os

import pytest

from backend.api import vms as vms_api
from backend.services import vm_host


@pytest.fixture
def isos(tmp_path, monkeypatch):
    root = tmp_path / "isos"
    (root / "exports").mkdir(parents=True)
    monkeypatch.setattr(vm_host, "iso_dirs", lambda: [str(root)])
    monkeypatch.setattr(vms_api, "add_event", lambda *a, **k: None)
    return root


def _delete(path):
    return vms_api.delete_iso_image(str(path), principal=None)


def test_the_last_export_takes_its_empty_folder_with_it(isos):
    (isos / "exports" / "Office-PC-2.qcow2").write_bytes(b"q")
    (isos / "exports" / "Office-PC-2.ova").write_bytes(b"o")
    assert _delete(isos / "exports" / "Office-PC-2.qcow2") == {"status": "ok"}
    assert (isos / "exports").is_dir()  # one export is left: the folder stays
    _delete(isos / "exports" / "Office-PC-2.ova")
    assert not (isos / "exports").exists()
    assert isos.is_dir()  # the installer folder itself stays


def test_a_disc_in_the_installer_folder_leaves_every_folder(isos):
    (isos / "debian.iso").write_bytes(b"i")
    _delete(isos / "debian.iso")
    assert isos.is_dir() and (isos / "exports").is_dir()


def test_a_folder_named_exports_deeper_down_stays(isos):
    deeper = isos / "mine" / "exports"
    deeper.mkdir(parents=True)
    (deeper / "a.qcow2").write_bytes(b"q")
    _delete(deeper / "a.qcow2")
    assert deeper.is_dir()


def test_an_export_folder_with_other_files_stays(isos):
    (isos / "exports" / "a.qcow2").write_bytes(b"q")
    (isos / "exports" / "notes.txt").write_text("keep")
    _delete(isos / "exports" / "a.qcow2")
    assert sorted(os.listdir(isos / "exports")) == ["notes.txt"]
