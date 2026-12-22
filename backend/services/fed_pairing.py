"""Friends' Kiboto (ADR 0028, batch F2): pairing two households' boxes by invite and check numbers.

1. The host makes an invite (a superadmin, with their password): `kbinv1:` and base32 of a few
   bytes: how its box is reached, a 128-bit secret, the expiry (24 hours) and the first bytes of
   the host's box key's hash. It works once; five wrong tries spend it.
2. The guest takes the invite and asks the host's listener (`POST /fed/v1/pair`). Each side sends
   its box key and a fresh X25519 key, with an HMAC keyed from the invite secret (HA's scheme) and a
   signature of its box key; the guest checks the host's key against the invite.
3. Both screens show the same check numbers (4 groups of 3 digits, from the hash of everything
   exchanged). The owners read them to each other on a call; each presses *They match* on their own
   box, which keeps the link (peer_link) and tells the other box. Until both have, the pairing waits.

How a box is reached is the invite's transport: the same tailnet (the host's tailnet address and port
8095, F2), or across two owners' Headscale servers (F3): the host's Headscale address and a single-use
key for one tagged node follow the address (pack_headscale), and the guest joins with a small tunnel
of its own. fed_headscale (the host's side) and fed_tunnel (the guest's) register themselves in
HOSTS, TRANSPORTS, POSTERS, ON_INVITE_GONE and ON_UNPAIR, so this module imports neither.

Every friend starts at *Known*; what a friend's box may do here (peer_link.GRANTS) is set on this
box. Unpair tells the other box; Block does not, and its box key can never link here again.

The household's own boxes (ADR 0030, batch M6) pair by the same ceremony, with `kind` "household":
the invite's transport is HOUSEHOLD (the host's web port at a home network or tailnet address, never a
name), its words and proofs are bound to that kind (a friend's invite never pairs a household box, and
the other way round), both boxes need Manage several boxes on (never Friends' Kiboto), the pairing
request goes to the web port (HOUSEHOLD_PAIR_PATH), and the link lands with origin `household` and the
grant `household` (never watch or manage). Its security log lines are boxes.* (refusals on both boxes).
boxes_pair says how this box is reached and offers it to the Boxes window."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import struct
import time
from collections.abc import Callable
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey,
    X25519PublicKey,
)  # gitleaks:allow (an import, not a key)
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from backend import secret_box
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.rate_limit import hit, waiting
from backend.services import peer_link
from backend.services.peer_link import LinkError

PAIRING_FILE = os.path.join(DATA_DIR, peer_link.FED_DIR, "pairing.json")  # invites, pairings waiting
PREFIX = "kbinv1:"
PAIR_PATH = "/fed/v1/pair"
INVITE_SECS = 86400
WAIT_SECS = 1800  # a pairing whose check numbers were not confirmed is dropped after this
INVITE_TRIES = 5
MAX_INVITES = 3
MAX_FRIENDS = 8
TAILNET = 0  # the invite's transport: the same tailnet (F2)
HEADSCALE = 1  # across two owners' Headscale servers: the guest joins the host's as one tagged node (F3)
HOUSEHOLD = 2  # a box of the household (ADR 0030 M6): its web port at a home network or tailnet address
WAYS = {TAILNET: "tailnet", HEADSCALE: "headscale", HOUSEHOLD: "household"}
FRIEND = "friend"
HOME_BOX = "household"
KINDS = (FRIEND, HOME_BOX)
HOUSEHOLD_PAIR_PATH = "/api/boxes/pairing/answer"  # the web port: household calls never use 8095
HOUSEHOLD_CALL_PATH = "/api/fleet/peer/call"
MAX_HOUSEHOLD = 8
_EVENTS = {FRIEND: "federation", HOME_BOX: "boxes"}
BAD_TRIES = (20, 600.0)  # pairing requests that fail, per address: then refused for a while
_ID = re.compile(r"^[a-f0-9]{16}$")

# transport number -> how this box reaches the host of such an invite: its listener's base URL
Reach = Callable[[dict[str, Any]], str]
TRANSPORTS: dict[int, Reach] = {}
# what else goes when a friend is unpaired or blocked (F3: the tunnel and the Headscale node)
ON_UNPAIR: list[Callable[[str], None]] = []
# transport number -> what the host puts in such an invite (iid, expiry) -> ip, extra, and what it keeps
HOSTS: dict[int, Callable[[str, int], dict[str, Any]]] = {}
# transport number -> how the guest sends the pairing request to the host of such an invite
POSTERS: dict[int, Callable[[dict[str, Any]], peer_link.Sender]] = {}
# an invite used up or withdrawn (its kept record): F3 expires its Headscale key
ON_INVITE_GONE: list[Callable[[dict[str, Any]], None]] = []
# whether this box hosts friends on another network now (fed_headscale registers it)
CAN_HOST: list[Callable[[], bool]] = []
# link fields a pairing's transport adds and renewing the link keeps
KEPT_FIELDS = ("both", "transport", "fed_tag", "fed_tunnel")
# what a pairing for a restore from a friend (F5) keeps until the backup is claimed: on the host the friend
# whose backup it is (restore_for), on the new box that it restores (restoring); both the transcript's hash
RESTORE_FIELDS = ("restore_for", "restoring", "pair_said")


def _now() -> float:
    return time.time()


# --- the invite --------------------------------------------------------------------------------------
def _check(raw: bytes) -> bytes:
    return hashlib.sha256(b"kiboto-fed-v1-invite|" + raw).digest()[:2]


def encode(inv: dict[str, Any]) -> str:
    """The invite as text: kbinv1: and base32 of version, transport, expiry, secret, the host key's
    hash (13 bytes), its address and port, what the transport adds, and 2 check bytes."""
    ip = ipaddress.ip_address(inv["ip"])
    raw = struct.pack(">BBI", 1, int(inv["t"]), int(inv["expires"])) + inv["secret"] + inv["fp"]
    raw += bytes([ip.version]) + ip.packed + struct.pack(">H", int(inv["port"])) + bytes(inv.get("extra") or b"")
    return PREFIX + base64.b32encode(raw + _check(raw)).decode().rstrip("=")


def decode(text: str) -> dict[str, Any]:
    """The invite's parts; LinkError "bad_invite" for text that is not a whole invite."""
    bad = LinkError("bad_invite", "That is not a whole invite: copy all of it, starting with kbinv1.")
    body = re.sub(r"[\s-]", "", str(text or "")).upper()
    if not body.startswith(PREFIX.upper()):
        raise bad
    body = body[len(PREFIX) :]
    try:
        raw = base64.b32decode(body + "=" * (-len(body) % 8))
    except ValueError:
        raise bad from None
    if len(raw) < 44 or not hmac.compare_digest(_check(raw[:-2]), raw[-2:]):
        raise bad
    raw = raw[:-2]
    version, transport, expires = struct.unpack(">BBI", raw[:6])
    size = {4: 4, 6: 16}.get(raw[35], 0)
    if version != 1 or not size or len(raw) < 36 + size + 2:
        raise bad
    ip = ipaddress.ip_address(raw[36 : 36 + size])
    (port,) = struct.unpack(">H", raw[36 + size : 38 + size])
    return {
        "t": transport,
        "expires": expires,
        "secret": raw[6:22],
        "fp": raw[22:35],
        "ip": str(ip),
        "port": port,
        "extra": raw[38 + size :],
    }


