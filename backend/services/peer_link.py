"""Friends' Kiboto (ADR 0028, batch F1): the sealed link between Kiboto boxes.

High availability's link (`ha_link`) made for many peers. Each box has a box key (Ed25519, made the
first time the household switch "Friends' Kiboto" is turned on); its fingerprint is what two owners
compare. Each linked box has:

  - its box public key, pinned when the link was made;
  - a link key from an X25519 exchange, bound to what the pairing proved;
  - a key for the day ("epoch"): once a day the box with the lower id sends a fresh X25519 key
    signed with its box key, the other answers in kind, and the day's key is derived from the link
    key and that exchange. Old day keys are dropped, so a copy of the data folder reads at most the
    current day's messages;
  - a sequence number per direction, kept on disk: a message is accepted once, also after a restart
    (ha_link's "seen once" set lives in memory only).

A message is an envelope {v, from, to, seq, e, n, c} sealed with AES-256-GCM; the additional data
names the version, both boxes, the sequence number, the day key's number and, for an answer, the
message it answers. The sealed text carries the time (±120 s). What a linked box may ask for is the
table OPS, each operation with the trust it needs; other modules add theirs (fleet).

Everything here is behind the switches (Friends' Kiboto, and Manage several boxes of ADR 0030): while
both are off nothing is sealed, answered or made. Each link follows its own: a friend's box (any link
not of the household's own) is linked, asked and answered only while Friends' Kiboto is on, never on
Manage several boxes alone (link_on); a household box's link while either is on. The box key and the
links live in `data/federation/`, which settings backups leave out (backup_engine): a box restored on
new hardware is a new box to its friends.

Several boxes (ADR 0030, batch M1): the grants `watch` and `manage` are given only by the managed box
(set_box_grants), only to a link of the household's own (origin fleet, household or ha), and hold only
while its switch is on; `household` does not imply them, and a friend's link never gets them."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)  # gitleaks:allow (an import, not a key)
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey,
    X25519PublicKey,
)  # gitleaks:allow (an import, not a key)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from backend import __version__, secret_box
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, json_locked, locked_json, read_json
from backend.rate_limit import hit, waiting

SETTINGS_FILE = os.path.join(DATA_DIR, "federation.json")  # the household switch (in settings backups)
# Manage several boxes (ADR 0030): its own switch, in settings backups (services/boxes.py writes it)
BOXES_FILE = os.path.join(DATA_DIR, "boxes.json")
FED_DIR = "federation"  # in the data folder: this machine's alone, never in a settings backup
IDENTITY_FILE = os.path.join(DATA_DIR, FED_DIR, "identity.json")
LINKS_FILE = os.path.join(DATA_DIR, FED_DIR, "links.json")
# the box key each box last linked with, kept past a dropped link (not past unpairing): a new key is said
PINS_FILE = os.path.join(DATA_DIR, FED_DIR, "pins.json")
# box keys blocked here (a stolen or misbehaving box, F2): never linked again
BLOCKED_FILE = os.path.join(DATA_DIR, FED_DIR, "blocked.json")
PORT = 8095  # the federation listener (peer_listener): /fed/v1/* only
CALL_PATH = "/fed/v1/call"
VERSION = 1
CLOCK_SLACK_SECS = 120
WINDOW = 64  # sequence numbers that may arrive out of order
SEND_BLOCK = 256  # sequence numbers set aside on disk at a time
REKEY_SECS = 86400
PREVIOUS_KEY_SECS = 30 * 86400  # after a new box key, the old one signs for boxes not told yet, this long
OLD_KEY_SECS = 600  # a day key the other box no longer uses is kept this long for messages on the way
KEEP_KEYS = 3
TIMEOUT = 10.0
MAX_REPLY = 4 * 1024 * 1024
UNREADABLE = (30, 60.0)  # messages that cannot be read, per address: then refused for a while
GRANTS = ("backups", "sharing", "household")  # given at pairing; "known" is every linked box
PAIR_GRANTS = ("backups", "sharing")  # what "household" implies (ADR 0030: never watch or manage)
BOX_GRANTS = ("watch", "manage")  # Manage several boxes: given only by the managed box, never at pairing
HOUSEHOLD_ORIGINS = ("fleet", "household", "ha")  # links of the household's own boxes
MAX_MANAGERS = 8  # boxes that may watch or manage this one
_ID = re.compile(r"^[a-f0-9]{16}$")
_MASK = (1 << WINDOW) - 1

_mem_lock = threading.Lock()
_next: dict[tuple[str, str], int] = {}  # (links file, peer) -> the next sequence number to send
_reserved: dict[tuple[str, str], int] = {}  # (links file, peer) -> the first number not yet set aside
_last: dict[str, dict[str, Any]] = {}  # peer -> the last contact: at, ok, error

Handler = Callable[[str, dict[str, Any], dict[str, Any]], Any]
Sender = Callable[[str, dict[str, Any]], dict[str, Any]]


class LinkError(RuntimeError):
    """Something that cannot be done; `key` names it for the other box and the screen. Never
    carries a key or a message's text."""

    def __init__(self, key: str, message: str, wait: int = 0):
        super().__init__(message)
        self.key = key
        self.wait = wait  # "busy": in how many seconds to ask again
        self.theirs = ""  # "refused": the reason the other box named (ADR 0030 M2), "" when it named none


# --- the switches ------------------------------------------------------------------------------------
def _on(path: str) -> bool:
    data = read_json(path, {})
    return isinstance(data, dict) and data.get("enabled") is True


def friends_enabled() -> bool:
    """Friends' Kiboto: the 8095 listener and its firewall rule follow this switch alone."""
    return _on(SETTINGS_FILE)


def boxes_enabled() -> bool:
    """Manage several boxes (ADR 0030): off by default and on upgrade."""
    return _on(BOXES_FILE)


