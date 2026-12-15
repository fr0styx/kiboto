"""Ready-made places for an off-site backup (mkt-e): the providers Kiboto already reaches.

Each preset fills in the technical settings (the kind of remote, the endpoint pattern, the port,
the region list) and asks only for the provider's own account fields. A cloud preset becomes an
rclone remote, saved exactly as Remote storage saves one (rclone.conf, sealed beside it, secrets
obscured, never in an answer), and the backup goes to rclone:<remote>:<bucket>/kiboto-backup. A
friend's Kiboto is a restic REST server (the backup-target app); its user name and password are
kept sealed with the backup, as for any rest: place. Nothing here stores data for anyone: there is
no Kiboto-run storage service.

The prices are a small table kept here, looked up on the providers' public price pages on
PRICES_CHECKED. They change; the page says so beside every estimate. No price is fetched.
"""

from __future__ import annotations

import base64
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from backend.config import logger

PRICES_CHECKED = "2026-12-15"  # the day the prices below were read on each provider's price page
FOLDER = "kiboto-backup"  # the folder the backup is kept in, inside the bucket or the account

# The account fields a preset may ask for: whether it is a secret (never sent back) and what it may hold.
_FIELD_RULES: dict[str, tuple[bool, str]] = {
    "key_id": (False, r"[A-Za-z0-9_-]{6,128}"),
    "app_key": (True, r"[!-~]{6,256}"),
    "access_key": (False, r"[A-Za-z0-9_+/=.-]{4,128}"),
    "secret_key": (True, r"[!-~]{6,256}"),
    "account_id": (False, r"[0-9a-f]{32}"),
    "bucket": (False, r"[A-Za-z0-9][A-Za-z0-9.-]{1,61}[A-Za-z0-9]"),
    "region": (False, r"[a-z0-9-]{0,40}"),
    "endpoint": (False, r"https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?/?"),
    "user": (False, r"u[0-9]{3,9}(-sub[0-9]{1,3})?"),
    "password": (True, r"[^\r\n]{1,256}"),
    "address": (False, r"(https?://)?([A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\])(:[0-9]{1,5})?/?"),
    "rest_user": (False, r"[A-Za-z0-9._@-]{1,64}"),
    "rest_password": (True, r"[^\r\n]{0,256}"),
}

_WASABI_REGIONS = [
    "us-east-1",
    "us-east-2",
    "us-central-1",
    "us-west-1",
    "ca-central-1",
    "eu-central-1",
    "eu-central-2",
    "eu-west-1",
    "eu-west-2",
    "ap-northeast-1",
    "ap-northeast-2",
    "ap-southeast-1",
    "ap-southeast-2",
]
_AWS_REGIONS = [
    "us-east-1",
    "us-east-2",
    "us-west-1",
    "us-west-2",
    "ca-central-1",
    "eu-central-1",
    "eu-west-1",
    "eu-west-2",
    "eu-west-3",
    "eu-north-1",
    "eu-south-1",
    "ap-northeast-1",
    "ap-south-1",
    "ap-southeast-1",
    "ap-southeast-2",
    "sa-east-1",
]

