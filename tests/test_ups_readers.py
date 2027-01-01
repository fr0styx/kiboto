"""UPS readers: NUT and apcupsd over TCP, their command-line tools, USB HID and sysfs, discovery."""

import socket
import subprocess
import threading

import pytest

from backend.hardware import ups


class FakeServer:
    """A one-shot TCP server answering each received line from a script."""

    def __init__(self, respond):
        self.respond = respond
        self.received = []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                self.respond(conn, self)

    def close(self):
        self.sock.close()


def nut_responder(ups_name="myups", vars_=None, list_ups=None, unknown_first=False):
    vars_ = vars_ or {}

    def respond(conn, srv):
        buf = b""
        first_var = True
        while True:
            try:
                chunk = conn.recv(1024)
            except OSError:
                return
            if not chunk:
                return
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                cmd = line.decode()
                srv.received.append(cmd)
                if cmd.startswith(("USERNAME", "PASSWORD")):
                    conn.sendall(b"OK\n")
                elif cmd == "LIST UPS":
                    names = list_ups or [ups_name]
                    body = "BEGIN LIST UPS\n" + "".join(f'UPS {n} "desc"\n' for n in names) + "END LIST UPS\n"
                    conn.sendall(body.encode())
                elif cmd.startswith("LIST VAR"):
                    name = cmd.split()[2]
                    if unknown_first and first_var:
                        first_var = False
                        conn.sendall(b"ERR UNKNOWN-UPS\n")
                        continue
                    body = f"BEGIN LIST VAR {name}\n" + "".join(f'VAR {name} {k} "{v}"\n' for k, v in vars_.items())
                    conn.sendall((body + f"END LIST VAR {name}\n").encode())
                elif cmd.startswith("INSTCMD"):
                    conn.sendall(b"OK\n")
                elif cmd == "LOGOUT":
                    conn.sendall(b"OK Goodbye\n")
                    return

    return respond


NUT_VARS = {
    "battery.charge": "87",
    "battery.charger.status": "charging",
    "battery.runtime": "1800",
    "ups.load": "23",
    "input.voltage": "231.0",
    "output.voltage": "230.0",
    "output.voltage.nominal": "230",
    "output.current": "1.2",
    "battery.current": "0.4",
    "ups.realpower": "180",
    "ups.power": "210",
    "battery.voltage": "13.5",
    "ups.status": "OL CHRG",
    "ups.model": "Back-UPS 900",
    "ups.mfr": "APC",
    "ups.realpower.nominal": "540",
    "ups.power.nominal": "900",
    "ups.load.nominal": "500",
    "battery.temperature": "29",
    "input.frequency": "50.0",
}


class TestNutSocket:
    def test_reads_and_maps_the_variables(self):
        srv = FakeServer(nut_responder("myups", NUT_VARS))
        try:
            out = ups._query_nut_socket("127.0.0.1", srv.port, ups_name="myups", username="mon", password="pw")
        finally:
            srv.close()
        assert out["BCHARGE"] == "87" and out["TIMELEFT"] == "30.0" and out["LOADPCT"] == "23"
        assert out["LINEV"] == "231.0" and out["STATUS"] == "OL CHRG" and out["MODEL"] == "Back-UPS 900"
        assert out["NOMPOWER"] == "540" and out["ITEMP"] == "29" and out["LINEFREQ"] == "50.0"
        assert out["CHARGER"] == "charging"
        assert srv.received[:2] == ["USERNAME mon", "PASSWORD pw"]

    def test_discovers_the_ups_name(self):
        srv = FakeServer(nut_responder("found", {"battery.charge": "50"}))
        try:
            out = ups._query_nut_socket("127.0.0.1", srv.port)
        finally:
            srv.close()
        assert out == {"BCHARGE": "50", "UPSNAME": "found"}

    def test_recovers_from_a_wrong_name(self):
        srv = FakeServer(nut_responder("real", {"battery.charge": "70"}, unknown_first=True))
        try:
            out = ups._query_nut_socket("127.0.0.1", srv.port, ups_name="wrong")
        finally:
            srv.close()
        assert out["BCHARGE"] == "70"

    def test_unreachable(self):
        assert ups._query_nut_socket("127.0.0.1", 1, timeout=0.2) == {}