def enabled() -> bool:
    """Whether links are made and answered at all: either switch on."""
    return friends_enabled() or boxes_enabled()


def set_switch(on: bool) -> None:
    """Keeps the switch; the box key is made the first time it is turned on (federation.set_enabled
    starts and stops what follows it)."""
    atomic_write_json(SETTINGS_FILE, {"enabled": bool(on)})
    if on:
        _identity()


def _off() -> LinkError:
    return LinkError("off", "Friends' Kiboto is off on this box.")


# --- who this box is ---------------------------------------------------------------------------------
# This box's 16-hex id, the one fleet already uses (fleet registers it): kept so pairs keep their names.
ID_SOURCE: list[Callable[[], str]] = []


def my_id() -> str:
    for source in ID_SOURCE:
        found = source()
        if _ID.match(found or ""):
            return found
    raise LinkError("no_id", "This box has no id yet.")


def my_name() -> str:
    from backend.services import nas_name

    try:
        return str(nas_name.config().get("name") or "") or "Kiboto"
    except (OSError, ValueError):
        return "Kiboto"


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def _unb64(text: Any) -> bytes:
    return base64.b64decode(str(text or ""), validate=True)


def _made(path: str) -> None:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)


@json_locked(lambda *a, **k: IDENTITY_FILE)
def _identity() -> dict[str, Any]:
    data = read_json(IDENTITY_FILE, None)
    if isinstance(data, dict) and secret_box.is_sealed(str(data.get("key") or "")) and data.get("public"):
        return data
    private = Ed25519PrivateKey.generate()
    raw = private.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    data = {"key": secret_box.seal(_b64(raw)), "public": _b64(public), "made_at": time.time()}
    _made(IDENTITY_FILE)
    atomic_write_json(IDENTITY_FILE, data)
    logger.info("[Federation] This box's key was made: %s", fingerprint(data["public"]))
    return data


def box_public() -> str:
    return str(_identity()["public"])


def _previous() -> dict[str, Any] | None:
    """The box key before the last new one, while it may still sign (PREVIOUS_KEY_SECS)."""
    kept = _identity().get("previous")
    if isinstance(kept, dict) and float(kept.get("until") or 0) > time.time() and kept.get("key"):
        return kept
    return None


def _sign(text: str, previous: bool = False) -> str:
    """Signed with this box's key, or with the one before it (`previous`, while it may still sign)."""
    kept = (_previous() if previous else None) or _identity()
    private = Ed25519PrivateKey.from_private_bytes(_unb64(secret_box.unseal(kept["key"])))
    return _b64(private.sign(text.encode()))


def _sign_for(rec: dict[str, Any], text: str) -> str:
    """Signed with the key that box knows: the one before a new box key until it was told (F2)."""
    return _sign(text, previous=rec.get("key_told") is False)


def sign(text: str) -> str:
    return _sign(text)


def verify(public: str, text: str, signature: Any) -> bool:
    return _verify(public, text, signature)


def _verify(public: str, text: str, signature: Any) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(_unb64(public)).verify(_unb64(signature), text.encode())
    except (InvalidSignature, ValueError, TypeError):
        return False
    return True


def fingerprint(public: str | None = None) -> str:
    """kb-XXXX-XXXX-XXXX-XXXX-XXXX: the first 100 bits of SHA-256 of a box public key, in base32
    ("" when this box has no key yet and none is given)."""
    if public is None:
        data = read_json(IDENTITY_FILE, None)
        public = str(data.get("public") or "") if isinstance(data, dict) else ""
        if not public:
            return ""
    signs = base64.b32encode(hashlib.sha256(_unb64(public)).digest()[:13]).decode()[:20]
    return "kb-" + "-".join(signs[i : i + 4] for i in range(0, 20, 4))


# --- keys --------------------------------------------------------------------------------------------
def _hkdf(secret: bytes, salt: bytes | None, info: str) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=info.encode()).derive(secret)


def _x_public(private: X25519PrivateKey) -> str:
    return _b64(private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))


def _exchange(private: X25519PrivateKey, their_public: Any) -> bytes:
    try:
        return private.exchange(X25519PublicKey.from_public_bytes(_unb64(their_public)))
    except (ValueError, TypeError) as e:
        raise LinkError("bad_link", "The other box sent a key that cannot be used.") from e


def _day_key(link_key: bytes, one: str, other: str, epoch: int, shared: bytes = b"") -> bytes:
    low, high = sorted((one, other))
    return _hkdf(link_key, shared or None, f"kiboto-fed-v1-day|{low}|{high}|{epoch}")


# --- what is kept ------------------------------------------------------------------------------------
def _links() -> dict[str, dict[str, Any]]:
    data = read_json(LINKS_FILE, {})
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if _ID.match(str(k)) and isinstance(v, dict)}


@json_locked(lambda *a, **k: LINKS_FILE)
def _change(change: Callable[[dict[str, dict[str, Any]]], Any]) -> Any:
    data = _links()
    out = change(data)
    _made(LINKS_FILE)
    atomic_write_json(LINKS_FILE, data)
    return out


def _forget_memory(peer: str) -> None:
    with _mem_lock:
        _next.pop((LINKS_FILE, peer), None)
        _reserved.pop((LINKS_FILE, peer), None)


def linked(peer: str) -> bool:
    return peer in _links()


def link(peer: str) -> dict[str, Any] | None:
    return _links().get(peer)


def forget(peer: str, unpaired: bool = False) -> bool:
    """Drops the link to that box. Its box key stays pinned (a new one is said when it links
    again) unless the boxes were unpaired. True when there was a link."""

    def drop(data: dict[str, dict[str, Any]]) -> bool:
        return data.pop(peer, None) is not None

    gone = bool(_change(drop)) if peer in _links() else False
    _forget_memory(peer)
    _last.pop(peer, None)
    if unpaired and peer in _pins():
        _pin(peer, "")
    return gone


