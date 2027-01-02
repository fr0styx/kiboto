"""Records what Kiboto reads from an Unraid or TrueNAS box, scrubbed, as a compatibility fixture (B9).

    python scripts/compat_capture.py unraid [--emhttp /var/local/emhttp] [--out tests/compat/unraid]
    TRUENAS_API_KEY=... python scripts/compat_capture.py truenas --url https://truenas.local [--out tests/compat/truenas]

TrueNAS: the JSON-RPC or legacy REST answers Kiboto reads (TRUENAS_PATHS) go to tests/compat/truenas/<version>/*.json with
only the fields it uses, pools and datasets renamed (pool_1, pool_1/ds_1, …), shares and paths likewise,
and sizes made neutral.

Writes tests/compat/unraid/<version>/emhttp/{var,disks,shares}.ini. Only the keys Kiboto's parsers
read are kept (KEEP), and their values are made safe to publish:

- names that say whose box it is go: the host name becomes "tower", comments are dropped, share
  sections become share_1, share_2, … and user-named pools pool_1, … (disk1, parity, cache stay);
- serial numbers become stable fakes ("DISK-" and 8 hex digits of a hash, so the same disk keeps the
  same fake id across files);
- sizes, usage, temperatures and counters are replaced with neutral numbers that keep their relations
  (used + free = size, free <= size), so no figure from the real box is published.

The replay test (tests/test_b9_compat_recordings.py) runs Kiboto's Unraid parsers over every recording.
"""

from __future__ import annotations

import argparse
import configparser
import hashlib
import io
import json
import math
import os
import re
import sys
from pathlib import Path

FILES = ("var.ini", "disks.ini", "shares.ini")
KEEP = {
    "var.ini": {
        "version",
        "NAME",
        "SYS_MODEL",
        "mdState",
        "mdColor",
        "mdNumDisks",
        "mdNumDisabled",
        "mdNumInvalid",
        "mdNumMissing",
        "mdNumErased",
        "mdResync",
        "mdResyncAction",
        "mdResyncPos",
        "mdResyncSize",
        "mdResyncCorr",
        "sbSyncErrs",
        "sbSyncExit",
        "shareCachePool",
        "shareMoverActive",
        "fsState",
        "RemainFilesFromSecondary",
        "RemainFilesToSecondary",
        "TotalFilesFromSecondary",
        "TotalFilesToSecondary",
    },
    "disks.ini": {
        "name",
        "device",
        "id",
        "status",
        "type",
        "color",
        "temp",
        "size",
        "fsSize",
        "fsFree",
        "fsUsed",
        "fsType",
        "fsProfile",
        "fsState",
        "fsMountpoint",
        "numErrors",
        "numReads",
        "numWrites",
        "spundown",
        "rotational",
        "exportable",
        "nameOrig",
        "autotrim",
        "idx",
        "slots",
        "transport",
    },
    "shares.ini": {
        "name",
        "nameOrig",
        "comment",
        "allocator",
        "cachePool",
        "cachePool2",
        "useCache",
        "cow",
        "export",
        "exportNFS",
        "security",
        "free",
        "size",
        "used",
        "include",
        "exclude",
        "floor",
        "splitLevel",
    },
}
GENERIC_POOLS = re.compile(r"^(disk\d+|parity\d*|cache|flash|array)$")
SIZE_KEYS = {"size", "fsSize", "fsFree", "fsUsed", "free", "used"}
BLANK_KEYS = {"comment", "sharecomment"}
ZERO_KEYS = {
    "numErrors",
    "numReads",
    "numWrites",
    "mdResyncPos",
    "mdResyncCorr",
    "sbSyncErrs",
    "RemainFilesFromSecondary",
    "RemainFilesToSecondary",
    "TotalFilesFromSecondary",
    "TotalFilesToSecondary",
}
_INT_LIKE = re.compile(r"\s*[+-]?\d(?:_?\d)*\s*")


def _fake_id(value: str) -> str:
    return "DISK-" + hashlib.sha256(value.encode()).hexdigest()[:8].upper() if value else ""


def _is_ascii_digits(value: str) -> bool:
    return bool(value) and value.isascii() and value.isdigit()


def _is_uint64(value: str) -> bool:
    return _is_ascii_digits(value) and len(value.lstrip("0")) <= 20 and int(value.lstrip("0") or "0") < 1 << 64


def _valid_counter(value: str) -> bool:
    if not value:
        return True
    if _is_ascii_digits(value):
        return _is_uint64(value)
    return not value.isdigit() and not _INT_LIKE.fullmatch(value)


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
        return value[1:-1]
    return value


