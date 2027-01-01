"""
Kiboto - Universal UPS & Power Integrity Telemetry Subsystem
Multi-protocol Hardware Abstraction Layer (HAL) supporting Network UPS Tools (NUT),
APCUPSD NIS protocol, direct USB HID discovery, and enterprise SNMP monitoring.
"""

import contextlib
import copy
import glob
import ipaddress
import os
import re
import socket
import subprocess
import time
from typing import Any, Optional

from backend import settings as _settings
from backend.hardware import ups_state
from backend.ignored_errors import ignored

try:
    import fcntl
except ImportError:
    fcntl = None  # Non-Unix fallback

from backend.config import DATA_DIR, POOL_PATH, UPS_CONFIG_FILE, logger
from backend.db import log_ups_event
from backend.fsutil import SETTINGS_RECHECK_SECS, atomic_write_json, read_json, read_json_cached

# Host paths read here (module constants so tests can point them elsewhere)
PSY_ROOTS = ("/sys/class/power_supply", "/host/sys/class/power_supply")
HIDRAW_ROOTS = ("/sys/class/hidraw", "/host/sys/class/hidraw")
USB_DEVICE_ROOTS = ("/sys/bus/usb/devices", "/host/sys/bus/usb/devices")
DEV_ROOTS = ("/dev", "/host/dev")
PROC_NET_ROUTE = "/proc/net/route"

_CACHED_UPS: dict[str, Any] = {}
_LAST_UPS_POLL = 0.0
_UPS_CACHE_TTL = 10.0

# No UPS set up and none found (PERF-19): the next look is after 1, then 5, then every 15 minutes,
# instead of a full probe (USB, apcupsd, NUT, two CLIs, the config recovery tiers) every 10 s. A
# changed USB device list, the Power pane, or saving a config looks again at once. A UPS that was
# set up keeps the 10 s polling: an outage of its server must show quickly.
NOTHING_FOUND_BACKOFF_SECS = (60.0, 300.0, 900.0)
_NOTHING_FOUND: dict[str, Any] = {"until": 0.0, "step": 0, "usb": None}
_DEFAULT_CFG_MEMO: dict[str, Any] = {"until": 0.0, "cfg": None, "env": None}
# the environment variables the last recovery tier reads: a change recovers again
_UPS_ENV_KEYS = ("UPS_HOST", "UPS_PORT", "NUT_HOST", "NUT_PORT", "UPS_TYPE", "NUT_UPS_NAME")
# The hidraw UPS found by the last scan: node, device path, ids and parsed report descriptor
_HID_UPS_CACHE: dict[str, Any] = {}

DEFAULT_UPS_CONFIG: dict[str, Any] = {
    "enabled": True,
    "mode": "auto",  # 'auto', 'nut_client', 'apcupsd_client', 'usb_hid', 'snmp'
    "host": "127.0.0.1",
    "port": 3551,
    "ups_name": "ups",
    "username": "",
    "password": "",
    "shutdown_policy": "runtime_left",  # 'runtime_left', 'battery_pct', 'timer'
    "shutdown_timer_sec": 300,
    "battery_threshold_pct": 20,
    "runtime_threshold_min": 5,
    "container_shutdown_timeout_sec": 30,
    "poweroff_ups": False,
}


def no_permission_text(what: str, vid: str = "", pid: str = "") -> str:
    """Why the UPS cannot be opened, for this edition (C5, C12): on Kiboto OS a maker's devices are
    opened by Kiboto's own user only when the maker is on its list; in a container it is Docker's
    device setting."""
    from backend import runtime

    if runtime.native():
        ids = f" ({vid}:{pid})" if vid and pid else ""
        return (
            f"Kiboto may not open {what}: this UPS{ids} is not on Kiboto's list of UPS makers yet. "
            "Connect it through a NUT server instead (Power, Connection), and tell us its USB IDs on GitHub."
        )
    return f"Docker lacks permission to open {what}. Add device_cgroup_rules for hidraw or run with privileged: true."


KNOWN_UPS_VENDORS = {
    "051d": "American Power Conversion (APC)",
    "0764": "CyberPower Systems",
    "0463": "Eaton / MGE",
    "09ae": "Tripp Lite",
    "0d9f": "Powercom",
    "06da": "Phoenixtec Power",
    "04d8": "WalleCube / OpenUPS (Microchip)",
    "047c": "Dell",
    "0400": "National Semiconductor",
    "04b4": "Cypress (HID UPS)",
    "10af": "Liebert / Vertiv",
    "0001": "Fry's / Generic HID",
    "0f03": "Unitek",
    "14b0": "SOCA",
    "03f0": "HP / Hewlett-Packard",
    "0592": "Powerware",
    "1d40": "Delta Energy Systems",
    "2e51": "Mustek",
    "048d": "ITE Tech",
}


def _detect_host_nut_config(custom_dirs: list[str] | None = None) -> dict[str, Any] | None:
    """Inspects host /etc/nut configuration files (ups.conf, upsmon.conf)
    and automatically extracts configured UPS names, hosts, and monitors.
    """
    nut_dirs = custom_dirs or ["/etc/nut", "/host/etc/nut"]
    ups_name = None
    host = "127.0.0.1"
    port = 3493
    user = ""
    password = ""

    for nd in nut_dirs:
        if not os.path.isdir(nd):
            continue
        ups_conf = os.path.join(nd, "ups.conf")
        if os.path.isfile(ups_conf) and os.access(ups_conf, os.R_OK):  # root:nut 640 on a Debian with NUT
            try:
                with open(ups_conf, encoding="utf-8", errors="replace") as f:
                    for line in f:
                        line_str = line.strip()
                        if line_str.startswith("[") and line_str.endswith("]"):
                            cand = line_str[1:-1].strip()
                            if cand and cand.lower() != "default":
                                ups_name = cand
                                break
            except Exception:
                ignored("backend.hardware.ups._detect_host_nut_config")

        upsmon_conf = os.path.join(nd, "upsmon.conf")
        if os.path.isfile(upsmon_conf) and os.access(upsmon_conf, os.R_OK):
            try:
                with open(upsmon_conf, encoding="utf-8", errors="replace") as f:
                    for line in f:
                        line_str = line.strip()
                        if line_str.startswith("MONITOR"):
                            parts = line_str.split()
                            if len(parts) >= 2:
                                sys_target = parts[1]
                                if "@" in sys_target:
                                    u_name, u_host = sys_target.split("@", 1)
                                    if u_name:
                                        ups_name = u_name
                                    if u_host:
                                        if ":" in u_host:
                                            h_part, p_part = u_host.split(":", 1)
                                            host = h_part
                                            with contextlib.suppress(ValueError):
                                                port = int(p_part)
                                        else:
                                            host = u_host
                                if len(parts) >= 5:
                                    user = parts[3]
                                    password = parts[4]
                            break
            except Exception:
                ignored("backend.hardware.ups._detect_host_nut_config")

        if ups_name:
            return {
                "enabled": True,
                "mode": "nut_client",
                "host": host,
                "port": port,
                "ups_name": ups_name,
                "username": user,
                "password": password,
            }
    return None


def _usb_devices() -> tuple[str, ...]:
    """The USB device names the host lists (sysfs, no device I/O): a UPS plugged in changes it."""
    names: list[str] = []
    for root in USB_DEVICE_ROOTS:
        try:
            names += os.listdir(root)
        except OSError:
            continue
    return tuple(sorted(names))


def _ups_set_up() -> bool:
    """A UPS was set up: the saved config names a host or a mode."""
    stored = read_json_cached(UPS_CONFIG_FILE, None, max_age=SETTINGS_RECHECK_SECS)
    return isinstance(stored, dict) and bool(stored.get("host") or stored.get("mode"))


# A UPS answered since Kiboto started, with the settings it has now: when it stops, it is missing.
_ANSWERED = {"ever": False}


def _ups_expected(cfg: dict[str, Any]) -> bool:
    """Whether no answer means a UPS is out of reach, not that there is none: the settings name one,
    or one answered before. The settings file alone says nothing: saving any limit writes the
    defaults into it too, "look for one" on this machine."""
    if _ANSWERED["ever"]:
        return True
    host = str(cfg.get("host") or "").strip().lower()
    return str(cfg.get("mode") or "auto").lower() != "auto" or host not in ("", "localhost", "127.0.0.1")


def _forget_nothing_found() -> None:
    _ANSWERED["ever"] = False
    _NOTHING_FOUND.update(until=0.0, step=0, usb=None)
    _DEFAULT_CFG_MEMO.update(until=0.0, cfg=None, env=None)