def _pins() -> dict[str, str]:
    data = read_json(PINS_FILE, {})
    return {k: str(v) for k, v in data.items() if _ID.match(str(k))} if isinstance(data, dict) else {}


@json_locked(lambda *a, **k: PINS_FILE)
def _pin(peer: str, box_pub: str) -> str:
    """Pins that box's key ("" unpins it); the one pinned before."""
    data = _pins()
    before = data.pop(peer, "")
    if box_pub:
        data[peer] = box_pub
    _made(PINS_FILE)
    atomic_write_json(PINS_FILE, data)
    return before


def _key(rec: dict[str, Any], epoch: int) -> bytes | None:
    kept = (rec.get("keys") or {}).get(str(epoch))
    if not isinstance(kept, dict) or float(kept.get("drop_at") or 0) and float(kept["drop_at"]) <= time.time():
        return None
    try:
        return _unb64(secret_box.unseal(str(kept.get("k") or "")))
    except (secret_box.SecretBoxError, ValueError):
        return None


def _keep_key(rec: dict[str, Any], epoch: int, key: bytes) -> None:
    keys = rec.setdefault("keys", {})
    keys[str(epoch)] = {"k": secret_box.seal(_b64(key)), "at": time.time()}
    for old in sorted(keys, key=int)[:-KEEP_KEYS]:
        del keys[old]


def _settle(rec: dict[str, Any], epoch: int) -> bool:
    """A message under `epoch` came from the other box: a day key it answered is now the one this
    box sends with, and older ones go after OLD_KEY_SECS. True when something changed."""
    now, changed = time.time(), False
    if rec.get("pending") == epoch:
        rec["tx_e"], rec["pending"], changed = epoch, None, True
    keys = rec.get("keys") or {}
    if epoch == int(rec.get("tx_e") or 0):
        for e, kept in keys.items():
            if int(e) < epoch and not kept.get("drop_at"):
                kept["drop_at"], changed = now + OLD_KEY_SECS, True
    for e in [e for e, kept in keys.items() if kept.get("drop_at") and float(kept["drop_at"]) <= now]:
        del keys[e]
        changed = True
    return changed


def _accept_seq(rec: dict[str, Any], seq: int) -> bool:
    """Whether a sequence number from that box is new (then it is recorded): greater than any seen,
    or within the last WINDOW and not seen."""
    high, bits = int(rec.get("rx_high") or 0), int(rec.get("rx_bits") or 0)
    if seq <= 0:
        return False
    if seq > high:
        shift = seq - high
        rec["rx_high"], rec["rx_bits"] = seq, ((bits << shift) | 1) & _MASK if shift < WINDOW else 1
        return True
    back = high - seq
    if back >= WINDOW or (bits >> back) & 1:
        return False
    rec["rx_bits"] = bits | (1 << back)
    return True


def _next_seq(peer: str) -> int:
    """The next sequence number to send to that box. Numbers are set aside on disk SEND_BLOCK at a
    time, so after a restart this box starts above any it may have used."""
    k = (LINKS_FILE, peer)
    with _mem_lock:
        n = _next.get(k)
        if n is None or n >= _reserved.get(k, 0):
            low = n or 1

            def take(data: dict[str, dict[str, Any]]) -> int:
                rec = data.get(peer)
                if rec is None:
                    raise LinkError("not_linked", "That box is not linked.")
                start = max(int(rec.get("tx_reserved") or 1), low)
                rec["tx_reserved"] = start + SEND_BLOCK
                return start

            n = int(_change(take))
            _reserved[k] = n + SEND_BLOCK
        _next[k] = n + 1
        return n


# --- envelopes ---------------------------------------------------------------------------------------
def _aad(sender: str, receiver: str, seq: int, epoch: int, reply_to: str) -> bytes:
    return f"kiboto-fed-v{VERSION}|{sender}|{receiver}|{seq}|{epoch}|{reply_to}".encode()


def seal(key: bytes, sender: str, receiver: str, seq: int, epoch: int, message: Any, reply_to: str = "") -> dict:
    nonce = secrets.token_bytes(12)
    plain = json.dumps({"t": time.time(), "m": message}, separators=(",", ":")).encode()
    sealed = AESGCM(key).encrypt(nonce, plain, _aad(sender, receiver, seq, epoch, reply_to))
    return {"v": VERSION, "from": sender, "to": receiver, "seq": seq, "e": epoch, "n": _b64(nonce), "c": _b64(sealed)}


def _number(value: Any, below: int) -> int:
    """A whole number 0 <= value < below (never a bool); -1 for anything else."""
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < below else -1


def _shape(envelope: Any) -> tuple[str, str, int, int]:
    """(from, to, seq, e) of an envelope of this version; LinkError for anything else."""
    if not isinstance(envelope, dict) or envelope.get("v") != VERSION:
        raise LinkError("bad_message", "That is not a message from a linked box.")
    sender, receiver = str(envelope.get("from") or ""), str(envelope.get("to") or "")
    seq, epoch = _number(envelope.get("seq"), 1 << 62), _number(envelope.get("e"), 1 << 31)
    if not (_ID.match(sender) and _ID.match(receiver)) or seq < 0 or epoch < 0:
        raise LinkError("bad_message", "That is not a message from a linked box.")
    return sender, receiver, seq, epoch


def _open(key: bytes, envelope: dict[str, Any], reply_to: str = "") -> Any:
    sender, receiver, seq, epoch = _shape(envelope)
    try:
        nonce, sealed = _unb64(envelope.get("n")), _unb64(envelope.get("c"))
        said = json.loads(AESGCM(key).decrypt(nonce, sealed, _aad(sender, receiver, seq, epoch, reply_to)))
        at = float(said.get("t") or 0) if isinstance(said, dict) else 0.0
    except (InvalidTag, ValueError, TypeError) as e:
        raise LinkError("bad_message", "A message from the other box could not be read.") from e
    if abs(time.time() - at) > CLOCK_SLACK_SECS:
        raise LinkError("clock", "The two boxes do not agree on the time.")
    return said.get("m")


