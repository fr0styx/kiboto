"""Unit tests for Linux kernel sysctl tuning inspector."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import host_sysctl


def test_collect_reads_curated_proc_sys_and_flags_advisories(tmp_path: Path):
    files = {
        "vm/swappiness": "80\n",
        "net/core/rmem_max": "212992\n",
        "net/ipv4/tcp_congestion_control": "bbr\n",
        "fs/inotify/max_user_watches": "8192\n",
        "fs/file-max": "1048576\n",
    }
    for rel, content in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

    res = host_sysctl.collect(str(tmp_path))
    assert res["total_count"] == 5
    assert res["attention_count"] == 3
    by_key = {item["key"]: item for item in res["parameters"]}
    assert by_key["net.ipv4.tcp_congestion_control"]["value"] == "bbr"
    assert by_key["net.ipv4.tcp_congestion_control"]["status"] == "ok"
    assert by_key["fs.inotify.max_user_watches"]["status"] == "attention"
    assert by_key["net.core.rmem_max"]["status"] == "attention"
    assert by_key["vm.swappiness"]["status"] == "attention"


def test_api_machine_sysctl_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_sysctl,
        "collect",
        lambda: {
            "total_count": 1,
            "attention_count": 0,
            "parameters": [
                {
                    "key": "net.ipv4.tcp_congestion_control",
                    "category": "network",
                    "label": "Active TCP congestion control",
                    "value": "cubic",
                    "status": "ok",
                    "hint": "",
                }
            ],
        },
    )
    r = client.get("/api/system/machine/sysctl", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["total_count"] == 1
    assert body["parameters"][0]["value"] == "cubic"