def load_ups_config() -> dict[str, Any]:
    """The UPS settings: UPS_CONFIG_FILE, the one place they are kept (NARC-8). Without it, in order:
    a copy an older version kept (the app_config table, then ups_config.backup.json), which is then
    moved into the file; the host's NUT setup (/etc/nut, /host/etc/nut); the environment.
    Older versions also kept a copy on the pool (in a hidden folder): it is no longer read, so a
    stale copy can't come back and the array isn't touched.
    """
    cfg = dict(DEFAULT_UPS_CONFIG)
    # saves go through atomic_write_json, which refreshes the cached copy (PERF-5)
    stored = copy.deepcopy(read_json_cached(UPS_CONFIG_FILE, None, max_age=SETTINGS_RECHECK_SECS))

    recovered_from_backup = False

    # Tier 1: Primary JSON file
    if isinstance(stored, dict) and (stored.get("host") or stored.get("mode")):
        cfg.update(stored)
        return cfg

    # Nothing to recover the last time: the defaults again, without the database, the pool mirror
    # on the array and the host NUT search (PERF-19)
    env_now = tuple(os.getenv(k) or "" for k in _UPS_ENV_KEYS)
    memo = _DEFAULT_CFG_MEMO.get("cfg")
    if memo is not None and time.time() < _DEFAULT_CFG_MEMO["until"] and _DEFAULT_CFG_MEMO.get("env") == env_now:
        return copy.deepcopy(memo)

    # Tier 2: SQLite database
    try:
        from backend.db import get_app_config_value

        db_cfg = get_app_config_value("ups_config")
        if isinstance(db_cfg, dict) and (db_cfg.get("mode") or db_cfg.get("host") or db_cfg.get("ups_name")):
            cfg.update(db_cfg)
            recovered_from_backup = True
    except Exception as e:
        logger.debug(f"[UPS] Error querying db app_config: {e}")

    # Tier 3: Local backup file in DATA_DIR
    if not recovered_from_backup:
        backup_file = os.path.join(DATA_DIR, "ups_config.backup.json")
        b_stored = read_json(backup_file, None)
        if isinstance(b_stored, dict):
            cfg.update(b_stored)
            recovered_from_backup = True

    # Tier 5: Host NUT configuration auto-detection
    if not recovered_from_backup:
        host_nut = _detect_host_nut_config()
        if host_nut:
            cfg.update(host_nut)
            recovered_from_backup = True

    # Tier 6: Legacy environment variables fallback
    if not recovered_from_backup:
        env_host = _settings.current("ups_host") or None
        env_port = _settings.current("ups_port") or None
        env_nut_host = os.getenv("NUT_HOST")
        env_nut_port = os.getenv("NUT_PORT")
        env_ups_type = _settings.current("ups_type") or None
        env_ups_name = _settings.current("nut_ups_name") or None

        if env_ups_type and env_ups_type.lower() == "nut":
            cfg["mode"] = "nut_client"
            cfg["host"] = env_nut_host or env_host or "127.0.0.1"
            cfg["port"] = int(env_nut_port or 3493)
        elif env_host:
            cfg["host"] = env_host
            cfg["port"] = int(env_port or 3551)
            cfg["mode"] = "apcupsd_client" if cfg["port"] == 3551 else "auto"

        if env_ups_name:
            cfg["ups_name"] = env_ups_name

    # If recovered from an alternative tier, synchronize primary state file
    if recovered_from_backup:
        try:
            atomic_write_json(UPS_CONFIG_FILE, cfg)
            _drop_old_copies()
            logger.info(
                "[UPS] Successfully recovered persistent UPS config (mode: %s, host: %s)",
                cfg.get("mode"),
                cfg.get("host"),
            )
        except Exception as e:
            logger.debug(f"[UPS] Could not write recovered config to file: {e}")
    else:
        _DEFAULT_CFG_MEMO.update(
            until=time.time() + NOTHING_FOUND_BACKOFF_SECS[-1], cfg=copy.deepcopy(cfg), env=env_now
        )

    return cfg


def _drop_old_copies() -> None:
    """Removes the copies older versions kept beside the file, once it holds the settings."""
    try:
        from backend.db import set_app_config_value

        set_app_config_value("ups_config", None)
    except Exception:  # the database copy stays; the file wins over it anyway
        logger.debug("[UPS] the older database copy was not removed", exc_info=True)
    with contextlib.suppress(FileNotFoundError):
        os.remove(os.path.join(DATA_DIR, "ups_config.backup.json"))