# --- making a link -----------------------------------------------------------------------------------
def offer(peer: str) -> tuple[X25519PrivateKey, dict[str, Any]]:
    """The asking box's half of a new link: a fresh X25519 key signed with this box's key. The way
    the offer travels authenticates the asker (fleet: its pairing token)."""
    if not enabled():
        raise _off()
    linked_now = _links().get(peer)
    if linked_now is not None:  # a link renewed (fed_pairing.renew) follows its own switch
        need_on(linked_now)
    mine, private = my_id(), X25519PrivateKey.generate()
    x_pub, box = _x_public(private), box_public()
    sig = _sign(f"kiboto-fed-v1-link|{mine}|{peer}|{x_pub}|{box}")
    return private, {"v": VERSION, "box_id": mine, "box_pub": box, "x_pub": x_pub, "sig": sig}


def _transcript(answerer: str, asker: str, ans_x: str, ask_x: str, ans_box: str, ask_box: str) -> str:
    return f"kiboto-fed-v1-link-answer|{answerer}|{asker}|{ans_x}|{ask_x}|{ans_box}|{ask_box}"


def answer(asker: str, said: dict[str, Any], binding: bytes, proof_key: bytes, **record: Any) -> dict[str, Any]:
    """The answering box's half: checks the offer's signature, keeps the link, and answers with its
    own key, signed, and an HMAC under `proof_key` (a secret of the pairing the asker can check).
    `binding` (both boxes know it from the pairing) goes into the link key."""
    if not enabled():
        raise _off()
    need_on(record)  # a friend's box only while Friends' Kiboto is on
    mine = my_id()
    their_box, their_x = str(said.get("box_pub") or ""), str(said.get("x_pub") or "")
    if said.get("v") != VERSION or said.get("box_id") != asker or asker == mine:
        raise LinkError("bad_link", "That is not an offer for a link.")
    if not _verify(their_box, f"kiboto-fed-v1-link|{asker}|{mine}|{their_x}|{their_box}", said.get("sig")):
        raise LinkError("bad_link", "The other box's offer is not signed by its key.")
    private = X25519PrivateKey.generate()
    shared = _exchange(private, their_x)
    my_x, my_box = _x_public(private), box_public()
    _keep_link(asker, their_box, _hkdf(shared, binding, f"kiboto-fed-v1-link|{asker}|{mine}"), **record)
    text = _transcript(mine, asker, my_x, their_x, my_box, their_box)
    proof = hmac.new(proof_key, text.encode(), hashlib.sha256).hexdigest()
    return {"v": VERSION, "box_id": mine, "box_pub": my_box, "x_pub": my_x, "sig": _sign(text), "proof": proof}


