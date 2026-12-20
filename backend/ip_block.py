"""
IP block-list, auto-block threshold policy, and IP allowlist (M5 + Security Hub).

An address is blocked for a while when it keeps failing to sign in (web or WebDAV),
or at once when the ransomware guard sees an attack from it. Blocked addresses get
403 on the web app and WebDAV, and are listed under `hosts deny` in Kiboto's own
Samba config, and the WebDAV and SFTP ports refuse them (SEC-34). Loopback,
KIBOTO_TRUSTED_IPS, and user-configured allowlist CIDRs are never blocked,
so the admin can't lock themselves out of the console; nor is a container bridge's address,
which every visitor behind a tunnel app shares (OS9-SECURITY-7).
"""

import ipaddress
import json
import os
import threading
import time
from typing import Any

from backend import config
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, file_stamp

STORE = os.path.join(DATA_DIR, "ip_blocks.json")
POLICY_STORE = os.path.join(DATA_DIR, "ip_block_policy.json")
FAIL_WINDOW_S = 15 * 60
FAIL_LIMIT = 20
FAIL_BLOCK_S = 60 * 60
MAX_ALLOWLIST = 100
_MIN_FAIL_LIMIT = 3
_MAX_FAIL_LIMIT = 100
_MIN_WINDOW_MIN = 1
_MAX_WINDOW_MIN = 1440
_MIN_BLOCK_HOURS = 0.25
_MAX_BLOCK_HOURS = 8760.0
_MAX_NOTE_LEN = 120

_lock = threading.Lock()
_failures: dict[str, list[float]] = {}
_cache: dict[str, Any] = {"loaded": False, "blocks": {}, "mtime": None, "checked": 0.0}