def mask_ups_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Masks secret passwords before returning over API."""
    out = dict(cfg)
    if out.get("password"):
        out["password"] = "********"
    return out


def save_ups_config(new_cfg: dict[str, Any]) -> dict[str, Any]:
    """Saves the UPS settings into UPS_CONFIG_FILE (written atomically and synced, NARC-7)."""
    global _CACHED_UPS, _LAST_UPS_POLL
    current = load_ups_config()
    merged = dict(current)
    merged.update(new_cfg)

    # Protect masked password from being overwritten with mask placeholder
    if new_cfg.get("password") == "********":
        merged["password"] = current.get("password", "")

    # Ensure numeric types
    for int_key in (
        "port",
        "shutdown_timer_sec",
        "battery_threshold_pct",
        "runtime_threshold_min",
        "container_shutdown_timeout_sec",
    ):
        if int_key in merged and merged[int_key] is not None:
            with contextlib.suppress(ValueError, TypeError):
                merged[int_key] = int(merged[int_key])

    atomic_write_json(UPS_CONFIG_FILE, merged)
    _drop_old_copies()  # nothing older can stand in for this save later

    _forget_nothing_found()
    _CACHED_UPS = {}
    _LAST_UPS_POLL = 0.0
    return mask_ups_config(merged)


def _get_docker_gateway() -> str | None:
    """Detects Docker bridge gateway (which points to the host) if running in container.

    Strictly validates that the gateway belongs to a private Docker bridge subnet (172.16.0.0/12)
    to prevent probing local LAN router gateways when running in host networking mode.
    """
    try:
        with open(PROC_NET_ROUTE) as f:
            for line in f:
                fields = line.strip().split()
                if len(fields) >= 3 and (fields[1] == "00000000" or fields[1] == "0"):
                    gw_hex = fields[2]
                    gw_ip = socket.inet_ntoa(bytes.fromhex(gw_hex)[::-1])
                    parts = [int(p) for p in gw_ip.split(".")]
                    if len(parts) == 4 and parts[0] == 172 and 16 <= parts[1] <= 31:
                        return gw_ip
    except Exception:
        ignored("backend.hardware.ups._get_docker_gateway")
    return None


def _query_apcupsd_socket(host: str = "127.0.0.1", port: int = 3551, timeout: float = 1.0) -> dict[str, str]:
    """Queries apcupsd NIS server via 2-byte length prefixed NIS protocol."""
    out: dict[str, str] = {}
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect((host, port))
            cmd = b"status"
            s.sendall(len(cmd).to_bytes(2, "big") + cmd)

            while True:
                len_bytes = s.recv(2)
                if not len_bytes or len(len_bytes) < 2:
                    break
                length = int.from_bytes(len_bytes, "big")
                if length == 0:
                    break
                line_bytes = b""
                while len(line_bytes) < length:
                    chunk = s.recv(length - len(line_bytes))
                    if not chunk:
                        break
                    line_bytes += chunk
                line = line_bytes.decode("utf-8", errors="replace").strip()
                if ":" in line:
                    k, v = line.split(":", 1)
                    out[k.strip().upper()] = v.strip()
    except Exception as e:
        logger.debug("[UPS] apcupsd socket check at %s:%s returned: %s", host, port, e)
    return out


def _query_apcaccess_cli() -> dict[str, str]:
    for bin_path in ("/sbin/apcaccess", "/usr/sbin/apcaccess", "apcaccess"):
        try:
            r = subprocess.run([bin_path, "status"], capture_output=True, text=True, timeout=2.5)
            if r.returncode == 0 and r.stdout:
                out = {}
                for line in r.stdout.splitlines():
                    if ":" in line:
                        k, v = line.split(":", 1)
                        out[k.strip().upper()] = v.strip()
                return out
        except Exception:
            continue
    return {}


def _query_nut_socket(
    host: str = "127.0.0.1",
    port: int = 3493,
    timeout: float = 1.5,
    ups_name: str | None = None,
    username: str | None = None,
    password: str | None = None,
) -> dict[str, str]:
    """Queries Network UPS Tools (NUT) server natively over TCP port 3493 (zero subprocesses)."""
    out: dict[str, str] = {}
    target_ups = ups_name or ""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect((host, port))

            buf = ""

            def read_line():
                nonlocal buf
                while "\n" not in buf:
                    chunk = s.recv(1024)
                    if not chunk:
                        return None
                    buf += chunk.decode("utf-8", errors="replace")
                line, buf = buf.split("\n", 1)
                return line.strip()

            # Authenticate if credentials provided
            if username:
                s.sendall(f"USERNAME {username}\n".encode())
                read_line()
            if password:
                s.sendall(f"PASSWORD {password}\n".encode())
                read_line()

            # If no UPS name provided, auto-discover first UPS via LIST UPS
            if not target_ups:
                s.sendall(b"LIST UPS\n")
                while True:
                    line = read_line()
                    if line is None or line.startswith("ERR") or line.startswith("END LIST UPS"):
                        break
                    if line.startswith("UPS "):
                        parts = line.split()
                        if len(parts) >= 2:
                            target_ups = parts[1]
                            break
                while True:
                    line = read_line()
                    if line is None or line.startswith("END LIST UPS") or line.startswith("ERR"):
                        break

            if not target_ups:
                target_ups = "ups"

            s.sendall(f"LIST VAR {target_ups}\n".encode())

            first_line = read_line()
            if first_line and first_line.startswith("ERR UNKNOWN-UPS"):
                # Target UPS name was not recognized; discover available UPS names via LIST UPS
                s.sendall(b"LIST UPS\n")
                discovered_name = None
                while True:
                    line_ups = read_line()
                    if line_ups is None or line_ups.startswith("ERR") or line_ups.startswith("END LIST UPS"):
                        break
                    if line_ups.startswith("UPS "):
                        parts = line_ups.split()
                        if len(parts) >= 2:
                            discovered_name = parts[1]
                            break
                while True:
                    line_ups = read_line()
                    if line_ups is None or line_ups.startswith("END LIST UPS") or line_ups.startswith("ERR"):
                        break
                if discovered_name:
                    target_ups = discovered_name
                    s.sendall(f"LIST VAR {target_ups}\n".encode())
                    first_line = read_line()

            line = first_line
            while line is not None:
                if line.startswith("END LIST VAR") or line.startswith("ERR"):
                    break
                if line.startswith(f"VAR {target_ups} "):
                    m = re.match(rf"^VAR\s+{re.escape(target_ups)}\s+(\S+)\s+(.*)$", line)
                    if m:
                        k_clean = m.group(1).strip()
                        v_clean = m.group(2).strip().strip('"')
                        if k_clean == "battery.charge":
                            out["BCHARGE"] = v_clean
                        elif k_clean == "battery.runtime":
                            with contextlib.suppress(ValueError):
                                out["TIMELEFT"] = str(round(float(v_clean) / 60, 1))
                        elif k_clean == "battery.charger.status":
                            out["CHARGER"] = v_clean
                        elif k_clean in ("ups.load", "output.load", "output.power.percent"):
                            out["LOADPCT"] = v_clean
                        elif k_clean in ("input.voltage", "ups.input.voltage"):
                            out["LINEV"] = v_clean
                        elif k_clean in ("output.voltage", "ups.output.voltage", "ups.voltage"):
                            out["OUTV"] = v_clean
                        elif k_clean in ("output.voltage.nominal", "ups.voltage.nominal", "output.voltage.target"):
                            out.setdefault("NOMOUTV", v_clean)
                        elif k_clean in (
                            "output.current",
                            "ups.output.current",
                            "ups.current",
                        ):
                            out["OUTCURR"] = v_clean
                        elif k_clean in ("battery.current", "ups.battery.current"):
                            out.setdefault("BATTCURR", v_clean)
                        elif k_clean in ("output.realpower", "ups.realpower", "output.power.real", "ups.power.real"):
                            out["REALPOWER"] = v_clean
                        elif k_clean in ("output.power", "ups.power", "output.apparentpower", "ups.apparentpower"):
                            out["APPARENTPOWER"] = v_clean
                        elif k_clean == "battery.voltage":
                            out["BATTV"] = v_clean
                        elif k_clean == "ups.status":
                            out["STATUS"] = v_clean
                        elif k_clean in ("ups.model", "device.model"):
                            out.setdefault("MODEL", v_clean)
                        elif k_clean in ("ups.mfr", "device.mfr"):
                            out.setdefault("MFR", v_clean)
                        elif k_clean in ("ups.realpower.nominal", "output.realpower.nominal"):
                            out["NOMPOWER"] = v_clean
                        elif k_clean in ("battery.temperature", "ups.temperature"):
                            out["ITEMP"] = v_clean
                        elif k_clean in ("input.frequency", "ups.input.frequency"):
                            out["LINEFREQ"] = v_clean
                line = read_line()

            if out and target_ups and "MODEL" not in out:  # an error reply leaves nothing, not a name
                out["UPSNAME"] = target_ups

            try:
                s.sendall(b"LOGOUT\n")
            except Exception:
                ignored("backend.hardware.ups._query_nut_socket")
    except Exception as e:
        logger.debug("[UPS] NUT socket check at %s:%s returned: %s", host, port, e)
    return out


def _query_nut_cli(ups_name: str = "ups") -> dict[str, str]:
    for bin_path in ("/usr/bin/upsc", "/bin/upsc", "upsc"):
        try:
            r = subprocess.run([bin_path, ups_name], capture_output=True, text=True, timeout=2.5)
            if r.returncode == 0 and r.stdout:
                out = {}
                for line in r.stdout.splitlines():
                    if ":" in line:
                        k, v = line.split(":", 1)
                        k_clean = k.strip()
                        v_clean = v.strip()
                        if k_clean == "battery.charge":
                            out["BCHARGE"] = v_clean
                        elif k_clean == "battery.runtime":
                            with contextlib.suppress(ValueError):
                                out["TIMELEFT"] = str(round(float(v_clean) / 60, 1))
                        elif k_clean == "battery.charger.status":
                            out["CHARGER"] = v_clean
                        elif k_clean in ("ups.load", "output.load", "output.power.percent"):
                            out["LOADPCT"] = v_clean
                        elif k_clean in ("input.voltage", "ups.input.voltage"):
                            out["LINEV"] = v_clean
                        elif k_clean in ("output.voltage", "ups.output.voltage", "ups.voltage"):
                            out["OUTV"] = v_clean
                        elif k_clean in ("output.voltage.nominal", "ups.voltage.nominal", "output.voltage.target"):
                            out.setdefault("NOMOUTV", v_clean)
                        elif k_clean in ("output.current", "ups.output.current", "ups.current"):
                            out["OUTCURR"] = v_clean
                        elif k_clean in ("battery.current", "ups.battery.current"):
                            out.setdefault("BATTCURR", v_clean)
                        elif k_clean in ("output.realpower", "ups.realpower", "output.power.real", "ups.power.real"):
                            out["REALPOWER"] = v_clean
                        elif k_clean in ("output.power", "ups.power", "output.apparentpower", "ups.apparentpower"):
                            out["APPARENTPOWER"] = v_clean
                        elif k_clean == "battery.voltage":
                            out["BATTV"] = v_clean
                        elif k_clean == "ups.status":
                            out["STATUS"] = v_clean
                        elif k_clean in ("ups.model", "device.model"):
                            out["MODEL"] = v_clean
                        elif k_clean in ("ups.mfr", "device.mfr"):
                            out["MFR"] = v_clean
                        elif k_clean in ("ups.realpower.nominal", "output.realpower.nominal"):
                            out["NOMPOWER"] = v_clean
                        elif k_clean in ("battery.temperature", "ups.temperature"):
                            out["ITEMP"] = v_clean
                        elif k_clean in ("input.frequency", "ups.input.frequency"):
                            out["LINEFREQ"] = v_clean
                return out
        except Exception:
            continue
    return {}


def _parse_hid_report_descriptor(desc_bytes: bytes) -> dict[tuple[int, int], tuple[int, int, int]]:
    """Map feature usages to (report ID, size in bits, bit offset in the payload).

    HIDIOCGFEATURE cannot read Input/Output items. They have their own offsets, even if
    the report ID is shared. A PresentStatus feature often packs many flags into one byte.
    """
    pos = usage_page = report_id = 0
    report_size, report_count = 8, 1
    globals_stack: list[tuple[int, int, int, int]] = []
    collections: list[tuple[int, int] | None] = []
    usages: list[tuple[int, int]] = []
    usage_min: tuple[int, int] | None = None
    offsets: dict[int, int] = {}
    mapping: dict[tuple[int, int], tuple[int, int, int]] = {}

    while pos < len(desc_bytes):
        b = desc_bytes[pos]
        pos += 1
        if b == 0xFE:  # Long item
            if pos + 2 > len(desc_bytes):
                break
            pos += 2 + desc_bytes[pos]
            continue
        size = (0, 1, 2, 4)[b & 3]
        if pos + size > len(desc_bytes):
            break
        typ, tag = (b >> 2) & 3, b >> 4
        val = int.from_bytes(desc_bytes[pos : pos + size], "little")
        pos += size

        if typ == 1:  # Global
            if tag == 0:
                usage_page = val
            elif tag == 8:
                report_id = val
            elif tag == 7:
                report_size = val
            elif tag == 9:
                report_count = val
            elif tag == 10:
                globals_stack.append((usage_page, report_id, report_size, report_count))
            elif tag == 11 and globals_stack:
                usage_page, report_id, report_size, report_count = globals_stack.pop()
        elif typ == 2 and tag in (0, 1, 2):  # Usage, Usage Minimum, Usage Maximum
            key = (val >> 16, val & 0xFFFF) if size == 4 else (usage_page, val)
            if tag == 2:
                if usage_min is None or usage_min[0] != key[0] or usage_min[1] > key[1]:
                    return {}  # An ambiguous offset could turn mains power into an outage.
                # Preserve declaration order, bounded by the 64-byte feature buffer.
                stop = min(key[1] + 1, usage_min[1] + 512 - len(usages))
                usages.extend((key[0], n) for n in range(usage_min[1], stop))
                usage_min = None
            elif usage_min is not None:
                return {}
            elif tag == 1:
                usage_min = key
            elif len(usages) < 512:
                usages.append(key)
        elif typ == 0:
            if usage_min is not None:
                return {}
            if tag == 10:
                collections.append(usages[-1] if usages else None)
            elif tag == 12 and collections:
                collections.pop()
            elif tag == 11:  # Feature. Constant padding occupies bits as well.
                start = offsets.get(report_id, 0)
                offsets[report_id] = start + report_size * report_count
                if val & 3 == 2 and 0 <= report_id <= 255 and 1 <= report_size <= 32:
                    for index, key in enumerate(usages[:report_count]):
                        # Voltage is reused under battery, input and output collections.
                        if key == (0x84, 0x30) and (0x84, 0x1A) not in collections:
                            continue
                        mapping.setdefault(key, (report_id, report_size, start + index * report_size))
            usages.clear()
    return mapping


def _read_hid_reports(fd: int, mapping: dict, vid: str, pid: str, hid_name: str) -> dict[str, Any]:
    """Read only the data the UPS actually returned, never the zero-filled tail of a buffer."""
    out: dict[str, Any] = {}
    reports_cache: dict[int, bytearray] = {}

    def value(page: int, usage: int) -> int | None:
        field = mapping.get((page, usage))
        if field is None or fcntl is None:
            return None
        rid, bits, offset = field
        if rid not in reports_cache:
            buf = bytearray(64)
            buf[0] = rid
            try:
                length = fcntl.ioctl(fd, 0xC0404807, buf)  # HIDIOCGFEATURE(64)
            except OSError:
                length = 0
            # Unnumbered reports return their first data byte in place of the ID.
            if rid and buf[0] != rid:
                length = 0
            reports_cache[rid] = buf[1 if rid else 0 : length]
        payload = reports_cache[rid]
        if offset + bits > len(payload) * 8:
            return None
        return (int.from_bytes(payload, "little") >> offset) & ((1 << bits) - 1)

    charge = value(0x85, 0x66)  # RemainingCapacity
    if charge is not None and charge <= 100:
        out["BCHARGE"] = str(charge)
    runtime = value(0x85, 0x68)  # RunTimeToEmpty
    if runtime is not None and 0 < runtime < 65535:
        out["TIMELEFT"] = str(round(runtime / 60.0, 1))
    volts = value(0x84, 0x30)  # Input.Voltage
    if volts is not None:
        if 80 <= volts <= 260:
            out["LINEV"] = str(volts)
        elif 800 <= volts <= 2600:
            out["LINEV"] = str(round(volts / 10.0, 1))
    load = value(0x84, 0x35)  # PercentLoad
    if load is not None and load <= 150:
        out["LOADPCT"] = str(load)

    # Battery System flags. Discharging (0x45) is a flag, never output current.
    # A self-test may discharge on mains. Only an explicit loss of AC identifies
    # an outage, never a missing field, an unavailable voltage or charge level.
    ac = value(0x85, 0xD0)
    charging = value(0x85, 0x44)
    discharging = value(0x85, 0x45)
    status_parts = []
    if ac == 1:
        status_parts.append("ONLINE")
    elif (
        ac == 0 and ((0x85, 0x44) not in mapping or charging == 0) and ((0x85, 0x45) not in mapping or discharging == 1)
    ):
        # An advertised flag whose report failed is not an unsupported flag.
        # All flags clear can be standby. Do not start an outage from that sample.
        status_parts.append("OB")
    if charging == 1:
        status_parts.append("CHRG")
    if discharging == 1:
        status_parts.append("DISCHRG")
    if charging == discharging == 0:
        out["CHARGER"] = "idle"
    if value(0x85, 0x4B) == 1:
        status_parts.append("RB")
    if value(0x84, 0x65) == 1:
        status_parts.append("OVER")
    if not status_parts and not out:
        return {}
    out["STATUS"] = " ".join(status_parts) or "UNKNOWN"
    out["MODEL"] = hid_name or KNOWN_UPS_VENDORS.get(vid, "USB HID UPS")
    out["MFR"] = KNOWN_UPS_VENDORS.get(vid, "Generic USB")
    out["PROTOCOL"] = "direct_usb_hid"
    out["VENDOR_ID"] = vid
    out["PRODUCT_ID"] = pid
    return out


def _hid_descriptor(node_dir: str, uevent: str) -> bytes:
    """Check identity after opening the device. Linux can reuse a hidraw number between polls."""
    if not uevent or _read_text_file(os.path.join(node_dir, "device/uevent")) != uevent:
        return b""
    with open(os.path.join(node_dir, "device/report_descriptor"), "rb") as f:
        return f.read()


def _cached_hid_ups() -> dict[str, Any] | None:
    """Skip scanning and parsing only while the device and its exact report layout still match."""
    c = _HID_UPS_CACHE.copy()
    if not c or fcntl is None:
        return None
    try:
        fd = os.open(c["char"], os.O_RDWR | os.O_NONBLOCK)
        try:
            # Even the same model can have a different bit layout after a firmware change.
            if _hid_descriptor(c["node_dir"], c["uevent"]) == c["descriptor"]:
                out = _read_hid_reports(fd, c["mapping"], c["vid"], c["pid"], c["name"])
                if out.get("STATUS"):
                    return out
        finally:
            os.close(fd)
    except (OSError, UnicodeError) as e:
        logger.debug("[Direct USB] cached hidraw device unavailable: %s", e)
    _HID_UPS_CACHE.clear()
    return None


def _read_text_file(path: str) -> str:
    if not os.path.isfile(path):
        return ""
    with open(path) as f:
        return f.read().strip()


def _read_psy_attr(node_dir: str, name: str) -> str | None:
    fp = os.path.join(node_dir, name)
    if os.path.isfile(fp):
        try:
            with open(fp) as f:
                return f.read().strip()
        except Exception:
            ignored("backend.hardware.ups._query_direct_usb._read_attr")
    return None


def _query_psy_usb_ups() -> dict[str, Any]:
    """Layer 1: Linux sysfs power_supply class UPS telemetry."""
    fallback: dict[str, Any] = {}
    for root in (p for p in PSY_ROOTS if os.path.isdir(p)):
        try:
            for node in sorted(os.listdir(root)):
                node_dir = os.path.join(root, node)
                if not os.path.isdir(node_dir):
                    continue
                type_file = os.path.join(node_dir, "type")
                psy_type = _read_text_file(type_file).upper()
                if psy_type != "UPS" and not node.lower().startswith("ups"):
                    continue
                cap = _read_psy_attr(node_dir, "capacity")
                status = _read_psy_attr(node_dir, "status")
                online = _read_psy_attr(node_dir, "online")
                v_now = _read_psy_attr(node_dir, "voltage_now")
                curr_now = _read_psy_attr(node_dir, "current_now")
                p_now = _read_psy_attr(node_dir, "power_now")
                mfr = _read_psy_attr(node_dir, "manufacturer")
                model = _read_psy_attr(node_dir, "model_name")
                time_left = _read_psy_attr(node_dir, "time_to_empty_now")
                if not (cap or status or online or v_now or curr_now or p_now):
                    continue
                out: dict[str, Any] = {"STATUS": "UNKNOWN"}
                if cap and cap.isdigit():
                    out["BCHARGE"] = cap
                activity = (status or "").strip().lower()
                if activity:
                    out["CHARGER"] = activity
                if online == "1":
                    out["STATUS"] = "ONLINE"
                elif online == "0" and activity in ("discharging", ""):
                    out["STATUS"] = "OB"
                if activity == "charging" and out.get("STATUS") == "ONLINE":
                    out["STATUS"] = "ONLINE CHRG"
                # Linux power_supply reports the battery's voltage, current and power.
                # Charging a battery is not the same as powering the attached load.
                if v_now and v_now.isdigit() and float(v_now) / 1_000_000.0 > 1.0:
                    out["BATTV"] = str(round(float(v_now) / 1_000_000.0, 1))
                if curr_now and curr_now.lstrip("-").isdigit():
                    out["BATTCURR"] = str(round(float(curr_now) / 1_000_000.0, 2))
                if p_now and p_now.lstrip("-").isdigit():
                    out["BATTPOWER"] = str(round(float(p_now) / 1_000_000.0, 1))
                if time_left and time_left.isdigit():
                    out["TIMELEFT"] = str(round(float(time_left) / 60.0, 1))
                if model:
                    out["MODEL"] = model
                if mfr:
                    out["MFR"] = mfr
                out["PROTOCOL"] = "direct_usb_sysfs"
                if out["STATUS"] != "UNKNOWN":
                    return out
                fallback = out
        except Exception as e:
            logger.debug(f"[Direct USB] sysfs power_supply scan error: {e}")
    return fallback


def _query_hidraw_usb_ups() -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Layer 2: Direct HIDRAW query via fcntl ioctl (with cached device fast-path)."""
    cached = _cached_hid_ups()
    if cached:
        return cached, None
    permission_error_info: dict[str, Any] | None = None
    if fcntl is None:
        return {}, None
    for root in (p for p in HIDRAW_ROOTS if os.path.isdir(p)):
        try:
            for node in sorted(os.listdir(root)):
                node_dir = os.path.join(root, node)
                uevent = _read_text_file(os.path.join(node_dir, "device/uevent"))
                if not uevent:
                    continue
                vid, pid, hid_name = "", "", ""
                for line in uevent.splitlines():
                    if line.startswith("HID_ID="):
                        parts = line.strip().split("=")[1].split(":")
                        if len(parts) >= 3:
                            vid = parts[1].lstrip("0").lower().zfill(4)
                            pid = parts[2].lstrip("0").lower().zfill(4)
                    elif line.startswith("HID_NAME="):
                        hid_name = line.strip().split("=", 1)[1].strip()
                is_ups = vid in KNOWN_UPS_VENDORS or any(
                    k in hid_name.lower()
                    for k in ("ups", "power", "battery", "wallecube", "open", "apc", "cyberpower", "eaton", "tripp")
                )
                desc_file = os.path.join(node_dir, "device/report_descriptor")
                if not is_ups or not os.path.isfile(desc_file):
                    continue
                fd = None
                c_path = ""
                for cand in (os.path.join(d, node) for d in DEV_ROOTS):
                    if not os.path.exists(cand):
                        continue
                    try:
                        fd = os.open(cand, os.O_RDWR | os.O_NONBLOCK)
                        c_path = cand
                        break
                    except PermissionError:
                        permission_error_info = {
                            "MODEL": hid_name or KNOWN_UPS_VENDORS.get(vid, "USB UPS"),
                            "MFR": KNOWN_UPS_VENDORS.get(vid, "USB Power Device"),
                            "STATUS": "PERMISSION_REQUIRED",
                            "PROTOCOL": "direct_usb_hid",
                            "PERMISSION_ERROR": True,
                            "ERROR": no_permission_text(cand, vid, pid),
                            "VENDOR_ID": vid,
                            "PRODUCT_ID": pid,
                        }
                    except OSError:
                        ignored("ups.query_direct_usb.open")
                if fd is not None:
                    try:
                        descriptor = _hid_descriptor(node_dir, uevent)
                        if not descriptor:
                            continue
                        mapping = _parse_hid_report_descriptor(descriptor)
                        out = _read_hid_reports(fd, mapping, vid, pid, hid_name)
                        if not out:
                            continue
                        _HID_UPS_CACHE.update(
                            node_dir=node_dir,
                            char=c_path,
                            vid=vid,
                            pid=pid,
                            name=hid_name,
                            uevent=uevent,
                            descriptor=descriptor,
                            mapping=mapping,
                        )
                        return out, None
                    finally:
                        os.close(fd)
        except Exception as e:
            logger.debug(f"[Direct USB] hidraw scan error: {e}")
    return {}, permission_error_info