def test_apcupsd_nis_protocol():
    lines = ["STATUS   : ONLINE", "BCHARGE  : 100.0 Percent", "MODEL    : Smart-UPS 750"]

    def respond(conn, srv):
        size = int.from_bytes(conn.recv(2), "big")
        srv.received.append(conn.recv(size))
        for ln in lines:
            data = ln.encode()
            conn.sendall(len(data).to_bytes(2, "big") + data)
        conn.sendall(b"\x00\x00")

    srv = FakeServer(respond)
    try:
        out = ups._query_apcupsd_socket("127.0.0.1", srv.port)
    finally:
        srv.close()
    assert srv.received == [b"status"]
    assert out == {"STATUS": "ONLINE", "BCHARGE": "100.0 Percent", "MODEL": "Smart-UPS 750"}


class TestCommandLineTools:
    def fake_run(self, monkeypatch, stdout, code=0):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            if cmd[0].startswith("/"):
                raise FileNotFoundError(cmd[0])
            return subprocess.CompletedProcess(cmd, code, stdout, "")

        monkeypatch.setattr(ups.subprocess, "run", run)
        return calls

    def test_upsc(self, monkeypatch):
        text = "\n".join(f"{k}: {v}" for k, v in NUT_VARS.items()) + "\nbattery.runtime.low: x\n"
        calls = self.fake_run(monkeypatch, text)
        out = ups._query_nut_cli("myups")
        assert out["CHARGER"] == "charging" and out["NOMPOWER"] == "540" and out["LOADPCT"] == "23"
        assert out["BCHARGE"] == "87" and out["MFR"] == "APC" and calls[-1] == ["upsc", "myups"]

    def test_apcaccess(self, monkeypatch):
        self.fake_run(monkeypatch, "STATUS : ONBATT\nTIMELEFT : 12.0 Minutes\n")
        assert ups._query_apcaccess_cli() == {"STATUS": "ONBATT", "TIMELEFT": "12.0 Minutes"}

    def test_not_installed(self, monkeypatch):
        self.fake_run(monkeypatch, "", code=1)
        assert ups._query_nut_cli() == {} and ups._query_apcaccess_cli() == {}


def test_host_nut_config(tmp_path):
    (tmp_path / "ups.conf").write_text("[default]\n[rackups]\n  driver = usbhid-ups\n")
    (tmp_path / "upsmon.conf").write_text("# monitor\nMONITOR rackups@192.168.5.2:3494 1 monuser secret primary\n")
    cfg = ups._detect_host_nut_config([str(tmp_path)])
    assert cfg == {
        "enabled": True,
        "mode": "nut_client",
        "host": "192.168.5.2",
        "port": 3494,
        "ups_name": "rackups",
        "username": "monuser",
        "password": "secret",
    }
    assert ups._detect_host_nut_config([str(tmp_path / "none")]) is None


def test_docker_gateway(tmp_path, monkeypatch):
    route = tmp_path / "route"
    # default route via 172.17.0.1 (hex little endian 010011AC)
    route.write_text("Iface\tDestination\tGateway\neth0\t00000000\t010011AC\n")
    monkeypatch.setattr(ups, "PROC_NET_ROUTE", str(route))
    assert ups._get_docker_gateway() == "172.17.0.1"
    route.write_text("Iface\tDestination\tGateway\neth0\t00000000\t0101A8C0\n")  # 192.168.1.1: LAN, not docker
    assert ups._get_docker_gateway() is None


