"""OpenZFS pool properties (autotrim, autoexpand, compression, atime, recordsize) and on-demand SSD TRIM.

Reads pool/dataset properties and `zpool status -t` trim status on any ZFS host (read-only on
observer hosts), and applies validated changes or starts/cancels `zpool trim` through the host
door (ADR 0006) on managed hosts (Kiboto OS, plain Linux).
"""

import re
from collections.abc import Callable
from typing import Any

from backend import door, machine_key
from backend.hardware.pal import pool_rules

Run = Callable[[list[str]], tuple[int, str, str]]

POOL_PROP_VALUES: dict[str, tuple[str, ...]] = {
    "autotrim": ("on", "off"),
    "autoexpand": ("on", "off"),
}
DATASET_PROP_VALUES: dict[str, tuple[str, ...]] = {
    "compression": ("zstd", "lz4", "off"),
    "atime": ("off", "on"),
    "recordsize": ("16K", "32K", "64K", "128K", "1M"),
}
TRIM_ACTIONS = ("start", "cancel")


def parse_trim_status(status_text: str) -> dict[str, Any]:
    """Extracts SSD TRIM status summary from `zpool status -t <pool>` output."""
    low = status_text.lower()
    trimming = "(trimming" in low
    pct_match = re.search(r"\(trimming,\s*([0-9]+(?:\.[0-9]+)?)%", low)
    trim_pct = float(pct_match.group(1)) if pct_match else None
    has_trimmed = "(trimmed" in low
    has_untrimmed = "(untrimmed)" in low
    has_unsupported = "(trim unsupported)" in low

    if trimming:
        state = "trimming"
    elif has_trimmed:
        state = "trimmed"
    elif has_untrimmed:
        state = "untrimmed"
    elif has_unsupported:
        state = "unsupported"
    else:
        state = "unknown"

    supported = not (has_unsupported and not (trimming or has_trimmed or has_untrimmed))
    return {
        "trim_state": state,
        "trim_running": trimming,
        "trim_percent": trim_pct,
        "trim_supported": supported,
    }


def get_properties_here(pool_id: str, do: Run | None = None) -> dict[str, Any]:
    """Reads current ZFS pool & root-dataset properties plus SSD TRIM status."""
    pool_rules.pool_id(pool_id)
    do = do or machine_key.run

    code, pout, perr = do(["zpool", "get", "-H", "-o", "value", "autotrim,autoexpand,readonly", pool_id])
    if code != 0:
        raise LookupError((perr or pout or f"ZFS pool {pool_id} not found.").strip())
    pvals = [ln.strip() for ln in pout.splitlines() if ln.strip()]
    autotrim = pvals[0] if len(pvals) > 0 else "off"
    autoexpand = pvals[1] if len(pvals) > 1 else "off"
    read_only = (pvals[2].lower() == "on") if len(pvals) > 2 else False

    code2, dout, derr = do(["zfs", "get", "-H", "-o", "value", "compression,atime,recordsize", pool_id])
    if code2 != 0:
        raise LookupError((derr or dout or f"ZFS dataset {pool_id} not found.").strip())
    dvals = [ln.strip() for ln in dout.splitlines() if ln.strip()]
    compression = dvals[0] if len(dvals) > 0 else "off"
    atime = dvals[1] if len(dvals) > 1 else "off"
    recordsize = dvals[2] if len(dvals) > 2 else "128K"

    code3, tout, _ = do(["zpool", "status", "-t", pool_id])
    trim = parse_trim_status(tout if code3 == 0 else "")

    return {
        "pool_id": pool_id,
        "read_only": read_only,
        "autotrim": autotrim,
        "autoexpand": autoexpand,
        "compression": compression,
        "atime": atime,
        "recordsize": recordsize,
        **trim,
    }


def set_properties_here(
    pool_id: str,
    autotrim: str = "",
    autoexpand: str = "",
    compression: str = "",
    atime: str = "",
    recordsize: str = "",
    do: Run | None = None,
) -> dict[str, Any]:
    """Applies validated ZFS pool and root-dataset property updates."""
    pool_rules.pool_id(pool_id)
    do = do or machine_key.run
    current = get_properties_here(pool_id, do=do)
    if current["read_only"]:
        raise ValueError("Allow changes to this pool before changing its ZFS properties.")

    pool_updates = {"autotrim": autotrim, "autoexpand": autoexpand}
    ds_updates = {"compression": compression, "atime": atime, "recordsize": recordsize}
    chosen_pool: list[tuple[str, str]] = []
    chosen_ds: list[tuple[str, str]] = []

    for key, raw in pool_updates.items():
        val = str(raw or "").strip()
        if not val:
            continue
        if val not in POOL_PROP_VALUES[key]:
            raise ValueError(f"Invalid value for {key}: expected one of {', '.join(POOL_PROP_VALUES[key])}.")
        chosen_pool.append((key, val))

    for key, raw in ds_updates.items():
        val = str(raw or "").strip()
        if not val:
            continue
        if val not in DATASET_PROP_VALUES[key]:
            raise ValueError(f"Invalid value for {key}: expected one of {', '.join(DATASET_PROP_VALUES[key])}.")
        chosen_ds.append((key, val))

    if not chosen_pool and not chosen_ds:
        raise ValueError("Specify at least one ZFS property to update.")

    for key, val in chosen_pool:
        code, out, err = do(["zpool", "set", f"{key}={val}", pool_id])
        if code != 0:
            raise RuntimeError((err or out or f"zpool set {key} failed").strip())

    for key, val in chosen_ds:
        code, out, err = do(["zfs", "set", f"{key}={val}", pool_id])
        if code != 0:
            raise RuntimeError((err or out or f"zfs set {key} failed").strip())

    return get_properties_here(pool_id, do=do)


def trim_pool_here(pool_id: str, action: str = "start", do: Run | None = None) -> dict[str, Any]:
    """Starts or cancels an on-demand SSD TRIM sweep on a ZFS pool."""
    pool_rules.pool_id(pool_id)
    act = str(action or "start").strip().lower()
    if act not in TRIM_ACTIONS:
        raise ValueError("TRIM action must be 'start' or 'cancel'.")
    do = do or machine_key.run
    current = get_properties_here(pool_id, do=do)
    if current["read_only"]:
        raise ValueError("Allow changes to this pool before running TRIM.")

    cmd = ["zpool", "trim", pool_id] if act == "start" else ["zpool", "trim", "-c", pool_id]
    code, out, err = do(cmd)
    if code != 0:
        raise RuntimeError((err or out or f"zpool trim {act} failed").strip())
    updated = get_properties_here(pool_id, do=do)
    return {"status": "started" if act == "start" else "cancelled", **updated}


# --- door-routed client functions --------------------------------------------------------------
def get_properties(pool_id: str) -> dict[str, Any]:
    return get_properties_here(pool_id)


def set_properties(
    pool_id: str,
    autotrim: str = "",
    autoexpand: str = "",
    compression: str = "",
    atime: str = "",
    recordsize: str = "",
) -> dict[str, Any]:
    return door.via(
        "storage.zfs_props_set",
        set_properties_here,
        pool_id=pool_id,
        autotrim=autotrim,
        autoexpand=autoexpand,
        compression=compression,
        atime=atime,
        recordsize=recordsize,
    )


def trim_pool(pool_id: str, action: str = "start") -> dict[str, Any]:
    return door.via("storage.zfs_trim", trim_pool_here, pool_id=pool_id, action=action)