def _unquote_strict(value: str) -> str:
    unquoted = _unquote(value)
    if '"' in unquoted or unquoted.startswith("'") or unquoted.endswith("'"):
        raise ValueError("Invalid quote in emhttp data")
    return unquoted


def read_unraid(directory: Path) -> tuple[str, dict[str, configparser.RawConfigParser]]:
    """Validate the same emhttp snapshot for capture and offline qualification."""
    # var.ini is flat. Read the same physical assignments as the host, so a
    # section header or alternate delimiter cannot hide a parity counter.
    status: dict[str, str] = {}
    raw_status: dict[str, str] = {}
    with (directory / "var.ini").open(encoding="utf-8") as stream:
        for raw in stream:
            line = raw.strip()
            if not line or line.startswith(("#", ";")):
                continue
            key, eq, value = line.partition("=")
            key = key.strip()
            if not eq or not key or key in status or not raw.removesuffix("\n").isprintable():
                raise ValueError("Invalid emhttp assignment")
            raw_value = value.strip()
            status[key] = (
                _unquote(raw_value)
                if key not in KEEP["var.ini"] or key.lower() in BLANK_KEYS
                else _unquote_strict(raw_value)
            )
            raw_status[key] = raw_value
    version = status.get("version", "")
    if not re.fullmatch(r"[0-9][0-9A-Za-z.\-]{0,30}", version) or not status.get("mdState", "").strip():
        raise ValueError("Missing or invalid Unraid version or array state")
    for key in ("mdResyncPos", "mdResyncSize"):
        val = status.get(key, "")
        if val and not _is_uint64(val):
            raise ValueError("Invalid parity counter")
    for key in (ZERO_KEYS & KEEP["var.ini"]) - {"mdResyncPos"}:
        val = status.get(key, "")
        if val and not _valid_counter(val.removeprefix("-")):
            raise ValueError("Invalid emhttp counter")

    var = configparser.RawConfigParser()
    var.optionxform = str
    var.read_dict({"global": raw_status})
    records = {"var.ini": var}

    def rows(filename, field, counters):
        # Unlike var.ini these files must have real sections. The host parser reads key=value.
        data = configparser.RawConfigParser(delimiters=("=",))
        data.optionxform = str
        # Emhttp writes one assignment per line. Reject continuations in
        # any key and trailing header text before ConfigParser interprets it.
        with (directory / filename).open(encoding="utf-8") as stream:
            lines = stream.readlines()
        for line in lines:
            if not line.removesuffix("\n").isprintable():
                raise ValueError("Invalid control character in emhttp data")
            if not line.strip() or line.lstrip().startswith(("#", ";")):
                continue
            if line[0].isspace() or (line.startswith("[") and not re.fullmatch(r"\[[^\[\]]+\]", line.rstrip())):
                raise ValueError("Invalid emhttp line")
        data.read_file(lines)
        if data.defaults():
            raise ValueError("Unexpected defaults in an emhttp recording")
        found = {}
        for section in data.sections():
            # Match the host parser: whitespace inside quotes is significant.
            name = _unquote_strict(section)
            if not name.strip() or name in found:
                raise ValueError("Invalid or duplicate emhttp section")
            # The adapter converts digit-like counters with int(). Reject non-ASCII
            # digits, Python int() formatting and 64-bit overflows while keeping "*".
            for key, raw_value in data.items(section):
                if key.lower() in BLANK_KEYS or (key not in KEEP[filename] and key != field and key not in counters):
                    continue
                parsed = _unquote_strict(raw_value.strip())
                if key in counters and not _valid_counter(parsed):
                    raise ValueError("Invalid emhttp counter")
            found[name] = _unquote_strict(data.get(section, field, fallback="").strip())
        records[filename] = data
        return found

    # Empty disk slots are common. At least one disk must have a device.
    disk_counters = ("temp", "size", "numReads", "numWrites", "numErrors", "fsUsed", "fsFree", "fsSize")
    disks = rows("disks.ini", "device", disk_counters)
    if not any(device.strip() for device in disks.values()):
        raise ValueError("Missing disk device")
    shares = rows("shares.ini", "name", ("size", "free", "used", "floor"))
    if not shares or any(name != value for name, value in shares.items()):
        raise ValueError("Missing or inconsistent share name")
    return version, records


def _q(v: str) -> str:
    return f'"{v}"'


