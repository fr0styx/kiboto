"""Friends' Kiboto F6 (ADR 0028): shared folders, live, to a friend's box. The sharing side.

An administrator shares one of this box's shared folders with a friend's box, to read or to read and
change (decision 6: shared with the box; its administrator picks its people, and each gets the lower
of both levels). Only a friend's box this box allows *Sharing* (F2) sees it. Never shareable: the
private folders, an encrypted folder, the system's folders (appdata, system, domains, isos), Kiboto's
own folders (a friend's backup space, `kiboto-*`) and Kiboto's data folder.

How the friend's box reaches it: it asks over the sealed link for a ticket (`fold.open`): a ticket id
for the listener and a secret it sends inside TLS, with this box's TLS certificate signed by this box's
key. It then opens a WebSocket to `/fed/v1/fold/<ticket>` on the federation listener (the tailnet or a
friend's tunnel only), which carries a TLS connection to this box's folder server
(fed_folders_dav): the friend's box pins the certificate the box key signed, so even a compromised
Headscale cannot sit in between. The TLS key is made when Kiboto starts and is never written down for
longer than it takes to load it; the friend's box learns the new one with its next ticket.

Every request is checked again (fed_folders_dav.allowed): Friends' Kiboto on, the friend's box still
linked with *Sharing*, the share still there, writing only on a share to read and change. Unpairing,
blocking, taking *Sharing* back or stopping the share refuses the next request and closes the
connections that are open (fed_folders_pipe.close).

Shares live in data/federation/folders.json (this machine's alone, never in a settings backup)."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import os
import re
import secrets
import tempfile
import threading
import time
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import fed_folders_pipe, fed_pairing, peer_link
from backend.services.peer_link import LinkError

SHARES_FILE = os.path.join(DATA_DIR, peer_link.FED_DIR, "folders.json")
NEED = "sharing"  # the trust a friend's box needs here (F2)
LEVELS = ("read", "write")
MAX_SHARES = 40  # folders this box shares, all friends together
TICKET_SECS = 1800  # a ticket opens connections and answers requests this long; the friend's box asks again
MAX_TICKETS = 48  # open tickets of one friend's box (one per shared folder is enough); its own oldest goes first
FOLD_PATH = "/fed/v1/fold/{ticket}"
TLS_NAME = "kiboto-fed"  # the name in the certificate (the friend's box pins the certificate, not a name)
ENDORSE = "kiboto-fed-v1|fold-tls|"  # what the box key signs: this and the certificate's SHA-256
NEVER = ("appdata", "system", "domains", "isos", "homes")  # never shareable, whatever is in them
_ID = re.compile(r"^[a-f0-9]{16}$")
_TICKET = re.compile(r"^[A-Za-z0-9_-]{22,64}$")

_lock = threading.Lock()
_tickets: dict[str, dict[str, Any]] = {}  # ticket id -> {peer, share, secret (its hash), until}
_tls: dict[str, Any] = {}  # this run's certificate: "cert" (PEM), "files" (made, loaded, gone), "sig"
_last: dict[str, dict[str, Any]] = {}  # share id -> the last change a friend's box made: who, what, at
_to_tell: set[str] = set()  # friends' boxes to nudge at the next look (a share made, changed or stopped)


class Refused(Exception):
    """A request of the friend's box this box does not answer: `status` and a reason (never a path)."""

    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


# --- the shares ----------------------------------------------------------------------------------------
def _read() -> list[dict[str, Any]]:
    data = read_json(SHARES_FILE, {})
    shares = data.get("shares") if isinstance(data, dict) else None
    return (
        [s for s in shares if isinstance(s, dict) and _ID.match(str(s.get("id") or ""))]
        if isinstance(shares, list)
        else []
    )