def _query_sysfs_usb_ups() -> dict[str, Any]:
    """Layer 3: Scan /sys/bus/usb/devices/ to detect connected USB UPS metadata when hidraw is inaccessible."""
    for u_root in (p for p in USB_DEVICE_ROOTS if os.path.isdir(p)):
        try:
            for d in sorted(os.listdir(u_root)):
                d_path = os.path.join(u_root, d)
                v_f, p_f = os.path.join(d_path, "idVendor"), os.path.join(d_path, "idProduct")
                if not (os.path.isfile(v_f) and os.path.isfile(p_f)):
                    continue
                vid = _read_text_file(v_f).lower()
                pid = _read_text_file(p_f).lower()
                prod = _read_text_file(os.path.join(d_path, "product"))
                mfr = _read_text_file(os.path.join(d_path, "manufacturer"))
                if (
                    vid in KNOWN_UPS_VENDORS
                    or any(k in prod.lower() for k in ("ups", "power", "battery"))
                    or "wallecube" in mfr.lower()
                ):
                    vendor_name = KNOWN_UPS_VENDORS.get(vid, mfr or "Generic USB")
                    model_name = prod or f"{vendor_name} UPS"
                    return {
                        "MODEL": model_name,
                        "MFR": mfr or vendor_name,
                        "STATUS": "ACTION_REQUIRED",
                        "PROTOCOL": "direct_usb_sysfs",
                        "PERMISSION_ERROR": True,
                        "ERROR": no_permission_text(model_name, vid, pid),
                        "VENDOR_ID": vid,
                        "PRODUCT_ID": pid,
                    }
        except Exception as e:
            logger.debug(f"[Direct USB] sysfs usb scan error: {e}")
    return {}