def _pool_name(value: str, names: dict[str, str]) -> str:
    if not value or GENERIC_POOLS.fullmatch(value):
        return value
    key = "pool:" + value
    if key not in names:
        names[key] = f"pool_{sum(k.startswith('pool:') for k in names) + 1}"
    return names[key]


def scrub(name: str, cp: configparser.RawConfigParser, names: dict[str, str]) -> str:
    """The file's text with only KEEP's keys, scrubbed (names maps real share/pool names to fakes)."""
    out = io.StringIO()
    # A mountpoint can refer to a pool whose section comes later in the file.
    sections = {}
    for section in cp.sections():
        label = _unquote(section)
        if name == "disks.ini":
            sections[section] = _pool_name(label, names)
        elif name == "shares.ini":
            sections[section] = names.setdefault(
                "share:" + label, f"share_{sum(k.startswith('share:') for k in names) + 1}"
            )
        else:
            sections[section] = label
    for section, sec in sections.items():
        if name != "var.ini":
            out.write(f'["{sec}"]\n')
        values = {k: _unquote(v.strip()) for k, v in cp.items(section) if k in KEEP[name]}
        values.update(_sizes(values))
        for key, value in values.items():
            if key == "NAME":
                value = "tower"
            elif key.lower() in BLANK_KEYS:
                value = ""
            elif key == "id":
                value = _fake_id(value)
            elif key in ("name", "nameOrig") and name == "shares.ini":
                value = names.get("share:" + value, sec)
            elif key in ("name", "nameOrig", "cachePool", "cachePool2", "shareCachePool"):
                value = _pool_name(value, names)
            elif key == "mdResyncSize" and _is_ascii_digits(value):
                value = "7814037064"  # the array's size: a neutral two-disk figure
            elif key == "temp" and _is_ascii_digits(value):
                value = "35"
            elif key in ZERO_KEYS and _is_ascii_digits(value.lstrip("-")):
                value = "0"
            elif key == "fsMountpoint" and value:
                value = "/mnt/" + _pool_name(os.path.basename(value.rstrip("/")), names)
            out.write(f"{key}={_q(value)}\n")
    return out.getvalue()


def _sizes(values: dict[str, str]) -> dict[str, str]:
    """Neutral sizes that keep their relations: a 4 TB disk, half used."""
    out = {}
    for key in SIZE_KEYS & values.keys():
        if not _is_ascii_digits(values[key]):
            continue
        out[key] = {
            "size": "3907018532",
            "fsSize": "3906988012",
            "fsUsed": "1953494006",
            "fsFree": "1953494006",
            "used": "1953494006",
            "free": "1953494006",
        }[key]
    return out


def capture_unraid(emhttp: str, out_root: str) -> str:
    try:
        version, cps = read_unraid(Path(emhttp))
    except (configparser.Error, OSError, ValueError):
        # Parser errors can include private input lines, names or paths.
        raise SystemExit("Missing or invalid Unraid emhttp data") from None
    folder = os.path.join(out_root, version, "emhttp")
    os.makedirs(folder, exist_ok=True)
    names: dict[str, str] = {}
    for f in ("disks.ini", "shares.ini", "var.ini"):  # pools first, so var.ini's cache pool maps the same
        with open(os.path.join(folder, f), "w", encoding="utf-8") as fh:
            fh.write(scrub(f, cps[f], names))
    return folder


TRUENAS_PATHS = {
    "pool.json": ("/pool", ("name", "status", "healthy", "size", "allocated", "free")),
    "pool_dataset.json": ("/pool/dataset?limit=500", ("id", "pool", "mountpoint", "type")),
    "sharing_smb.json": ("/sharing/smb", ("name", "path", "enabled")),
    "sharing_nfs.json": ("/sharing/nfs", ("path", "paths", "enabled")),
    "zfs_snapshot.json": ("/zfs/snapshot?limit=5000", ("name", "id", "dataset", "snapshot_name")),
}
NEUTRAL = {"size": 3985729650688, "allocated": 1992864825344, "free": 1992864825344}


class _Names:
    """Real pool/dataset/share names to stable fakes: tank/media/films -> pool_1/ds_1/ds_2."""

    def __init__(self):
        self.map: dict[str, str] = {}

    def part(self, kind: str, real: str) -> str:
        key = f"{kind}:{real}"
        if key not in self.map:
            self.map[key] = f"{kind}_{sum(k.startswith(kind + ':') for k in self.map) + 1}"
        return self.map[key]

    def dataset(self, real: str) -> str:
        bits = [b for b in str(real).split("/") if b]
        if not bits:
            return ""
        return "/".join([self.part("pool", bits[0])] + [self.part("ds", b) for b in bits[1:]])

    def path(self, real: str) -> str:
        real = str(real or "")
        return "/mnt/" + self.dataset(real[len("/mnt/") :]) if real.startswith("/mnt/") else ""


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _dataset(value):
    return (
        _text(value) and "@" not in value and all(part.strip() and part not in (".", "..") for part in value.split("/"))
    )


