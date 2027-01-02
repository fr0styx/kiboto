"""Which Unraid and TrueNAS release lines have no recording yet (B9, run nightly in CI).

    python scripts/compat_trains.py [--summary $GITHUB_STEP_SUMMARY]

A release line is major.minor (Unraid 7.3, TrueNAS 25.10). The newest stable lines come from
Unraid's release list (releases.unraid.net/json) and TrueNAS's release tags on GitHub; a line counts
as covered when tests/compat/<platform>/ has a usable recording for that version. Exits 1 when
either feed is empty or a current Unraid line lacks evidence. Use --require-truenas to also gate TrueNAS.
"""

from __future__ import annotations

import argparse
import configparser
import json
import os
import pathlib
import re
import sys
import tempfile
import urllib.request
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parent.parent / "tests" / "compat"
UNRAID_FEED = "https://releases.unraid.net/json"
TRUENAS_TAGS = "https://api.github.com/repos/truenas/middleware/tags?per_page=100"
NEWEST = 2  # release lines per platform that should have a recording


def _get(url: str) -> object:
    headers = {"User-Agent": "kiboto-compat-check", "Accept": "application/json"}
    token = os.environ.get("GITHUB_TOKEN", "")
    if token and url.startswith("https://api.github.com/"):
        # without it the runner shares GitHub's per-address limit: "403 rate limit exceeded" on 17 Nov
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310 (two fixed https addresses)
        return json.loads(r.read())


def line(version: str) -> str:
    m = re.match(r"(\d+)\.(\d+)", version)
    return f"{m.group(1)}.{m.group(2)}" if m else ""


def unraid_lines(feed: object) -> list[str]:
    """Newest first, stable releases only."""
    out: list[str] = []
    for r in feed if isinstance(feed, list) else []:
        v = str((r or {}).get("version") or "")
        if re.fullmatch(r"\d+\.\d+\.\d+", v) and line(v) not in out:
            out.append(line(v))
    return sorted(out, key=lambda s: [int(x) for x in s.split(".")], reverse=True)


def truenas_lines(tags: object) -> list[str]:
    out: list[str] = []
    for t in tags if isinstance(tags, list) else []:
        m = re.fullmatch(r"TS-(\d+\.\d+)(\.\d+)*", str((t or {}).get("name") or ""))
        if m and m.group(1) not in out:
            out.append(m.group(1))
    return sorted(out, key=lambda s: [int(x) for x in s.split(".")], reverse=True)


def replay_truenas(folder: pathlib.Path) -> list[dict]:
    """Exercise the production read paths offline and require useful parsed results."""
    from scripts.compat_capture import RPC, TRUENAS_PATHS, validate_truenas

    def read_record(name):
        path = folder / name
        if path.is_symlink() or not path.is_file():
            raise ValueError("Expected a regular recording file")
        return json.loads(path.read_text(encoding="utf-8"))

    if folder.is_symlink() or read_record("version.json") != {"version": folder.name}:
        raise ValueError("Recorded TrueNAS version differs from the release folder")

    rows = {}
    for filename, (path, _) in TRUENAS_PATHS.items():
        data = read_record(filename)
        validate_truenas(filename, data)
        rows[RPC[path][0]] = data

    def replay(method, params):
        if (method, params or []) not in RPC.values():
            raise ValueError("The recorded query differs from the production query")
        return rows[method]

    # Importing the client loads application settings. Never read the operator's settings
    # or create a key in the real data folder when running this command standalone.
    with (
        tempfile.TemporaryDirectory() as scratch,
        patch.dict(os.environ, {"TESTING": "1", "DATA_DIR": scratch, "STORAGE_POOL_PATH": scratch}, clear=True),
    ):
        from backend.hardware.pal import truenas_api as api

        with patch.object(api, "_get", side_effect=api._RestGone), patch.object(api, "_rpc", replay):
            pools = api.pools()
            datasets = api.datasets()
            shares = api.shares()
            snapshots = api.list_snapshots()

    def text(value):
        return isinstance(value, str) and bool(value.strip())

    if not pools or not all(text(p["name"]) and type(p["size"]) is int and p["size"] > 0 for p in pools):
        raise ValueError("Incomplete pool recording")
    if not datasets or not all(text(d["id"]) and text(d["pool"]) for d in datasets):
        raise ValueError("Incomplete filesystem recording")
    if {s["protocol"] for s in shares} != {"smb", "nfs"} or not all(
        text(s["name"]) and text(s["path"]) and s["path"].startswith("/mnt/") for s in shares
    ):
        raise ValueError("Incomplete share recording")
    if len(snapshots) != len(rows["pool.snapshot.query"]) or not all(
        text(s["dataset"]) and text(s["name"]) and s["created"] == 1700000000 for s in snapshots
    ):
        raise ValueError("Incomplete snapshot recording")
    return snapshots


