"""Friends' Kiboto across two owners' Headscale servers: the host's side (ADR 0028 batch F3; ADR 0029 H7).

The host is a box whose owner runs Kiboto's own Headscale (headscale_server) and whose NAS joined it as
`tag:nas` (headscale_join). Only one of the two owners needs it: the box that makes the invite hosts.
For each invite to a friend on another network it makes, through the server's admin interface on this
machine (headscale_api: no API key, no new root operation):

- a tag of the friend's own, `tag:kb-fed-<the invite id's first 8 hex signs>`, with its two grants in
  the policy (fed_policy): Headscale checks a copy first (`policy check`), then the copy is put in
  place and the server reads it again (SIGHUP);
- a single-use key for that tag that expires with the invite; its secret goes only into the invite.

The key is expired as soon as the invite is used, withdrawn or spent by wrong tries. The tag stays while
the invite is open, the pairing waits for the check numbers, or the friend stays paired; everything else
(the tag, its grants, any node that carries it) goes at the next tidy: at once after an unpairing, and
once an hour. Nothing here runs while Friends' Kiboto is off."""

from __future__ import annotations

import contextlib
import ipaddress
import math
import os
import time
from typing import Any

from backend.config import logger
from backend.fsutil import atomic_write_text, locked_json
from backend.services import (
    fed_pairing,
    fed_policy,
    headscale_api,
    headscale_config,
    headscale_server,
    headscale_state,
    peer_link,
)
from backend.services.peer_link import LinkError

KEY_ID = "key_id"  # in an invite's kept record: the Headscale key's id (never its secret)
NEXT = "policy-next.hujson"  # the copy Headscale checks before it is put in place
INSIDE_NEXT = "/etc/headscale/" + NEXT
TAILNET_V4 = ipaddress.ip_network("100.64.0.0/10")
FRESH_SECS = 120.0  # a tag made for an invite that is being written is kept this long by the tidy
_fresh: dict[str, float] = {}

WHY = {
    "no_server": "Turn on this NAS's own remote access server first (Away from home).",
    "server_down": "This NAS's own remote access server does not answer.",
    "not_joined": "Put this NAS on its own server first (the server's setup, step This NAS).",
}


def _api() -> Any:
    return headscale_api.adapter(headscale_server.MINOR)


def _policy_path() -> str:
    return os.path.join(headscale_server.folders()["etc"], "policy.hujson")


def host_address(api: Any) -> str:
    """This NAS's IPv4 address on its own server (its node tagged tag:nas); "" when it has none."""
    for node in api.nodes():
        if fed_policy.HOST_TAG not in node["tags"]:
            continue
        for ip in node["ips"]:
            with contextlib.suppress(ValueError):  # an address Headscale wrote oddly is not this NAS's
                if ipaddress.ip_address(ip) in TAILNET_V4:
                    return ip
    return ""


def can_host(api: Any = None) -> dict[str, Any]:
    """Whether this box can invite a friend on another network now ({can, why}: a key of WHY)."""
    if not headscale_state.is_on():
        return {"can": False, "why": "no_server"}
    try:
        ip = host_address(api or _api())
    except (headscale_api.HeadscaleApiError, ValueError):
        return {"can": False, "why": "server_down"}
    return {"can": bool(ip), "why": "" if ip else "not_joined"}


def hosts_now() -> bool:
    """fed_pairing's default way: Headscale invites while Friends' Kiboto is on and this box can host."""
    return peer_link.friends_enabled() and bool(can_host()["can"])


def wanted() -> set[str]:
    """The friends' tags something still holds: an open invite, a pairing waiting, a paired friend, or
    an invite being written right now."""
    kept = fed_pairing.pairings()
    recs = [*kept["invites"].values(), *kept["waiting"].values()]
    recs += [peer_link.link(item["id"]) or {} for item in peer_link.status()["links"]]
    now = time.monotonic()
    fresh = {s for s, at in _fresh.items() if now - at < FRESH_SECS}
    return {
        s for s in {str(r.get("fed_tag") or "") for r in recs} | fresh if fed_policy.short_of(fed_policy.TAG_PREFIX + s)
    }


def _read_doc() -> dict[str, Any]:
    try:
        with open(_policy_path(), encoding="utf-8") as f:
            text = f.read(4 << 20)
    except FileNotFoundError:
        text = headscale_config.POLICY_NOBODY
    except OSError:
        raise LinkError("policy", "The private network's rules cannot be read.") from None
    try:
        return fed_policy.read(text)
    except fed_policy.PolicyRefused as e:
        raise LinkError("policy", str(e)) from None


def _reload() -> None:
    """The server reads its policy again (Headscale reloads it on SIGHUP)."""
    from backend.docker_client import DockerError, docker_request

    try:
        st, _ = docker_request("POST", f"/containers/{headscale_api.CONTAINER}/kill?signal=HUP")
    except (DockerError, RuntimeError):  # RuntimeError: the socket is not there
        st = 0
    if st not in (204, 304):
        logger.warning("[Federation] Headscale was not told to read its rules again (%s)", st)


def _apply(doc: dict[str, Any], api: Any) -> None:
    """Checked by Headscale on a copy first, then put in place and read again by the server."""
    path = _policy_path()
    nxt = os.path.join(os.path.dirname(path), NEXT)
    atomic_write_text(nxt, fed_policy.render(doc), mode=0o640)
    try:
        check = getattr(api, "check_policy", None)
        why = check(INSIDE_NEXT) if check else ""
        if why:
            raise LinkError("policy", f"Headscale refused the rules for friends' boxes: {why[-200:]}")
        os.replace(nxt, path)
    finally:
        with contextlib.suppress(FileNotFoundError):  # put in place, or refused: gone either way
            os.unlink(nxt)
    _reload()


