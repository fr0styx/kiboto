"""Regression tests for Batch 5.4 (r577) structural debt burn-down."""

from __future__ import annotations

import json
import subprocess
import zipfile
from unittest.mock import patch

from backend import fan_heartbeat as core_fh
from backend.hardware.hal import DiskDiscoveryHAL
from backend.services import fan_heartbeat as svc_fh
from backend.services import media_engine, rag_documents


def test_fan_heartbeat_core_module_alias():
    assert svc_fh is core_fh
    assert callable(core_fh.beat) and callable(core_fh.heartbeat_path)


def test_hal_query_lsblk_disks_filters_virtual_devices():
    payload = {
        "blockdevices": [
            {"name": "sda", "type": "disk"},
            {"name": "loop0", "type": "disk"},
            {"name": "zram0", "type": "disk"},
            {"name": "sda1", "type": "part"},
            {"name": "mmcblk0", "type": "mmc"},
            {"name": "mmcblk0boot0", "type": "mmc"},
        ]
    }
    ok = subprocess.CompletedProcess(["lsblk"], 0, stdout=json.dumps(payload), stderr="")
    with patch("backend.hardware.hal.subprocess.run", return_value=ok):
        found = DiskDiscoveryHAL._query_lsblk_disks()
    assert [d["name"] for d in found] == ["sda", "mmcblk0"]

    with patch("backend.hardware.hal.subprocess.run", side_effect=OSError("no lsblk")):
        assert DiskDiscoveryHAL._query_lsblk_disks() == []


def test_probe_npu_accelerators_detects_device_nodes(monkeypatch):
    monkeypatch.setattr(media_engine.os.path, "exists", lambda p: p == "/dev/hailo0")
    intel, rk, hailo, coral, any_npu = media_engine._probe_npu_accelerators()
    assert (intel, rk, hailo, coral, any_npu) == (False, False, True, False, True)


def test_extract_docx_text_parses_paragraphs_and_rejects_corrupt(tmp_path):
    doc = tmp_path / "note.docx"
    xml = (
        '<?xml version="1.0"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>Hello </w:t></w:r><w:r><w:t>Kiboto</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Second line</w:t></w:r></w:p></w:body></w:document>"
    )
    with zipfile.ZipFile(doc, "w") as zf:
        zf.writestr("word/document.xml", xml)
    assert rag_documents.extract_document_text(str(doc), ".docx") == "Hello Kiboto\n\nSecond line"

    bad = tmp_path / "broken.docx"
    bad.write_bytes(b"not a zip")
    assert rag_documents.extract_document_text(str(bad), ".docx") == ""

    empty_zip = tmp_path / "empty.docx"
    with zipfile.ZipFile(empty_zip, "w") as zf:
        zf.writestr("other.txt", "x")
    assert rag_documents.extract_document_text(str(empty_zip), ".docx") == ""
