"""Unit tests for helpers extracted from disks._parse_smart_json, topology.get_network_topology,
and ups.read_ups_status."""

from backend.hardware import disks, ups
from backend.hardware.net import topology


def test_disks_opt_int_and_parse_ata_temp():
    assert disks._opt_int("42") == 42
    assert disks._opt_int(None, 7) == 7
    assert disks._opt_int("not-a-number", 9) == 9
    assert disks._parse_ata_temp({"raw": {"string": "37 (Min/Max 20/45)"}}, 0) == 37
    assert disks._parse_ata_temp({"raw": {"string": "n/a"}}, 0x002A) == 42
    assert disks._parse_ata_temp({"raw": {"string": "n/a"}}, 0) is None
    assert disks._parse_ata_temp({"raw": {"string": "bad"}}, "bad") is None


def test_disks_parse_smart_json_ata_190_and_241_242():
    doc = {
        "smart_status": {"passed": True},
        "ata_smart_attributes": {
            "table": [
                {"id": 190, "raw": {"string": "34 (Min/Max 20/40)", "value": 34}},
                {"id": 12, "raw": {"value": 15}},
                {"id": 241, "raw": {"value": 2_000_000_000}},
                {"id": 242, "raw": {"value": 4_000_000_000}},
            ]
        },
        "scsi_grown_defect_list": 3,
    }
    temp, health, metrics = disks._parse_smart_json(doc, is_nvme=False)
    assert temp == 34 and health == "warn" and metrics["power_cycles"] == 15 and metrics["realloc"] == 3
    assert metrics["tbw_tb"] == 1.02 and metrics["tbr_tb"] == 2.05


def test_topology_default_route_bond_modes_and_bridge(tmp_path):
    assert topology._default_route_info([]) == ("", "")
    shim_only = [{"is_default": True, "iface": "shim-br0", "gateway": "192.168.1.1", "metric": 10}]
    assert topology._default_route_info(shim_only) == ("192.168.1.1", "shim-br0")

    basics = {
        "link_target": "",
        "operstate": "up",
        "carrier": 1,
        "is_up": True,
        "speed_val": 1000,
        "duplex": "full",
        "mtu": 1500,
        "mac": "00:11:22:33:44:55",
        "master": None,
    }
    for mode_text, expected_code in (
        ("802.3ad", "4"),
        ("balance-alb", "6"),
        ("balance-rr", "0"),
        ("balance-xor", "2"),
        ("custom-mode", "1"),
    ):
        bdir = tmp_path / f"bond_{expected_code}"
        (bdir / "bonding").mkdir(parents=True)
        (bdir / "bonding" / "mode").write_text(mode_text, encoding="utf-8")
        (bdir / "bonding" / "miimon").write_text("100", encoding="utf-8")
        rec = topology._build_bond("bond0", str(bdir), "uplink", basics)
        assert rec["mode_code"] == expected_code and rec["miimon"] == 100

    brdir = tmp_path / "br0"
    (brdir / "bridge").mkdir(parents=True)
    (brdir / "brif").mkdir()
    (brdir / "brif" / "eth0").write_text("", encoding="utf-8")
    (brdir / "bridge" / "stp_state").write_text("1", encoding="utf-8")
    (brdir / "bridge" / "forward_delay").write_text("1500", encoding="utf-8")
    routes = [{"iface": "br0", "destination": "192.168.1.0", "cidr": 24}]
    br = topology._build_bridge("br0", str(brdir), "lan", basics, routes)
    assert br["stp"] is True and br["forward_delay"] == 15 and br["ip_address"] == "192.168.1.0/24"

    (brdir / "bridge" / "forward_delay").write_text("bad", encoding="utf-8")
    assert topology._build_bridge("br0", str(brdir), "", basics, [])["forward_delay"] == 0


def test_ups_probe_and_format_helpers(monkeypatch):
    assert ups._disabled_ups_status({"mode": "auto"})["protocol"] == "disabled"
    perm = ups._permission_ups_status({"MODEL": "APC", "ERROR": "EPERM"}, None, {}, "usb_hid")
    assert perm["permission_error"] is True and perm["protocol"] == "direct_usb"

    # Gateway fallback when localhost fails
    monkeypatch.setattr(ups, "_get_docker_gateway", lambda: "172.17.0.1")
    seen = []

    def q(host, port, **kw):
        seen.append((host, port))
        return {"STATUS": "ONLINE"} if host == "172.17.0.1" else {}

    assert ups._query_socket_with_gateway(q, "127.0.0.1", 3493) == {"STATUS": "ONLINE"}
    assert seen == [("127.0.0.1", 3493), ("172.17.0.1", 3493)]

    # Probe explicit modes and auto fallbacks
    monkeypatch.setattr(ups, "_query_direct_usb", lambda: {})
    monkeypatch.setattr(ups, "_query_nut_socket", lambda *a, **k: {})
    monkeypatch.setattr(ups, "_query_apcupsd_socket", lambda *a, **k: {})
    monkeypatch.setattr(ups, "_query_nut_cli", lambda name: {"STATUS": "OL"})
    monkeypatch.setattr(ups, "_query_apcaccess_cli", lambda: {"STATUS": "ONLINE"})
    assert ups._probe_ups_source("usb_hid", "127.0.0.1", 3551, "ups", "", "") == (None, {})
    assert ups._probe_ups_source("nut", "127.0.0.1", 3493, "ups", "", "") == ("upsc_cli", {"STATUS": "OL"})
    assert ups._probe_ups_source("apcupsd", "127.0.0.1", 3551, "ups", "", "") == ("apcaccess_cli", {"STATUS": "ONLINE"})
    assert ups._probe_ups_source("auto", "127.0.0.1", 3551, "ups", "", "") == ("apcaccess_cli", {"STATUS": "ONLINE"})
    monkeypatch.setattr(ups, "_query_apcaccess_cli", lambda: {})
    assert ups._probe_ups_source("auto", "127.0.0.1", 3551, "ups", "", "") == ("upsc_cli", {"STATUS": "OL"})


def test_ups_load_estimates_require_a_known_rating():
    for watts in (180, 150, 120):
        raw = {"STATUS": "ONLINE", "MODEL": f"Smart UPS W{watts}", "LOADPCT": "50"}
        out = ups._format_ups_reading(raw, "nut_socket", {}, "auto")
        assert out["nominal_power_watts"] == watts and out["power_watts"] == watts / 2
        assert out["power_watts_estimated"] is True

        # A similar model suffix alone does not establish a watt rating.
        raw["MODEL"] = f"Mini W{watts}"
        out = ups._format_ups_reading(raw, "nut_socket", {}, "auto")
        assert out["nominal_power_watts"] is None and out["power_watts"] is None
        assert out["load_pct"] == 50 and out["power_watts_estimated"] is False


def test_ups_ac_output_current_does_not_establish_real_power():
    raw = {"STATUS": "ONLINE", "MODEL": "X", "OUTV": "120", "OUTCURR": "1.5", "NOMPOWER": "360"}
    out = ups._format_ups_reading(raw, "direct_usb_hid", {}, "usb_hid")
    assert out["is_usb"] is True
    assert out["output_volts"] == 120 and out["output_amps"] == 1.5
    assert out["power_watts"] is None and out["load_pct"] is None

    # 180 VA can represent a real load below 180 W.
    raw["REALPOWER"] = "144"
    out = ups._format_ups_reading(raw, "direct_usb_hid", {}, "usb_hid")
    assert out["power_watts"] == 144 and out["load_pct"] == 40
    assert out["power_watts_estimated"] is False