def hid_descriptor():
    """Eight independent feature reports, including a test result that must never become amps."""
    out = bytearray()
    items = [
        (0x85, 0x66, 8),  # RemainingCapacity
        (0x85, 0x68, 16),  # RunTimeToEmpty
        (0x84, 0x30, 16),  # Voltage
        (0x84, 0x35, 8),  # PercentLoad
        (0x84, 0x58, 16),  # Test
        (0x85, 0xD0, 1),  # ACPresent
        (0x85, 0x45, 1),  # Discharging
        (0x85, 0x44, 1),  # Charging
    ]
    for rid, (page, usage, size) in enumerate(items, start=1):
        out += bytes([0x05, page])
        if rid == 3:
            out += bytes.fromhex("09 1a a1 02")  # Input collection
        out += bytes([0x85, rid, 0x75, size, 0x95, 1, 0x09, usage, 0xB1, 2])
        if rid == 3:
            out += bytes([0xC0])
    out += bytes([0xFE, 0x00, 0x00])  # a long item is skipped
    return bytes(out)


class FakeIoctl:
    def __init__(self, reports):
        self.reports = reports

    def ioctl(self, fd, req, buf):
        rid = buf[0]
        if rid not in self.reports:
            raise OSError("no report")
        data = self.reports[rid]
        start = 1 if rid else 0
        buf[start : start + len(data)] = data
        return start + len(data)