def invite_id(secret: bytes) -> str:
    return hashlib.sha256(b"kiboto-fed-v1-invite-id|" + secret).hexdigest()[:16]


def _key_hash(box_pub: str) -> bytes:
    return hashlib.sha256(base64.b64decode(box_pub)).digest()[:13]


def _url(ip: str, port: int) -> str:
    addr = ipaddress.ip_address(ip)
    addr = getattr(addr, "ipv4_mapped", None) or addr
    return f"http://[{addr}]:{port}" if addr.version == 6 else f"http://{addr}:{port}"


TAILNETS = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))


def _same_tailnet(inv: dict[str, Any]) -> str:
    """A same-tailnet invite names a tailnet address: this box never asks anything else for it."""
    if not any(ipaddress.ip_address(inv["ip"]) in net for net in TAILNETS):
        raise LinkError("bad_invite", "That invite does not name a tailnet address.")
    return _url(inv["ip"], inv["port"])


TRANSPORTS[TAILNET] = _same_tailnet


def household_address(ip: str) -> bool:
    """A home network address (a private one: not loopback, link-local, multicast or unspecified) or a
    tailnet address: the only addresses a household box is paired at. No names are looked up."""
    try:
        addr = ipaddress.ip_address(str(ip))
    except ValueError:
        return False
    addr = getattr(addr, "ipv4_mapped", None) or addr
    if any(addr in net for net in TAILNETS):
        return True
    odd = addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_unspecified
    return addr.is_private and not odd


def _household(inv: dict[str, Any]) -> str:
    """A household invite names a home network or tailnet address and the host's web port."""
    if not household_address(inv["ip"]) or not 0 < int(inv["port"]) < 65536:
        raise LinkError("bad_invite", "That invite does not name a home network or tailnet address.")
    return _url(inv["ip"], inv["port"])


TRANSPORTS[HOUSEHOLD] = _household
_HOST = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$")
_JOIN_KEY = re.compile(r"^[A-Za-z0-9_-]{16,200}$")


def pack_headscale(host: str, key: str) -> bytes:
    """What a Headscale invite adds after the address: its server's name and the single-use key."""
    if not _HOST.match(host) or not _JOIN_KEY.match(key):
        raise LinkError("bad_invite", "The Headscale server's name or key cannot go into an invite.")
    return bytes([len(host)]) + host.encode() + bytes([len(key)]) + key.encode()


def unpack_headscale(extra: bytes) -> tuple[str, str]:
    """The server's name and key of a Headscale invite; LinkError "bad_invite" when they don't read."""
    bad = LinkError("bad_invite", "That invite does not fit: check that all of it was copied.")
    try:
        n = extra[0]
        host = extra[1 : 1 + n].decode("ascii")
        m = extra[1 + n]
        key = extra[2 + n : 2 + n + m].decode("ascii")
    except (IndexError, UnicodeDecodeError):
        raise bad from None
    if len(extra) != 2 + n + m or not _HOST.match(host) or not _JOIN_KEY.match(key):
        raise bad
    return host, key


def my_address() -> str:
    """This box's own tailnet address ("" when Tailscale is not connected)."""
    from backend.services import remote_access

    try:
        ips = remote_access.status().get("ips") or []
    except (OSError, RuntimeError, ValueError):
        return ""
    return str(ips[0]) if ips else ""


# --- what is kept ------------------------------------------------------------------------------------
def _state() -> dict[str, Any]:
    data = read_json(PAIRING_FILE, {})
    data = data if isinstance(data, dict) else {}
    now = _now()
    invites = {k: v for k, v in (data.get("invites") or {}).items() if float(v.get("expires") or 0) > now}
    waiting_ = {k: v for k, v in (data.get("waiting") or {}).items() if float(v.get("expires") or 0) > now}
    return {"invites": invites, "waiting": waiting_}


def pairings() -> dict[str, dict[str, dict[str, Any]]]:
    """The open invites and the pairings waiting for the check numbers, as kept (secrets sealed):
    F3 reads which Headscale tags and tunnels they hold."""
    return _state()


