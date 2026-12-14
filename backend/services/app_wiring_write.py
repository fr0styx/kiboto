"""Connecting two apps for real, where the receiving app has a documented API for it (P2-6).

app_wiring.wire() works out what one app needs to reach another (a network for the two, the
address, the other app's API key) and leaves the pasting to the person. For the pairs below the
receiving app has an API that takes exactly those details, so "Connect" can write them into it,
after the person has seen exactly what goes where:

- Prowlarr with Sonarr, Radarr, Lidarr or Readarr: Prowlarr's Applications (POST /api/v1/applications)
  take the *arr's address and API key, and Prowlarr then hands its indexers to it.
- SABnzbd with Sonarr, Radarr, Lidarr, Readarr or Prowlarr: their Download Clients
  (POST /api/v3|v1/downloadclient) take SABnzbd's address and API key.

Every other pair (a downloader that needs a password, Jellyfin, Bazarr, Seerr) keeps the copy-these-
details view: Kiboto has no key to write with, or the app's API wants more than these details.

plan() changes nothing and says what would be sent where, the API key shown only by its first four
characters; its plan_id is a fingerprint of the full plan (keys included), and write() refuses when
the plan it would carry out has a different one ("look again"). write() puts the two apps on their
own network, makes sure the receiving app has no such entry yet, and sends one request; when that
request fails, the network it joined for this is left again, so a failed write changes nothing, and
the app's own reason is said. API keys are never logged, and never sent anywhere but the receiving app.
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

import httpx

from backend.services import app_wiring

logger = logging.getLogger(__name__)

TIMEOUT_S = 15.0
ARRS = {"sonarr": "v3", "radarr": "v3", "lidarr": "v1", "readarr": "v1"}
API_VERSION = {**ARRS, "prowlarr": "v1"}


class WriteError(RuntimeError):
    """The receiving app could not be written to; nothing was changed (HTTP 400; 409 for Stale)."""


class Stale(WriteError):
    """What would be sent differs from what the person confirmed (HTTP 409)."""


def rule_for(app_id: str, to_id: str) -> dict[str, str] | None:
    """Which app is written to, and what: {target, source, kind, path, implementation} for a pair with
    a documented API, else None. The order the person named them in does not matter."""
    pair = {app_id, to_id}
    for arr in ARRS:
        if pair == {"prowlarr", arr}:
            return {
                "target": "prowlarr",
                "source": arr,
                "kind": "application",
                "path": "/api/v1/applications",
                "implementation": arr.capitalize(),
            }
    for client in (*ARRS, "prowlarr"):
        if pair == {"sabnzbd", client}:
            return {
                "target": client,
                "source": "sabnzbd",
                "kind": "download_client",
                "path": f"/api/{API_VERSION[client]}/downloadclient",
                "implementation": "Sabnzbd",
            }
    return None


def _name(c: dict[str, Any]) -> str:
    return (app_wiring._names_of(c) or [str(c.get("Id") or "")])[0]


def _networks(c: dict[str, Any]) -> dict[str, Any]:
    return ((c.get("NetworkSettings") or {}).get("Networks")) or {}


def api_base(c: dict[str, Any], port: int, me: dict[str, Any] | None) -> str:
    """Where Kiboto itself reaches the app's API: by its address on a network Kiboto shares with it,
    by any of its addresses when Kiboto runs on the machine or on the host's network, else through
    the port it publishes on the machine. "" when none of these works."""
    nets = _networks(c)
    mine = _networks(me or {})
    shared = sorted(set(mine) & set(nets))
    for net in shared:
        ip = str((nets[net] or {}).get("IPAddress") or "")
        if ip:
            return f"http://{ip}:{port}"
    on_machine = me is None or "host" in mine or ((me.get("HostConfig") or {}).get("NetworkMode")) == "host"
    if on_machine:
        if "host" in nets:
            return f"http://127.0.0.1:{port}"
        for cfg in nets.values():
            if (cfg or {}).get("IPAddress"):
                return f"http://{cfg['IPAddress']}:{port}"
    for p in c.get("Ports") or []:
        if p.get("PrivatePort") == port and p.get("PublicPort") and str(p.get("Type") or "tcp") == "tcp":
            gateway = next((str(cfg.get("Gateway")) for cfg in mine.values() if (cfg or {}).get("Gateway")), "")
            if gateway:
                return f"http://{gateway}:{p['PublicPort']}"
    return ""


def _me() -> dict[str, Any] | None:
    from backend.services import app_networks

    return app_networks._me()


def _entry(catalog: list[dict[str, Any]], cid: str) -> dict[str, Any]:
    return next((e for e in catalog if e.get("id") == cid), {})


def _full_plan(app: str, to: str) -> dict[str, Any]:
    """The plan with the keys in full: never sent to the page (plan() masks it)."""
    from backend.services.app_catalog import get_all_catalog_apps

    if app == to:
        raise ValueError("An app can't be connected to itself.")
    mine, theirs = app_wiring._container_of(app), app_wiring._container_of(to)
    if app_wiring.is_kiboto_own(mine) or app_wiring.is_kiboto_own(theirs):
        raise app_wiring.OwnPart("Kiboto's own parts can't be connected to an app.")
    catalog = get_all_catalog_apps()
    ids = {
        app: app_wiring.catalog_id_of(str(mine.get("Image") or ""), catalog),
        to: app_wiring.catalog_id_of(str(theirs.get("Image") or ""), catalog),
    }
    rule = rule_for(ids[app], ids[to])
    out: dict[str, Any] = {"app": app, "to": to, "can_write": False, "reason": "no_api"}
    if not rule:
        return out
    target, source = (mine, theirs) if ids[app] == rule["target"] else (theirs, mine)
    if any(((c.get("HostConfig") or {}).get("NetworkMode")) == "host" for c in (target, source)):
        return {**out, "reason": "host_network"}
    t_port = app_wiring.container_port(_entry(catalog, rule["target"]), target)
    s_port = app_wiring.container_port(_entry(catalog, rule["source"]), source)
    t_key = app_wiring.read_api_key(rule["target"], target)
    s_key = app_wiring.read_api_key(rule["source"], source)
    if not (t_port and s_port and t_key and s_key):
        return {**out, "reason": "no_key" if t_port and s_port else "no_port"}
    base = api_base(target, t_port, _me())
    if not base:
        return {**out, "reason": "unreachable"}
    plan = {
        **out,
        "can_write": True,
        "reason": "",
        "kind": rule["kind"],
        "target": _name(target),
        "source": _name(source),
        "target_address": f"http://{_name(target)}:{t_port}",
        "source_address": f"http://{_name(source)}:{s_port}",
        "via": base,
        "_rule": rule,
        "_target_key": t_key,
        "_source_key": s_key,
        "_containers": (target, source),
    }
    fingerprint = {k: v for k, v in plan.items() if k not in ("_containers", "app", "to")}  # what goes where
    plan["plan_id"] = hashlib.sha256(json.dumps(fingerprint, sort_keys=True).encode()).hexdigest()[:24]
    return plan


def _public(plan: dict[str, Any]) -> dict[str, Any]:
    shown = {k: v for k, v in plan.items() if not k.startswith("_")}
    if plan.get("can_write"):
        shown["sends"] = [
            {"key": "address", "value": plan["source_address"]},
            {"key": "api_key", "value": app_wiring._mask(plan["_source_key"]), "masked": True},
        ]
    return shown


def plan(app: str, to: str) -> dict[str, Any]:
    """What "Connect" would write into which app, keys masked; can_write False (with a reason:
    no_api, host_network, no_key, no_port, unreachable) keeps the copy-these-details view."""
    return _public(_full_plan(app, to))


def _fields(schema_fields: list[dict[str, Any]], values: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for f in schema_fields:
        f = dict(f)
        if f.get("name") in values:
            f["value"] = values[f["name"]]
        out.append(f)
    return out


def _body(rule: dict[str, str], schema: list[dict[str, Any]], plan: dict[str, Any]) -> dict[str, Any]:
    """The receiving app's own empty entry (its schema) with the details filled in."""
    item = next((s for s in schema if s.get("implementation") == rule["implementation"]), None)
    if not item:
        raise WriteError(f"{plan['target']} does not offer {rule['implementation']} here.")
    if rule["kind"] == "application":
        values = {
            "prowlarrUrl": plan["target_address"],
            "baseUrl": plan["source_address"],
            "apiKey": plan["_source_key"],
        }
    else:
        host, _, port = plan["source_address"].removeprefix("http://").rpartition(":")
        values = {"host": host, "port": int(port), "apiKey": plan["_source_key"], "useSsl": False}
    body = {k: v for k, v in item.items() if k not in ("id", "presets")}
    body.update(name=plan["source"], fields=_fields(item.get("fields") or [], values))
    if rule["kind"] == "download_client":
        body["enable"] = True
    return body