class TestHid:
    def test_descriptor_mapping(self):
        mapping = ups._parse_hid_report_descriptor(hid_descriptor())
        assert mapping[(0x85, 0x66)] == (1, 8, 0) and mapping[(0x85, 0x44)] == (8, 1, 0)

    def test_reads_the_reports(self, monkeypatch):
        reports = {
            1: bytes([88]),
            2: bytes([0x08, 0x07]),
            3: bytes([0xE6, 0x00]),
            4: bytes([31]),
            5: bytes([0xD0, 0x07]),
            6: bytes([1]),
            7: bytes([0]),
            8: bytes([1]),
        }
        monkeypatch.setattr(ups, "fcntl", FakeIoctl(reports))
        out = ups._read_hid_reports(3, ups._parse_hid_report_descriptor(hid_descriptor()), "051d", "0002", "Back-UPS")
        assert out["BCHARGE"] == "88" and out["LINEV"] == "230" and out["LOADPCT"] == "31"
        assert "OUTCURR" not in out and out["TIMELEFT"] == "30.0"
        assert out["STATUS"] == "ONLINE CHRG" and out["MFR"].startswith("American Power")

    @pytest.mark.parametrize("reports", [{6: b"\0", 8: b"\0"}, {6: b"\0", 7: b"\1"}])
    def test_incomplete_flags_cannot_start_outage(self, monkeypatch, reports):
        monkeypatch.setattr(ups, "fcntl", FakeIoctl({1: b"X", **reports}))
        out = ups._read_hid_reports(3, ups._parse_hid_report_descriptor(hid_descriptor()), "051d", "0002", "")
        assert ups.ups_state.power_state(out["STATUS"]) == "unknown"

    def test_on_battery(self, monkeypatch):
        monkeypatch.setattr(ups, "fcntl", FakeIoctl({6: bytes([0]), 7: bytes([1]), 8: bytes([0])}))
        out = ups._read_hid_reports(3, ups._parse_hid_report_descriptor(hid_descriptor()), "0000", "0000", "")
        assert out["STATUS"] == "OB DISCHRG" and out["MODEL"] == "USB HID UPS"

    @pytest.mark.parametrize(
        ("flags", "source", "activity"),
        [
            (0b000, "unknown", "idle"),  # standby
            (0b011, "online", "charging"),
            (0b100, "on_battery", "discharging"),
            (0b101, "online", "discharging"),  # a test on mains
            (0b001, "online", "idle"),
            (0b010, "unknown", "charging"),  # conflicting AC and charger
            (0b111, "online", "unknown"),
        ],
    )
    def test_packed_status_and_shared_runtime(self, monkeypatch, flags, source, activity):
        desc = bytes.fromhex(
            "05 85 85 01 75 08 95 01 09 66 b1 02 "  # capacity, then runtime in one report
            "75 10 09 68 b1 02 "
            "85 02 75 08 09 44 81 02 "  # Input item on same ID, unrelated
            "75 05 b1 01 "  # 5 bits of padding before ACPresent, Charging, Discharging
            "75 01 95 03 09 d0 09 44 09 45 b1 02"
        )
        monkeypatch.setattr(ups, "fcntl", FakeIoctl({1: bytes([19, 0x84, 0x03]), 2: bytes([(flags << 5) | 6])}))
        raw = ups._read_hid_reports(3, ups._parse_hid_report_descriptor(desc), "051d", "0002", "Back-UPS")
        reading = ups._format_ups_reading(raw, "direct_usb_hid", {}, "usb_hid")
        assert reading["power_state"] == source and reading["battery_state"] == activity
        assert reading["battery_charge_pct"] == 19 and reading["time_left_min"] == 15
        assert reading["output_amps"] is None and reading["power_watts"] is None
        assert reading["line_volts"] is None
        assert bool(ups.ups_state.shutdown_reason(raw["STATUS"], 19, 15, 0, {})) == (source == "on_battery")

    @pytest.mark.parametrize(
        ("flags", "expected"),
        [(0b100, "ONLINE"), (0b101, "ONLINE CHRG"), (0b010, "OB DISCHRG")],
    )
    def test_usage_range_before_ac_present(self, monkeypatch, flags, expected):
        # Charging through Discharging occupy bits 0 and 1. AC Present is bit 2.
        desc = bytes.fromhex("05 85 85 01 75 01 95 03 19 44 29 45 09 d0 b1 02")
        monkeypatch.setattr(ups, "fcntl", FakeIoctl({1: bytes([flags])}))
        raw = ups._read_hid_reports(3, ups._parse_hid_report_descriptor(desc), "", "", "")
        assert raw["STATUS"] == expected
        assert bool(ups.ups_state.shutdown_reason(raw["STATUS"], 10, 2, 0, {})) == (flags == 0b010)

    def test_usage_ranges_keep_their_position_and_stop_at_the_feature_boundary(self):
        desc = bytes.fromhex(
            "05 85 75 01 95 05 09 4b 19 44 29 45 19 d0 29 d1 b1 02 "  # Five status flags
            "75 08 95 01 09 66 b1 02"  # Capacity follows in the same report
        )
        mapping = ups._parse_hid_report_descriptor(desc)
        assert mapping[(0x85, 0x44)] == (0, 1, 1)
        assert mapping[(0x85, 0xD0)] == (0, 1, 3)
        assert mapping[(0x85, 0x66)] == (0, 8, 5)

    @pytest.mark.parametrize("ambiguous", ["19 45 29 44", "19 44", "29 45", "19 44 05 84 29 45 05 85", "09 d0 19 44"])
    def test_invalid_usage_range_cannot_shift_ac_present(self, ambiguous):
        desc = bytes.fromhex(f"05 85 85 01 75 01 95 03 {ambiguous} 09 d0 b1 02")
        assert (0x85, 0xD0) not in ups._parse_hid_report_descriptor(desc)

    def test_truncated_or_absent_source_is_not_an_outage_or_mains(self, monkeypatch):
        mapping = ups._parse_hid_report_descriptor(hid_descriptor())
        monkeypatch.setattr(ups, "fcntl", FakeIoctl({1: bytes([43]), 6: b""}))
        raw = ups._read_hid_reports(3, mapping, "051d", "0002", "")
        assert raw["STATUS"] == "UNKNOWN" and raw["BCHARGE"] == "43"
        monkeypatch.setattr(ups, "fcntl", FakeIoctl({}))
        assert not ups._read_hid_reports(3, mapping, "051d", "0002", "")

    def test_unnumbered_status_and_warnings(self, monkeypatch):
        desc = bytes.fromhex("05 84 75 01 95 01 a4 05 85 09 d0 b1 02 09 4b b1 02 b4 09 65 b1 02")
        monkeypatch.setattr(ups, "fcntl", FakeIoctl({0: bytes([7])}))
        raw = ups._read_hid_reports(3, ups._parse_hid_report_descriptor(desc), "", "", "")
        assert raw["STATUS"] == "ONLINE RB OVER"


