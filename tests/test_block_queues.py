"""Unit tests for block device I/O scheduler, read-ahead & TRIM queue auditor."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.hardware import block_queues


def test_parse_scheduler_and_collect(tmp_path: Path):
    assert block_queues.parse_active_scheduler("none [mq-deadline] kyber bfq") == (
        "mq-deadline",
        ["none", "mq-deadline", "kyber", "bfq"],
    )

    # NVMe SSD without TRIM (triggers hint)
    nvme = tmp_path / "nvme0n1"
    (nvme / "queue").mkdir(parents=True)
    (nvme / "device").mkdir(parents=True)
    (nvme / "queue" / "scheduler").write_text("[none] mq-deadline\n", encoding="utf-8")
    (nvme / "queue" / "read_ahead_kb").write_text("128\n", encoding="utf-8")
    (nvme / "queue" / "nr_requests").write_text("1023\n", encoding="utf-8")
    (nvme / "queue" / "rotational").write_text("0\n", encoding="utf-8")
    (nvme / "queue" / "logical_block_size").write_text("512\n", encoding="utf-8")
    (nvme / "queue" / "physical_block_size").write_text("512\n", encoding="utf-8")
    (nvme / "queue" / "discard_max_bytes").write_text("0\n", encoding="utf-8")
    (nvme / "queue" / "write_cache").write_text("write back\n", encoding="utf-8")
    (nvme / "device" / "model").write_text("NVMe Pro\n", encoding="utf-8")

    # SSD with bfq scheduler
    sdb = tmp_path / "sdb"
    (sdb / "queue").mkdir(parents=True)
    (sdb / "queue" / "scheduler").write_text("none [bfq]\n", encoding="utf-8")
    (sdb / "queue" / "rotational").write_text("0\n", encoding="utf-8")
    (sdb / "queue" / "discard_max_bytes").write_text("2147483648\n", encoding="utf-8")

    # Spinning HDD with low read_ahead_kb
    sda = tmp_path / "sda"
    (sda / "queue").mkdir(parents=True)
    (sda / "queue" / "scheduler").write_text("[mq-deadline] bfq\n", encoding="utf-8")
    (sda / "queue" / "read_ahead_kb").write_text("64\n", encoding="utf-8")
    (sda / "queue" / "rotational").write_text("1\n", encoding="utf-8")
    (sda / "queue" / "logical_block_size").write_text("512\n", encoding="utf-8")
    (sda / "queue" / "physical_block_size").write_text("4096\n", encoding="utf-8")

    # Ignored loop device
    (tmp_path / "loop0" / "queue").mkdir(parents=True)

    res = block_queues.collect(str(tmp_path))
    assert res["available"] is True
    assert res["device_count"] == 3
    by_dev = {d["device"]: d for d in res["devices"]}
    assert by_dev["nvme0n1"]["trim_supported"] is False
    assert "discard_max_bytes=0" in by_dev["nvme0n1"]["hint"]
    assert "BFQ scheduler" in by_dev["sdb"]["hint"]
    assert "Low read-ahead" in by_dev["sda"]["hint"]

    assert block_queues.collect(str(tmp_path / "missing"))["available"] is False
    assert block_queues._read_text(str(tmp_path), "../escape") == ""


def test_api_storage_disks_queues_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        block_queues,
        "collect",
        lambda: {
            "available": True,
            "device_count": 1,
            "devices": [
                {
                    "device": "nvme0n1",
                    "model": "SSD Pro",
                    "rotational": False,
                    "scheduler": "none",
                    "available_schedulers": ["none", "mq-deadline"],
                    "read_ahead_kb": 128,
                    "nr_requests": 1023,
                    "logical_block_size": 512,
                    "physical_block_size": 512,
                    "trim_supported": True,
                    "write_cache": "write back",
                    "hint": "",
                }
            ],
        },
    )
    r = client.get("/api/storage/disks/queues", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["device_count"] == 1
    assert body["devices"][0]["scheduler"] == "none"