def finish(
    peer: str,
    private: X25519PrivateKey,
    offered: dict[str, Any],
    said: dict[str, Any],
    binding: bytes,
    proof_key: bytes,
    **record: Any,
) -> None:
    """The asking box checks the answer (its proof and signature) and keeps the link."""
    need_on(record)
    mine = my_id()
    if not isinstance(said, dict) or said.get("v") != VERSION or said.get("box_id") != peer:
        raise LinkError("bad_link", "The other box did not answer the offer.")
    their_box, their_x = str(said.get("box_pub") or ""), str(said.get("x_pub") or "")
    text = _transcript(peer, mine, their_x, str(offered["x_pub"]), their_box, str(offered["box_pub"]))
    want = hmac.new(proof_key, text.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(want, str(said.get("proof") or "")) or not _verify(their_box, text, said.get("sig")):
        raise LinkError("bad_link", "The other box could not show that it is the paired one.")
    shared = _exchange(private, their_x)
    _keep_link(peer, their_box, _hkdf(shared, binding, f"kiboto-fed-v1-link|{mine}|{peer}"), **record)


def _keep_link(
    peer: str, box_pub: str, link_key: bytes, name: str, url: str, path: str, grants: list[str], origin: str
) -> None:
    need_on({"origin": origin})  # a friend's box is linked only while Friends' Kiboto is on
    if is_blocked(box_pub):
        raise LinkError("blocked", "That box was blocked on this box.")
    mine, now = my_id(), time.time()
    rec: dict[str, Any] = {
        "name": str(name or "Kiboto")[:64],
        "url": url,
        "path": path,
        "box_pub": box_pub,
        "link_key": secret_box.seal(_b64(link_key)),
        "tx_e": 0,
        "pending": None,
        "tx_reserved": 1,
        "rx_high": 0,
        "rx_bits": 0,
        "grants": [g for g in grants if g in GRANTS],
        "origin": origin,
        "linked_at": now,
    }
    _keep_key(rec, 0, _day_key(link_key, mine, peer, 0))

    def put(data: dict[str, dict[str, Any]]) -> None:
        data[peer] = rec

    _change(put)
    before = _pin(peer, box_pub)
    _forget_memory(peer)
    if before and before != box_pub:
        audit("federation.key_changed", f"{rec['name']}: now {fingerprint(box_pub)}, was {fingerprint(before)}", "")
    audit("federation.linked", f"{rec['name']} ({fingerprint(box_pub)})", "")


def keep_link(peer: str, box_pub: str, link_key: bytes, **record: Any) -> None:
    """Keeps a link whose key a pairing made (fed_pairing): name, url, path, grants, origin."""
    _keep_link(peer, box_pub, link_key, **record)


def update(peer: str, **fields: Any) -> bool:
    """Sets fields of a link that this module does not use itself (grants, both, ...). False when
    there is no such link."""

    def put(data: dict[str, dict[str, Any]]) -> bool:
        rec = data.get(peer)
        if rec is None:
            return False
        rec.update(fields)
        if "grants" in fields:
            rec["grants"] = [g for g in fields["grants"] or [] if g in GRANTS]
        return True

    return bool(_change(put)) if peer in _links() else False


# --- blocked boxes (F2) ------------------------------------------------------------------------------
def blocked() -> dict[str, dict[str, Any]]:
    """Fingerprint -> {name, at} of each box key blocked here."""
    data = read_json(BLOCKED_FILE, {})
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def is_blocked(box_pub: str) -> bool:
    try:
        return bool(box_pub) and fingerprint(box_pub) in blocked()
    except ValueError:
        return False


def block(box_pub: str, name: str) -> str:
    """Blocks that box key for good; its fingerprint."""
    return block_fingerprint(fingerprint(box_pub), name)


@json_locked(lambda *a, **k: BLOCKED_FILE)
def block_fingerprint(fp: str, name: str) -> str:
    """Blocks the box key with that fingerprint for good (F5: a box no longer linked whose backup here was
    restored on its owner's new box, known by the fingerprint kept with the backup)."""
    data = blocked()
    data[fp] = {"name": str(name or "Kiboto")[:64], "at": time.time()}
    _made(BLOCKED_FILE)
    atomic_write_json(BLOCKED_FILE, data)
    return fp


# --- talking -----------------------------------------------------------------------------------------
def _hello(_peer: str, _args: dict[str, Any], _rec: dict[str, Any]) -> dict[str, Any]:
    return {"name": my_name(), "version": __version__, "time": time.time()}


def _answer_rekey(peer: str, args: dict[str, Any], asked_by: dict[str, Any]) -> dict[str, Any]:
    """The other box (the lower id) starts a new day key: its fresh key, signed with its box key."""
    mine, their_x = my_id(), str(args.get("pub") or "")
    epoch = args.get("e")
    if not isinstance(epoch, int) or isinstance(epoch, bool):
        raise LinkError("bad_rekey", "That is not a new day key.")
    private = X25519PrivateKey.generate()
    my_x = _x_public(private)

    def keep(data: dict[str, dict[str, Any]]) -> None:
        rec = data.get(peer)
        if rec is None:
            raise LinkError("not_linked", "That box is not linked.")
        if epoch not in (int(rec.get("tx_e") or 0) + 1, rec.get("pending")):
            raise LinkError("bad_rekey", "That day key is not the next one.")
        text = f"kiboto-fed-v1-rekey|{peer}|{mine}|{epoch}|{their_x}"
        if not _verify(str(rec.get("box_pub") or ""), text, args.get("sig")):
            raise LinkError("bad_rekey", "The new day key is not signed by the other box's key.")
        link_key = _unb64(secret_box.unseal(rec["link_key"]))
        _keep_key(rec, epoch, _day_key(link_key, mine, peer, epoch, _exchange(private, their_x)))
        rec["pending"] = epoch  # this box sends with it once the other box has used it

    _change(keep)
    text = f"kiboto-fed-v1-rekey-answer|{mine}|{peer}|{epoch}|{my_x}|{their_x}"
    return {"pub": my_x, "sig": _sign_for(asked_by, text)}


def _answer_new_key(peer: str, args: dict[str, Any], rec: dict[str, Any]) -> dict[str, Any]:
    """The other box made a new box key (F2): signed by the key pinned here and by the new one."""
    new = str(args.get("pub") or "")
    text = f"kiboto-fed-v1-newkey|{peer}|{my_id()}|{new}"
    old = str(rec.get("box_pub") or "")
    if new == old:
        return {"ok": True}
    if not (_verify(old, text, args.get("sig_old")) and _verify(new, text, args.get("sig_new"))):
        raise LinkError("bad_key", "The new box key is not signed by the old one.")
    if is_blocked(new):
        raise LinkError("blocked", "That box was blocked on this box.")
    _change(lambda data: data.get(peer) is not None and data[peer].update(box_pub=new))
    _pin(peer, new)
    name = str(rec.get("name") or "")
    audit("federation.key_changed", f"{name}: now {fingerprint(new)}, was {fingerprint(old)} (it made a new key)", "")
    return {"ok": True}


# What a linked box may ask for: name -> (handler(peer, args, link record), the trust it needs).
# fleet adds its operations (fleet.LINK_OPS); later batches add theirs.
OPS: dict[str, tuple[Handler, str]] = {
    "hello": (_hello, "known"),
    "rekey": (_answer_rekey, "known"),
    "box_key": (_answer_new_key, "known"),
}


# Told when a linked box's request was refused before it ran (not allowed to it, or unknown here), with
# (box id, op, reason): Several boxes logs refused actions (boxes_act, ADR 0030 M3).
NOT_ALLOWED: list[Callable[[str, str, str], None]] = []
_REFUSED_WORDS = {
    "unknown_op": "This box does not know that request.",
    "not_allowed": "This box does not allow that to the other box.",
}


def household(rec: dict[str, Any]) -> bool:
    """A link of the household's own boxes (paired with a code, the household pairing, or HA)."""
    return rec.get("origin") in HOUSEHOLD_ORIGINS


def link_on(rec: dict[str, Any]) -> bool:
    """Whether that link is used now: a friend's box (any link not of the household's own) only while
    Friends' Kiboto is on, whatever Manage several boxes says; a household box's while either switch is
    on (what Manage several boxes gives it, watch and manage, holds only while that one is: box_grants)."""
    return enabled() if household(rec) else friends_enabled()


def need_on(rec: dict[str, Any]) -> None:
    """LinkError "off" when that link's switch is off (link_on)."""
    if not link_on(rec):
        raise _off()


def box_grants(rec: dict[str, Any]) -> dict[str, bool]:
    """What the managed box gave that box, as it holds now: watch, manage, paused. A friend's link, or
    a grant the file holds while the switch is off, holds nothing."""
    grants = rec.get("grants") or []
    ok = household(rec) and boxes_enabled()
    return {
        "watch": ok and "watch" in grants,
        "manage": ok and "manage" in grants and rec.get("paused") is not True,
        "paused": rec.get("paused") is True,
    }


def allowed(rec: dict[str, Any], need: str) -> bool:
    """Whether a linked box may ask for something needing `need`. `household` implies only the
    pairing grants (backups, sharing); `watch` and `manage` (ADR 0030) hold only as box_grants says,
    whatever the file holds."""
    grants = rec.get("grants") or []
    if need in BOX_GRANTS:
        return box_grants(rec)[need]
    return need == "known" or need in grants or (need in PAIR_GRANTS and "household" in grants)


def household_links() -> dict[str, dict[str, Any]]:
    """The links of the household's own boxes, by box id (copies)."""
    return {peer: dict(rec) for peer, rec in _links().items() if household(rec)}


def answered_from_anywhere(peer: str) -> bool:
    """False for a household link that was given watch or manage: its messages are answered only from
    the home network or the tailnet (the route checks the address before the message is opened)."""
    rec = _links().get(str(peer or ""))
    return not (rec and household(rec) and any(g in (rec.get("grants") or []) for g in BOX_GRANTS))


def set_box_grants(peer: str, watch: bool, manage: bool, paused: bool) -> dict[str, Any]:
    """The managed box gives or takes watch and manage, and pauses managing (ADR 0030). LinkError
    "not_household" for a friend's link (never, whatever is asked), "too_many" past MAX_MANAGERS, "off"
    while Manage several boxes is off and something is given. The link record after the change."""

    def put(data: dict[str, dict[str, Any]]) -> dict[str, Any]:
        rec = data.get(peer)
        if rec is None:
            raise LinkError("not_linked", "That box is not linked.")
        if not household(rec):
            raise LinkError("not_household", "Only the household's own boxes can watch or manage this one.")
        kept = [g for g in (rec.get("grants") or []) if g not in BOX_GRANTS]
        given = [g for g, on in (("watch", watch), ("manage", manage)) if on]
        if given and not boxes_enabled():
            raise LinkError("off", "Manage several boxes is off on this box.")
        others = [p for p, r in data.items() if p != peer and any(g in (r.get("grants") or []) for g in BOX_GRANTS)]
        if given and len(others) >= MAX_MANAGERS:
            raise LinkError("too_many", f"At most {MAX_MANAGERS} boxes may watch or manage this one.")
        rec["grants"] = kept + given
        rec["paused"] = bool(paused and manage)
        return dict(rec)

    return _change(put)


def handle_call(envelope: dict[str, Any]) -> dict[str, Any]:
    """A linked box asked for something: the sealed answer. LinkError for anyone else, a message
    that cannot be read, one too old or too new, or one seen before (also before a restart)."""
    if not enabled():
        raise _off()
    sender, receiver, seq, epoch = _shape(envelope)
    rec = _links().get(sender)
    mine = my_id()
    if rec is None or not hmac.compare_digest(receiver, mine):
        raise LinkError("not_linked", "Not a linked box.")
    key = _key(rec, epoch)
    if key is None:
        raise LinkError("epoch", "That message used a day key this box does not have.")
    asked = _open(key, envelope)
    need_on(rec)  # once the sender is proven: a friend's box is not answered on Manage several boxes alone

    def accept(data: dict[str, dict[str, Any]]) -> dict[str, Any]:
        found = data.get(sender)
        if found is None:
            raise LinkError("not_linked", "Not a linked box.")
        if not _accept_seq(found, seq):
            raise LinkError("replay", "A message from the other box came twice or too late.")
        _settle(found, epoch)
        return dict(found)

    rec = _change(accept)
    said = asked if isinstance(asked, dict) else {}
    raw = said.get("args")
    args: dict[str, Any] = raw if isinstance(raw, dict) else {}
    op = OPS.get(str(said.get("op") or ""))
    _last[sender] = {"at": time.time(), "ok": True, "error": ""}
    # a refusal names its reason beside the sentence (ADR 0030 M2): the asking box tells an older box
    # ("unknown_op") from one that was not allowed to it ("not_allowed") without reading the words
    if op is None or not allowed(rec, op[1]):
        reason = "unknown_op" if op is None else "not_allowed"
        out: Any = {"error": _REFUSED_WORDS[reason], "reason": reason}
        for tell in NOT_ALLOWED:
            tell(sender, str(said.get("op") or "")[:80], reason)
    else:
        try:
            out = op[0](sender, args, rec)
        except LinkError as e:
            out = {"error": str(e), "reason": e.key}
    return seal(key, mine, sender, 0, epoch, out, reply_to=str(envelope.get("n") or ""))


def answer_call(envelope: dict[str, Any], address: str) -> dict[str, Any]:
    """handle_call for a route: an address that sent too many messages that could not be read is
    refused for a while ("busy", with the wait). Readable messages are not counted."""
    who = "fed.unreadable:ip:" + address
    wait = waiting(who, *UNREADABLE)
    if wait:
        raise LinkError("busy", "Too many messages that could not be read.", wait)
    try:
        return handle_call(envelope)
    except LinkError as e:
        if e.key != "off":
            hit(who, *UNREADABLE)
        raise


THEIR_REASONS = ("off", "not_linked", "epoch", "bad_message", "clock", "replay", "busy", "bad_link", "outside")
# a pairing's refusals (fed_pairing, F2)
THEIR_REASONS += ("no_invite", "bad_invite", "blocked", "already", "too_many", "self", "bad_pair")


def _post(url: str, body: dict[str, Any], proxy: str = "") -> dict[str, Any]:
    """One request to the other box: no redirects followed, a bounded answer. `proxy`: the friend's
    tunnel (F3), which is then the only way out for this request."""

    class _Stay(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a: Any, **k: Any) -> None:
            return None

    req = urllib.request.Request(
        url, data=json.dumps(body).encode(), method="POST", headers={"Content-Type": "application/json"}
    )
    handlers: list[Any] = [_Stay]
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    try:
        with urllib.request.build_opener(*handlers).open(req, timeout=TIMEOUT) as r:  # noqa: S310 (a linked box's kept address)
            said = json.loads(r.read(MAX_REPLY + 1)[:MAX_REPLY])
    except urllib.error.HTTPError as e:
        raise LinkError(_their_reason(e), f"The other box refused ({e.code}).") from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise LinkError("unreachable", "The other box did not answer.") from e
    if not isinstance(said, dict):
        raise LinkError("refused", "The other box answered with something else.")
    return said


def _their_reason(e: urllib.error.HTTPError) -> str:
    """Why the other box refused, when it said a reason this box knows; "old" for a box that does
    not know the route (a version before the link); else "refused"."""
    if e.code in (404, 405):
        return "old"
    try:
        said = json.loads(e.read(4096))
    except (OSError, ValueError):
        return "refused"
    key = str(said.get("error") or "") if isinstance(said, dict) else ""
    return key[4:] if key.startswith("fed_") and key[4:] in THEIR_REASONS else "refused"


def post(url: str, body: dict[str, Any]) -> dict[str, Any]:
    """One request to another box's listener (fed_pairing's pairing request)."""
    return _post(url, body)


def post_via(proxy: str) -> Sender:
    """Requests that go out only through this proxy (a friend's tunnel, F3)."""

    def send(url: str, body: dict[str, Any]) -> dict[str, Any]:
        return _post(url, body, proxy)

    return send


# a link's transport -> the way its calls go out ((peer, link record) -> a Sender, or None for the
# default): F3's tunnel registers "headscale" (fed_tunnel)
SENDERS: dict[str, Callable[[str, dict[str, Any]], Sender | None]] = {}


def _sender(peer: str, rec: dict[str, Any]) -> Sender:
    way = SENDERS.get(str(rec.get("transport") or ""))
    return (way(peer, rec) if way else None) or _post


def call(peer: str, op: str, args: dict[str, Any] | None = None, send: Sender | None = None) -> Any:
    """Asks a linked box for something, sealed both ways. LinkError when it cannot be asked, does
    not answer, or answers with an error ("refused", with its sentence)."""
    if not enabled():
        raise _off()
    rec = _links().get(peer)
    if rec is None:
        raise LinkError("not_linked", "That box is not linked.")
    need_on(rec)
    mine, epoch = my_id(), int(rec.get("tx_e") or 0)
    key = _key(rec, epoch)
    if key is None:
        raise LinkError("epoch", "The day key for that box is missing.")
    envelope = seal(key, mine, peer, _next_seq(peer), epoch, {"op": op, "args": args or {}})
    try:
        said = (send or _sender(peer, rec))(str(rec.get("url") or "") + str(rec.get("path") or CALL_PATH), envelope)
        if _shape(said)[:4] != (peer, mine, 0, epoch):
            raise LinkError("bad_message", "The other box's answer is not for this message.")
        out = _open(key, said, reply_to=envelope["n"])
    except LinkError as e:
        _last[peer] = {"at": time.time(), "ok": False, "error": e.key}
        raise
    _last[peer] = {"at": time.time(), "ok": True, "error": ""}
    if rec.get("pending") == epoch or any(not k.get("drop_at") for e, k in rec["keys"].items() if int(e) < epoch):
        _change(lambda data: data.get(peer) is not None and _settle(data[peer], epoch))
    if isinstance(out, dict) and out.get("error"):
        refused = LinkError("refused", str(out["error"]))
        refused.theirs = str(out.get("reason") or "")[:40]
        raise refused
    return out


# --- the day key -------------------------------------------------------------------------------------
def rekey(peer: str, send: Sender | None = None) -> int:
    """Starts a new day key with that box; its number."""
    rec = _links().get(peer)
    if rec is None:
        raise LinkError("not_linked", "That box is not linked.")
    mine, epoch = my_id(), int(rec.get("tx_e") or 0) + 1
    private = X25519PrivateKey.generate()
    my_x = _x_public(private)
    sig = _sign_for(rec, f"kiboto-fed-v1-rekey|{mine}|{peer}|{epoch}|{my_x}")
    said = call(peer, "rekey", {"e": epoch, "pub": my_x, "sig": sig}, send=send)
    their_x = str(said.get("pub") or "") if isinstance(said, dict) else ""
    text = f"kiboto-fed-v1-rekey-answer|{peer}|{mine}|{epoch}|{their_x}|{my_x}"
    if not _verify(str(rec.get("box_pub") or ""), text, said.get("sig") if isinstance(said, dict) else ""):
        raise LinkError("bad_rekey", "The other box's day key is not signed by its key.")
    shared = _exchange(private, their_x)

    def keep(data: dict[str, dict[str, Any]]) -> None:
        found = data.get(peer)
        if found is None:
            raise LinkError("not_linked", "That box is not linked.")
        link_key = _unb64(secret_box.unseal(found["link_key"]))
        _keep_key(found, epoch, _day_key(link_key, mine, peer, epoch, shared))
        found.update(tx_e=epoch, pending=None, rekeyed_at=time.time())

    _change(keep)
    return epoch


def rekey_due(now: float | None = None, send: Sender | None = None) -> int:
    """The scheduler's look: each link whose day key is a day old (or still the first one, made from
    the link key alone) gets a new one, started by the box with the lower id. How many."""
    links = {p: r for p, r in _links().items() if link_on(r)} if enabled() else {}
    if not links:
        return 0
    now, mine, done = time.time() if now is None else now, my_id(), 0
    for peer, rec in links.items():
        epoch = int(rec.get("tx_e") or 0)
        kept = (rec.get("keys") or {}).get(str(epoch)) or {}
        if mine > peer or (epoch and now - float(kept.get("at") or 0) < REKEY_SECS):
            continue
        try:
            rekey(peer, send)
            done += 1
        except LinkError as e:
            logger.info("[Federation] A new day key with %s could not be made: %s", rec.get("name"), e.key)
    return done


# --- a new box key (F2) ------------------------------------------------------------------------------
@json_locked(lambda *a, **k: IDENTITY_FILE)
def new_box_key(actor: str = "") -> str:
    """Makes a new box key; the old one signs for boxes not told yet (PREVIOUS_KEY_SECS). Each
    linked box is told at once where it answers, the others at the hourly look. Refused while a
    box has not been told of the last new key. The new fingerprint."""
    if not enabled():
        raise _off()
    if _previous() and any(rec.get("key_told") is False for rec in _links().values()):
        raise LinkError("key_waiting", "A linked box has not been told of the last new key yet.")
    old = _identity()
    private = Ed25519PrivateKey.generate()
    raw = private.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    public = _b64(private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))
    previous = {"key": old["key"], "public": old["public"], "until": time.time() + PREVIOUS_KEY_SECS}
    atomic_write_json(
        IDENTITY_FILE,
        {"key": secret_box.seal(_b64(raw)), "public": public, "made_at": time.time(), "previous": previous},
    )

    def untold(data: dict[str, dict[str, Any]]) -> None:
        for rec in data.values():
            rec["key_told"] = False

    if _links():
        _change(untold)
    audit("federation.box_key_new", f"now {fingerprint(public)}, was {fingerprint(old['public'])}", actor)
    return fingerprint(public)