def _save(data: dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(PAIRING_FILE), mode=0o700, exist_ok=True)
    atomic_write_json(PAIRING_FILE, data)


def _friends() -> dict[str, dict[str, Any]]:
    return {p: rec for p, rec in _links().items() if rec.get("origin") == "friend"}


def _links() -> dict[str, dict[str, Any]]:
    return {item["id"]: item for item in peer_link.status()["links"]}


def kind_of(rec: dict[str, Any]) -> str:
    """Whether a kept invite or pairing is a friend's or a household box's (older records: a friend's)."""
    return HOME_BOX if rec.get("kind") == HOME_BOX else FRIEND


def _audit(kind: str, event: str, detail: str, actor: str) -> None:
    peer_link.audit(f"{_EVENTS[kind]}.{event}", detail, actor)


def _need_on(kind: str = FRIEND) -> None:
    """Every friend operation: Friends' Kiboto's own switch, never Manage several boxes alone. Only
    what keeps a friend's box out works while it is off: withdrawing an invite, blocking, giving less.
    A household box's pairing: Manage several boxes, never Friends' Kiboto alone."""
    if kind == HOME_BOX:
        if not peer_link.boxes_enabled():
            raise LinkError("off", "Turn on Manage several boxes first.")
        return
    if not peer_link.friends_enabled():
        raise LinkError("off", "Turn on Friends' Kiboto first.")


def _room(kind: str = FRIEND) -> None:
    if kind == HOME_BOX:
        if sum(1 for rec in _links().values() if rec.get("origin") == HOME_BOX) >= MAX_HOUSEHOLD:
            raise LinkError(
                "too_many", f"This box is paired with {MAX_HOUSEHOLD} boxes of the household, the most it keeps."
            )
        return
    if len(_friends()) >= MAX_FRIENDS:
        raise LinkError("too_many", f"This box is paired with {MAX_FRIENDS} friends' boxes, the most it keeps.")


def _open_invites(data: dict[str, Any], kind: str) -> int:
    return sum(1 for rec in data["invites"].values() if kind_of(rec) == kind)


def make_invite(
    actor: str = "",
    how: str = "",
    kind: str = FRIEND,
    reach: tuple[str, int] | None = None,
    keep: dict[str, str] | None = None,
) -> dict[str, Any]:
    """A new invite for a friend's box: its text (for a message or a QR code), id, expiry and way
    ("tailnet", or "headscale" for a friend on another network; "" picks headscale where this box hosts).
    For a household box (`kind` HOME_BOX): `reach` is this box's (address, web port) as the other box
    reaches it (boxes_pair.reach_here). `keep`: what the invite's record carries to the pairing (F5:
    restore_for, the friend whose backup a new box of theirs may claim)."""
    _need_on(kind)
    _room(kind)
    secret = secrets.token_bytes(16)
    iid, expires = invite_id(secret), int(_now()) + INVITE_SECS
    way = HOUSEHOLD if kind == HOME_BOX else _way(how)
    with locked_json(PAIRING_FILE):
        if _open_invites(_state(), kind) >= MAX_INVITES:
            raise LinkError("too_many", f"{MAX_INVITES} invites are open: withdraw one first.")
    port = peer_link.PORT
    if way == HOUSEHOLD:
        if reach is None or not household_address(reach[0]):
            raise LinkError("no_address", "This box has no home network or tailnet address to put in an invite.")
        (ip, port), extra = reach, b""
        kept: dict[str, Any] = {"kind": HOME_BOX, "where": "tailnet" if _on_tailnet(ip) else "home"}
    elif way == HEADSCALE:
        made = HOSTS[HEADSCALE](iid, expires)  # LinkError when this box cannot host
        ip, extra, kept = made["ip"], made["extra"], made.get("kept") or {}
    else:
        ip, extra, kept = my_address(), b"", {}
        if not ip:
            raise LinkError("no_tailnet", "Connect this box to your tailnet first: the friend's box reaches it there.")
    inv = {"t": way, "expires": expires, "secret": secret, "fp": _key_hash(peer_link.box_public())}
    text = encode({**inv, "ip": ip, "port": port, "extra": extra})
    with locked_json(PAIRING_FILE):
        data = _state()
        if _open_invites(data, kind) >= MAX_INVITES:  # another was made meanwhile: counted again here
            _gone_invite(kept)
            raise LinkError("too_many", f"{MAX_INVITES} invites are open: withdraw one first.")
        data["invites"][iid] = {
            "secret": secret_box.seal(base64.b64encode(secret).decode()),
            "expires": expires,
            "tries": 0,
            "made_at": _now(),
            **kept,
            **{k: str(v) for k, v in (keep or {}).items() if k in RESTORE_FIELDS},
        }
        _save(data)
    how_ = kept.get("where") if way == HOUSEHOLD else WAYS[way]
    _audit(kind, "invited", f"invite {iid[:6]} ({how_}), until {time.ctime(expires)}", actor)
    out = {"invite": text, "id": iid, "expires": expires, "way": WAYS[way]}
    return {**out, "where": kept["where"]} if way == HOUSEHOLD else out


def _on_tailnet(ip: str) -> bool:
    try:
        return any(ipaddress.ip_address(ip) in net for net in TAILNETS)
    except ValueError:
        return False


def _way(how: str) -> int:
    """The transport of a new invite: asked for, or Headscale where this box can host friends."""
    if how == "tailnet":
        return TAILNET
    if how == "headscale":
        if HEADSCALE not in HOSTS:
            raise LinkError("transport", "This box cannot invite a friend on another network.")
        return HEADSCALE
    if how:
        raise LinkError("bad_way", "Unknown way to invite.")
    return HEADSCALE if HEADSCALE in HOSTS and CAN_HOST and CAN_HOST[0]() else TAILNET