def _already(rule: dict[str, str], listed: list[dict[str, Any]], plan: dict[str, Any]) -> bool:
    """The receiving app has an entry for the other app already (by its address)."""
    wanted = {"application": ("baseUrl", plan["source_address"]), "download_client": ("host", plan["source"])}
    name, value = wanted[rule["kind"]]
    for item in listed:
        if item.get("implementation") != rule["implementation"]:
            continue
        if any(
            f.get("name") == name and str(f.get("value") or "").rstrip("/") == value for f in item.get("fields") or []
        ):
            return True
    return False


def _said(r: httpx.Response, key: str) -> str:
    """The receiving app's reason for refusing, without the key (its validation answer is a list)."""
    try:
        data = r.json()
    except ValueError:
        data = None
    if isinstance(data, list):
        text = "; ".join(str(e.get("errorMessage") or e) for e in data if isinstance(e, dict))
    elif isinstance(data, dict):
        text = str(data.get("message") or data.get("error") or "")
    else:
        text = ""
    text = (text or f"HTTP {r.status_code}")[:300]
    return text.replace(key, app_wiring._mask(key)) if key else text


def _join(target: dict[str, Any], source: dict[str, Any]) -> tuple[str, list[str], bool]:
    """Both apps on their own network, as wire() does; returns (network, containers joined now,
    network made now) so a failed write can undo exactly that."""
    from backend import product

    net = app_wiring.pair_network(_name(target), _name(source))
    st, _ = app_wiring._docker("GET", f"/networks/{net}")
    made = st == 404
    if made:
        from backend.services.docker_range import with_range

        new = with_range({"Name": net, "Driver": "bridge", "Labels": product.managed_labels()}, app_wiring._docker)
        st, body = app_wiring._docker("POST", "/networks/create", new)
        if st not in (200, 201):
            raise WriteError(f"The apps' network could not be made: {body}")
    joined = []
    for c in (target, source):
        if net not in _networks(c):
            st, body = app_wiring._docker("POST", f"/networks/{net}/connect", {"Container": c.get("Id")})
            if st not in (200, 204):
                _undo(net, joined, made)
                raise WriteError(f"Could not join the apps' network: {body}")
            joined.append(str(c.get("Id") or ""))
    return net, joined, made