class IpPolicyError(ValueError):
    """Static-coded validation error for IP block policy and allowlist operations."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


_policy_cache: dict[str, Any] = {"loaded": False, "policy": None, "mtime": None, "checked": 0.0}
RECHECK_S = 1.0  # the file is looked at at most this often on the request path (NPERF-3)


def _default_policy() -> dict[str, Any]:
    return {
        "auto_block_enabled": True,
        "fail_limit": FAIL_LIMIT,
        "fail_window_minutes": FAIL_WINDOW_S // 60,
        "block_hours": round(FAIL_BLOCK_S / 3600.0, 2),
        "allowlist": [],
    }


def _policy_path() -> str:
    default_path = os.path.join(DATA_DIR, "ip_block_policy.json")
    if default_path != POLICY_STORE:
        return POLICY_STORE
    return os.path.join(config.DATA_DIR, "ip_block_policy.json")


def _policy_mtime() -> tuple[int, int, int] | None:
    try:
        return file_stamp(_policy_path())
    except OSError:
        return None


def normalize_cidr(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        raise IpPolicyError("empty_cidr", "Enter an IP address or CIDR range.")
    try:
        net = ipaddress.ip_network(text, strict=False)
    except ValueError:
        raise IpPolicyError("invalid_cidr", "Not a valid IP address or CIDR range.") from None
    if net.prefixlen == 0:
        raise IpPolicyError("wildcard_cidr", "Wildcard networks (0.0.0.0/0 or ::/0) are not allowed.")
    return str(net)


_normalize_cidr = normalize_cidr


def _normalize_policy(raw: Any) -> dict[str, Any]:
    pol = _default_policy()
    if not isinstance(raw, dict):
        return pol
    pol["auto_block_enabled"] = bool(raw.get("auto_block_enabled", True))
    try:
        fl = int(raw.get("fail_limit", FAIL_LIMIT))
    except (TypeError, ValueError):
        fl = FAIL_LIMIT
    pol["fail_limit"] = max(_MIN_FAIL_LIMIT, min(_MAX_FAIL_LIMIT, fl))
    try:
        wm = int(raw.get("fail_window_minutes", FAIL_WINDOW_S // 60))
    except (TypeError, ValueError):
        wm = FAIL_WINDOW_S // 60
    pol["fail_window_minutes"] = max(_MIN_WINDOW_MIN, min(_MAX_WINDOW_MIN, wm))
    try:
        bh = float(raw.get("block_hours", FAIL_BLOCK_S / 3600.0))
    except (TypeError, ValueError):
        bh = FAIL_BLOCK_S / 3600.0
    pol["block_hours"] = round(max(_MIN_BLOCK_HOURS, min(_MAX_BLOCK_HOURS, bh)), 2)

    cleaned: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw.get("allowlist") or []:
        if isinstance(item, str):
            raw_cidr = item
            note = ""
            added_at = 0.0
            added_by = ""
        elif isinstance(item, dict):
            raw_cidr = str(item.get("cidr") or "")
            note = str(item.get("note") or "")[:_MAX_NOTE_LEN]
            try:
                added_at = float(item.get("added_at") or 0.0)
            except (TypeError, ValueError):
                added_at = 0.0
            added_by = str(item.get("added_by") or "")
        else:
            continue
        try:
            cidr = _normalize_cidr(raw_cidr)
        except ValueError:
            continue
        if cidr in seen or len(cleaned) >= MAX_ALLOWLIST:
            continue
        seen.add(cidr)
        cleaned.append({"cidr": cidr, "note": note, "added_at": added_at, "added_by": added_by})
    pol["allowlist"] = cleaned
    return pol


def _load_policy_locked() -> dict[str, Any]:
    now = time.monotonic()
    if _policy_cache["loaded"] and _policy_cache["policy"] is not None and now - _policy_cache["checked"] < RECHECK_S:
        return _policy_cache["policy"]
    _policy_cache["checked"] = now
    mtime = _policy_mtime()
    if not _policy_cache["loaded"] or mtime != _policy_cache["mtime"] or _policy_cache["policy"] is None:
        _policy_cache["mtime"] = mtime
        try:
            with open(_policy_path(), encoding="utf-8") as f:
                data = json.load(f)
            _policy_cache["policy"] = _normalize_policy(data)
        except (OSError, ValueError):
            _policy_cache["policy"] = _default_policy()
        _policy_cache["loaded"] = True
    return _policy_cache["policy"]


def _save_policy_locked(pol: dict[str, Any]) -> None:
    atomic_write_json(_policy_path(), pol, indent=2)
    _policy_cache["policy"] = pol
    _policy_cache["mtime"] = _policy_mtime()
    _policy_cache["checked"] = time.monotonic()
    _policy_cache["loaded"] = True


def get_policy() -> dict[str, Any]:
    with _lock:
        pol = _load_policy_locked()
        return {
            "auto_block_enabled": bool(pol["auto_block_enabled"]),
            "fail_limit": int(pol["fail_limit"]),
            "fail_window_minutes": int(pol["fail_window_minutes"]),
            "block_hours": float(pol["block_hours"]),
        }


def update_policy(
    *,
    auto_block_enabled: bool | None = None,
    fail_limit: int | None = None,
    fail_window_minutes: int | None = None,
    block_hours: float | None = None,
) -> dict[str, Any]:
    if fail_limit is not None and not (_MIN_FAIL_LIMIT <= int(fail_limit) <= _MAX_FAIL_LIMIT):
        raise IpPolicyError("invalid_fail_limit", "Failed attempts limit must be between 3 and 100.")
    if fail_window_minutes is not None and not (_MIN_WINDOW_MIN <= int(fail_window_minutes) <= _MAX_WINDOW_MIN):
        raise IpPolicyError("invalid_window", "Time window must be between 1 and 1440 minutes.")
    if block_hours is not None and not (_MIN_BLOCK_HOURS <= float(block_hours) <= _MAX_BLOCK_HOURS):
        raise IpPolicyError("invalid_block_hours", "Block duration must be between 0.25 and 8760 hours.")
    with _lock:
        pol = dict(_load_policy_locked())
        pol["allowlist"] = list(pol.get("allowlist") or [])
        if auto_block_enabled is not None:
            pol["auto_block_enabled"] = bool(auto_block_enabled)
        if fail_limit is not None:
            pol["fail_limit"] = int(fail_limit)
        if fail_window_minutes is not None:
            pol["fail_window_minutes"] = int(fail_window_minutes)
        if block_hours is not None:
            pol["block_hours"] = round(float(block_hours), 2)
        _save_policy_locked(pol)
        return {
            "auto_block_enabled": pol["auto_block_enabled"],
            "fail_limit": pol["fail_limit"],
            "fail_window_minutes": pol["fail_window_minutes"],
            "block_hours": pol["block_hours"],
        }


def list_allowlist() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen_env: set[str] = set()
    for entry in config.SETTINGS.trusted_ips:
        try:
            cidr = str(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            continue
        if cidr in seen_env:
            continue
        seen_env.add(cidr)
        out.append(
            {
                "cidr": cidr,
                "note": "KIBOTO_TRUSTED_IPS",
                "source": "env",
                "readonly": True,
                "added_at": None,
                "added_by": "",
            }
        )
    with _lock:
        pol = _load_policy_locked()
        for item in pol.get("allowlist") or []:
            out.append(
                {
                    "cidr": item["cidr"],
                    "note": item.get("note", ""),
                    "source": "user",
                    "readonly": False,
                    "added_at": item.get("added_at") or None,
                    "added_by": item.get("added_by", ""),
                }
            )
    return out


def add_allowlist(cidr: str, note: str = "", added_by: str = "") -> dict[str, Any]:
    norm = _normalize_cidr(cidr)
    clean_note = str(note or "").strip()[:_MAX_NOTE_LEN]
    now = time.time()
    with _lock:
        pol = dict(_load_policy_locked())
        items = [dict(x) for x in (pol.get("allowlist") or [])]
        for existing in items:
            if existing["cidr"] == norm:
                existing["note"] = clean_note or existing.get("note", "")
                pol["allowlist"] = items
                _save_policy_locked(pol)
                return {**existing, "source": "user", "readonly": False}
        if len(items) >= MAX_ALLOWLIST:
            raise IpPolicyError("allowlist_limit", "Allowlist limit reached (100 entries).")
        entry = {"cidr": norm, "note": clean_note, "added_at": now, "added_by": str(added_by or "")}
        items.append(entry)
        pol["allowlist"] = items
        _save_policy_locked(pol)
    return {**entry, "source": "user", "readonly": False}


def remove_allowlist(cidr: str) -> bool:
    norm = _normalize_cidr(cidr)
    with _lock:
        pol = dict(_load_policy_locked())
        items = list(pol.get("allowlist") or [])
        kept = [item for item in items if item["cidr"] != norm]
        if len(kept) == len(items):
            for entry in config.SETTINGS.trusted_ips:
                try:
                    env_cidr = str(ipaddress.ip_network(entry, strict=False))
                except ValueError:
                    continue
                if env_cidr == norm:
                    raise IpPolicyError(
                        "env_readonly",
                        "Environment trusted IP entries (KIBOTO_TRUSTED_IPS) cannot be removed here.",
                    )
            return False
        pol["allowlist"] = kept
        _save_policy_locked(pol)
    return True


def _trusted(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return True  # not an address we can block ("unknown", test clients)
    if addr.is_loopback:
        return True
    for entry in config.SETTINGS.trusted_ips:
        try:
            if addr in ipaddress.ip_network(entry, strict=False):
                return True
        except ValueError:
            continue
    with _lock:
        allowlist = list(_load_policy_locked().get("allowlist") or [])
    for item in allowlist:
        try:
            if addr in ipaddress.ip_network(item["cidr"], strict=False):
                return True
        except ValueError:
            continue
    return False


def _mtime() -> tuple[int, int, int] | None:
    """The store's stamp (time, size and file number: the time alone repeats on some kernels)."""
    try:
        return file_stamp(STORE)
    except OSError:
        return None