# kind: the rclone remote type ("rest": a restic REST server, no remote). params: the remote's settings,
# with {field} filled in from what was asked. price: per_gb (decimal GB a month, after free_gb, at least
# min_gb billed) or tiers (TB in the plan, the plan's monthly price; the smallest that fits).
PRESETS: dict[str, dict[str, Any]] = {
    "b2": {
        "name": "Backblaze B2",
        "kind": "b2",
        "fields": ["key_id", "app_key", "bucket"],
        "params": {"account": "{key_id}", "key": "{app_key}"},
        "path": "{bucket}/" + FOLDER,
        "lockable": True,
        "price": {"currency": "USD", "per_gb": 0.00695, "free_gb": 10},
    },
    "wasabi": {
        "name": "Wasabi",
        "kind": "s3",
        "fields": ["region", "access_key", "secret_key", "bucket"],
        "regions": _WASABI_REGIONS,
        "params": {
            "provider": "Wasabi",
            "access_key_id": "{access_key}",
            "secret_access_key": "{secret_key}",
            "region": "{region}",
            "endpoint": "s3.{region}.wasabisys.com",
        },
        "path": "{bucket}/" + FOLDER,
        "lockable": True,
        "price": {"currency": "USD", "per_gb": 0.00799, "min_gb": 1000},
    },
    "r2": {
        "name": "Cloudflare R2",
        "kind": "s3",
        "fields": ["account_id", "access_key", "secret_key", "bucket"],
        "params": {
            "provider": "Cloudflare",
            "access_key_id": "{access_key}",
            "secret_access_key": "{secret_key}",
            "region": "auto",
            "endpoint": "https://{account_id}.r2.cloudflarestorage.com",
        },
        "path": "{bucket}/" + FOLDER,
        "lockable": False,
        "price": {"currency": "USD", "per_gb": 0.015, "free_gb": 10},
    },
    "aws": {
        "name": "Amazon S3",
        "kind": "s3",
        "fields": ["region", "access_key", "secret_key", "bucket"],
        "regions": _AWS_REGIONS,
        "params": {
            "provider": "AWS",
            "access_key_id": "{access_key}",
            "secret_access_key": "{secret_key}",
            "region": "{region}",
        },
        "path": "{bucket}/" + FOLDER,
        "lockable": True,
        # S3 Standard in us-east-1; other regions cost a little more
        "price": {"currency": "USD", "per_gb": 0.023},
    },
    "hetzner_box": {
        "name": "Hetzner Storage Box",
        "kind": "sftp",
        "fields": ["user", "password"],
        "params": {"host": "{user}.your-storagebox.de", "user": "{user}", "port": "23", "pass": "{password}"},
        "path": FOLDER,
        "lockable": False,
        # BX11, BX21, BX31, BX41 without VAT
        "price": {"currency": "EUR", "tiers": [[1, 3.20], [5, 10.90], [10, 20.80], [20, 40.60]]},
    },
    "s3_other": {
        "name": "S3",
        "kind": "s3",
        "fields": ["endpoint", "region", "access_key", "secret_key", "bucket"],
        "params": {
            "provider": "Other",
            "access_key_id": "{access_key}",
            "secret_access_key": "{secret_key}",
            "region": "{region}",
            "endpoint": "{endpoint}",
        },
        "path": "{bucket}/" + FOLDER,
        "lockable": True,
        "price": None,
    },
    "kiboto": {
        "name": "Kiboto",
        "kind": "rest",
        "fields": ["address", "rest_user", "rest_password"],
        "lockable": False,
        "price": None,
    },
}

_OPTIONAL = {"region", "rest_password"}  # may be left empty (an S3 service without regions; keep the last password)


class PresetError(ValueError):
    """What was filled in does not make a place (said to the person as it is)."""


def presets() -> list[dict[str, Any]]:
    """The presets as the page needs them: what to ask, the regions, the price. No secrets in it."""
    out = []
    for pid, p in PRESETS.items():
        out.append(
            {
                "id": pid,
                "name": p["name"],
                "kind": p["kind"],
                "fields": [{"name": f, "secret": _FIELD_RULES[f][0], "optional": f in _OPTIONAL} for f in p["fields"]],
                "regions": list(p.get("regions") or []),
                "lockable": bool(p["lockable"]),
                "price": p["price"],
            }
        )
    return out


def _preset(preset_id: str) -> dict[str, Any]:
    p = PRESETS.get(preset_id)
    if not p:
        raise KeyError("No such place.")
    return p


def values(preset_id: str, given: dict[str, Any]) -> dict[str, str]:
    """The preset's account fields, checked: each one asked for, in its own shape, nothing else kept."""
    p = _preset(preset_id)
    out: dict[str, str] = {}
    for name in p["fields"]:
        raw = given.get(name)
        value = "" if raw is None else str(raw)
        value = value if _FIELD_RULES[name][0] else value.strip()
        if not value and name in _OPTIONAL:
            out[name] = ""
            continue
        if not re.fullmatch(_FIELD_RULES[name][1], value):
            raise PresetError(f"Check the field {name}: it is empty or not in the provider's form.")
        out[name] = value
    if p.get("regions") and out.get("region") not in p["regions"]:
        raise PresetError("Choose one of the provider's regions.")
    return out


def remote_settings(preset_id: str, given: dict[str, Any]) -> tuple[str, dict[str, str], str]:
    """(rclone type, the remote's settings, the path of the backup in it) for a cloud preset."""
    p = _preset(preset_id)
    if p["kind"] == "rest":
        raise PresetError("A friend's Kiboto is a backup server, not a cloud remote.")
    v = values(preset_id, given)
    params = {k: t.format_map(v) for k, t in p["params"].items()}
    params = {k: x for k, x in params.items() if x}  # an empty region stays out
    return p["kind"], params, p["path"].format_map(v)