def _query_direct_usb(target_device: str | None = None) -> dict[str, Any]:
    """
    Directly queries local USB HID Power Devices via sysfs and /dev/hidraw ioctl.
    Supports WalleCube (04d8:d005 / OpenUPS), APC, CyberPower, Eaton, and standard USB HID UPS units.
    Does not require external daemons (apcupsd/nut) or third-party pip libraries.
    """
    psy = _query_psy_usb_ups()
    if psy and ups_state.power_state(psy.get("STATUS")) != ups_state.UNKNOWN:
        return psy
    hid, perm_err = _query_hidraw_usb_ups()
    if hid:
        return hid
    if perm_err:
        return perm_err
    return psy or _query_sysfs_usb_ups()


def _discover_usb_hid(candidates: Any) -> Any:
    """discover_ups_sources: USB HID devices in sysfs, in the container and the host."""
    usb_devices = [d for root in USB_DEVICE_ROOTS for d in sorted(glob.glob(os.path.join(root, "*")))]
    seen_ids: set[str] = set()

    for dev_path in usb_devices:
        try:
            vendor_file = os.path.join(dev_path, "idVendor")
            product_file = os.path.join(dev_path, "idProduct")
            if os.path.isfile(vendor_file) and os.path.isfile(product_file):
                with open(vendor_file) as f:
                    vid = f.read().strip().lower()
                with open(product_file) as f:
                    pid = f.read().strip().lower()

                dev_key = f"{vid}:{pid}"
                if dev_key in seen_ids:
                    continue

                mfr = ""
                mfr_file = os.path.join(dev_path, "manufacturer")
                if os.path.isfile(mfr_file):
                    with open(mfr_file) as f:
                        mfr = f.read().strip()

                prod_name = ""
                prod_file = os.path.join(dev_path, "product")
                if os.path.isfile(prod_file):
                    with open(prod_file) as f:
                        prod_name = f.read().strip()

                is_ups_vendor = vid in KNOWN_UPS_VENDORS
                is_ups_prod = any(
                    k in prod_name.lower() or k in mfr.lower() for k in ("ups", "power", "battery", "wallecube", "open")
                )

                if is_ups_vendor or is_ups_prod:
                    seen_ids.add(dev_key)
                    vendor_title = KNOWN_UPS_VENDORS.get(vid, mfr or "Generic USB")
                    model_title = prod_name or vendor_title
                    candidates.append(
                        {
                            "type": "usb_hid",
                            "mode": "usb_hid",
                            "title": f"{vendor_title} ({model_title})",
                            "label": f"{vendor_title} ({model_title})",
                            "vendor_id": vid,
                            "product_id": pid,
                            "model": model_title,
                            "host": "",
                            "port": None,
                            "description": f"Direct USB Device ({vid}:{pid})",
                            "is_usb": True,
                        }
                    )
        except Exception:
            continue


