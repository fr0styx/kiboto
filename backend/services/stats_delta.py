"""
Live-stats delta encoder for the SSE stream.

Browsers merge every SSE message into the stats they already hold
(``state.setStats`` in frontend/src/state.js), so a tick only needs the
keys whose values changed since the previous tick.

Protocol versions:

- **v1** (legacy clients): top-level key diffing plus compact ``docker_tel``
  and ``events_new`` deltas.
- **v2** (``/api/stats/stream?v=2``): adds compact ``disks_tel`` keyed by
  device name, shallow field-level diffing for high-churn nested dicts
  (``cpu``, ``mem``, ``net``, ``fan_control``, ``gpu``, ``npu``, ``ups``,
  ``system``, ``docker_state``), and delta-only wire sanitization of
  high-churn unused/duplicate sub-keys (``system.uptime_sec``,
  ``net.rx_bytes_sec`` / ``net.tx_bytes_sec``, and ``docker_state.as_of``
  when nothing else in ``docker_state`` changed) without touching
  ``Z_STATE.cached_stats``.

Containers get special handling because the full list is large
(~650 bytes per container) while only a few numbers move each tick:

- ``docker`` (the full list) is sent only when a container's structure
  changes: one is added, removed, reordered, renamed, started/stopped,
  re-imaged, gets new ports, and so on. Rolling sparkline arrays
  (``cpu_history``, ``mem_history``) are excluded from the structural
  comparison so 6-second samples emit compact ``docker_tel`` instead of
  re-sending the full list; clients append to them locally.
- Otherwise ``docker_tel`` carries just the changed live fields per
  container id, e.g. ``{"abc123": {"cpu_pct": 2.5, "mem_used": 1048576}}``.

The event log gets the same treatment (SET-13): the list is up to 100 entries and changes one
entry at a time, so ``events_new`` carries only the entries that are new or whose count
changed, by id. The full ``events`` list is sent when entries went away (the log was cleared)
and with every keyframe.

A full tick (keyframe) is sent every ``KEYFRAME_SECS`` so a client can
never drift for long, and new subscribers always start from a full
snapshot (see ``StatsBroadcaster.subscribe``).
"""

import time
from collections.abc import Callable
from typing import Any

from backend.fast_json import dumps as fast_dumps

DOCKER_TEL_FIELDS = ("cpu_pct", "mem_used", "mem_limit", "mem_pct", "net_rx", "net_tx", "status")
DOCKER_HISTORY_FIELDS = ("cpu_history", "mem_history")
_DOCKER_NON_STRUCTURAL_FIELDS = frozenset((*DOCKER_TEL_FIELDS, *DOCKER_HISTORY_FIELDS))

DISK_TEL_FIELDS = (
    "temp",
    "active",
    "standby",
    "health",
    "io_active",
    "read_bytes_sec",
    "write_bytes_sec",
    "read_kbps",
    "write_kbps",
    "status",
)
_DISK_TEL_SET = frozenset(DISK_TEL_FIELDS)

NET_IFACE_TEL_FIELDS = (
    "rx",
    "tx",
    "rx_bytes",
    "tx_bytes",
    "rx_rate",
    "tx_rate",
    "rx_bytes_sec",
    "tx_bytes_sec",
)
_NET_IFACE_TEL_SET = frozenset(NET_IFACE_TEL_FIELDS)

NESTED_DIFF_KEYS = frozenset(("cpu", "mem", "net", "fan_control", "gpu", "npu", "ups", "system", "docker_state"))

# High-churn unused/duplicate keys omitted from v2 SSE deltas (Z_STATE.cached_stats stays intact
# for in-process readers like lcd_pil.py and /api/stats).
_V2_STRIP_NESTED: dict[str, frozenset[str]] = {
    "system": frozenset(("uptime_sec",)),
    "net": frozenset(("rx_bytes_sec", "tx_bytes_sec")),
}

KEYFRAME_SECS = 3600.0


def _docker_structure(docker: list[dict[str, Any]]) -> str:
    return fast_dumps([{k: v for k, v in c.items() if k not in _DOCKER_NON_STRUCTURAL_FIELDS} for c in docker])