def _mount(value):
    return _text(value) and value.startswith("/mnt/") and _dataset(value[5:].rstrip("/"))


def _timestamp(value):
    if type(value) not in (str, int, float) or not re.fullmatch(r"[0-9]+(?:[.][0-9]+)?", str(value)):
        return False
    return 0 < float(value) < math.inf


POOL_STATES = ("ONLINE", "DEGRADED", "FAULTED", "OFFLINE", "UNAVAIL", "REMOVED", "SUSPENDED", "UNKNOWN")


def _valid_row(name, row):
    if name == "pool.json":
        return (
            _text(row.get("name"))
            and type(row.get("size")) is int
            and row["size"] > 0
            and all(type(row[k]) is int and row[k] >= 0 for k in ("allocated", "free") if k in row)
            and ("healthy" not in row or type(row["healthy"]) is bool)
            and ("status" not in row or row["status"] in POOL_STATES)
        )
    if name == "pool_dataset.json":
        return (
            row.get("type") in ("FILESYSTEM", "VOLUME")
            and _dataset(row.get("id"))
            and row.get("pool") == row["id"].split("/", 1)[0]
            and (row.get("mountpoint") is None or _mount(row["mountpoint"]))
        )
    if name == "zfs_snapshot.json":
        full = row.get("name") or row.get("id")
        for key in ("name", "id"):
            if key in row and (not _text(row[key]) or row[key] != full):
                return False
        if full:
            ds, _, snap = full.partition("@")
            if ds != row.get("dataset", ds) or snap != row.get("snapshot_name", snap):
                return False
        else:
            ds, snap = row.get("dataset"), row.get("snapshot_name")
        return _dataset(ds) and _text(snap) and "@" not in snap and "/" not in snap
    if "enabled" in row and type(row["enabled"]) is not bool:
        return False
    if name == "sharing_smb.json":
        return _text(row.get("name")) and _mount(row.get("path"))
    paths = row.get("paths", [])
    return (
        isinstance(paths, list)
        and all(_mount(p) for p in paths)
        and (_mount(row["path"]) if "path" in row else bool(paths))
    )


def validate_truenas(name: str, rows: list) -> None:
    """Check originals before anonymization can turn missing data into plausible values."""
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"Need representative data for {name}")
    for row in rows:
        if not isinstance(row, dict) or not _valid_row(name, row):
            raise ValueError(f"Invalid record for {name}")
        if name == "zfs_snapshot.json":
            props = row.get("properties")
            creation = props.get("creation") if isinstance(props, dict) else None
            if not isinstance(creation, dict) or not _timestamp(creation.get("rawvalue", creation.get("value"))):
                raise ValueError("Need a numeric snapshot creation property")
    if name == "pool_dataset.json" and not any(r["type"] == "FILESYSTEM" for r in rows):
        raise ValueError("Need a filesystem dataset")


def scrub_truenas(name: str, rows: list, names: _Names) -> list:
    try:
        validate_truenas(name, rows)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    keep = TRUENAS_PATHS[name][1]
    out = []
    for row in rows:
        r = {k: row[k] for k in keep if k in row}
        for k in ("size", "allocated", "free"):
            if k in r:
                r[k] = NEUTRAL[k]
        if "name" in r and name == "pool.json":
            r["name"] = names.part("pool", r["name"])
        if "pool" in r:
            r["pool"] = names.part("pool", r["pool"])
        if "id" in r and name == "pool_dataset.json":
            r["id"] = names.dataset(r["id"])
        if r.get("mountpoint") is not None:
            r["mountpoint"] = names.path(r["mountpoint"])
        if name == "sharing_smb.json" and "name" in r:
            r["name"] = names.part("share", r["name"])
        if "path" in r:
            r["path"] = names.path(r["path"])
        if "paths" in r:
            r["paths"] = [names.path(x) for x in r["paths"] or []]
        if name == "zfs_snapshot.json":
            for field in ("name", "id"):
                if r.get(field):
                    ds, sep, snap = str(r[field]).partition("@")
                    r[field] = names.dataset(ds) + (sep + names.part("snap", snap) if sep and snap else "")
            if r.get("dataset"):
                r["dataset"] = names.dataset(r["dataset"])
            if r.get("snapshot_name"):
                r["snapshot_name"] = names.part("snap", r["snapshot_name"])
            # Keep the actual creation field and numeric type, never an identifying timestamp.
            creation = (row.get("properties") or {}).get("creation") or {}
            prop = {}
            for field in ("rawvalue", "value"):
                raw = creation.get(field)
                if _timestamp(raw):
                    prop[field] = type(raw)(1700000000)
            r["properties"] = {"creation": prop}
        out.append(r)
    return out


