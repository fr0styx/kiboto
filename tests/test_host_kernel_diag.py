"""Tests for kernel hardware error diagnostics (dmesg) and firmware info."""

from backend.services import host_door, host_kernel_diag

SAMPLE_DMESG = """2026-11-28T19:35:02,770155-04:00 kernel: nvme0n1: I/O Cmd(0x02) @ LBA 100
2026-11-28T19:36:10,100000-04:00 kernel: mce: [Hardware Error]: Machine check events logged
2026-11-28T19:37:00,000000-04:00 kernel: eth0: Link is Down
2026-11-28T19:38:00,000000-04:00 kernel: usb 1-2: device descriptor read/64, error -71
2026-11-28T19:39:00,000000-04:00 kernel: thermal_sys: package temperature above threshold
2026-11-28T19:40:00,000000-04:00 systemd[1]: generic kernel note
"""


def test_classify_and_parse_dmesg_and_firmware(tmp_path):
    entries = host_kernel_diag.parse_dmesg_iso(SAMPLE_DMESG, limit=10)
    assert len(entries) == 6
    subs = [e["subsystem"] for e in entries]
    assert subs == ["kernel", "thermal", "usb", "network", "memory", "storage"]

    sys_dir = tmp_path / "sys"
    dmi = sys_dir / "class" / "dmi" / "id"
    dmi.mkdir(parents=True)
    (dmi / "bios_vendor").write_text("American Megatrends\n")
    (dmi / "bios_version").write_text("1.04\n")
    (dmi / "bios_date").write_text("10/01/2026\n")
    (dmi / "product_name").write_text("Default string\n")
    (dmi / "board_name").write_text("ZNAS-Board\n")
    (sys_dir / "firmware" / "efi").mkdir(parents=True)

    fw = host_kernel_diag.read_firmware_info(sys_roots=(str(sys_dir),))
    assert fw["uefi"] is True
    assert fw["bios_vendor"] == "American Megatrends"
    assert fw["product_name"] == ""  # placeholder filtered
    assert fw["board_name"] == "ZNAS-Board"


def test_collect_here_and_door(monkeypatch, tmp_path):
    res = host_kernel_diag.collect_here(
        include_warnings=True,
        limit=50,
        do=lambda cmd: (0, SAMPLE_DMESG, ""),
        sys_roots=(str(tmp_path),),
    )
    assert res["dmesg_available"] is True
    assert res["storage_error_count"] == 1
    assert res["memory_error_count"] == 1

    denied = host_kernel_diag.collect_here(
        do=lambda cmd: (1, "", "Operation not permitted"), sys_roots=(str(tmp_path),)
    )
    assert denied["dmesg_available"] is False and "permitted" in denied["dmesg_note"]

    asked = []
    shown = "2026-11-28T19:35:02,770155-04:00 nvme0n1: I/O Cmd(0x02) @ LBA 100\n"
    audit = "2026-11-28T19:35:03,770155-04:00 audit: type=1123 audit(1767000000.1:7): msg='COMMAND=/usr/bin/zebra'\n"
    secret = "2026-11-28T19:35:04,770155-04:00 cifs: mount failed, password=Hunter2-is-long\n"
    only = host_kernel_diag.collect_here(
        do=lambda cmd: asked.append(cmd) or (0, shown + audit + secret, ""), sys_roots=(str(tmp_path),)
    )
    assert "--kernel" in asked[0]  # not what programs write into the kernel's log
    assert [e["message"][:13] for e in only["entries"]] == ["cifs: mount f", "nvme0n1: I/O "]
    assert "Hunter2" not in str(only) and "zebra" not in str(only)

    assert "host.kernel_diag" in host_door.OPERATIONS
    monkeypatch.setattr(host_kernel_diag.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(host_kernel_diag.door, "via", lambda op, fn, **kw: {"op": op, **kw})
    assert host_kernel_diag.collect(include_warnings=True, limit=40)["op"] == "host.kernel_diag"

    monkeypatch.setattr(host_kernel_diag, "collect_here", lambda **kw: {"dmesg_available": True, **kw})
    assert host_door.OPERATIONS["host.kernel_diag"].run(include_warnings=False, limit=30)["limit"] == 30


def test_kernel_diagnostics_api(client, auth_headers, monkeypatch):
    sample = {
        "dmesg_available": True,
        "dmesg_note": "",
        "include_warnings": False,
        "entry_count": 1,
        "storage_error_count": 1,
        "memory_error_count": 0,
        "entries": [{"timestamp": "2026-11-28T19:35:02", "subsystem": "storage", "message": "nvme reset"}],
        "firmware": {"kernel_release": "6.12", "uefi": True},
    }
    monkeypatch.setattr(host_kernel_diag, "collect", lambda include_warnings=False, limit=80: dict(sample))
    r = client.get("/api/system/machine/kernel-diagnostics?include_warnings=true&limit=20", headers=auth_headers)
    assert r.status_code == 200 and r.json()["storage_error_count"] == 1

    monkeypatch.setattr(host_kernel_diag, "collect", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("secret")))
    r500 = client.get("/api/system/machine/kernel-diagnostics", headers=auth_headers)
    assert r500.status_code == 500 and "secret" not in r500.text