def tell_new_key(peer: str, send: Sender | None = None) -> bool:
    """Tells that box of this box's new key, signed by the old one and the new one. True when told."""
    rec = _links().get(peer)
    if rec is None or rec.get("key_told") is not False:
        return rec is not None
    previous = _previous()
    if previous is None:
        return False
    new = box_public()
    text = f"kiboto-fed-v1-newkey|{my_id()}|{peer}|{new}"
    try:
        call(peer, "box_key", {"pub": new, "sig_old": _sign(text, previous=True), "sig_new": _sign(text)}, send=send)
    except LinkError as e:
        logger.info("[Federation] %s was not told of the new box key yet: %s", rec.get("name"), e.key)
        return False
    _change(lambda data: data.get(peer) is not None and data[peer].pop("key_told", None))
    return True


def tell_new_key_due(send: Sender | None = None) -> int:
    """The hourly look: boxes not yet told of a new box key are told. How many were."""
    if not enabled():
        return 0
    due = [peer for peer, rec in _links().items() if rec.get("key_told") is False and link_on(rec)]
    return sum(1 for peer in due if tell_new_key(peer, send))


def hourly(now: float | None = None) -> int:
    """The scheduler's hourly look: boxes not told of a new box key are told first (the day keys
    are signed with it), then day keys a day old are renewed. How many day keys were."""
    tell_new_key_due()
    return rekey_due(now)