def _docker_telemetry(docker: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for c in docker:
        cid = c.get("id")
        if cid:
            out[str(cid)] = {f: c.get(f) for f in DOCKER_TEL_FIELDS if f in c}
    return out


def _disks_structure(disks: list[dict[str, Any]]) -> str:
    return fast_dumps([{k: v for k, v in d.items() if k not in _DISK_TEL_SET} for d in disks])


def _disks_telemetry(disks: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for d in disks:
        if isinstance(d, dict):
            dev = d.get("dev")
            if dev:
                out[str(dev)] = {f: d.get(f) for f in DISK_TEL_FIELDS if f in d}
    return out


def _net_interfaces_parts(ifaces: Any) -> tuple[str, str, dict[str, dict[str, Any]]] | None:
    """Split net.interfaces (dict keyed by name, or list keyed by name/iface) into
    (kind, structural_json, live_telemetry_by_name), or None if unkeyed."""
    if isinstance(ifaces, dict) and all(isinstance(v, dict) for v in ifaces.values()):
        structure = fast_dumps(
            {k: {fk: fv for fk, fv in v.items() if fk not in _NET_IFACE_TEL_SET} for k, v in ifaces.items()}
        )
        tel = {str(k): {f: v[f] for f in NET_IFACE_TEL_FIELDS if f in v} for k, v in ifaces.items()}
        return "dict", structure, tel
    if isinstance(ifaces, list) and all(isinstance(item, dict) for item in ifaces):
        keys: list[str] = []
        seen: set[str] = set()
        for item in ifaces:
            key = item.get("name") or item.get("iface")
            if not key:
                return None
            skey = str(key)
            if skey in seen:
                return None
            seen.add(skey)
            keys.append(skey)
        structure = fast_dumps([{fk: fv for fk, fv in d.items() if fk not in _NET_IFACE_TEL_SET} for d in ifaces])
        tel = {skey: {f: d[f] for f in NET_IFACE_TEL_FIELDS if f in d} for skey, d in zip(keys, ifaces, strict=True)}
        return "list", structure, tel
    return None


class StatsDeltaEncoder:
    """Turns each full stats tick into the smallest message clients can merge."""

    def __init__(
        self,
        keyframe_secs: float = KEYFRAME_SECS,
        clock: Callable[[], float] = time.monotonic,
        version: int = 2,
    ):
        self._keyframe_secs = keyframe_secs
        self._clock = clock
        self._version = 2 if version >= 2 else 1
        self.reset()

    def reset(self) -> None:
        self._last: dict[str, str] = {}
        self._last_nested: dict[str, dict[str, str]] = {}
        self._last_docker_structure: str | None = None
        self._last_docker_tel: dict[str, dict[str, Any]] = {}
        self._last_disks_structure: str | None = None
        self._last_disks_tel: dict[str, dict[str, Any]] = {}
        self._last_net_ifaces_kind: str | None = None
        self._last_net_ifaces_structure: str | None = None
        self._last_net_ifaces_tel: dict[str, dict[str, Any]] = {}
        self._last_events: dict[Any, str] = {}
        self._last_keyframe: float | None = None

    def encode(self, data: dict[str, Any]) -> dict[str, Any]:
        now = self._clock()
        keyframe = self._last_keyframe is None or (now - self._last_keyframe) >= self._keyframe_secs
        v2 = self._version >= 2

        out: dict[str, Any] = {}
        for key, value in data.items():
            if key in ("docker", "events"):
                continue
            if v2 and key == "disks" and isinstance(value, list):
                continue
            if v2 and key in NESTED_DIFF_KEYS and isinstance(value, dict):
                self._encode_nested(key, value, keyframe, out)
                continue
            if v2 and key in NESTED_DIFF_KEYS:
                self._last_nested.pop(key, None)
                if key == "net":
                    self._last_net_ifaces_kind = None
                    self._last_net_ifaces_structure = None
                    self._last_net_ifaces_tel = {}
            ser = fast_dumps(value)
            if keyframe or self._last.get(key) != ser:
                out[key] = value
                self._last[key] = ser

        docker = data.get("docker")
        if isinstance(docker, list):
            self._encode_docker(docker, keyframe, out)

        if v2:
            disks = data.get("disks")
            if isinstance(disks, list):
                self._encode_disks(disks, keyframe, out)

        events = data.get("events")
        if isinstance(events, list):
            self._encode_events(events, keyframe, out)

        if keyframe:
            self._last_keyframe = now
        return out

    def _encode_nested(self, key: str, value: dict[str, Any], keyframe: bool, out: dict[str, Any]) -> None:
        self._last.pop(key, None)
        if key == "net":
            self._encode_net(value, keyframe, out)
            return
        strip = _V2_STRIP_NESTED.get(key, frozenset())
        if keyframe or key not in self._last_nested:
            out[key] = value
            self._last_nested[key] = {sk: fast_dumps(sv) for sk, sv in value.items() if sk not in strip}
            return

        prev = self._last_nested[key]
        if key == "docker_state":
            self._encode_docker_state(value, prev, out)
            return

        changed: dict[str, Any] = {}
        new_prev: dict[str, str] = {}
        for sk, sv in value.items():
            if sk in strip:
                continue
            s_sv = fast_dumps(sv)
            new_prev[sk] = s_sv
            if sk not in prev or prev[sk] != s_sv:
                changed[sk] = sv
        for sk in prev:
            if sk not in strip and sk not in value:
                changed[sk] = None
        self._last_nested[key] = new_prev
        if changed:
            out[key] = changed

    def _encode_net(self, value: dict[str, Any], keyframe: bool, out: dict[str, Any]) -> None:
        """Diff top-level net fields and emit compact net.interfaces_tel when only live counters move."""
        strip = _V2_STRIP_NESTED["net"]
        has_ifaces = "interfaces" in value
        parts = _net_interfaces_parts(value["interfaces"]) if has_ifaces else None

        if keyframe or "net" not in self._last_nested:
            out["net"] = value
            self._last_nested["net"] = {
                sk: fast_dumps(sv)
                for sk, sv in value.items()
                if sk not in strip and (sk != "interfaces" or parts is None)
            }
            if parts is not None:
                self._last_net_ifaces_kind, self._last_net_ifaces_structure, self._last_net_ifaces_tel = parts
            else:
                self._last_net_ifaces_kind = None
                self._last_net_ifaces_structure = None
                self._last_net_ifaces_tel = {}
            return

        prev = self._last_nested["net"]
        changed: dict[str, Any] = {}
        new_prev: dict[str, str] = {}
        for sk, sv in value.items():
            if sk in strip or sk == "interfaces":
                continue
            s_sv = fast_dumps(sv)
            new_prev[sk] = s_sv
            if sk not in prev or prev[sk] != s_sv:
                changed[sk] = sv
        for sk in prev:
            if sk not in strip and sk != "interfaces" and sk not in value:
                changed[sk] = None

        if not has_ifaces:
            if "interfaces" in prev or self._last_net_ifaces_kind is not None:
                changed["interfaces"] = None
            self._last_net_ifaces_kind = None
            self._last_net_ifaces_structure = None
            self._last_net_ifaces_tel = {}
        elif parts is None:
            s_if = fast_dumps(value["interfaces"])
            new_prev["interfaces"] = s_if
            if "interfaces" not in prev or prev["interfaces"] != s_if or self._last_net_ifaces_kind is not None:
                changed["interfaces"] = value["interfaces"]
            self._last_net_ifaces_kind = None
            self._last_net_ifaces_structure = None
            self._last_net_ifaces_tel = {}
        else:
            kind, structure, tel = parts
            if kind != self._last_net_ifaces_kind or structure != self._last_net_ifaces_structure:
                changed["interfaces"] = value["interfaces"]
                self._last_net_ifaces_kind = kind
                self._last_net_ifaces_structure = structure
                self._last_net_ifaces_tel = tel
            else:
                iface_delta: dict[str, dict[str, Any]] = {}
                for iname, fields in tel.items():
                    prev_fields = self._last_net_ifaces_tel.get(iname, {})
                    diff = {f: v for f, v in fields.items() if f not in prev_fields or prev_fields[f] != v}
                    for f in prev_fields:
                        if f not in fields:
                            diff[f] = None
                    if diff:
                        iface_delta[iname] = diff
                if iface_delta:
                    changed["interfaces_tel"] = iface_delta
                self._last_net_ifaces_tel = tel

        self._last_nested["net"] = new_prev
        if changed:
            out["net"] = changed

    def _encode_docker_state(self, value: dict[str, Any], prev: dict[str, str], out: dict[str, Any]) -> None:
        """Suppress pure `as_of` timestamp ticks when no other docker_state field changed."""
        changed: dict[str, Any] = {}
        for sk, sv in value.items():
            if sk == "as_of":
                continue
            s_sv = fast_dumps(sv)
            if sk not in prev or prev[sk] != s_sv:
                changed[sk] = sv
        for sk in prev:
            if sk != "as_of" and sk not in value:
                changed[sk] = None
        if not changed:
            return
        if "as_of" in value:
            s_as_of = fast_dumps(value["as_of"])
            if "as_of" not in prev or prev["as_of"] != s_as_of:
                changed["as_of"] = value["as_of"]
        elif "as_of" in prev:
            changed["as_of"] = None
        self._last_nested["docker_state"] = {sk: fast_dumps(sv) for sk, sv in value.items()}
        out["docker_state"] = changed

    def _encode_docker(self, docker: list[dict[str, Any]], keyframe: bool, out: dict[str, Any]) -> None:
        structure = _docker_structure(docker)
        tel = _docker_telemetry(docker)
        if keyframe or structure != self._last_docker_structure:
            out["docker"] = docker
            self._last_docker_structure = structure
        else:
            delta: dict[str, dict[str, Any]] = {}
            for cid, fields in tel.items():
                prev = self._last_docker_tel.get(cid, {})
                changed = {f: v for f, v in fields.items() if f not in prev or prev[f] != v}
                if changed:
                    delta[cid] = changed
            if delta:
                out["docker_tel"] = delta
        self._last_docker_tel = tel

    def _encode_disks(self, disks: list[Any], keyframe: bool, out: dict[str, Any]) -> None:
        tel = _disks_telemetry(disks)
        all_keyed = len(tel) == len(disks) and all(isinstance(d, dict) and d.get("dev") for d in disks)
        if not all_keyed:
            whole = fast_dumps(disks)
            if keyframe or whole != self._last.get("disks"):
                out["disks"] = disks
                self._last["disks"] = whole
            self._last_disks_structure = None
            self._last_disks_tel = {}
            return

        self._last.pop("disks", None)
        structure = _disks_structure(disks)
        if keyframe or structure != self._last_disks_structure:
            out["disks"] = disks
            self._last_disks_structure = structure
        else:
            delta: dict[str, dict[str, Any]] = {}
            for dev, fields in tel.items():
                prev = self._last_disks_tel.get(dev, {})
                changed = {f: v for f, v in fields.items() if f not in prev or prev[f] != v}
                for f in prev:
                    if f not in fields:
                        changed[f] = None
                if changed:
                    delta[dev] = changed
            if delta:
                out["disks_tel"] = delta
        self._last_disks_tel = tel

    def _encode_events(self, events: list[Any], keyframe: bool, out: dict[str, Any]) -> None:
        """`events` in full, or only what is new or changed as `events_new`."""
        whole = fast_dumps(events)
        ser = {e.get("id"): fast_dumps(e) for e in events if isinstance(e, dict)}
        by_id = None not in ser and len(ser) == len(events)  # entries without an id can only be sent whole
        last = self._last_events
        went_away = bool(last.keys() - ser.keys()) and len(events) < len(last)  # cleared, not pushed out
        if keyframe or ((not by_id or went_away) and whole != self._last.get("events")):
            out["events"] = events
        elif by_id and not went_away:
            changed = [e for e in events if last.get(e["id"]) != ser[e["id"]]]
            if changed:
                out["events_new"] = changed
        self._last_events = ser if by_id else {}
        self._last["events"] = whole