def _undo(net: str, joined: list[str], made: bool) -> None:
    for cid in joined:
        app_wiring._docker("POST", f"/networks/{net}/disconnect", {"Container": cid, "Force": True})
    if made:
        app_wiring._docker("DELETE", f"/networks/{net}")


def write(app: str, to: str, plan_id: str, client: httpx.Client | None = None) -> dict[str, Any]:
    """Writes the confirmed plan into the receiving app. {written, already, target, source, kind}.
    Raises Stale when the plan changed, WriteError (nothing changed) when the app refuses or can't
    be reached, ValueError / OwnPart as plan() does."""
    p = _full_plan(app, to)
    if not p.get("can_write"):
        raise WriteError("These two apps can't be connected this way; copy the details instead.")
    if p["plan_id"] != plan_id:
        raise Stale("What would be sent changed since you looked: look at it again.")
    rule, target, source = p["_rule"], *p["_containers"]
    done = {"target": p["target"], "source": p["source"], "kind": p["kind"]}
    url, headers = p["via"] + rule["path"], {"X-Api-Key": p["_target_key"]}
    own = client is None
    http = client or httpx.Client(timeout=TIMEOUT_S)
    net, joined, made = "", [], False
    try:
        listed = http.get(url, headers=headers)
        listed.raise_for_status()
        if _already(rule, listed.json() if isinstance(listed.json(), list) else [], p):
            return {**done, "written": False, "already": True}
        schema = http.get(url + "/schema", headers=headers)
        schema.raise_for_status()
        body = _body(rule, schema.json() if isinstance(schema.json(), list) else [], p)
        net, joined, made = _join(target, source)
        r = http.post(url, headers=headers, json=body)
        if r.status_code not in (200, 201):
            raise WriteError(f"{p['target']} did not take it: {_said(r, p['_source_key'])}")
    except httpx.HTTPStatusError as exc:
        _undo(net, joined, made)
        logger.info("[Apps] %s refused Kiboto's request: HTTP %s", p["target"], exc.response.status_code)
        raise WriteError(f"{p['target']} refused Kiboto's request (HTTP {exc.response.status_code}).") from None
    except httpx.HTTPError as exc:
        _undo(net, joined, made)
        logger.info("[Apps] Connecting %s to %s failed: %s", p["source"], p["target"], type(exc).__name__)
        raise WriteError(f"{p['target']} could not be reached at {p['via']}.") from None
    except ValueError:
        _undo(net, joined, made)
        raise WriteError(f"{p['target']} answered in a way Kiboto can't read.") from None
    except WriteError:
        _undo(net, joined, made)
        logger.info("[Apps] %s refused the details of %s", p["target"], p["source"])
        raise
    finally:
        if own:
            http.close()
    logger.info("[Apps] %s now knows %s (%s)", p["target"], p["source"], p["kind"])
    return {**done, "written": True, "already": False}