def discover_ups_sources() -> list[dict[str, Any]]:
    """Auto-discovers locally connected USB HID UPS devices and active LAN power daemons."""
    candidates: list[dict[str, Any]] = []

    _discover_usb_hid(candidates)

    # 2. Check /sys/class/power_supply devices
    psy_paths = [d for root in PSY_ROOTS for d in sorted(glob.glob(os.path.join(root, "*")))]
    for p_dir in psy_paths:
        try:
            bname = os.path.basename(p_dir)
            t_file = os.path.join(p_dir, "type")
            psy_type = ""
            if os.path.isfile(t_file):
                with open(t_file) as f:
                    psy_type = f.read().strip().upper()
            if (psy_type in ("UPS", "BATTERY") or "ups" in bname.lower()) and not any(
                c.get("is_usb") for c in candidates
            ):
                candidates.append(
                    {
                        "type": "usb_hid",
                        "mode": "usb_hid",
                        "title": f"Linux Power Supply ({bname})",
                        "label": f"Linux Power Supply ({bname})",
                        "model": bname,
                        "host": "",
                        "port": None,
                        "description": f"Detected sysfs power supply node {bname}",
                        "is_usb": True,
                    }
                )
        except Exception:
            continue

    # 3. Check /dev/usb/hiddev* devices
    hiddev_nodes = glob.glob("/dev/usb/hiddev*") + glob.glob("/host/dev/usb/hiddev*")
    if hiddev_nodes and not candidates:
        candidates.append(
            {
                "type": "usb_hid",
                "mode": "usb_hid",
                "title": f"USB HID Power Device ({os.path.basename(hiddev_nodes[0])})",
                "label": f"USB HID Power Device ({os.path.basename(hiddev_nodes[0])})",
                "model": "Generic USB HID UPS",
                "host": "",
                "port": None,
                "description": f"Detected character node {hiddev_nodes[0]}",
                "is_usb": True,
            }
        )

    # 4. Probe LAN / Host apcupsd and NUT daemons
    hosts_to_test = ["127.0.0.1"]
    gw = _get_docker_gateway()
    if gw and gw not in hosts_to_test:
        hosts_to_test.append(gw)

    for h in hosts_to_test:
        # Check apcupsd port 3551
        apc_raw = _query_apcupsd_socket(h, 3551, timeout=0.8)
        if apc_raw:
            model = apc_raw.get("MODEL", "APC UPS")
            status = apc_raw.get("STATUS", "UNKNOWN")
            candidates.append(
                {
                    "type": "apcupsd_client",
                    "mode": "apcupsd_client",
                    "title": f"APCUPSD Server @ {h}:3551",
                    "label": f"APCUPSD Server @ {h}:3551",
                    "model": model,
                    "host": h,
                    "port": 3551,
                    "status": status,
                    "charge": apc_raw.get("BCHARGE"),
                    "description": f"Active APC daemon on {h}:3551 ({status})",
                    "is_usb": False,
                }
            )

        # Check NUT port 3493
        nut_raw = _query_nut_socket(h, 3493, timeout=0.8)
        if nut_raw:
            model = nut_raw.get("MODEL", nut_raw.get("UPSNAME", "NUT UPS"))
            status = nut_raw.get("STATUS", "UNKNOWN")
            candidates.append(
                {
                    "type": "nut_client",
                    "mode": "nut_client",
                    "title": f"Network UPS Tools (NUT) @ {h}:3493",
                    "label": f"Network UPS Tools (NUT) @ {h}:3493",
                    "model": model,
                    "host": h,
                    "port": 3493,
                    "ups_name": nut_raw.get("UPSNAME", "ups"),
                    "status": status,
                    "charge": nut_raw.get("BCHARGE"),
                    "description": f"Active NUT daemon on {h}:3493 ({status})",
                    "is_usb": False,
                }
            )

    return candidates


def test_ups_connection(
    host: str = "127.0.0.1",
    port: int = 3551,
    mode: str = "auto",
    ups_name: str = "",
    username: str = "",
    password: str = "",
) -> dict[str, Any]:
    """Tests connection to a UPS daemon or Direct USB without modifying persistent configuration."""
    clean_mode = (mode or "auto").lower()

    if clean_mode in ("usb_hid", "usb"):
        raw = _query_direct_usb()
        if raw:
            if raw.get("PERMISSION_ERROR"):
                return {
                    "success": False,
                    "connected": False,
                    "error": raw.get("ERROR", no_permission_text("/dev/hidraw")),
                    "model": raw.get("MODEL", "USB UPS"),
                }
            bcharge_str = raw.get("BCHARGE", "")
            m = re.search(r"([0-9]+(?:\.[0-9]+)?)", bcharge_str)
            bcharge = float(m.group(1)) if m else None
            return {
                "success": True,
                "connected": True,
                "model": raw.get("MODEL", "USB HID UPS"),
                "status": raw.get("STATUS", "UNKNOWN"),
                "battery_charge_pct": bcharge,
                "raw_keys": list(raw.keys()),
            }
        return {
            "success": False,
            "connected": False,
            "error": "No USB UPS device detected on local USB bus. Ensure the USB data cable is securely connected to the host.",
        }

    clean_host = (host or "127.0.0.1").strip()
    try:
        ip = ipaddress.ip_address(clean_host)
        if ip.is_link_local:
            return {
                "success": False,
                "connected": False,
                "error": "Probing link-local or cloud metadata addresses is forbidden.",
            }
    except ValueError:
        if clean_host.lower() in ("metadata.google.internal",):
            return {
                "success": False,
                "connected": False,
                "error": "Probing link-local or cloud metadata addresses is forbidden.",
            }
        try:
            for info in socket.getaddrinfo(clean_host, None):
                if ipaddress.ip_address(info[4][0]).is_link_local:
                    return {
                        "success": False,
                        "connected": False,
                        "error": "Probing link-local or cloud metadata addresses is forbidden.",
                    }
        except Exception:
            ignored("backend.hardware.ups.test_ups_connection")

    try:
        clean_port = int(port or 3551)
    except (ValueError, TypeError):
        clean_port = 3551
    if clean_port <= 0:
        clean_port = 3493 if clean_mode in ("nut_client", "nut") else 3551

    raw: dict[str, str] = {}

    if clean_mode in ("nut_client", "nut") or clean_port == 3493:
        raw = _query_nut_socket(
            clean_host, clean_port, timeout=2.0, ups_name=ups_name, username=username, password=password
        )
        if not raw and clean_host in ("127.0.0.1", "localhost"):
            gw = _get_docker_gateway()
            if gw and gw != clean_host:
                raw = _query_nut_socket(
                    gw, clean_port, timeout=2.0, ups_name=ups_name, username=username, password=password
                )
    else:
        raw = _query_apcupsd_socket(clean_host, clean_port, timeout=2.0)
        if not raw and clean_host in ("127.0.0.1", "localhost"):
            gw = _get_docker_gateway()
            if gw and gw != clean_host:
                raw = _query_apcupsd_socket(gw, clean_port, timeout=2.0)
        if not raw and clean_port == 3551:
            raw = _query_apcaccess_cli()

    if raw and not ups_state.is_reading(raw):
        return {
            "success": False,
            "connected": False,
            "error": f"The UPS service at {clean_host}:{clean_port} answered, but gave no status for this UPS. "
            "Check the UPS name and the sign-in.",
        }
    if raw:
        bcharge_str = raw.get("BCHARGE", "")
        m = re.search(r"([0-9]+(?:\.[0-9]+)?)", bcharge_str)
        bcharge = float(m.group(1)) if m else None
        return {
            "success": True,
            "connected": True,
            "model": raw.get("MODEL", raw.get("UPSNAME", "Generic UPS")),
            "status": raw.get("STATUS", "UNKNOWN"),
            "battery_charge_pct": bcharge,
            "raw_keys": list(raw.keys()),
        }
    return {
        "success": False,
        "connected": False,
        "error": f"Unable to reach UPS daemon at {clean_host}:{clean_port}. Ensure service is running and accessible.",
    }