def _gone_invite(rec: dict[str, Any]) -> None:
    for hook in list(ON_INVITE_GONE):
        try:
            hook(rec)
        except (OSError, RuntimeError, ValueError, LinkError) as e:
            logger.warning("[Federation] cleaning up after an invite failed: %s", e)


def withdraw(iid: str, actor: str = "", kind: str = FRIEND) -> bool:
    with locked_json(PAIRING_FILE):
        data = _state()
        rec = data["invites"].get(iid)
        if rec is not None and kind_of(rec) == kind:
            data["invites"].pop(iid)
        else:
            rec = None
        _save(data)
    if rec is not None:
        _gone_invite(rec)
        _audit(kind, "invite_withdrawn", f"invite {iid[:6]}", actor)
    return rec is not None


# --- the handshake -----------------------------------------------------------------------------------
# why the friend's box refused, said here (its own words are not shown)
THEIRS = {
    "no_invite": "That invite was used, withdrawn or ran out. Ask for a new one.",
    "bad_invite": "That invite does not fit: check that all of it was copied.",
    "blocked": "The friend's box does not accept this box.",
    "already": "These two boxes are already paired.",
    "too_many": "The friend's box is paired with as many boxes as it keeps.",
    "self": "That is this box's own invite: send it to your friend.",
    "off": "Friends' Kiboto is off on the friend's box.",
    "busy": "The friend's box refuses for a while after failed tries. Try again later.",
    "old": "The friend's box runs an older Kiboto that cannot pair this way.",
    "unreachable": "The friend's box did not answer: is it on and connected to the tailnet?",
}
# the same for a box of the household (ADR 0030 M6)
THEIRS_HOUSEHOLD = {
    "no_invite": "That invite was used, withdrawn or ran out. Make a new one on the other box.",
    "bad_invite": "That invite does not fit: check that all of it was copied.",
    "blocked": "The other box does not accept this box.",
    "already": "These two boxes are already paired.",
    "already_friend": "These two boxes are already paired as friends' boxes. A friend's box can't also be a box of "
    "this household, so the invite was not used.",
    "too_many": "The other box is paired with as many boxes as it keeps.",
    "self": "That is this box's own invite: take it on the other box.",
    "off": "Manage several boxes is off on the other box.",
    "busy": "The other box refuses for a while after failed tries. Try again later.",
    "old": "The other box runs an older Kiboto that cannot pair this way.",
    "unreachable": "The other box did not answer: is it on, at home or on the tailnet?",
    "outside": "The other box pairs only with boxes on the home network or the tailnet.",
}


def _hkdf(secret: bytes, salt: bytes | None, info: str) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=info.encode()).derive(secret)


def _invite_key(secret: bytes) -> bytes:
    return _hkdf(secret, None, f"kiboto-fed-v1-invite|{invite_id(secret)}")


def _mac(key: bytes, *parts: str) -> str:
    return hmac.new(key, "|".join(parts).encode(), hashlib.sha256).hexdigest()


def _x_pub(private: X25519PrivateKey) -> str:
    raw = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode()


def _exchange(private: X25519PrivateKey, their: str) -> bytes:
    try:
        return private.exchange(X25519PublicKey.from_public_bytes(base64.b64decode(their, validate=True)))
    except (ValueError, TypeError) as e:
        raise LinkError("bad_pair", "The other box sent a key that cannot be used.") from e


def transcript(iid: str, host: dict[str, str], guest: dict[str, str], kind: str = FRIEND) -> bytes:
    """The hash of everything both boxes said: both ids, box keys and fresh keys, and the kind of
    pairing (a household box's is never a friend's: the check numbers and proofs differ)."""
    label = "kiboto-boxes-v1-pair" if kind == HOME_BOX else "kiboto-fed-v1-pair"
    text = "|".join(
        [label, iid, host["box_id"], guest["box_id"], host["box_pub"], guest["box_pub"]]
        + [host["x_pub"], guest["x_pub"]]
    )
    return hashlib.sha256(text.encode()).digest()


def numbers(said: bytes) -> str:
    """Four groups of three digits from the transcript's hash (about 40 bits), read aloud on a call."""
    n = int.from_bytes(said[:5], "big") % 10**12
    digits = f"{n:012d}"
    return " ".join(digits[i : i + 3] for i in range(0, 12, 3))


def _link_key(shared: bytes, ikey: bytes, host: str, guest: str) -> bytes:
    return _hkdf(shared, ikey, f"kiboto-fed-v1-link|{host}|{guest}")


def _offer_text(iid: str, box_id: str, x_pub: str, box_pub: str, reach: str = "") -> str:
    """What the guest signs and proves. A household box's offer also names where the host reaches it
    (its address and web port), so that cannot be changed on the way."""
    if reach:
        return f"kiboto-boxes-v1-pair-offer|{iid}|{box_id}|{x_pub}|{box_pub}|{reach}"
    return f"kiboto-fed-v1-pair-offer|{iid}|{box_id}|{x_pub}|{box_pub}"


def _reach_text(said: Any) -> str:
    """Where a household guest says it is reached: "ip|port", a home network or tailnet address only."""
    ip, port = str(said.get("ip") or ""), said.get("port")
    if not household_address(ip) or not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536:
        raise LinkError("bad_pair", "That is not a pairing request of this version.")
    return f"{ipaddress.ip_address(ip)}|{port}"