# --- the rest ----------------------------------------------------------------------------------------
def reseal() -> int:
    """After the install's secret key was replaced: the box key and every link and day key sealed
    with the new one. How many."""
    done = 0

    def again(value: str) -> str:
        nonlocal done
        done += 1
        return secret_box.seal(secret_box.unseal(value))

    with locked_json(IDENTITY_FILE):
        ident = read_json(IDENTITY_FILE, None)
        if isinstance(ident, dict) and secret_box.is_sealed(str(ident.get("key") or "")):
            ident["key"] = again(ident["key"])
            before = ident.get("previous")
            if isinstance(before, dict) and secret_box.is_sealed(str(before.get("key") or "")):
                before["key"] = again(before["key"])
            atomic_write_json(IDENTITY_FILE, ident)

    def links(data: dict[str, dict[str, Any]]) -> None:
        for rec in data.values():
            if secret_box.is_sealed(str(rec.get("link_key") or "")):
                rec["link_key"] = again(rec["link_key"])
            for kept in (rec.get("keys") or {}).values():
                if secret_box.is_sealed(str(kept.get("k") or "")):
                    kept["k"] = again(kept["k"])

    if _links():
        _change(links)
    return done


def audit(event: str, detail: str, actor: str) -> None:
    import sqlite3

    from backend.users_db import log_security_event

    try:
        log_security_event(event, "success", actor_username=actor or None, details={"detail": detail})
    except (OSError, ValueError, TypeError, sqlite3.Error):
        logger.debug("[Federation] could not write the security log", exc_info=True)


def status() -> dict[str, Any]:
    """The switch, this box's fingerprint and each link: name, where it came from, what it may do,
    its day key's number and the last contact. No key, address or sequence number."""
    links = []
    for peer, rec in _links().items():
        last = _last.get(peer) or {}
        links.append(
            {
                "id": peer,
                "name": rec.get("name") or "",
                "origin": rec.get("origin") or "",
                "grants": list(rec.get("grants") or []),
                "fingerprint": fingerprint(str(rec.get("box_pub") or "")) if rec.get("box_pub") else "",
                "day_key": int(rec.get("tx_e") or 0),
                "linked_at": rec.get("linked_at"),
                "rekeyed_at": rec.get("rekeyed_at"),
                "last_contact": last.get("at"),
                "reachable": last.get("ok"),
                "error": last.get("error") or "",
                "new_key_waiting": rec.get("key_told") is False,
                "both": rec.get("both"),
                "transport": rec.get("transport") or "",
            }
        )
    return {"enabled": friends_enabled(), "fingerprint": fingerprint(), "port": PORT, "links": links}
