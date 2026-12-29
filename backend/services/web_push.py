"""
Web Push to the installed phone app (M1).

Each browser that turns on notifications sends its push subscription; Kiboto keeps
them in data/push_subscriptions.json, per user. Alerts are encrypted for that browser
(RFC 8291, aes128gcm, via http_ece) and signed with this NAS's VAPID key (RFC 8292),
then posted to the browser vendor's push service (Google, Mozilla, Apple, Microsoft).
The push service only sees ciphertext.

Only signed-in users subscribe; alerts go to admins' devices, and to each person as their
Notification Center choices say (notif_prefs). Subscriptions the push service reports as gone
(404/410) are dropped.

Each subscription is one device of the Kiboto app (notifcv-b): its person can pause it, and what its
push service did not take waits for it in push_queue until the app checks in. A kid's phone gets
pushes only once an adult added it, and then only for Calendar and for folders shared with the kid.
"""

import base64
import hashlib
import json
import os
import sqlite3
import threading
import time
import urllib.parse
from collections.abc import Container
from typing import Any

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from backend.config import DATA_DIR, SETTINGS, logger
from backend.fsutil import atomic_write_json
from backend.services import push_queue

KEY_FILE = os.path.join(DATA_DIR, "vapid.json")
SUBS_FILE = os.path.join(DATA_DIR, "push_subscriptions.json")
CONTACT = SETTINGS.push_contact
_lock = threading.Lock()
TEST = "test"  # a test the person sent themself: never held, and a kid's added phone gets it too
KID_KINDS = ("calendar", "calendar_invite", "files_shared", TEST)
KEPT = ("paused", "linked_by", "linked_at")  # a device's own settings, kept when it subscribes again


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64u_decode(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _keys() -> tuple[ec.EllipticCurvePrivateKey, str]:
    with _lock:
        try:
            with open(KEY_FILE, encoding="utf-8") as f:
                pem = json.load(f)["private_pem"].encode()
            priv = serialization.load_pem_private_key(pem, password=None)
            assert isinstance(priv, ec.EllipticCurvePrivateKey)
        except (OSError, ValueError, KeyError, AssertionError):
            priv = ec.generate_private_key(ec.SECP256R1())
            pem = priv.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
            atomic_write_json(KEY_FILE, {"private_pem": pem.decode(), "created": time.time()})  # owner-only
    pub = priv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return priv, b64u(pub)


def public_key() -> str:
    """The applicationServerKey browsers subscribe with (base64url, uncompressed P-256 point)."""
    return _keys()[1]


def vapid_header(endpoint: str, now: float | None = None) -> str:
    priv, pub = _keys()
    p = urllib.parse.urlsplit(endpoint)
    header = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}).encode())
    claims = b64u(
        json.dumps(
            {"aud": f"{p.scheme}://{p.netloc}", "exp": int((now or time.time()) + 12 * 3600), "sub": CONTACT}
        ).encode()
    )
    signing_input = f"{header}.{claims}".encode()
    r, s = decode_dss_signature(priv.sign(signing_input, ec.ECDSA(hashes.SHA256())))
    sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    return f"vapid t={header}.{claims}.{b64u(sig)}, k={pub}"