_SHAPE = {
    "i": re.compile(r"^[a-f0-9]{16}$"),
    "box_id": _ID,
    "box_pub": re.compile(r"^[A-Za-z0-9+/]{43}=$"),
    "x_pub": re.compile(r"^[A-Za-z0-9+/]{43}=$"),
    "sig": re.compile(r"^[A-Za-z0-9+/]{86}==$"),
    "proof": re.compile(r"^[a-f0-9]{64}$"),
}


def _shaped(said: Any, need: tuple[str, ...]) -> dict[str, str]:
    if not isinstance(said, dict) or said.get("v") != 1:
        raise LinkError("bad_pair", "That is not a pairing request of this version.")
    out = {k: str(said.get(k) or "") for k in need}
    if not all(_SHAPE[k].match(out[k]) for k in need):
        raise LinkError("bad_pair", "That is not a pairing request of this version.")
    out["name"] = re.sub(r"[\x00-\x1f]", "", str(said.get("name") or "Kiboto"))[:64] or "Kiboto"
    return out


def _wait(
    peer: str,
    role: str,
    who: dict[str, str],
    key: bytes,
    url: str,
    said: bytes,
    transport: str = "tailnet",
    **extra: str,
) -> dict[str, Any]:
    """Keeps a pairing until both owners compared the check numbers (WAIT_SECS); `extra`: the link
    fields its transport adds (fed_tag on the host, fed_tunnel on the guest), and `kind` for a household
    box's pairing."""
    rec = {
        "role": role,
        "name": who["name"],
        "box_pub": who["box_pub"],
        "url": url,
        "link_key": secret_box.seal(base64.b64encode(key).decode()),
        "numbers": numbers(said),
        "expires": _now() + WAIT_SECS,
        "transport": transport,
        **extra,
    }
    with locked_json(PAIRING_FILE):
        data = _state()
        data["waiting"][peer] = rec
        _save(data)
    return _shown(peer, rec)


def _shown(peer: str, rec: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": peer,
        "name": rec["name"],
        "fingerprint": peer_link.fingerprint(rec["box_pub"]),
        "numbers": rec["numbers"],
        "role": rec["role"],
        "expires": rec["expires"],
        "restore": bool(rec.get("restore_for") or rec.get("restoring")),
    }


def _not_me(box_id: str, box_pub: str, kind: str = FRIEND) -> None:
    if box_id == peer_link.my_id() or box_pub == peer_link.box_public():
        raise LinkError("self", "A box cannot pair with itself.")
    if peer_link.is_blocked(box_pub):
        raise LinkError("blocked", "That box was blocked on this box.")
    rec = peer_link.link(box_id)
    if rec is not None:
        raise _already(rec, kind)


def _already(rec: dict[str, Any], kind: str) -> LinkError:
    """Two boxes linked already (in any way, ADR 0030 M6): a friend's box never becomes a household box.
    Said with the kind of link they have when a household pairing meets a friend's."""
    if kind == HOME_BOX and rec.get("origin") == "friend":
        return LinkError("already_friend", THEIRS_HOUSEHOLD["already_friend"])
    return LinkError("already", "These two boxes are already paired.")


def _linked_already(inv: dict[str, Any], kind: str) -> None:
    """The box that made the invite is linked here already: said before anything is sent to it, so its
    invite stays unused there."""
    for peer in _links():
        rec = peer_link.link(peer) or {}
        pub = str(rec.get("box_pub") or "")
        with contextlib.suppress(ValueError, TypeError):
            if pub and hmac.compare_digest(_key_hash(pub), inv["fp"]):
                raise _already(rec, kind)


def answer_pair(said: Any, address: str, kind: str = FRIEND) -> dict[str, Any]:
    """The host's side (its listener, POST /fed/v1/pair; a household box's on the web port, kind
    HOME_BOX): checks the invite's proof, answers with its own half and keeps the pairing waiting for
    the check numbers. The invite is used up. A household box's refusals go into the security log."""
    who = "fed.pair:ip:" + address
    try:
        _need_on(kind)
        wait = waiting(who, *BAD_TRIES)
        if wait:
            raise LinkError("busy", "Too many pairing requests that failed.", wait)
        try:
            guest = _shaped(said, ("i", "box_id", "box_pub", "x_pub", "sig", "proof"))
            if kind == HOME_BOX:
                guest["reach"] = _reach_text(said)
            return _answer_pair(guest, address, kind)
        except LinkError:
            hit(who, *BAD_TRIES)
            raise
    except LinkError as e:
        if kind == HOME_BOX:
            _audit(kind, "pair_refused", f"a pairing request from {address}: {e.key}", "")
        raise


def _spend(
    iid: str, guest: dict[str, str], kind: str = FRIEND, check: Callable[[], None] | None = None
) -> tuple[bytes, dict[str, Any]]:
    """The invite's secret and kept record when the guest's proof and signature are right; LinkError
    otherwise (a wrong one counts: after INVITE_TRIES the invite is gone). Used up when it works, and
    only then: `check` (the guest is not this box, not blocked, not linked already, and there is room)
    runs once the proof is right, and its refusal leaves the invite as it was. An invite of the other
    kind (a friend's at the household's door, or the other way round) is not one."""
    gone = LinkError("no_invite", "That invite was used, withdrawn or ran out. Ask for a new one.")
    with locked_json(PAIRING_FILE):
        data = _state()
        inv = data["invites"].get(iid)
        if inv is None or kind_of(inv) != kind:
            raise gone
        secret = base64.b64decode(secret_box.unseal(inv["secret"]))
        offer = _offer_text(iid, guest["box_id"], guest["x_pub"], guest["box_pub"], guest.get("reach", ""))
        right = hmac.compare_digest(guest["proof"], _mac(_invite_key(secret), "guest", offer))
        if not right or not peer_link.verify(guest["box_pub"], offer, guest["sig"]):
            inv["tries"] = int(inv.get("tries") or 0) + 1
            spent = inv["tries"] >= INVITE_TRIES
            if spent:
                data["invites"].pop(iid)
            _save(data)
            if spent:
                _gone_invite(inv)
            raise LinkError("bad_invite", "That invite does not fit: check that all of it was copied.")
        if check is not None:
            check()
        data["invites"].pop(iid)
        _save(data)
    _gone_invite(inv)
    return secret, inv