RPC = {
    "/system/info": ("system.info", []),
    "/pool": ("pool.query", []),
    "/pool/dataset?limit=500": ("pool.dataset.query", [[], {"limit": 500}]),
    "/sharing/smb": ("sharing.smb.query", []),
    "/sharing/nfs": ("sharing.nfs.query", []),
    "/zfs/snapshot?limit=5000": ("pool.snapshot.query", [[], {"limit": 5000, "extra": {"properties": ["creation"]}}]),
}


def _rpc_rows(url, user, key):
    """Use the named user's API key once, only over a verified TLS connection."""
    from websockets.sync.client import connect

    with connect("wss://" + url.removeprefix("https://") + "/api/current", open_timeout=15) as ws:

        def call(i, method, params):
            ws.send(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}))
            reply = json.loads(ws.recv(timeout=30))
            if reply.get("id") != i or reply.get("error") or "result" not in reply:
                raise SystemExit(f"TrueNAS call failed: {method}")
            return reply["result"]

        login = call(1, "auth.login_ex", [{"mechanism": "API_KEY_PLAIN", "username": user, "api_key": key}])
        if not isinstance(login, dict) or login.get("response_type") != "SUCCESS":
            raise SystemExit("TrueNAS refused sign-in")
        return {path: call(i, method, params) for i, (path, (method, params)) in enumerate(RPC.items(), 2)}


def capture_truenas(url: str, key: str, out_root: str, get=None, *, legacy=False) -> str:
    from urllib.parse import urlsplit

    url = url.rstrip("/")
    parts = urlsplit(url)
    if (
        not url.startswith("https://")
        or not parts.hostname
        or parts.username
        or parts.path
        or parts.query
        or parts.fragment
    ):
        raise SystemExit("Use the HTTPS origin of the TrueNAS server")

    def fetch(path):
        import httpx

        r = httpx.get(f"{url}/api/v2.0{path}", headers={"Authorization": f"Bearer {key}"}, timeout=30)
        r.raise_for_status()
        return r.json()

    if get is None:
        if legacy:
            get = fetch
        else:
            user = os.environ.get("TRUENAS_USER")
            if not user:
                raise SystemExit("Set TRUENAS_USER for JSON-RPC or use --legacy-rest on older releases")
            get = _rpc_rows(url, user, key).__getitem__
    info = get("/system/info")
    if not isinstance(info, dict) or not _text(info.get("version")):
        raise SystemExit("Expected a stable TrueNAS release number")
    version = info["version"].removeprefix("TrueNAS-SCALE-").removeprefix("TrueNAS-")
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", version):
        raise SystemExit("Expected a stable TrueNAS release number")
    names = _Names()
    records = {"version.json": {"version": version}}
    for name, (path, _keep) in TRUENAS_PATHS.items():
        rows = get(path)
        records[name] = scrub_truenas(name, rows, names)
    folder = os.path.join(out_root, version)
    os.makedirs(folder, exist_ok=False)
    for name, data in records.items():
        with open(os.path.join(folder, name), "x", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1)
            fh.write("\n")
    return folder


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Record what Kiboto reads from Unraid, scrubbed (B9)")
    sub = ap.add_subparsers(dest="platform", required=True)
    u = sub.add_parser("unraid")
    u.add_argument("--emhttp", default="/var/local/emhttp")
    u.add_argument("--out", default="tests/compat/unraid")
    t = sub.add_parser("truenas")
    t.add_argument("--url", required=True)
    t.add_argument("--legacy-rest", action="store_true")
    t.add_argument("--out", default="tests/compat/truenas")
    args = ap.parse_args(argv)
    if args.platform == "truenas":
        key = os.environ.get("TRUENAS_API_KEY", "")
        if not key:
            raise SystemExit("set TRUENAS_API_KEY")
        folder = capture_truenas(args.url, key, args.out, legacy=args.legacy_rest)
    else:
        folder = capture_unraid(args.emhttp, args.out)
    print(f"recorded {folder}; read it before committing")
    return 0


if __name__ == "__main__":
    sys.exit(main())