def set_friends(shorts: set[str], api: Any) -> bool:
    """The policy with exactly these friends' tags, written only when it differs. True when it changed.
    Adding one is refused (LinkError "policy") where the household's own rules would let it in wider."""
    with locked_json(_policy_path()):
        doc = _read_doc()
        now = fed_policy.friends_in(doc)
        if now == shorts:
            return False
        try:
            new = fed_policy.with_friends(doc, sorted(shorts), check=bool(shorts - now))
        except fed_policy.PolicyRefused as e:
            raise LinkError("policy", str(e)) from None
        _apply(new, api)
    return True


def prepare_invite(iid: str, expires: int, api: Any = None, now: float | None = None) -> dict[str, Any]:
    """The host's part of a Headscale invite (fed_pairing.HOSTS): this NAS's address on its own server,
    the server's name and a single-use key for the friend's new tag, and what the invite keeps (the tag
    and the key's id). LinkError when this box cannot host."""
    if not peer_link.friends_enabled():
        raise LinkError("off", "Turn on Friends' Kiboto first.")
    if not headscale_state.is_on():
        raise LinkError("no_server", WHY["no_server"])
    api = api or _api()
    try:
        ip = host_address(api)
    except (headscale_api.HeadscaleApiError, ValueError):
        raise LinkError("server_down", WHY["server_down"]) from None
    if not ip:
        raise LinkError("not_joined", WHY["not_joined"])
    short = iid[:8]
    _fresh[short] = time.monotonic()
    set_friends(wanted() | {short}, api)
    left = float(expires) - (time.time() if now is None else now)
    minutes = max(1, min(headscale_api.MAX_KEY_MINUTES, math.ceil(left / 60)))
    try:
        key = api.create_key(tags=[fed_policy.tag(short)], minutes=minutes)
    except (headscale_api.HeadscaleApiError, ValueError) as e:
        _fresh.pop(short, None)
        tidy(api)
        raise LinkError("headscale", f"Headscale made no key for the friend's box: {e}") from None
    extra = fed_pairing.pack_headscale(str(headscale_state.state()["hostname"]), key["key"])
    return {"ip": ip, "extra": extra, "kept": {"fed_tag": short, KEY_ID: str(key.get("id") or "")}}


def invite_gone(rec: dict[str, Any]) -> None:
    """An invite was used, withdrawn or spent by wrong tries: its key can make no node any more (and its
    tag stays only while a pairing or a link holds it)."""
    _fresh.pop(str(rec.get("fed_tag") or ""), None)
    key_id = str(rec.get(KEY_ID) or "")
    if not key_id or not headscale_state.is_on():
        return
    try:
        _api().expire_key(key_id)
    except (headscale_api.HeadscaleApiError, ValueError) as e:
        logger.info("[Federation] a friend's Headscale key was not expired (it runs out anyway): %s", e)


def tidy(api: Any = None) -> int:
    """Friends' tags and grants nothing holds any more go from the policy, and nodes that carry only
    such tags are deleted. How many nodes went. Never raises."""
    if not headscale_state.is_on():
        return 0
    keep, gone = wanted(), 0
    try:
        api = api or _api()
        set_friends(keep, api)
        for node in api.nodes():
            shorts = {fed_policy.short_of(t) for t in node["tags"]} - {""}
            if shorts and not shorts & keep and node["id"]:
                api.delete_node(node["id"])
                gone += 1
    except (headscale_api.HeadscaleApiError, LinkError, OSError, ValueError) as e:
        logger.warning("[Federation] friends' boxes on this NAS's server were not tidied: %s", e)
    return gone


def on_unpair(_peer: str) -> None:
    tidy()


def health(api: Any = None) -> dict[str, Any]:
    """What the card shows on the host: whether it can invite a friend on another network, and each
    friend's node on this NAS's server (there, online, last seen)."""
    hosting = can_host(api)
    friends = []
    mine = {}
    for item in peer_link.status()["links"]:
        rec = peer_link.link(item["id"]) or {}
        if rec.get("fed_tag"):
            mine[item["id"]] = rec
    nodes: list[dict[str, Any]] = []
    if mine and hosting["why"] != "no_server":
        with contextlib.suppress(headscale_api.HeadscaleApiError, ValueError):  # the server is down: none seen
            nodes = (api or _api()).nodes()
    for peer, rec in sorted(mine.items()):
        tag = fed_policy.TAG_PREFIX + str(rec["fed_tag"])
        node = next((n for n in nodes if tag in n["tags"]), None)
        friends.append(
            {
                "id": peer,
                "name": rec.get("name") or "",
                "role": "host",
                "node": node is not None,
                "online": bool(node and node["online"]),
                "last_seen": node["last_seen"] if node else 0,
            }
        )
    return {"host": hosting, "friends": friends}


fed_pairing.HOSTS[fed_pairing.HEADSCALE] = prepare_invite
fed_pairing.CAN_HOST[:] = [hosts_now]
if invite_gone not in fed_pairing.ON_INVITE_GONE:
    fed_pairing.ON_INVITE_GONE.append(invite_gone)
if on_unpair not in fed_pairing.ON_UNPAIR:
    fed_pairing.ON_UNPAIR.append(on_unpair)
