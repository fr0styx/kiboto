"""Tests for Linux PSI resource stall pressure, detailed RAM breakdown, and swap/ZRAM."""

from backend.services import resource_pressure

SAMPLE_PSI_MEM = """some avg10=1.25 avg60=0.50 avg300=0.10 total=123456
full avg10=0.40 avg60=0.15 avg300=0.05 total=54321
"""

SAMPLE_MEMINFO = """MemTotal:       16384000 kB
MemFree:         2048000 kB
MemAvailable:   10240000 kB
Buffers:          512000 kB
Cached:          6144000 kB
Slab:            1024000 kB
SReclaimable:     768000 kB
Dirty:              4096 kB
Writeback:             0 kB
SwapTotal:       4096000 kB
SwapFree:        3072000 kB
"""

SAMPLE_SWAPS = """Filename				Type		Size		Used		Priority
/dev/zram0                              partition	4095996		1024000		100
/swapfile                               file		2097148		0		-2
"""


def test_parsers_and_collect(tmp_path):
    psi = resource_pressure.parse_psi(SAMPLE_PSI_MEM)
    assert psi["some"]["avg10"] == 1.25 and psi["full"]["avg60"] == 0.15

    mem = resource_pressure.parse_meminfo(SAMPLE_MEMINFO)
    assert mem["total_bytes"] == 16384000 * 1024
    assert mem["used_bytes"] == (16384000 - 10240000) * 1024
    assert mem["swap_used_bytes"] == 1024000 * 1024

    swaps = resource_pressure.parse_swaps(SAMPLE_SWAPS)
    assert len(swaps) == 2
    assert swaps[0]["kind"] == "zram" and swaps[0]["priority"] == 100
    assert swaps[1]["kind"] == "file" and swaps[1]["priority"] == -2

    pdir = tmp_path / "proc"
    (pdir / "pressure").mkdir(parents=True)
    (pdir / "pressure" / "cpu").write_text("some avg10=2.50 avg60=1.00 avg300=0.50 total=100\n")
    (pdir / "pressure" / "memory").write_text(SAMPLE_PSI_MEM)
    (pdir / "pressure" / "io").write_text(
        "some avg10=0.00 avg60=0.00 avg300=0.00 total=0\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=0\n"
    )
    (pdir / "meminfo").write_text(SAMPLE_MEMINFO)
    (pdir / "swaps").write_text(SAMPLE_SWAPS)

    res = resource_pressure.collect(proc_roots=(str(pdir),))
    assert res["psi_supported"] is True
    assert res["psi"]["cpu"]["some"]["avg10"] == 2.5
    assert res["swap_count"] == 2


def test_resource_pressure_api(client, auth_headers, monkeypatch):
    sample = {
        "psi_supported": True,
        "psi": {"cpu": {"some": {"avg10": 1.0, "avg60": 0.5, "avg300": 0.2}}, "memory": {}, "io": {}},
        "memory": {"total_bytes": 1000, "used_bytes": 400},
        "swap_count": 0,
        "swaps": [],
    }
    monkeypatch.setattr(resource_pressure, "collect", lambda: dict(sample))
    r = client.get("/api/system/machine/pressure", headers=auth_headers)
    assert r.status_code == 200 and r.json()["psi_supported"] is True