def _answer_pair(guest: dict[str, str], address: str, kind: str = FRIEND) -> dict[str, Any]:
    def check() -> None:
        _not_me(guest["box_id"], guest["box_pub"], kind)
        _room(kind)

    secret, inv = _spend(guest["i"], guest, kind, check)
    private = X25519PrivateKey.generate()
    host = {"box_id": peer_link.my_id(), "box_pub": peer_link.box_public(), "x_pub": _x_pub(private)}
    said = transcript(guest["i"], host, guest, kind)
    ikey = _invite_key(secret)
    key = _link_key(_exchange(private, guest["x_pub"]), ikey, host["box_id"], guest["box_id"])
    extra = {"fed_tag": str(inv["fed_tag"])} if inv.get("fed_tag") else {}
    way = "headscale" if extra else "tailnet"
    if kind == HOME_BOX:  # the household box's web port, where it said it is reached
        ip, port = guest["reach"].rsplit("|", 1)
        url, way, extra = _url(ip, int(port)), "tailnet" if _on_tailnet(ip) else "home", {"kind": HOME_BOX}
    else:
        url = _url(address, peer_link.PORT)
        if inv.get("restore_for"):  # a restore invite (F5): the new box claims that friend's backup once paired
            extra.update(restore_for=str(inv["restore_for"]), pair_said=said.hex())
    _wait(guest["box_id"], "host", guest, key, url, said, way, **extra)
    _audit(kind, "invite_used", f"{guest['name']} ({peer_link.fingerprint(guest['box_pub'])})", "")
    return {
        "v": 1,
        **host,
        "name": peer_link.my_name(),
        "proof": _mac(ikey, "host", said.hex()),
        "sig": peer_link.sign("kiboto-fed-v1-pair-answer|" + said.hex()),
    }


def join(
    text: str,
    actor: str = "",
    post: peer_link.Sender | None = None,
    kind: str = FRIEND,
    reach: tuple[str, int] | None = None,
    restoring: bool = False,
) -> dict[str, Any]:
    """The guest's side: takes an invite, asks the host and keeps the pairing waiting for the check
    numbers. What to show: the other box's name, fingerprint and the check numbers. A household box's
    (`kind` HOME_BOX) also says where the host reaches it (`reach`: its address and web port); the
    host's refusal goes into the security log. `restoring`: a restore invite (F5): once paired, this box
    claims its backup there with the friend backup code."""
    try:
        return _join(text, actor, post, kind, reach, restoring)
    except LinkError as e:
        if kind == HOME_BOX:
            _audit(kind, "pair_refused", f"taking an invite: {e.key}", actor)
        raise


def _invite_for(text: str, kind: str) -> dict[str, Any]:
    """The invite's parts when it is one this kind of pairing takes."""
    inv = decode(text)
    if inv["expires"] <= _now():
        raise LinkError("expired", "That invite ran out. Ask for a new one.")
    if kind == HOME_BOX and inv["t"] != HOUSEHOLD:
        raise LinkError(
            "friend_invite", "That invite is for a friend's box: take it in Friends' Kiboto on Away from home."
        )
    if kind == FRIEND and inv["t"] == HOUSEHOLD:
        raise LinkError("household_invite", "That invite is for a box of this household: take it in the Boxes window.")
    if hmac.compare_digest(inv["fp"], _key_hash(peer_link.box_public())):
        mine = "take it on the other box" if kind == HOME_BOX else "send it to your friend"
        raise LinkError("self", f"That is this box's own invite: {mine}.")
    return inv


def _join(
    text: str,
    actor: str,
    post: peer_link.Sender | None,
    kind: str,
    reach_me: tuple[str, int] | None,
    restoring: bool = False,
) -> dict[str, Any]:
    _need_on(kind)
    inv = _invite_for(text, kind)
    _linked_already(inv, kind)
    reach = TRANSPORTS.get(inv["t"])
    if reach is None:
        raise LinkError("transport", "That invite needs a newer Kiboto on this box.")
    _room(kind)
    base, iid, private = reach(inv), invite_id(inv["secret"]), X25519PrivateKey.generate()
    send = post or (POSTERS[inv["t"]](inv) if inv["t"] in POSTERS else peer_link.post)
    me = {"box_id": peer_link.my_id(), "box_pub": peer_link.box_public(), "x_pub": _x_pub(private)}
    where: dict[str, Any] = {}
    if kind == HOME_BOX:
        if reach_me is None or not household_address(reach_me[0]):
            raise LinkError("no_address", "This box has no home network or tailnet address the other box reaches.")
        where = {"ip": str(ipaddress.ip_address(reach_me[0])), "port": int(reach_me[1])}
    offer = _offer_text(iid, me["box_id"], me["x_pub"], me["box_pub"], _reach_text(where) if where else "")
    ikey = _invite_key(inv["secret"])
    asked = {"v": 1, "i": iid, **me, "name": peer_link.my_name(), "sig": peer_link.sign(offer), **where}
    asked["proof"] = _mac(ikey, "guest", offer)
    words = THEIRS_HOUSEHOLD if kind == HOME_BOX else THEIRS
    try:
        answered = send(base + (HOUSEHOLD_PAIR_PATH if kind == HOME_BOX else PAIR_PATH), asked)
    except LinkError as e:
        raise LinkError(e.key, words.get(e.key, "The other box refused the invite.")) from None
    host = _shaped(answered, ("box_id", "box_pub", "x_pub", "sig", "proof"))
    if not hmac.compare_digest(_key_hash(host["box_pub"]), inv["fp"]):
        raise LinkError("bad_pair", "The box that answered is not the one in the invite.")
    said = transcript(iid, host, me, kind)
    good = hmac.compare_digest(host["proof"], _mac(ikey, "host", said.hex()))
    if not good or not peer_link.verify(host["box_pub"], "kiboto-fed-v1-pair-answer|" + said.hex(), host["sig"]):
        raise LinkError("bad_pair", "The box that answered could not show it made the invite.")
    _not_me(host["box_id"], host["box_pub"], kind)
    key = _link_key(_exchange(private, host["x_pub"]), ikey, host["box_id"], me["box_id"])
    extra = {"fed_tunnel": iid[:8]} if inv["t"] == HEADSCALE else {}
    way = WAYS.get(inv["t"], "tailnet")
    if kind == HOME_BOX:
        way, extra = "tailnet" if _on_tailnet(inv["ip"]) else "home", {"kind": HOME_BOX}
    if restoring:
        extra.update(restoring="1", pair_said=said.hex())
    shown = _wait(host["box_id"], "guest", host, key, base, said, way, **extra)
    _audit(kind, "invite_taken", f"{host['name']} ({shown['fingerprint']})", actor)
    return shown