@pytest.fixture
def sysfs(tmp_path, monkeypatch):
    for name in ("PSY_ROOTS", "HIDRAW_ROOTS", "USB_DEVICE_ROOTS"):
        monkeypatch.setattr(ups, name, (str(tmp_path / name),))
    monkeypatch.setattr(ups, "DEV_ROOTS", (str(tmp_path / "dev"),))
    monkeypatch.setattr(ups, "_HID_UPS_CACHE", {})
    return tmp_path


def write(path, **files):
    path.mkdir(parents=True, exist_ok=True)
    for k, v in files.items():
        (path / k).write_text(v)


class TestDirectUsb:
    def test_power_supply_class(self, sysfs):
        write(
            sysfs / "PSY_ROOTS" / "ups0",
            type="UPS",
            capacity="64",
            status="Discharging",
            online="0",
            voltage_now="13500000",
            current_now="-1500000",
            power_now="20000000",
            time_to_empty_now="900",
            model_name="Eco 650",
            manufacturer="Eaton",
        )
        out = ups._query_direct_usb()
        assert out["BCHARGE"] == "64" and out["STATUS"] == "OB" and out["BATTV"] == "13.5"
        assert out["BATTCURR"] == "-1.5" and out["BATTPOWER"] == "20.0" and out["TIMELEFT"] == "15.0"
        assert "OUTCURR" not in out and "REALPOWER" not in out and "OUTV" not in out
        assert out["PROTOCOL"] == "direct_usb_sysfs"

    @pytest.mark.parametrize(
        ("status", "online", "source", "activity"),
        [
            ("Charging", "1", "online", "charging"),
            ("Not charging", "1", "online", "idle"),
            ("Full", "1", "online", "idle"),
            ("Charging", "0", "unknown", "charging"),
            ("Discharging", "1", "online", "discharging"),
            ("Unknown", "0", "unknown", "unknown"),
            ("Unknown", "", "unknown", "unknown"),
            ("Discharging", "", "unknown", "discharging"),
            ("Charging", "", "unknown", "charging"),
        ],
    )
    def test_power_supply_activity(self, sysfs, status, online, source, activity):
        write(sysfs / "PSY_ROOTS" / "ups0", type="UPS", capacity="43", status=status, online=online)
        reading = ups._format_ups_reading(ups._query_direct_usb(), "direct_usb_sysfs", {}, "usb_hid")
        assert reading["power_state"] == source and reading["battery_state"] == activity

    def test_power_supply_online_flag(self, sysfs):
        write(sysfs / "PSY_ROOTS" / "battery0", type="Battery", capacity="99", online="0", status="Discharging")
        assert not ups._query_direct_usb()
        write(sysfs / "PSY_ROOTS" / "ups0", type="UPS", capacity="41", status="Charging")
        write(sysfs / "PSY_ROOTS" / "ups1", type="UPS", capacity="92", online="1")
        assert ups._query_direct_usb()["STATUS"] == "ONLINE"

    def test_hidraw_device(self, sysfs, monkeypatch):
        node = sysfs / "HIDRAW_ROOTS" / "hidraw0" / "device"
        write(node, uevent="HID_ID=0003:0000051D:00000002\nHID_NAME=APC Back-UPS\n")
        (node / "report_descriptor").write_bytes(hid_descriptor())
        write(sysfs / "dev", hidraw0="")
        monkeypatch.setattr(ups, "fcntl", FakeIoctl({1: bytes([77]), 6: bytes([1])}))
        out = ups._query_direct_usb()
        assert out["BCHARGE"] == "77" and out["PROTOCOL"] == "direct_usb_hid"
        assert ups._HID_UPS_CACHE["vid"] == "051d"
        assert ups._cached_hid_ups()["BCHARGE"] == "77"  # the next poll skips the scan

    def test_reused_hidraw_path_cannot_trigger_a_false_shutdown(self, sysfs, monkeypatch):
        node = sysfs / "HIDRAW_ROOTS" / "hidraw0" / "device"
        write(node, uevent="HID_ID=0003:0000051D:00000002\nHID_NAME=APC Back-UPS\n")
        write(sysfs / "dev", hidraw0="")
        desc = node / "report_descriptor"
        desc.write_bytes(bytes.fromhex("05 85 85 01 75 01 95 03 09 d0 09 44 09 45 b1 02"))
        reports = {1: bytes([1])}
        monkeypatch.setattr(ups, "fcntl", FakeIoctl(reports))
        assert ups._query_direct_usb()["STATUS"] == "ONLINE"

        # Same path and model, but AC Present moved from bit 0 to bit 2.
        desc.write_bytes(bytes.fromhex("05 85 85 01 75 01 95 03 19 44 29 45 09 d0 b1 02"))
        reports[1] = bytes([4])
        status = ups._query_direct_usb()["STATUS"]
        assert ups.ups_state.shutdown_reason(status, None, None, 301, {}) is None
        assert status == "ONLINE"
        assert ups._cached_hid_ups()["STATUS"] == "ONLINE"
        reports[1] = bytes([2])
        assert ups._query_direct_usb()["STATUS"] == "OB DISCHRG"

    def test_cached_hidraw_requires_current_identity_and_descriptor(self, sysfs, monkeypatch):
        node = sysfs / "HIDRAW_ROOTS" / "hidraw0" / "device"
        write(node, uevent="HID_ID=0003:0000051D:00000002\nHID_NAME=APC Back-UPS\n")
        write(sysfs / "dev", hidraw0="")
        (node / "report_descriptor").write_bytes(hid_descriptor())
        monkeypatch.setattr(ups, "fcntl", FakeIoctl({6: bytes([1])}))
        assert ups._query_direct_usb()["MODEL"] == "APC Back-UPS"
        write(node, uevent="HID_ID=0003:00000764:00000501\nHID_NAME=CPS UPS\n")
        assert ups._query_direct_usb()["MODEL"] == "CPS UPS"
        (node / "report_descriptor").unlink()
        assert not ups._query_direct_usb()
        assert not ups._HID_UPS_CACHE

    def test_hidraw_identity_changed_during_scan_is_not_polled(self, sysfs, monkeypatch):
        node = sysfs / "HIDRAW_ROOTS" / "hidraw0" / "device"
        write(node, uevent="HID_ID=0003:0000051D:00000002\nHID_NAME=APC Back-UPS\n")
        write(sysfs / "dev", hidraw0="")
        (node / "report_descriptor").write_bytes(hid_descriptor())
        original_open = ups.os.open

        def replace_on_open(path, flags):
            write(node, uevent="HID_ID=0003:0000046D:00000001\nHID_NAME=Keyboard\n")
            return original_open(path, flags)

        monkeypatch.setattr(ups.os, "open", replace_on_open)
        monkeypatch.setattr(ups, "fcntl", FakeIoctl({6: bytes([1])}))
        monkeypatch.setattr(ups, "_read_hid_reports", lambda *args: pytest.fail("polled the replacement device"))
        assert ups._query_hidraw_usb_ups() == ({}, None)
        assert not ups._HID_UPS_CACHE

    def test_hidraw_without_permission(self, sysfs, monkeypatch):
        node = sysfs / "HIDRAW_ROOTS" / "hidraw0" / "device"
        write(node, uevent="HID_ID=0003:00000764:00000501\nHID_NAME=CPS UPS\n")
        (node / "report_descriptor").write_bytes(hid_descriptor())
        write(sysfs / "dev", hidraw0="")
        monkeypatch.setattr(ups, "fcntl", FakeIoctl({}))

        def deny(path, flags):
            raise PermissionError(path)

        monkeypatch.setattr(ups.os, "open", deny)
        out = ups._query_direct_usb()
        assert out["STATUS"] == "PERMISSION_REQUIRED" and out["VENDOR_ID"] == "0764"

    def test_usb_device_without_a_driver(self, sysfs):
        write(
            sysfs / "USB_DEVICE_ROOTS" / "1-1",
            idVendor="0463",
            idProduct="ffff",
            product="Ellipse ECO",
            manufacturer="EATON",
        )
        write(sysfs / "USB_DEVICE_ROOTS" / "1-2", idVendor="046d", idProduct="c52b", product="Unifying Receiver")
        out = ups._query_direct_usb()
        assert out["STATUS"] == "ACTION_REQUIRED" and out["MODEL"] == "Ellipse ECO"

    def test_nothing_connected(self, sysfs):
        assert ups._query_direct_usb() == {}

    def test_discovery_lists_usb_ups(self, sysfs, monkeypatch):
        write(
            sysfs / "USB_DEVICE_ROOTS" / "1-1",
            idVendor="051d",
            idProduct="0002",
            product="Back-UPS",
            manufacturer="APC",
        )
        monkeypatch.setattr(ups, "_query_nut_socket", lambda *a, **k: {})
        monkeypatch.setattr(ups, "_query_apcupsd_socket", lambda *a, **k: {})
        monkeypatch.setattr(ups, "_get_docker_gateway", lambda: None)
        found = ups.discover_ups_sources()
        assert any(c.get("vendor_id") == "051d" or "Back-UPS" in str(c) for c in found)