class SelfTestNotSent(Exception):
    """No connection could send the battery test (SET-15, Power B3)."""


def run_ups_self_test() -> dict[str, Any]:
    """Issues battery diagnostics self-test command to the configured UPS and logs event. Raises
    SelfTestNotSent when nothing accepted it: it answered "done" and wrote a history row for a test
    that was never sent (SET-15, Power B3). The result is not read back, so an accepted test is "sent"."""
    cfg = load_ups_config()
    host = cfg.get("host", "127.0.0.1")
    port = cfg.get("port", 3551)
    mode = cfg.get("mode", "auto")
    ups_name = cfg.get("ups_name", "ups")

    test_executed = False
    result_msg = "Diagnostic self-test initiated."

    # 1. Attempt NUT socket instant command
    if mode in ("nut_client", "nut") or port == 3493:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(2.5)
                s.connect((host, port))
                if cfg.get("username"):
                    s.sendall(f"USERNAME {cfg['username']}\n".encode())
                    s.recv(1024)
                if cfg.get("password"):
                    s.sendall(f"PASSWORD {cfg['password']}\n".encode())
                    s.recv(1024)
                s.sendall(f"INSTCMD {ups_name} test.battery.start.quick\n".encode())
                resp = s.recv(1024).decode("utf-8", errors="replace")
                if "OK" in resp:
                    test_executed = True
                    result_msg = "NUT quick battery self-test accepted."
                else:
                    s.sendall(f"INSTCMD {ups_name} test.battery.start\n".encode())
                    resp2 = s.recv(1024).decode("utf-8", errors="replace")
                    if "OK" in resp2:
                        test_executed = True
                        result_msg = "NUT standard battery self-test accepted."
        except Exception as e:
            logger.debug(f"[UPS Self-Test] NUT socket self-test error: {e}")

    # 2. Attempt CLI upscmd fallback
    if not test_executed:
        for bin_path in ("/usr/bin/upscmd", "upscmd"):
            try:
                r = subprocess.run(
                    [
                        bin_path,
                        "-u",
                        cfg.get("username", "monuser"),
                        "-p",
                        cfg.get("password", ""),
                        f"{ups_name}@{host}",
                        "test.battery.start.quick",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=3.0,
                )
                if r.returncode == 0:
                    test_executed = True
                    result_msg = "Executed upscmd battery self-test."
                    break
            except Exception:
                continue

    if not test_executed:
        raise SelfTestNotSent(mode)

    # Record the self-test event in SQLite
    current_status = read_ups_status(force=True)
    curr_charge = current_status.get("battery_charge_pct")
    curr_volts = current_status.get("line_volts")
    curr_load = current_status.get("load_pct")

    log_ups_event(
        event_type="SELF_TEST",
        status="SENT",
        duration_sec=10.0,
        start_battery_pct=curr_charge,
        end_battery_pct=curr_charge,
        min_line_volts=curr_volts,
        max_load_pct=curr_load,
        action_taken=result_msg,
        details=f"Target: {host}:{port} ({mode})",
    )

    return {
        "success": True,
        "message": result_msg,
        "text": {"msg_key": "upx.selftest_accepted", "params": {}},
        "battery_charge_pct": curr_charge,
        "status": current_status.get("status", ""),
    }


def _no_reading(cfg: dict[str, Any], ups_mode: str, unreadable: bool) -> dict[str, Any]:
    """The status when no UPS gave a reading: none found, one that answered without a status, or
    one that is set up and does not answer (its cable is out, its server is down)."""
    return {
        "available": False,
        "unreadable": unreadable,
        "unreachable": not unreadable and _ups_expected(cfg),
        "status": "Not readable" if unreadable else "Not Configured / Offline",
        "model": "N/A",
        "battery_charge_pct": None,
        "time_left_min": None,
        "load_pct": None,
        "line_volts": None,
        "battery_volts": None,
        "power_watts": None,
        "power_watts_estimated": False,
        "battery_state": ups_state.UNKNOWN,
        "battery_temp_c": None,
        "line_freq_hz": None,
        "protocol": "offline",
        "mode": ups_mode,
        "active_policy": cfg.get("shutdown_policy", "runtime_left"),
        "failsafe_active": False,
    }


def _disabled_ups_status(cfg: dict[str, Any]) -> dict[str, Any]:
    return {
        "available": False,
        "status": "Disabled",
        "model": "Disabled in Settings",
        "battery_charge_pct": None,
        "time_left_min": None,
        "load_pct": None,
        "line_volts": None,
        "battery_volts": None,
        "power_watts": None,
        "power_watts_estimated": False,
        "battery_state": ups_state.UNKNOWN,
        "protocol": "disabled",
        "mode": cfg.get("mode", "auto"),
        "active_policy": cfg.get("shutdown_policy", "runtime_left"),
    }


def _permission_ups_status(
    raw: dict[str, Any], protocol: str | None, cfg: dict[str, Any], ups_mode: str
) -> dict[str, Any]:
    return {
        "available": True,
        "status": "Permission Required",
        "model": raw.get("MODEL", "USB UPS"),
        "battery_charge_pct": None,
        "time_left_min": None,
        "load_pct": None,
        "line_volts": None,
        "output_volts": None,
        "output_amps": None,
        "battery_volts": None,
        "power_watts": None,
        "power_watts_estimated": False,
        "battery_state": ups_state.UNKNOWN,
        "battery_temp_c": None,
        "line_freq_hz": None,
        "protocol": protocol or "direct_usb",
        "mode": ups_mode,
        "on_battery": False,
        "permission_error": True,
        "permission_detail": raw.get("ERROR"),
        "active_policy": cfg.get("shutdown_policy", "runtime_left"),
        "failsafe_active": False,
    }


def _query_socket_with_gateway(query_fn: Any, ups_host: str, port: int, **kw: Any) -> dict[str, Any]:
    """Queries a UPS socket on `ups_host`, falling back to the Docker host gateway for localhost."""
    raw = query_fn(ups_host, port, **kw)
    if raw or ups_host not in ("127.0.0.1", "localhost"):
        return raw
    gw = _get_docker_gateway()
    return query_fn(gw, port, **kw) if gw and gw != ups_host else {}


def _probe_ups_source(
    ups_mode: str, ups_host: str, ups_port: int, ups_name: str, ups_user: str, ups_pass: str
) -> tuple[str | None, dict[str, Any]]:
    """Probes the configured UPS protocol (or auto-probes USB, apcupsd, NUT, and CLIs)."""
    if ups_mode in ("usb_hid", "usb"):
        raw = _query_direct_usb()
        return (raw.get("PROTOCOL", "direct_usb_hid"), raw) if raw else (None, {})

    if ups_mode in ("nut_client", "nut") or (ups_mode != "auto" and ups_port == 3493):
        raw = _query_socket_with_gateway(
            _query_nut_socket,
            ups_host,
            ups_port if ups_port > 0 else 3493,
            ups_name=ups_name,
            username=ups_user,
            password=ups_pass,
        )
        if raw:
            return "nut_socket", raw
        raw = _query_nut_cli(ups_name)
        return ("upsc_cli", raw) if raw else (None, {})

    if ups_mode in ("apcupsd_client", "apcupsd") or (ups_mode != "auto" and ups_port == 3551):
        raw = _query_socket_with_gateway(_query_apcupsd_socket, ups_host, ups_port if ups_port > 0 else 3551)
        if raw:
            return "apcupsd_socket", raw
        raw = _query_apcaccess_cli()
        return ("apcaccess_cli", raw) if raw else (None, {})

    # Auto mode: direct USB first, then apcupsd, NUT, and CLI fallbacks
    raw = _query_direct_usb()
    if raw:
        return (None if raw.get("PERMISSION_ERROR") else raw.get("PROTOCOL", "direct_usb_hid")), raw
    raw = _query_socket_with_gateway(_query_apcupsd_socket, ups_host, ups_port if ups_port > 0 else 3551)
    if raw:
        return "apcupsd_socket", raw
    target_nut_port = ups_port if (ups_port > 0 and ups_port != 3551) else 3493
    raw = _query_socket_with_gateway(_query_nut_socket, ups_host, target_nut_port, ups_name=ups_name)
    if raw:
        return "nut_socket", raw
    raw = _query_apcaccess_cli()
    if raw:
        return "apcaccess_cli", raw
    raw = _query_nut_cli(ups_name)
    return ("upsc_cli", raw) if raw else (None, {})


def _extract_ups_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    m = re.search(r"([0-9]+(?:\.[0-9]+)?)", str(val))
    return float(m.group(1)) if m else None


def _format_ups_reading(
    raw: dict[str, Any], protocol: str | None, cfg: dict[str, Any], ups_mode: str
) -> dict[str, Any]:
    """Converts a raw UPS key/value dict into the enriched telemetry structure."""
    charge_pct = _extract_ups_float(raw.get("BCHARGE"))
    time_left = _extract_ups_float(raw.get("TIMELEFT"))
    load_pct = _extract_ups_float(raw.get("LOADPCT"))
    line_v = _extract_ups_float(raw.get("LINEV"))
    batt_v = _extract_ups_float(raw.get("BATTV"))
    batt_temp = _extract_ups_float(raw.get("ITEMP"))
    line_freq = _extract_ups_float(raw.get("LINEFREQ"))
    out_v = _extract_ups_float(raw.get("OUTV") or raw.get("OUTPUTV"))
    out_curr = _extract_ups_float(raw.get("OUTCURR") or raw.get("OUTPUT_A"))
    # VA and battery current cannot tell us the real AC output power.
    direct_power = _extract_ups_float(raw.get("REALPOWER"))
    model_str = (raw.get("MODEL") or "").lower()
    dc_match = re.fullmatch(r"(?:wallecube )?smart ups w(180|150|120)", model_str.strip())
    dc_model = int(dc_match[1]) if dc_match else None
    nom_power = _extract_ups_float(raw.get("NOMPOWER"))
    if nom_power is None and cfg.get("nominal_power_watts"):
        nom_power = _extract_ups_float(cfg.get("nominal_power_watts"))
    if nom_power is None and dc_model:
        nom_power = float(dc_model)

    power_watts = None
    if direct_power is not None and direct_power >= 0:
        power_watts = round(direct_power, 1)
    elif dc_model and out_curr is not None:
        # The supported DC mini-UPS family also reports the load as V × A.
        dc_volts = out_v if out_v is not None else batt_v
        if dc_volts is not None and 0 < dc_volts <= 60 and out_curr >= 0:
            power_watts = round(dc_volts * out_curr, 1)

    if load_pct is not None and power_watts is None and nom_power and nom_power > 0:
        power_watts = round((load_pct / 100.0) * nom_power, 1)
    elif load_pct is None and power_watts is not None and nom_power and nom_power > 0:
        load_pct = round(max(0.0, min(150.0, (power_watts / nom_power) * 100.0)), 1)
    elif load_pct is not None:
        load_pct = round(max(0.0, min(150.0, load_pct)), 1)

    status_str = str(raw.get("STATUS") or "").strip().upper()
    cable_str = str(raw.get("CABLE", "")).lower()
    driver_str = str(raw.get("DRIVER", "")).lower()
    proto_str = str(protocol or "").lower()
    is_usb = (
        "usb" in cable_str
        or "usb" in driver_str
        or "hid" in driver_str
        or "usb" in proto_str
        or "hid" in proto_str
        or ups_mode == "usb_hid"
    )

    return {
        "available": True,
        "status": status_str,
        "model": raw.get("MODEL", raw.get("UPSNAME", "Generic UPS")),
        "battery_charge_pct": charge_pct,
        "time_left_min": time_left,
        "load_pct": load_pct,
        "line_volts": line_v,
        "output_volts": out_v,
        "output_amps": out_curr,
        "battery_volts": batt_v,
        "battery_temp_c": batt_temp,
        "line_freq_hz": line_freq,
        "nominal_power_watts": nom_power,
        "power_watts": power_watts,
        "power_watts_estimated": power_watts is not None and direct_power is None,
        "battery_state": ups_state.battery_state(status_str, raw.get("CHARGER")),
        "protocol": protocol or "unknown",
        "is_usb": is_usb,
        "cable": raw.get("CABLE"),
        "driver": raw.get("DRIVER"),
        "mode": ups_mode,
        "on_battery": ups_state.power_state(status_str) == ups_state.ON_BATTERY,
        "power_state": ups_state.power_state(status_str),
        "battery_low": ups_state.battery_low(status_str),
        "active_policy": cfg.get("shutdown_policy", "runtime_left"),
        "policy_threshold_batt": cfg.get("battery_threshold_pct", 20),
        "policy_threshold_runtime": cfg.get("runtime_threshold_min", 5),
        "policy_threshold_timer": cfg.get("shutdown_timer_sec", 300),
    }


def last_reading() -> dict[str, Any]:
    """What the last read of the UPS said ({} before the first); nothing is asked."""
    return _CACHED_UPS


def read_ups_status(force: bool = False, reprobe: bool = False) -> dict[str, Any]:
    """Reads enriched real-time UPS telemetry across configured protocols. With no UPS set up and
    none found, it looks again only on the back-off schedule (PERF-19); `reprobe` (the Power pane)
    looks at the usual 10 s pace, `force` at once."""
    global _CACHED_UPS, _LAST_UPS_POLL
    now = time.time()
    if not force and _CACHED_UPS and (now - _LAST_UPS_POLL) < _UPS_CACHE_TTL:
        return _CACHED_UPS
    if (
        not force
        and not reprobe
        and _CACHED_UPS.get("protocol") == "offline"
        and now < _NOTHING_FOUND["until"]
        and _usb_devices() == _NOTHING_FOUND["usb"]
    ):
        return _CACHED_UPS

    cfg = load_ups_config()
    if not cfg.get("enabled", True):
        _CACHED_UPS = _disabled_ups_status(cfg)
        _LAST_UPS_POLL = now
        return _CACHED_UPS

    raw_port = cfg.get("port")
    try:
        ups_port = int(raw_port) if raw_port is not None else 3551
    except (ValueError, TypeError):
        ups_port = 3551
    ups_mode = cfg.get("mode", "auto").lower()
    protocol, raw = _probe_ups_source(
        ups_mode,
        cfg.get("host", "127.0.0.1"),
        ups_port,
        cfg.get("ups_name", "ups"),
        cfg.get("username", ""),
        cfg.get("password", ""),
    )

    # what came back without a status is not a reading (SET-08): it was shown as "online, 100 %"
    unreadable = bool(raw) and not ups_state.is_reading(raw)
    if unreadable:
        logger.debug("[UPS] the UPS connection answered without a status: no reading")
        raw = {}

    if not raw:
        status_obj = _no_reading(cfg, ups_mode, unreadable)
        _CACHED_UPS = status_obj
        _LAST_UPS_POLL = now
        if _ups_set_up():
            _NOTHING_FOUND.update(until=0.0, step=0, usb=None)
        else:
            step = int(_NOTHING_FOUND["step"])
            delay = NOTHING_FOUND_BACKOFF_SECS[min(step, len(NOTHING_FOUND_BACKOFF_SECS) - 1)]
            _NOTHING_FOUND.update(until=now + delay, step=step + 1, usb=_usb_devices())
        return status_obj

    _NOTHING_FOUND.update(until=0.0, step=0, usb=None)
    _ANSWERED["ever"] = True
    status_obj = (
        _permission_ups_status(raw, protocol, cfg, ups_mode)
        if raw.get("PERMISSION_ERROR")
        else _format_ups_reading(raw, protocol, cfg, ups_mode)
    )
    _CACHED_UPS = status_obj
    _LAST_UPS_POLL = now
    return status_obj


def get_ups_diagnostic_telemetry() -> dict[str, Any]:
    """Audits local USB HID devices, cgroup permissions, report descriptors, and active daemon."""
    audit = {
        "active_status": read_ups_status(force=False),
        "config": mask_ups_config(load_ups_config()),
        "discovered_candidates": discover_ups_sources(),
        "hidraw_nodes": [],
        "cgroup_permission_ok": True,
    }
    # Check accessibility of /dev/hidraw* nodes
    candidate_nodes = sorted(list(set(glob.glob("/dev/hidraw*") + glob.glob("/host/dev/hidraw*"))))
    for h in candidate_nodes:
        try:
            fd = os.open(h, os.O_RDWR | os.O_NONBLOCK)
            os.close(fd)
            audit["hidraw_nodes"].append({"node": h, "accessible": True})
        except PermissionError:
            audit["hidraw_nodes"].append({"node": h, "accessible": False, "error": "PermissionDenied"})
            audit["cgroup_permission_ok"] = False
        except OSError as e:
            audit["hidraw_nodes"].append({"node": h, "accessible": False, "error": str(e)})

    return audit
