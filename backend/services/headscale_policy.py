"""Who on this NAS's own private network reaches what (ADR 0029, decision 5; batch H4).

Kiboto writes the server's access rules (policy.hujson, file mode) from people's roles; the only other
writer is Friends' Kiboto (fed_headscale, ADR 0028 F3), whose friends' tags and grants every write here
keeps as they are. Groups follow Kiboto roles, ports come from what this NAS serves:

| Who                                   | Reaches                                                         |
|---------------------------------------|-----------------------------------------------------------------|
| admins (superadmin, admin)            | everything on the network; home network and exit node when on   |
| adults (every other role with devices)| the NAS's web page, its apps and its files (SMB, NFS, WebDAV,   |
|                                       | SFTP), and their own other devices                              |
| kids                                  | the NAS's web page and its apps only; not even each other       |
| guests and helpers                    | no devices at all                                               |
| the NAS (tag:nas)                     | nothing outbound                                                |

The subnet router and the exit node stay off: when an administrator turns one on (a later batch),
`build` gets the prefixes or the flag and only the admins' group gets the grant.

The rules carry their own `tests`, made from the same table (a kid reaches the web page and never
SMB or SSH...), so a generator slip cannot open SMB to a kid: Kiboto writes the new rules beside the
live ones, has Headscale check them (tests included) and only then puts them in place and tells the
server (SIGHUP). Refused rules leave the old ones in force and are said on the person's page."""

from __future__ import annotations

import contextlib
import json
import os
import threading
import time
from collections.abc import Iterable
from typing import Any

from backend import helper_access
from backend.config import logger
from backend.fsutil import atomic_write_text, locked_json
from backend.services import fed_policy, headscale_config, headscale_server, headscale_state

GROUPS = ("admins", "adults", "kids")
ADMIN_ROLES = ("superadmin", "admin")
KID_ROLES = ("kid",)
NO_DEVICES = ("guest", helper_access.ROLE)  # guests use share links; a helper's sign-in ends
NAS_TAG = "tag:nas"
SSH = 22
SMB = 445
LIVE = "policy.hujson"
NEXT = "policy.next.hujson"  # checked by Headscale before it replaces the live file
HEAD = "// Written by Kiboto from people's roles. Kiboto writes it again on every change: a change made here is lost.\n"
# Headscale versions whose policy check runs the `tests` block (H8 checks 0.30's on the real binary)
TESTS_IN_POLICY = ("0.29", "0.30")
_lock = threading.Lock()


def group_of(role_id: str) -> str:
    """The group a role's devices are in, or "" when the role has no devices. A role Kiboto does not
    know gets the kids' reach (web page and apps), the least one."""
    role = str(role_id or "")
    if role in NO_DEVICES or not role:
        return ""
    if role in ADMIN_ROLES:
        return "admins"
    if role in KID_ROLES:
        return "kids"
    known = ("storage_admin", "app_operator", "backup_operator", "share_user", "auditor")
    return "adults" if role in known else "kids"


def _tcp(ports: Iterable[int]) -> list[str]:
    return [f"tcp:{p}" for p in sorted({int(p) for p in ports if 0 < int(p) < 65536})]


def _app_ports() -> list[int]:
    """The apps a phone opens on the private network: each app with a web page that may be reached
    there (per-app access), through its sign-in gate when it has one, and Immich."""
    from backend.services import remote_access

    out: set[int] = set()
    with contextlib.suppress(OSError, ValueError, RuntimeError, TypeError, KeyError):
        for app in remote_access.web_apps():
            out.add(int(app.get("local") or app["port"]))
    with contextlib.suppress(OSError, ValueError, RuntimeError, TypeError):
        immich = remote_access.immich_port()
        if immich:
            out.add(int(immich))
    return sorted(out)


def ports() -> dict[str, list[str]]:
    """web, apps and files, each as Headscale's "proto:port" entries."""
    from backend.services import firewall

    svc = firewall.services()
    files = [*_tcp([*svc["smb"][0], *svc["webdav"][0], *svc["sftp"][0], *svc["nfs"][0]])]
    files += [f"udp:{p}" for p in sorted(set(svc["nfs"][1]))]
    return {"web": _tcp([443, *svc["web"][0]]), "apps": _tcp(_app_ports()), "files": files}


def _reach(group: str, p: dict[str, list[str]]) -> list[str]:
    if group == "adults":
        return [*p["web"], *p["apps"], *p["files"]]
    return [*p["web"], *p["apps"]]  # kids


def _port_of(entry: str) -> int:
    return int(entry.split(":", 1)[1])


def _tests(tested: dict[str, str], p: dict[str, list[str]]) -> list[dict[str, Any]]:
    """For each group with a person who has a device: what they reach, and what they must not."""
    web = next((x for x in map(_port_of, p["web"]) if x != 443), 443)  # Kiboto's own page
    out = []
    for group in GROUPS:
        user = tested.get(group)
        if not user:
            continue
        if group == "admins":
            accept, deny = [web, SMB, SSH], []
        else:
            allowed = {_port_of(e) for e in _reach(group, p) if e.startswith("tcp:")}
            accept = [web, SMB] if group == "adults" else [web]
            deny = [x for x in ((SSH,) if group == "adults" else (SMB, SSH)) if x not in allowed]
        row: dict[str, Any] = {"src": f"{user}@", "accept": [f"{NAS_TAG}:{x}" for x in accept]}
        if deny:
            row["deny"] = [f"{NAS_TAG}:{x}" for x in deny]
        out.append(row)
    return out