def _write(shares: list[dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(SHARES_FILE), mode=0o700, exist_ok=True)
    atomic_write_json(SHARES_FILE, {"shares": shares})


def _friends() -> dict[str, dict[str, Any]]:
    return {rec["id"]: rec for rec in peer_link.status()["links"] if rec.get("origin") == "friend"}


def sharing_allowed(peer: str) -> bool:
    rec = peer_link.link(peer)
    return bool(rec and rec.get("origin") == "friend" and peer_link.allowed(rec, NEED))


def _known() -> dict[str, str]:
    """The shared folders this box has, by name: their real paths."""
    from backend.services.share_access import known_shares

    return {str(s["name"]): str(s["path"]) for s in known_shares() if s.get("name") and s.get("path")}


def refused_folder(name: str, path: str) -> str:
    """Why a shared folder may not go to a friend's box ("" when it may): the private folders, an
    encrypted folder, the system's folders, Kiboto's own and its data folder (a path's words and the
    registers only: no drive is read)."""
    from backend import encrypted_places, places
    from backend.fsutil import protected_dirs

    low = str(name or "").lower()
    real = os.path.normpath(str(path or ""))
    if not name or not os.path.isabs(real) or real == os.sep:
        return "not_a_folder"
    if low in NEVER or low.startswith("kiboto-") or os.path.basename(real).lower() in NEVER:
        return "system"
    if any(
        real == h or real.startswith(h.rstrip("/") + "/") or h.startswith(real.rstrip("/") + "/")
        for h in places.homes_roots(resolve=False)
    ):
        return "private"
    if encrypted_places.inside_encrypted(real, resolve=False) or any(
        t.startswith(real.rstrip("/") + "/") for t in encrypted_places.roots()
    ):
        return "encrypted"
    for kept in protected_dirs():
        if real == kept or real.startswith(kept.rstrip("/") + "/") or kept.startswith(real.rstrip("/") + "/"):
            return "system"
    return ""


def shareable() -> list[dict[str, Any]]:
    """The shared folders an administrator may share with a friend's box, by name."""
    return [{"name": n} for n, p in sorted(_known().items(), key=lambda kv: kv[0].lower()) if not refused_folder(n, p)]


def path_of(share: dict[str, Any]) -> str:
    """The folder of a share as it is now: "" when its shared folder went, moved or may no longer be shared."""
    name, kept = str(share.get("folder") or ""), str(share.get("path") or "")
    now = _known().get(name, "")
    if not now or os.path.normpath(now) != os.path.normpath(kept) or refused_folder(name, now):
        return ""
    return now


def _out(share: dict[str, Any], boxes: dict[str, dict[str, Any]]) -> dict[str, Any]:
    out = {k: share.get(k) for k in ("id", "folder", "peer", "level", "at", "by")}
    out["box"] = str((boxes.get(str(share.get("peer"))) or {}).get("name") or "")
    out["allowed"] = sharing_allowed(str(share.get("peer") or ""))
    out["gone"] = not path_of(share)
    last = _last.get(str(share.get("id")))
    out["last"] = dict(last) if last else None
    return out


def shares() -> list[dict[str, Any]]:
    boxes = _friends()
    return [_out(s, boxes) for s in _read()]


def _need_on() -> None:
    if not peer_link.friends_enabled():
        raise LinkError("off", "Turn on Friends' Kiboto first.")


def share(folder: str, peer: str, level: str, actor: str = "") -> dict[str, Any]:
    """Shares a shared folder with a friend's box (or changes its level when it is shared with it)."""
    _need_on()
    if not _ID.match(peer or "") or peer not in _friends():
        raise LinkError("not_found", "No friend's box with that id is paired here.")
    if not sharing_allowed(peer):
        raise LinkError("no_sharing", "Allow Sharing for that box first.")
    if level not in LEVELS:
        raise LinkError("bad_level", "Share it to read, or to read and change.")
    path = _known().get(folder, "")
    why = refused_folder(folder, path) if path else "not_a_folder"
    if why:
        raise LinkError(f"folder_{why}", _REFUSED_WORDS.get(why, _REFUSED_WORDS["not_a_folder"]))
    with locked_json(SHARES_FILE):
        found_all = _read()
        found = next((s for s in found_all if s.get("folder") == folder and s.get("peer") == peer), None)
        if found is None:
            if len(found_all) >= MAX_SHARES:
                raise LinkError("too_many", f"At most {MAX_SHARES} folders are shared with friends' boxes.")
            found = {"id": secrets.token_hex(8), "folder": folder, "peer": peer, "by": actor, "at": time.time()}
            found_all.append(found)
        found.update(path=path, level=level)
        _write(found_all)
    box = _friends()[peer].get("name") or ""
    peer_link.audit("federation.folder_shared", f"{folder} with {box}: {level}", actor)
    _to_tell.add(peer)
    if level == "read":
        _drop_tickets(share=found["id"])  # connections that may write are closed; the friend's box asks again
    return _out(found, _friends())


_REFUSED_WORDS = {
    "not_a_folder": "Choose one of this box's shared folders.",
    "system": "That folder belongs to the system or to Kiboto itself: it is never shared with a friend's box.",
    "private": "Private folders are never shared with a friend's box.",
    "encrypted": "Encrypted folders are never shared with a friend's box.",
}


def change(sid: str, level: str, actor: str = "") -> dict[str, Any]:
    with locked_json(SHARES_FILE):
        found_all = _read()
        found = next((s for s in found_all if s.get("id") == sid), None)
        if found is None:
            raise LinkError("not_found", "That folder is not shared.")
        peer = str(found.get("peer") or "")
    return share(str(found.get("folder") or ""), peer, level, actor)


def stop(sid: str, actor: str = "") -> None:
    """Stops sharing: refused at once, its connections closed, the friend's box lets go at its next look."""
    with locked_json(SHARES_FILE):
        found_all = _read()
        found = next((s for s in found_all if s.get("id") == sid), None)
        if found is None:
            raise LinkError("not_found", "That folder is not shared.")
        _write([s for s in found_all if s is not found])
    _drop_tickets(share=sid)
    _last.pop(sid, None)
    box = str((_friends().get(str(found.get("peer"))) or {}).get("name") or "")
    peer_link.audit("federation.folder_unshared", f"{found.get('folder')} with {box}", actor)
    _to_tell.add(str(found.get("peer") or ""))


def given(peer: str) -> list[dict[str, Any]]:
    """What this box shares with that box now; nothing while Friends' Kiboto is off or *Sharing* is not
    allowed (the link may still answer for Manage several boxes, ADR 0030)."""
    if not peer_link.friends_enabled() or not sharing_allowed(peer):
        return []
    return [s for s in _read() if s.get("peer") == peer and path_of(s)]


def find(peer: str, sid: str) -> dict[str, Any] | None:
    return next((s for s in given(peer) if s.get("id") == sid), None)


def note_change(sid: str, who: str, what: str) -> None:
    """The last change a friend's box made in a share (the card shows it)."""
    _last[sid] = {"who": who[:160], "what": what[:16], "at": time.time()}


# --- the certificate --------------------------------------------------------------------------------------
def _make_tls() -> dict[str, Any]:
    """This run's TLS key and certificate (ECDSA P-256, self-signed, 10 years), and the box key's signature
    over the certificate's SHA-256, so the friend's box knows it is this box's (peer_link pins the box key)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Kiboto shared folders")])
    now = datetime.datetime.now(datetime.UTC)
    ski = x509.SubjectKeyIdentifier.from_public_key(key.public_key())
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.KeyUsage(True, False, False, False, False, True, False, False, False), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(TLS_NAME)]), critical=False)
        .add_extension(ski, critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ski), critical=False)
        .sign(key, hashes.SHA256())
    )
    pem = cert.public_bytes(serialization.Encoding.PEM).decode()
    digest = hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
    key_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    return {
        "cert": pem,
        "key": key_pem,
        "sha256": digest,
        "sig": peer_link.sign(ENDORSE + digest),
        "box": peer_link.box_public(),
    }


def tls() -> dict[str, Any]:
    """This run's certificate (made once, again after a new box key)."""
    with _lock:
        if not _tls or _tls.get("box") != peer_link.box_public():
            _tls.clear()
            _tls.update(_make_tls())
        return dict(_tls)


def server_context() -> Any:
    """The folder server's TLS settings: the key goes to a file only for as long as loading it takes
    (Python reads a key from a file only), in a folder only Kiboto opens."""
    import ssl

    made = tls()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    where = fed_folders_pipe.run_dir()
    fd, key_path = tempfile.mkstemp(dir=where, prefix=".k-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(made["key"])
        cert_fd, cert_path = tempfile.mkstemp(dir=where, prefix=".c-")
        try:
            with os.fdopen(cert_fd, "w") as f:
                f.write(made["cert"])
            ctx.load_cert_chain(cert_path, key_path)
        finally:
            os.unlink(cert_path)
    finally:
        os.unlink(key_path)
    return ctx


def checked_cert(box_pub: str, cert: str, sig: str) -> str:
    """The friend's box: the certificate the other box sent, when its box key (pinned at pairing) signed it;
    "" otherwise."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    try:
        der = x509.load_pem_x509_certificate(str(cert or "").encode()).public_bytes(serialization.Encoding.DER)
    except ValueError:
        return ""
    digest = hashlib.sha256(der).hexdigest()
    return str(cert) if box_pub and peer_link.verify(box_pub, ENDORSE + digest, sig) else ""


# --- tickets ----------------------------------------------------------------------------------------------
def _hash(secret: str) -> str:
    return hashlib.sha256(str(secret or "").encode()).hexdigest()


def _drop_tickets(peer: str = "", share: str = "") -> None:
    with _lock:
        for tid, t in list(_tickets.items()):
            if (peer and t["peer"] == peer) or (share and t["share"] == share):
                _tickets.pop(tid, None)
    fed_folders_pipe.close(peer=peer, share=share)


def open_ticket(peer: str, sid: str, now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    tid, secret = secrets.token_urlsafe(24), secrets.token_urlsafe(32)
    with _lock:
        for old, t in list(_tickets.items()):
            if t["until"] <= now:
                _tickets.pop(old, None)
        mine = [k for k, t in _tickets.items() if t["peer"] == peer]
        while len(mine) >= MAX_TICKETS:  # one box never pushes out another box's tickets
            oldest = min(mine, key=lambda k: _tickets[k]["until"])
            _tickets.pop(oldest, None)
            mine.remove(oldest)
        _tickets[tid] = {"peer": peer, "share": sid, "secret": _hash(secret), "until": now + TICKET_SECS}
    return {"ticket": tid, "secret": secret, "until": now + TICKET_SECS}


def ticket(tid: str, now: float | None = None) -> dict[str, Any] | None:
    """A ticket the listener lets in: one that is known and has not run out."""
    if not _TICKET.match(str(tid or "")):
        return None
    now = time.time() if now is None else now
    with _lock:
        found = _tickets.get(tid)
        return dict(found) if found and found["until"] > now else None


def by_secret(secret: str, now: float | None = None) -> dict[str, Any] | None:
    """The ticket whose secret a request sent inside TLS (compared by hash, in constant time)."""
    if not secret:
        return None
    now = time.time() if now is None else now
    want = _hash(secret)
    with _lock:
        for t in _tickets.values():
            if hmac.compare_digest(t["secret"], want) and t["until"] > now:
                return dict(t)
    return None


# --- what the friend's box asks over the link (fed_folders_dav registers these; fold.nudge: fed_folders_in) ----
def op_list(peer: str, _args: dict[str, Any], _rec: dict[str, Any]) -> dict[str, Any]:
    return {"shares": [{"id": s["id"], "name": s.get("folder"), "level": s.get("level")} for s in given(peer)]}


def op_open(peer: str, args: dict[str, Any]) -> dict[str, Any]:
    """A ticket for one share, the certificate and the box key's signature over it ({"gone": True} when that
    box may not open it)."""
    found = find(peer, str(args.get("share") or ""))
    if found is None:
        return {"gone": True}
    made = tls()
    return {**open_ticket(peer, found["id"]), "cert": made["cert"], "sig": made["sig"], "level": found.get("level")}


def tell_due() -> int:
    """The friends' boxes whose shares changed here: told now (they read again at once)."""
    told = 0
    for peer in list(_to_tell):
        _to_tell.discard(peer)
        if not peer:
            continue
        try:
            peer_link.call(peer, "fold.nudge", {})
            told += 1
        except LinkError as e:
            logger.info("[Federation] %s was not told its shared folders changed: %s", peer, e.key)
    return told


def forget(peer: str) -> None:
    """A friend's box was unpaired or blocked: what this box shares with it goes, and its connections close."""
    with locked_json(SHARES_FILE):
        found_all = _read()
        gone = [s for s in found_all if s.get("peer") == peer]
        if gone:
            _write([s for s in found_all if s.get("peer") != peer])
    for s in gone:
        _last.pop(str(s.get("id")), None)
    _drop_tickets(peer=peer)
    _to_tell.discard(peer)


fed_pairing.ON_UNPAIR.append(forget)


def secret_of(header: str) -> str:
    """The secret of `Authorization: Bearer <secret>` ("" for anything else)."""
    kind, _, value = str(header or "").partition(" ")
    return value.strip() if kind.lower() == "bearer" else ""