class TestConnectionTest:
    def test_refuses_link_local(self):
        r = ups.test_ups_connection(host="169.254.169.254", port=3551)
        assert not r["success"] and "forbidden" in r["error"]

    def test_nut(self):
        srv = FakeServer(nut_responder("myups", {"battery.charge": "81", "ups.status": "OL"}))
        try:
            r = ups.test_ups_connection(host="127.0.0.1", port=srv.port, mode="nut", ups_name="myups")
        finally:
            srv.close()
        assert r["connected"] and r["battery_charge_pct"] == 81.0 and r["status"] == "OL"

    def test_usb(self, monkeypatch):
        monkeypatch.setattr(ups, "_query_direct_usb", lambda: {"BCHARGE": "55", "MODEL": "X"})
        assert ups.test_ups_connection(mode="usb")["battery_charge_pct"] == 55.0
        monkeypatch.setattr(ups, "_query_direct_usb", lambda: {"PERMISSION_ERROR": True, "ERROR": "denied"})
        assert ups.test_ups_connection(mode="usb")["error"] == "denied"
        monkeypatch.setattr(ups, "_query_direct_usb", lambda: {})
        assert not ups.test_ups_connection(mode="usb")["success"]

    def test_unreachable_apcupsd(self, monkeypatch):
        monkeypatch.setattr(ups, "_query_apcaccess_cli", lambda: {})
        monkeypatch.setattr(ups, "_get_docker_gateway", lambda: None)
        r = ups.test_ups_connection(host="127.0.0.1", port=1, mode="apcupsd")
        assert not r["success"] and "Unable to reach" in r["error"]


