"""OpenZFS pool feature flags, compatibility profile, and core pool properties.

Read-only, on-demand inspection via `zpool get -H -o property,value all <pool>` across
Companion, plain Linux, and Kiboto OS. Never polled on idle/page-load paths.
"""

from collections.abc import Callable
from typing import Any

from backend import machine_key
from backend.hardware.pal import pool_rules

Run = Callable[[list[str]], tuple[int, str, str]]

_SUMMARY_KEYS = (
    "ashift",
    "version",
    "compatibility",
    "autotrim",
    "failmode",
    "autoexpand",
    "autoreplace",
    "readonly",
    "dedupratio",
    "fragmentation",
    "bcloneused",
    "bclonesaved",
    "bcloneratio",
    "health",
    "size",
    "allocated",
    "free",
    "capacity",
    "guid",
)

_STATE_RANK = {
    "active": 0,
    "enabled": 1,
    "readonly compatible": 2,
    "disabled": 3,
}


def parse_pool_features(raw: str) -> dict[str, Any]:
    """Parses `zpool get -H -o property,value all <pool>` into summary properties and feature flags."""
    props: dict[str, str] = {}
    features: list[dict[str, str]] = []
    active_count = 0
    enabled_count = 0
    disabled_count = 0

    for line in (raw or "").splitlines():
        if not line.strip():
            continue
        parts = line.split("\t", 1)
        if len(parts) < 2:
            parts = line.split(None, 1)
        if len(parts) < 2:
            continue
        key = parts[0].strip()
        val = parts[1].strip()
        if key.startswith("feature@"):
            name = key[len("feature@") :]
            state = val.lower()
            if state == "active":
                active_count += 1
            elif state == "enabled":
                enabled_count += 1
            elif state == "disabled":
                disabled_count += 1
            features.append({"name": name, "state": val})
        elif key in _SUMMARY_KEYS:
            props[key] = val

    features.sort(key=lambda item: (_STATE_RANK.get(item["state"].lower(), 9), item["name"]))
    return {
        "properties": props,
        "active_count": active_count,
        "enabled_count": enabled_count,
        "disabled_count": disabled_count,
        "total_features": len(features),
        "upgradable": disabled_count > 0,
        "features": features,
    }


def get_features_here(pool_id: str, do: Run | None = None) -> dict[str, Any]:
    """Reads OpenZFS pool feature flags and core properties for an unlocked pool."""
    pool_rules.pool_id(pool_id)
    do = do or machine_key.run

    code, out, err = do(["zpool", "get", "-H", "-o", "property,value", "all", pool_id])
    if code != 0:
        msg = (err or out or f"ZFS pool {pool_id} not found.").strip()
        if "no such pool" in msg.lower() or "cannot open" in msg.lower():
            raise LookupError(msg)
        raise RuntimeError(msg)

    parsed = parse_pool_features(out)
    return {"pool_id": pool_id, **parsed}


def get_features(pool_id: str) -> dict[str, Any]:
    return get_features_here(pool_id)