def _load() -> dict[str, dict[str, Any]]:
    """The block-list, read again when the file changed: the SFTP sidecar is another
    process and sees the web app's blocks this way (SEC-34)."""
    now = time.monotonic()
    if _cache["loaded"] and now - _cache["checked"] < RECHECK_S:
        return _cache["blocks"]
    _cache["checked"] = now
    mtime = _mtime()
    if not _cache["loaded"] or mtime != _cache["mtime"]:
        _cache["mtime"] = mtime
        try:
            with open(STORE, encoding="utf-8") as f:
                data = json.load(f)
            _cache["blocks"] = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            _cache["blocks"] = {}
        _cache["loaded"] = True
    return _cache["blocks"]


def _save(blocks: dict[str, dict[str, Any]]) -> None:
    now = time.time()
    for ip in [ip for ip, e in blocks.items() if e.get("until") and e["until"] < now]:
        del blocks[ip]  # expired blocks go with the next change, not on the request path
    try:
        atomic_write_json(STORE, blocks, indent=1)
        _cache["mtime"] = _mtime()
    except OSError:
        logger.warning("[IPBlock] Could not save the block-list", exc_info=True)


def _bridge(ip: str) -> bool:
    """A container bridge's address: behind a tunnel app every visitor has it (OS9-SECURITY-7)."""
    from backend import bridge_peers

    return bridge_peers.on_bridge(ip)


def block(ip: str, reason: str, seconds: int | None = FAIL_BLOCK_S) -> bool:
    """Blocks ip for `seconds` (None: until unblocked). Returns False for trusted addresses and
    container bridge addresses."""
    if not ip or _trusted(ip) or _bridge(ip):
        return False
    with _lock:
        blocks = _load()
        blocks[ip] = {"reason": reason[:200], "since": time.time(), "until": time.time() + seconds if seconds else None}
        _save(blocks)
    logger.warning("[IPBlock] Blocked %s: %s", ip, reason)
    try:
        from backend.state import add_event, event_text

        add_event(
            "warning", "Address blocked", f"Blocked {ip}: {reason}", event_text("ip_blocked", ip=ip, reason=reason)
        )
    except Exception:
        logger.debug("ip_block.block: event log unavailable", exc_info=True)
    _sync_samba()
    return True