def test_self_test_over_nut(monkeypatch):
    srv = FakeServer(nut_responder("myups", {"battery.charge": "90"}))
    logged = []
    monkeypatch.setattr(
        ups,
        "load_ups_config",
        lambda: {
            "mode": "nut",
            "host": "127.0.0.1",
            "port": srv.port,
            "ups_name": "myups",
            "username": "u",
            "password": "p",
        },
    )
    monkeypatch.setattr(ups, "read_ups_status", lambda force=False: {"battery_charge_pct": 90, "status": "ONLINE"})
    monkeypatch.setattr(ups, "log_ups_event", lambda **kw: logged.append(kw))
    try:
        r = ups.run_ups_self_test()
    finally:
        srv.close()
    assert (
        r["success"] and "accepted" in r["message"] and logged[0]["status"] == "SENT"
    )  # sent, its result is not read (SET-15)
    assert any(c.startswith("INSTCMD myups test.battery.start.quick") for c in srv.received)


def test_auto_looks_past_apcupsd_to_usb_and_nut_with_the_default_port(monkeypatch, tmp_path):
    """ "auto" with the default settings (port 3551, apcupsd\x27s) used to ask apcupsd only: a UPS on
    USB or behind a local NUT server (Kiboto OS) was never found."""
    import backend.hardware.ups as ups

    asked = []
    monkeypatch.setattr(ups, "load_ups_config", lambda: dict(ups.DEFAULT_UPS_CONFIG))
    monkeypatch.setattr(ups, "_query_direct_usb", lambda *a, **k: asked.append("usb") or {})
    monkeypatch.setattr(ups, "_query_apcupsd_socket", lambda *a, **k: asked.append("apcupsd") or {})
    monkeypatch.setattr(ups, "_get_docker_gateway", lambda: None)
    monkeypatch.setattr(
        ups,
        "_query_nut_socket",
        lambda host, port, **k: (
            asked.append(f"nut:{port}") or {"STATUS": "OL", "BCHARGE": "100", "MODEL": "Pretend UPS"}
        ),
    )
    monkeypatch.setattr(ups, "_CACHED_UPS", {})
    got = ups.read_ups_status(force=True)
    assert asked[:3] == ["usb", "apcupsd", "nut:3493"]
    assert got["available"] is True