# --- the check numbers -------------------------------------------------------------------------------
def confirm(
    peer: str, match: bool, actor: str = "", send: peer_link.Sender | None = None, kind: str = FRIEND
) -> dict[str, Any]:
    """The owner compared the check numbers. They match: the link is kept here and the other box is
    told (it keeps its own when its owner confirms too). They don't: the pairing is dropped. A household
    box's link lands with origin `household` and the grant `household`: never watch or manage, which
    only that box's SuperAdmin gives (ADR 0030)."""
    _need_on(kind)
    with locked_json(PAIRING_FILE):
        data = _state()
        rec = data["waiting"].get(peer)
        if rec is not None and kind_of(rec) == kind:
            data["waiting"].pop(peer)
        else:
            rec = None
        _save(data)
    if rec is None:
        raise LinkError("not_found", "No pairing is waiting for that box (it may have run out).")
    fp = peer_link.fingerprint(rec["box_pub"])
    if not match:
        _audit(kind, "pair_refused", f"{rec['name']} ({fp}): the check numbers did not match", actor)
        return {"paired": False}
    key = base64.b64decode(secret_box.unseal(rec["link_key"]))
    home = kind == HOME_BOX
    peer_link.keep_link(
        peer,
        rec["box_pub"],
        key,
        name=rec["name"],
        url=rec["url"],
        path=HOUSEHOLD_CALL_PATH if home else peer_link.CALL_PATH,
        grants=["household"] if home else [],
        origin=HOME_BOX if home else "friend",
    )
    fields = {k: rec[k] for k in ("fed_tag", "fed_tunnel", *RESTORE_FIELDS) if rec.get(k)}
    peer_link.update(peer, both=False, transport=rec.get("transport") or "tailnet", **fields)
    _audit(kind, "paired", f"{rec['name']} ({fp})", actor)
    return {"paired": True, "both": tell_paired(peer, send)}


def tell_paired(peer: str, send: peer_link.Sender | None = None) -> bool:
    """Tells the other box this owner confirmed; True when it had confirmed too (both have the link)."""
    try:
        peer_link.call(peer, "fed.paired", {}, send=send)
    except LinkError as e:
        logger.info("[Federation] the other box has not confirmed yet: %s", e.key)
        return False
    peer_link.update(peer, both=True)
    return True


def _kind_of_link(rec: dict[str, Any]) -> str:
    """A friend's link or a household box's paired here (M6); LinkError for any other (RES-9, HA)."""
    origin = rec.get("origin")
    if origin == HOME_BOX:
        return HOME_BOX
    if origin != "friend":
        raise LinkError("not_friend", "Not a friend's box.")
    return FRIEND


def _op_paired(peer: str, _args: dict[str, Any], rec: dict[str, Any]) -> dict[str, Any]:
    _need_on(_kind_of_link(rec))
    peer_link.update(peer, both=True)
    return {"ok": True}


# --- trust, unpairing, blocking, renewing -------------------------------------------------------------
def _friend(peer: str) -> dict[str, Any]:
    rec = peer_link.link(peer)
    if rec is None or rec.get("origin") != "friend":
        raise LinkError("not_found", "No friend's box with that id is paired here.")
    return rec


def raises(peer: str, grants: list[str]) -> bool:
    """Whether these grants give that box more than it has now (that needs the password)."""
    now = set(_friend(peer).get("grants") or [])
    return bool(set(grants) - now)


def set_trust(peer: str, grants: list[str], actor: str = "") -> list[str]:
    rec = _friend(peer)
    unknown = [g for g in grants if g not in peer_link.GRANTS]
    if unknown:
        raise LinkError("bad_trust", f"Unknown trust: {', '.join(unknown)[:80]}.")
    before, after = list(rec.get("grants") or []), [g for g in peer_link.GRANTS if g in grants]
    if set(after) - set(before):
        _need_on()  # giving more; giving less keeps a friend's box out, so it works while off too
    peer_link.update(peer, grants=after)
    if before != after:
        said = f"{rec.get('name')}: {', '.join(after) or 'known'} (was {', '.join(before) or 'known'})"
        peer_link.audit("federation.trust_changed", said, actor)
    return after