def rest_location(given: dict[str, Any]) -> str:
    """rest:http://host:8000/<user>/ for a friend's Kiboto (the backup-target app keeps each user's
    backups under their own name). Plain http to an address outside this network is refused: the
    password would cross the internet in the clear (reach it over Tailscale, or use https)."""
    from backend.services.offsite_backup import plain_http_outside

    v = values("kiboto", given)
    address = v["address"].rstrip("/")
    if "://" not in address:
        address = "http://" + address
    scheme, host = address.split("://", 1)
    if not re.search(r":[0-9]{1,5}$", host):
        host += ":8000"
    location = f"rest:{scheme}://{host}/{v['rest_user']}/"
    if plain_http_outside(location):
        raise PresetError(
            "This address is outside your network: use https://, or reach the other Kiboto over Tailscale."
        )
    return location


def _probe_rest(
    location: str, user: str, password: str, opener: Callable[..., Any] = urllib.request.urlopen
) -> dict[str, Any]:
    """Asks the backup server for the backup's settings file: found or not found means it answered and
    took the sign-in; 401/403 means the user name or password was refused."""
    url = location[len("rest:") :].rstrip("/") + "/config"
    req = urllib.request.Request(url, method="HEAD")
    if user:
        sign_in = base64.b64encode(f"{user}:{password}".encode()).decode()
        req.add_header("Authorization", f"Basic {sign_in}")
    try:
        with opener(req, timeout=10):
            pass
        return {"ok": True, "error": ""}
    except urllib.error.HTTPError as e:
        if e.code == 404:  # reached and signed in; no backup there yet
            return {"ok": True, "error": ""}
        if e.code in (401, 403):
            return {"ok": False, "error": "The backup server refused the user name or password."}
        return {"ok": False, "error": f"The backup server answered {e.code}."}
    except (urllib.error.URLError, OSError, ValueError) as e:
        reason = getattr(e, "reason", e)
        return {"ok": False, "error": f"Kiboto could not reach the backup server ({reason})."}


def try_place(
    preset_id: str, given: dict[str, Any], opener: Callable[..., Any] = urllib.request.urlopen
) -> dict[str, Any]:
    """Tries the place with what was filled in, before anything is saved. {"ok": bool, "error": str}."""
    p = _preset(preset_id)
    if p["kind"] == "rest":
        location = rest_location(given)
        v = values(preset_id, given)
        return _probe_rest(location, v["rest_user"], v["rest_password"], opener)
    from backend.services.rclone_engine import get_rclone_engine

    kind, params, path = remote_settings(preset_id, given)
    top = path.split("/", 1)[0] if p["kind"] != "sftp" else ""  # the bucket: a key may reach only that
    res = get_rclone_engine().test_remote_config(kind, params, path=top)
    if res.get("success"):
        return {"ok": True, "error": ""}
    return {"ok": False, "error": str(res.get("error") or "The provider did not answer.")[:500]}


def connect(preset_id: str, given: dict[str, Any]) -> dict[str, Any]:
    """Tries the place, then makes it: a new cloud remote (a free name, an existing one is never
    changed) or a backup-server address. {"location", "remote", "lockable"}. Raises PresetError
    with the provider's answer when the try fails: nothing is saved then."""
    p = _preset(preset_id)
    tried = try_place(preset_id, given)
    if not tried["ok"]:
        raise PresetError(tried["error"])
    if p["kind"] == "rest":
        return {"location": rest_location(given), "remote": "", "lockable": False}
    from backend.services.rclone_engine import get_rclone_engine

    kind, params, path = remote_settings(preset_id, given)
    engine = get_rclone_engine()
    base = "backup-" + preset_id.replace("_", "-")
    for n in range(1, 100):
        name = base if n == 1 else f"{base}-{n}"
        try:
            engine.create_remote(name, kind, params, new_only=True)
        except FileExistsError:
            continue
        logger.info("[Offsite] a %s place was set up as the remote %s", p["name"], name)
        return {"location": f"rclone:{name}:{path}", "remote": name, "lockable": bool(p["lockable"])}
    raise PresetError("Too many remotes with this name: remove one in Remote storage first.")


def sizes() -> dict[str, int | None]:
    """What each shared folder would send, by its path: the folder's own usage where the system
    reports it per folder, else the size its last "Where the space goes" counted, else unknown
    (None). Read from figures already there: nothing is walked and no drive is woken."""
    from backend.hardware.pal_storage import get_storage_platform
    from backend.services import storage_analyzer

    out: dict[str, int | None] = {}
    for share in get_storage_platform().list_shares():
        if not share.mountpoint:
            continue
        if share.usage_is_own:
            out[share.mountpoint] = int(share.used_bytes)
            continue
        try:
            last = storage_analyzer.last_result(share.name)
        except ValueError:  # a name the analysis can't keep a result for
            last = None
        counted = last.get("bytes") if isinstance(last, dict) else None
        out[share.mountpoint] = int(counted) if isinstance(counted, int) else None
    return out