def test_a_chosen_mode_still_follows_its_port(monkeypatch):
    import backend.hardware.ups as ups

    asked = []
    monkeypatch.setattr(ups, "load_ups_config", lambda: {**ups.DEFAULT_UPS_CONFIG, "mode": "snmp", "port": 3493})
    monkeypatch.setattr(ups, "_query_direct_usb", lambda *a, **k: asked.append("usb") or {})
    monkeypatch.setattr(ups, "_query_nut_socket", lambda *a, **k: asked.append("nut") or {})
    monkeypatch.setattr(ups, "_query_nut_cli", lambda *a, **k: asked.append("upsc") or {})
    monkeypatch.setattr(ups, "_get_docker_gateway", lambda: None)
    monkeypatch.setattr(ups, "_CACHED_UPS", {})
    ups.read_ups_status(force=True)
    assert asked == ["nut", "upsc"]  # not the automatic search


def test_nut_files_the_web_user_cannot_read_are_skipped_quietly(tmp_path, monkeypatch, caplog):
    import backend.hardware.ups as ups

    (tmp_path / "ups.conf").write_text("[ups]\n  driver = usbhid-ups\n")
    monkeypatch.setattr(ups.os, "access", lambda path, mode: False)
    assert ups._detect_host_nut_config([str(tmp_path)]) is None
    assert "PermissionError" not in caplog.text


@pytest.mark.parametrize(
    ("status", "charger", "expected"),
    [
        ("OL", "charging", "charging"),
        ("OL", "floating", "idle"),
        ("OL", "resting", "idle"),
        ("OL CHRG LB", None, "charging"),
        ("OL DISCHRG", None, "discharging"),
        ("ONBATT", "discharging", "discharging"),
        ("OB CHRG", None, "unknown"),
        ("OL NOBATT CHRG", None, "unknown"),
        ("ONLINE", None, "unknown"),
        ("ONLINE", "unknown", "unknown"),
    ],
)
def test_reported_battery_activity(status, charger, expected):
    raw = {"STATUS": status, "CHARGER": charger, "BCHARGE": "43"}
    assert ups._format_ups_reading(raw, "nut_socket", {}, "nut")["battery_state"] == expected


def test_do_not_estimate_watts_from_mains_voltage_current_or_va():
    raw = {"STATUS": "ONLINE", "LOADPCT": "2", "LINEV": "229.4", "OUTCURR": "6", "APPARENTPOWER": "1376.4"}
    reading = ups._format_ups_reading(raw, "nut_socket", {}, "nut")
    assert reading["load_pct"] == 2 and reading["power_watts"] is None
    assert reading["output_volts"] is None and not reading["power_watts_estimated"]
    raw["NOMPOWER"] = "900"
    reading = ups._format_ups_reading(raw, "nut_socket", {}, "nut")
    assert reading["power_watts"] == 18 and reading["power_watts_estimated"]
    raw["REALPOWER"] = "17"
    reading = ups._format_ups_reading(raw, "nut_socket", {}, "nut")
    assert reading["power_watts"] == 17 and not reading["power_watts_estimated"]


def test_ac_model_name_containing_dc_model_number_does_not_imply_watts():
    data = ups._format_ups_reading(
        {"MODEL": "AC W1800", "OUTV": "220", "OUTCURR": "6", "LOADPCT": "2"}, "nut_socket", {}, "nut"
    )
    assert data["power_watts"] is None and data["nominal_power_watts"] is None