def _load_subs() -> dict[str, dict[str, Any]]:
    try:
        with open(SUBS_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_subs(subs: dict[str, dict[str, Any]]) -> None:
    atomic_write_json(SUBS_FILE, subs, indent=1)  # owner-only (0600)


def valid_endpoint(endpoint: str) -> bool:
    """Push services are public https endpoints; never a LAN address (SSRF)."""
    if not str(endpoint).startswith("https://") or len(endpoint) > 1024:
        return False
    try:
        from backend.services.ssrf_guard import validate_public_url

        return validate_public_url(endpoint)[0]
    except Exception:
        logger.debug("web_push: endpoint check failed", exc_info=True)
        return False


class EndpointTaken(ValueError):
    """The browser's push address already belongs to another person (OS10-UI-17a)."""


def subscribe(username: str, sub: dict[str, Any], user_agent: str = "") -> None:
    endpoint = str(sub.get("endpoint") or "")
    keys = sub.get("keys") or {}
    if not valid_endpoint(endpoint) or not keys.get("p256dh") or not keys.get("auth"):
        raise ValueError("Not a valid push subscription")
    b64u_decode(keys["p256dh"])
    b64u_decode(keys["auth"])
    with _lock:
        subs = _load_subs()
        held = subs.get(endpoint)
        # another person's address is not taken over: their alerts would come here, and this person's go to them
        if held and held.get("user") != username:
            raise EndpointTaken("This browser already gets another person's alerts.")
        subs[endpoint] = {
            "user": username,
            "p256dh": keys["p256dh"],
            "auth": keys["auth"],
            "ua": user_agent[:120],
            "created": time.time(),
            **{k: held[k] for k in KEPT if held and k in held},
        }
        _save_subs(subs)


def unsubscribe(endpoint: str, username: str | None = None) -> bool:
    with _lock:
        subs = _load_subs()
        if endpoint in subs and (username is None or subs[endpoint]["user"] == username):
            del subs[endpoint]
            _save_subs(subs)
            push_queue.drop([device_id(endpoint)])
            return True
    return False


def forget_person(username: str) -> int:
    """A deleted account's browsers get no more alerts: a new account with the same name must not
    receive them. How many subscriptions went."""
    with _lock:
        subs = _load_subs()
        kept = {e: v for e, v in subs.items() if v.get("user") != username}
        if len(kept) != len(subs):
            _save_subs(kept)
            push_queue.drop([device_id(e) for e in subs if e not in kept])
    return len(subs) - len(kept)


def device_id(endpoint: str) -> str:
    """A short name for a subscription the app can show and send back: the endpoint itself works like a
    password for pushing to that device, so it never leaves the server."""
    return hashlib.sha256(endpoint.encode()).hexdigest()[:16]


def remove_device(dev_id: str, username: str) -> bool:
    """Removes one of this person's subscriptions by its device_id; someone else's is never found."""
    for s in subscriptions(username):
        if device_id(s["endpoint"]) == dev_id:
            return unsubscribe(s["endpoint"], username)
    return False


def subscriptions(username: str | None = None) -> list[dict[str, Any]]:
    return [{"endpoint": e, **v} for e, v in _load_subs().items() if username is None or v["user"] == username]


def _change(dev_id: str, username: str, change: dict[str, Any]) -> bool:
    """Sets (or with None removes) a device's own settings; only a device of `username` is found."""
    with _lock:
        subs = _load_subs()
        for endpoint, sub in subs.items():
            if sub.get("user") == username and device_id(endpoint) == dev_id:
                for k, v in change.items():
                    if v is None:
                        sub.pop(k, None)
                    else:
                        sub[k] = v
                _save_subs(subs)
                return True
    return False


def set_paused(dev_id: str, username: str, paused: bool) -> bool:
    """Pauses one of a person's devices (no pushes, nothing kept for it) or lets it get them again."""
    changed = _change(dev_id, username, {"paused": True if paused else None})
    if changed and paused:
        push_queue.drop([dev_id])
    return changed


def link_kid(dev_id: str, kid: str, by: str, on: bool) -> bool:
    """An adult adds a kid's phone (it then gets Calendar and shared folders) or takes it off again."""
    return _change(
        dev_id, kid, {"linked_by": by, "linked_at": time.time()} if on else {"linked_by": None, "linked_at": None}
    )


def roles() -> dict[str, str]:
    """{username: role_id} of every account ({} when the accounts cannot be read)."""
    try:
        from backend.users_db import list_users

        return {str(u.get("username") or ""): str(u.get("role_id") or "") for u in list_users()}
    except (sqlite3.Error, OSError):  # an unreadable account list must not stop an alert
        logger.debug("web_push: the accounts could not be read", exc_info=True)
        return {}


def device_gets(sub: dict[str, Any], kind: str, role: str) -> bool:
    """Whether one device takes a push of this kind: not when its person paused it; a kid's phone only
    once an adult added it, and then only for Calendar, folders shared with the kid and a test."""
    if sub.get("paused"):
        return False
    if role == "kid":
        return bool(sub.get("linked_by")) and kind in KID_KINDS
    return True


def _people_with_a_device() -> list[str]:
    return sorted({str(s.get("user") or "") for s in subscriptions()} - {""})


def _devices_of(users: Container[str], kind: str) -> list[dict[str, Any]]:
    role_of = roles()
    return [s for s in subscriptions() if s["user"] in users and device_gets(s, kind, role_of.get(s["user"], ""))]


def reaches_a_phone(kind: str, level: str) -> bool:
    """Whether the household's alert of this kind gets to any phone, now or when somebody's quiet time ends:
    what notify goes by when nobody is named."""
    from backend.services import notif_prefs

    return bool(_devices_of(notif_prefs.push_choices(_people_with_a_device(), kind, level, time.time()), kind))


def encrypt(payload: bytes, p256dh: str, auth: str) -> bytes:
    import http_ece

    eph = ec.generate_private_key(ec.SECP256R1())
    return http_ece.encrypt(
        payload, private_key=eph, dh=b64u_decode(p256dh), auth_secret=b64u_decode(auth), version="aes128gcm"
    )


def send(sub: dict[str, Any], message: dict[str, Any], ttl: int = 86400, client: httpx.Client | None = None) -> int:
    body = encrypt(json.dumps(message).encode(), sub["p256dh"], sub["auth"])
    headers = {
        "Authorization": vapid_header(sub["endpoint"]),
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
        "TTL": str(ttl),
        "Urgency": "high" if message.get("level") in ("critical", "alert", "error") else "normal",
    }
    own = client is None
    c = client or httpx.Client(timeout=10)
    try:
        return c.post(sub["endpoint"], content=body, headers=headers).status_code
    finally:
        if own:
            c.close()


def notify(
    title: str,
    body: str,
    level: str = "normal",
    url: str = "/",
    users: list[str] | None = None,
    client: httpx.Client | None = None,
    kind: str = "",
    held: bool = False,
    mark: dict[str, Any] | None = None,
) -> dict[str, int]:
    """Sends to the devices of `users` (default: all admins). Returns status per endpoint.
    `kind` (an alert kind, or signins/calendar/files) follows each person's own choices
    (notif_prefs): their Phone tick, their quiet time and their daily summary; without users, the
    household's alert goes to who may get it and chose to. `held`: it already waited for those
    choices (notif_held). `mark`: what it is about (silences.mark_of); who silenced that gets no push.
    What a device's push service does not take waits in push_queue."""
    msg = {
        "id": os.urandom(6).hex(),
        "title": title[:120],
        "body": body[:400],
        "level": level,
        "url": url,
        "ts": int(time.time()),
    }
    if kind and not held and kind != TEST:
        from backend.services import notif_prefs

        named = users is not None
        candidates = users if named else _people_with_a_device()
        users = notif_prefs.push_audience(list(candidates or []), kind, level, msg, explicit=named, mark=mark)
    elif users is None:
        from backend.users_db import list_users

        users = [
            u["username"]
            for u in list_users()
            if u.get("status", "active") == "active" and u.get("role_id") in ("superadmin", "admin")
        ]
    out: dict[str, int] = {}
    for sub in _devices_of(users, kind):
        try:
            status = send(sub, msg, client=client)
        except Exception as e:
            logger.debug(f"[WebPush] send failed: {e}")
            status = 0
        out[sub["endpoint"][:60]] = status
        if status in (404, 410):
            unsubscribe(sub["endpoint"])
        elif not 200 <= status < 300:
            push_queue.put(device_id(sub["endpoint"]), msg)  # the app takes it when it checks in
    return out