def build(
    members: dict[str, list[str]],
    p: dict[str, list[str]],
    tested: dict[str, str] | None = None,
    routes: Iterable[str] = (),
    exit_node: bool = False,
) -> dict[str, Any]:
    """The rules. members: group -> Headscale user names; tested: group -> one member who has a device
    (only with the NAS on the network: a test needs both ends); routes / exit_node: what an
    administrator turned on (admins only)."""
    groups = {f"group:{g}": [f"{u}@" for u in sorted(set(members.get(g, [])))] for g in GROUPS}
    grants: list[dict[str, Any]] = [
        {"src": ["group:admins"], "dst": ["*"], "ip": ["*"]},
        {"src": ["group:adults"], "dst": [NAS_TAG], "ip": _reach("adults", p)},
        {"src": ["group:adults"], "dst": ["autogroup:self"], "ip": ["*"]},
        {"src": ["group:kids"], "dst": [NAS_TAG], "ip": _reach("kids", p)},
    ]
    prefixes = sorted({str(r) for r in routes})
    if prefixes:
        grants.append({"src": ["group:admins"], "dst": prefixes, "ip": ["*"]})
    if exit_node:
        grants.append({"src": ["group:admins"], "dst": ["autogroup:internet"], "ip": ["*"]})
    doc: dict[str, Any] = {
        "groups": groups,
        "tagOwners": {NAS_TAG: ["group:admins"]},
        "hosts": {},
        "grants": grants,
        "autoApprovers": {
            "routes": {r: [NAS_TAG] for r in prefixes},
            "exitNode": [NAS_TAG] if exit_node else [],
        },
    }
    tests = _tests(tested or {}, p) if headscale_server.MINOR in TESTS_IN_POLICY else []
    if tests:
        doc["tests"] = tests
    return doc


def render(doc: dict[str, Any]) -> str:
    return HEAD + json.dumps(doc, indent=2, sort_keys=False) + "\n"


def with_friends_kept(doc: dict[str, Any], live_text: str) -> dict[str, Any]:
    """The household's new rules with the friends' boxes of the live rules kept exactly as Friends'
    Kiboto wrote them (their tags in tagOwners and their grants, ADR 0028 F3): a device sync must not cut
    a friend's box off, and keeps nothing more, so a friend removed from the live rules stays removed.
    Live rules Kiboto cannot read keep no friend; neither do new rules a friend's box would be let in
    wider by (never Kiboto's own)."""
    try:
        live = fed_policy.read(live_text) if live_text else {}
    except fed_policy.PolicyRefused:
        return doc
    found = live.get("tagOwners")
    owners = {k: v for k, v in found.items() if fed_policy.short_of(k)} if isinstance(found, dict) else {}
    rules = [r for r in live.get("grants") or [] if fed_policy.ours(r)] if isinstance(live.get("grants"), list) else []
    if not owners and not rules:
        return doc
    why = fed_policy.refused(doc)
    if why:
        logger.warning("[Headscale] friends' boxes left out of the new access rules: %s", why)
        return doc
    out = dict(doc)
    out["tagOwners"] = {**(doc.get("tagOwners") or {}), **owners}
    out["grants"] = [*(doc.get("grants") or []), *rules]
    return out


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def apply(doc: dict[str, Any], api: Any, now: float | None = None) -> str:
    """Puts these rules in force: "" when they are (or already were), else why Headscale refused
    them (the old rules stay). Needs the server running: Headscale checks the file first."""
    now = time.time() if now is None else now
    etc = headscale_server.folders()["etc"]
    live, nxt = os.path.join(etc, LIVE), os.path.join(etc, NEXT)
    with _lock, locked_json(live):  # fed_headscale writes the friends' part under the same lock
        before = _read(live)
        text = render(with_friends_kept(doc, before))
        if before == text:
            return ""
        check = getattr(api, "check_policy", None)
        if check is None:
            why = "Kiboto can't check access rules on this version of Headscale."
        else:
            atomic_write_text(nxt, text, mode=0o640)
            inside = os.path.join(os.path.dirname(headscale_config.POLICY_PATH), NEXT)
            try:
                why = str(check(inside) or "")
            except (OSError, ValueError, RuntimeError) as e:
                why = str(e) or "The access rules could not be checked."
        if why:
            with contextlib.suppress(OSError):
                os.unlink(nxt)
            headscale_state.update(policy_error=why[:400], policy_at=now)
            logger.warning("[Headscale] new access rules refused, the old ones stay: %s", why[:400])
            return why[:400]
        os.replace(nxt, live)
    headscale_server.reload()
    headscale_state.update(policy_error="", policy_at=now)
    logger.info("[Headscale] access rules written")
    return ""