def unblock(ip: str) -> bool:
    with _lock:
        blocks = _load()
        found = blocks.pop(ip, None) is not None
        if found:
            _save(blocks)
    if found:
        _sync_samba()
    return found


def is_blocked(ip: str) -> bool:
    """Whether ip is blocked now. Asked on every request, so it reads a cached copy and writes
    nothing: an expired block simply no longer counts, and is dropped at the next change."""
    if not ip:
        return False
    with _lock:
        entry = _load().get(ip)
    if not entry:
        return False
    return not (entry.get("until") and entry["until"] < time.time())


def list_blocks() -> list[dict[str, Any]]:
    now = time.time()
    with _lock:
        return [{"ip": ip, **e} for ip, e in sorted(_load().items()) if not e.get("until") or e["until"] > now]


APP_NETWORK_SECS = 600
_app_net: dict[str, Any] = {"at": -1e9, "net": ()}


def _app_networks() -> tuple[Any, ...]:
    """The subnets of the Docker networks Kiboto shares with apps it installs (its own network,
    and each app's own since NSEC-10), where the office suite relays its users' sign-ins; none on
    the default bridge or host networking. Cached."""
    now = time.monotonic()
    if now - _app_net["at"] < APP_NETWORK_SECS:
        return _app_net["net"]
    found = []
    try:
        from backend import docker_client, runtime

        ref = runtime.own_container_hostname()
        status, me = docker_client.request("GET", f"/containers/{ref}/json") if ref else (0, None)
        nets = ((me or {}).get("NetworkSettings") or {}).get("Networks") or {} if status == 200 else {}
        for name, info in nets.items():
            if name not in ("host", "bridge", "none") and info.get("IPAddress") and info.get("IPPrefixLen"):
                found.append(ipaddress.ip_network(f"{info['IPAddress']}/{info['IPPrefixLen']}", strict=False))
    except (OSError, ValueError, RuntimeError, docker_client.DockerUnavailable):
        logger.debug("ip_block: own network unknown", exc_info=True)
    _app_net.update(at=now, net=tuple(found))
    return _app_net["net"]


def _relay(ip: str) -> bool:
    """An app on Kiboto's own network checking a person's password for them: its address is
    shared by the whole family, so it isn't blocked; each account's own lockout still holds (NSEC-6)."""
    try:
        addr = ipaddress.ip_address(ip)
        return any(addr in net for net in _app_networks())
    except ValueError:
        return False


def record_auth_failure(ip: str, service: str = "web") -> bool:
    """Counts a failed sign-in; blocks the address after fail_limit in fail_window_minutes."""
    if not ip or _trusted(ip) or _relay(ip) or _bridge(ip):
        return False
    now = time.time()
    with _lock:
        pol = _load_policy_locked()
        if not pol.get("auto_block_enabled", True):
            return False
        window_s = int(pol["fail_window_minutes"]) * 60
        limit = int(pol["fail_limit"])
        block_s = max(60, int(round(float(pol["block_hours"]) * 3600)))
        hits = [t for t in _failures.get(ip, []) if now - t < window_s] + [now]
        _failures[ip] = hits
        if len(_failures) > 5000:
            for k in [k for k, v in _failures.items() if now - v[-1] > window_s]:
                _failures.pop(k, None)
    if len(hits) >= limit:
        _failures.pop(ip, None)
        reason = f"{len(hits)} failed {service} sign-ins in {window_s // 60} minutes"
        if block_s == FAIL_BLOCK_S:
            return block(ip, reason)
        return block(ip, reason, seconds=block_s)
    return False


_CHANGE_HOOKS: list[Any] = []


def on_block_change(hook: Any) -> None:
    """Register a callback invoked after the IP block list changes (e.g. Samba hosts deny sync)."""
    if hook not in _CHANGE_HOOKS:
        _CHANGE_HOOKS.append(hook)


def _sync_samba() -> None:
    for hook in list(_CHANGE_HOOKS):
        try:
            hook()
        except Exception:
            logger.debug("ip_block._sync_samba: hook failed", exc_info=True)


def _reset_for_tests() -> None:
    with _lock:
        _failures.clear()
        _cache.update(loaded=True, blocks={}, mtime=None, checked=0.0)  # nothing of the last test's file or clock
        _policy_cache.update(loaded=False, policy=None, mtime=None, checked=0.0)


if __name__ == "__main__":
    # docker exec kiboto python3 -m backend.services.ip_block --unblock 192.168.1.50
    import sys

    if len(sys.argv) == 3 and sys.argv[1] == "--unblock":
        print("unblocked" if unblock(sys.argv[2]) else "not blocked")
    else:
        for b in list_blocks():
            print(b["ip"], b.get("reason", ""))