def _gone(peer: str) -> None:
    peer_link.forget(peer, unpaired=True)
    for hook in list(ON_UNPAIR):
        try:
            hook(peer)
        except (OSError, RuntimeError, ValueError, LinkError) as e:
            logger.warning("[Federation] cleaning up after unpairing failed: %s", e)


def unpair(peer: str, actor: str = "", send: peer_link.Sender | None = None, kind: str = FRIEND) -> bool:
    """Unpairs a friend's box (a household box's paired in the Boxes window with `kind` HOME_BOX); it is
    told when it can be reached. True when it was told. A household box is unpaired here also while
    Manage several boxes is off: that only keeps it out."""
    if kind == HOME_BOX:
        rec = peer_link.link(peer)
        if rec is None or rec.get("origin") != HOME_BOX:
            raise LinkError("not_found", "No box of this household with that id was paired here.")
    else:
        _need_on()
        rec = _friend(peer)
    told = True
    try:
        peer_link.call(peer, "fed.unpair", {}, send=send)
    except LinkError:
        told = False
    _gone(peer)
    _audit(kind, "unpaired", f"{rec.get('name')} ({peer_link.fingerprint(rec['box_pub'])})", actor)
    return told


def _op_unpair(peer: str, _args: dict[str, Any], rec: dict[str, Any]) -> dict[str, Any]:
    kind = _kind_of_link(rec)
    if kind == FRIEND:
        _need_on()
    _gone(peer)
    detail = f"{rec.get('name')} ({peer_link.fingerprint(rec['box_pub'])}): the other box unpaired"
    _audit(kind, "unpaired", detail, "")
    return {"ok": True}


def block(peer: str, actor: str = "") -> str:
    """Blocks a friend's box (stolen or misbehaving): its key never links here again; it is not told."""
    rec = _friend(peer)
    fp = peer_link.block(rec["box_pub"], str(rec.get("name") or ""))
    _gone(peer)
    peer_link.audit("federation.blocked", f"{rec.get('name')} ({fp})", actor)
    return fp


def _renew_keys(link_key: bytes) -> tuple[bytes, bytes]:
    return hashlib.sha256(b"kiboto-fed-v1-renew|" + link_key).digest(), _hkdf(link_key, None, "kiboto-fed-v1-renew")


def _record(rec: dict[str, Any]) -> dict[str, Any]:
    keep = ("name", "url", "path", "grants", "origin")
    return {k: rec.get(k) or ("" if k != "grants" else []) for k in keep}


def _old_key(rec: dict[str, Any]) -> bytes:
    return base64.b64decode(secret_box.unseal(str(rec.get("link_key") or "")))


def renew(peer: str, actor: str = "", send: peer_link.Sender | None = None) -> None:
    """A new link key with that box, over the link it has (both box keys as pinned)."""
    _need_on()
    rec = peer_link.link(peer)
    if rec is None or rec.get("origin") != "friend":
        raise LinkError("not_found", "No friend's box with that id is paired here.")
    binding, proof = _renew_keys(_old_key(rec))
    private, offered = peer_link.offer(peer)
    said = peer_link.call(peer, "fed.renew", offered, send=send)
    if not isinstance(said, dict) or said.get("box_pub") != rec.get("box_pub"):
        raise LinkError("bad_link", "The other box answered with another box key.")
    extra = {k: rec[k] for k in KEPT_FIELDS if k in rec}
    peer_link.finish(peer, private, offered, said, binding, proof, **_record(rec))
    peer_link.update(peer, **extra)
    peer_link.audit("federation.renewed", f"{rec.get('name')} ({peer_link.fingerprint(rec['box_pub'])})", actor)


def _op_renew(peer: str, args: dict[str, Any], rec: dict[str, Any]) -> dict[str, Any]:
    if rec.get("origin") != "friend":
        raise LinkError("not_friend", "Not a friend's box.")
    _need_on()
    if args.get("box_pub") != rec.get("box_pub"):
        raise LinkError("bad_link", "That offer is not signed by the pinned box key.")
    binding, proof = _renew_keys(_old_key(rec))
    extra = {k: rec[k] for k in KEPT_FIELDS if k in rec}
    said = peer_link.answer(peer, args, binding, proof, **_record(rec))
    peer_link.update(peer, **extra)
    return said


peer_link.OPS.update(
    {
        "fed.paired": (_op_paired, "known"),
        "fed.unpair": (_op_unpair, "known"),
        "fed.renew": (_op_renew, "known"),
    }
)


# --- what the page shows -----------------------------------------------------------------------------
def status(kind: str = FRIEND) -> dict[str, Any]:
    """Open invites (id and expiry, never the text), pairings waiting for the check numbers, the
    friends' boxes and the blocked ones. No key, secret or address. A household box's pairing
    (`kind` HOME_BOX): its open invites (with where they are reached) and pairings waiting only."""
    data = _state()
    invites = sorted((k, v) for k, v in data["invites"].items() if kind_of(v) == kind)
    waiting_ = [_shown(k, v) for k, v in sorted(data["waiting"].items()) if kind_of(v) == kind]
    if kind == HOME_BOX:
        return {
            "invites": [{"id": k, "expires": v["expires"], "where": v.get("where") or "home"} for k, v in invites],
            "waiting": waiting_,
            "max": MAX_HOUSEHOLD,
        }
    return {
        "invites": [{"id": k, "expires": v["expires"]} for k, v in invites],
        "waiting": waiting_,
        "friends": list(_friends().values()),
        "blocked": [{"fingerprint": k, **v} for k, v in sorted(peer_link.blocked().items())],
        "max_friends": MAX_FRIENDS,
    }