def _unraid_evidence(directory: pathlib.Path) -> bool:
    """Check the sectioned emhttp files even when the nightly job has no app dependencies."""

    # var.ini is flat. Read the same physical assignments as the host, so a
    # section header or alternate delimiter cannot hide a parity counter.
    status = {}
    with (directory / "var.ini").open(encoding="utf-8") as stream:
        for raw in stream:
            line = raw.strip()
            if not line or line.startswith(("#", ";")):
                continue
            key, eq, value = line.partition("=")
            key = key.strip()
            if not eq or not key or key in status or not raw.removesuffix("\n").isprintable():
                return False
            status[key] = value.strip().strip('"').strip("'")
    if status.get("version") != directory.parent.name or not status.get("mdState", "").strip():
        return False
    for key in ("mdResyncPos", "mdResyncSize"):
        if status.get(key) and not 0 <= int(status[key]) < 1 << 64:
            return False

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
            # The adapter converts digit-like counters with int(). Some Unicode
            # digits pass isdigit() but cannot be converted. Keep "*" (asleep).
            for key in counters:
                counter = data.get(section, key, fallback="").strip().strip('"').strip("'")
                if counter.isdigit() and int(counter) >= 1 << 64:
                    raise ValueError("Counter exceeds the unsigned 64-bit range")
            value = data.get(section, field, fallback="")
            # Match the host parser: whitespace inside quotes is significant.
            name = section.strip('"').strip("'")
            if not name.strip() or name in found:
                raise ValueError("Invalid or duplicate emhttp section")
            found[name] = value.strip().strip('"').strip("'")
        return found

    # Empty disk slots are common. At least one disk must have a device.
    disk_counters = ("temp", "size", "numReads", "numWrites", "numErrors", "fsUsed", "fsFree", "fsSize")
    disks = rows("disks.ini", "device", disk_counters)
    if not any(device.strip() for device in disks.values()):
        return False
    shares = rows("shares.ini", "name", ("free", "used", "floor"))
    return bool(shares) and all(name and name == value for name, value in shares.items())


def recorded(platform: str) -> set[str]:
    from scripts.compat_capture import FILES

    folder = ROOT / platform
    if folder.is_symlink() or not folder.is_dir():
        return set()

    def complete(p):
        if p.is_symlink() or not p.is_dir() or not re.fullmatch(r"\d+(?:\.\d+)+", p.name):
            return False
        try:
            if platform == "unraid":
                directory = p / "emhttp"
                if directory.is_symlink() or not directory.is_dir():
                    return False
                for name in FILES:
                    path = directory / name
                    if path.is_symlink() or not path.is_file():
                        return False
                return _unraid_evidence(directory)
            replay_truenas(p)
        except (
            configparser.Error,
            OSError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            IndexError,
            OverflowError,
        ):
            return False
        return True

    return {line(p.name) for p in folder.iterdir() if complete(p)}


def report(unraid: list[str], truenas: list[str], have_unraid: set[str], have_truenas: set[str]) -> tuple[str, bool]:
    rows = ["| Platform | Release line | Recording |", "|---|---|---|"]
    missing = False
    for name, lines, have in (("Unraid", unraid, have_unraid), ("TrueNAS", truenas, have_truenas)):
        if not lines:
            rows.append(f"| {name} | unknown | **unverified (empty feed)** |")
            missing = True
        for ln in lines[:NEWEST]:
            missing |= ln not in have
            rows.append(f"| {name} | {ln} | {'yes' if ln in have else '**unverified**'} |")
    return "\n".join(rows) + "\n", missing


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--summary", default="")
    ap.add_argument("--require-truenas", action="store_true", help="Fail on missing TrueNAS recordings")
    args = ap.parse_args(argv)
    unraid, truenas = unraid_lines(_get(UNRAID_FEED)), truenas_lines(_get(TRUENAS_TAGS))
    have_unraid, have_truenas = recorded("unraid"), recorded("truenas")
    text, missing = report(unraid, truenas, have_unraid, have_truenas)
    if set(truenas[:NEWEST]) - have_truenas and not args.require_truenas:
        print("::warning::TrueNAS compatibility unverified. Recordings required before qualification.")
        text += "\nTrueNAS is advisory until recordings are available.\n"
        missing = not unraid or bool(set(unraid[:NEWEST]) - have_unraid)
    print(text)
    if args.summary:
        with open(args.summary, "a", encoding="utf-8") as fh:
            fh.write("## Compatibility recordings\n\n" + text)
    if missing:
        print("Compatibility unverified. Check release feeds and the recordings listed in docs/COMPATIBILITY.md.")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
    sys.exit(main())
