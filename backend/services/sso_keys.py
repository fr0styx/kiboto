"""The signing keys of Kiboto's own sign-in for apps (OpenID Connect provider, sso-1).

RSA 2048 keys sign ID tokens with RS256, the one algorithm every OpenID Connect provider must offer
and every app takes. A key's `kid` is its RFC 7638 thumbprint. The keys live in
DATA_DIR/sso/keys.json (owner only), each private key sealed with secret_box; a rotation of Kiboto's
own secret key seals them again (reseal, called by key_rotation).

Planned rotation, every ROTATE_DAYS: PUBLISH_DAYS before the key in use is due, the next key is made
and published in the JWKS without being used; on its day it signs, and the old key stays published
for PUBLISH_DAYS more, then it is dropped. So an app that caches the JWKS for hours always knows a
key before it signs anything. The timeline moves on whenever the keys are read (tick), so no
scheduler job is needed: a next key is always made with a start PUBLISH_DAYS after the moment it
is made, whenever that is. "Rotate now" (an administrator) switches at once and drops the old keys.

Losing the keys does no harm: ID tokens live a few minutes, and new keys simply follow.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
import time
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from backend import config, secret_box
from backend.fsutil import atomic_write_json, read_json

DAY = 86400.0
ROTATE_DAYS = 90
PUBLISH_DAYS = 7
BITS = 2048
_lock = threading.RLock()
_cache: dict[str, Any] = {}  # kid -> private key object (opened once per process)


def _path() -> str:
    return os.path.join(config.DATA_DIR, "sso", "keys.json")


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unb64(text: str) -> bytes:
    text = str(text or "")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _int_b64(n: int) -> str:
    return b64(n.to_bytes((n.bit_length() + 7) // 8, "big"))


def public_jwk(key: rsa.RSAPublicKey) -> dict[str, str]:
    nums = key.public_numbers()
    return {"kty": "RSA", "e": _int_b64(nums.e), "n": _int_b64(nums.n)}


def thumbprint(jwk: dict[str, str]) -> str:
    """RFC 7638: SHA-256 of the required members in lexical order, without white space."""
    need = {"e": jwk["e"], "kty": jwk["kty"], "n": jwk["n"]}
    return b64(hashlib.sha256(json.dumps(need, separators=(",", ":"), sort_keys=True).encode()).digest())


def _read() -> list[dict[str, Any]]:
    data = read_json(_path(), {})
    keys = data.get("keys") if isinstance(data, dict) else None
    return [k for k in keys or [] if isinstance(k, dict) and k.get("kid") and k.get("private")]


def _save(keys: list[dict[str, Any]]) -> None:
    atomic_write_json(_path(), {"keys": keys})


def _new(use_from: float, now: float) -> dict[str, Any]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=BITS)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    jwk = public_jwk(key.public_key())
    kid = thumbprint(jwk)
    _cache[kid] = key
    return {
        "kid": kid,
        "public": jwk,
        "private": secret_box.seal(pem.decode("ascii")),
        "made": now,
        "use_from": use_from,
    }


def _private(entry: dict[str, Any]) -> rsa.RSAPrivateKey:
    kid = entry["kid"]
    key = _cache.get(kid)
    if key is None:
        loaded = serialization.load_pem_private_key(secret_box.unseal(entry["private"]).encode("ascii"), password=None)
        if not isinstance(loaded, rsa.RSAPrivateKey):
            raise ValueError("not an RSA key")
        key = _cache[kid] = loaded
    return key


def _signing(keys: list[dict[str, Any]], now: float) -> dict[str, Any] | None:
    """The newest key whose day has come."""
    ready = [k for k in keys if float(k.get("use_from") or 0) <= now]
    return max(ready, key=lambda k: float(k["use_from"])) if ready else None


def tick(now: float | None = None) -> list[dict[str, Any]]:
    """Moves the timeline on (first key, next key published, old key dropped); returns the keys."""
    now = time.time() if now is None else now
    with _lock:
        keys = _read()
        changed = False
        current = _signing(keys, now)
        if current is None and not keys:
            keys, current, changed = [_new(now, now)], None, True
            current = keys[0]
        if current is not None:
            later = [k for k in keys if float(k["use_from"]) > float(current["use_from"])]
            due = float(current["use_from"]) + ROTATE_DAYS * DAY
            if not later and now >= due - PUBLISH_DAYS * DAY:
                keys.append(_new(now + PUBLISH_DAYS * DAY, now))
                changed = True
            # a key no longer used is dropped PUBLISH_DAYS after its successor started signing
            keep = [k for k in keys if not _retired(k, keys, now)]
            if len(keep) != len(keys):
                keys, changed = keep, True
        if changed:
            _save(keys)
        return keys


def _retired(entry: dict[str, Any], keys: list[dict[str, Any]], now: float) -> bool:
    after = [float(k["use_from"]) for k in keys if float(k["use_from"]) > float(entry["use_from"])]
    started = [t for t in after if t <= now]
    return bool(started) and now >= min(started) + PUBLISH_DAYS * DAY


def rotate_now(now: float | None = None) -> str:
    """A new key signs at once; every other key is dropped. Returns the new kid."""
    now = time.time() if now is None else now
    with _lock:
        entry = _new(now, now)
        _save([entry])
        return entry["kid"]


def jwks(now: float | None = None) -> dict[str, Any]:
    """The public keys: the one in use, the next one and the previous one (never a private part)."""
    keys = tick(now)
    return {"keys": [{**k["public"], "kid": k["kid"], "use": "sig", "alg": "RS256"} for k in keys]}


def summary(now: float | None = None) -> list[dict[str, Any]]:
    """For the settings card: each key's kid, when it signs from and whether it signs now."""
    now = time.time() if now is None else now
    keys = tick(now)
    current = _signing(keys, now)
    out = []
    for k in sorted(keys, key=lambda k: float(k["use_from"])):
        state = (
            "signing"
            if current and k["kid"] == current["kid"]
            else ("next" if float(k["use_from"]) > now else "previous")
        )
        out.append({"kid": k["kid"], "use_from": float(k["use_from"]), "state": state})
    return out


def sign(claims: dict[str, Any], now: float | None = None) -> str:
    """A compact JWS (RS256) of the claims, with the key in use."""
    keys = tick(now)
    entry = _signing(keys, time.time() if now is None else now)
    if entry is None:
        raise RuntimeError("no signing key")
    header = {"alg": "RS256", "typ": "JWT", "kid": entry["kid"]}
    head = b64(json.dumps(header, separators=(",", ":")).encode())
    body = b64(json.dumps(claims, separators=(",", ":")).encode())
    signed = f"{head}.{body}".encode("ascii")
    sig = _private(entry).sign(signed, padding.PKCS1v15(), hashes.SHA256())
    return f"{head}.{body}.{b64(sig)}"


def verify(token: str, now: float | None = None) -> dict[str, Any] | None:
    """The claims of a token this provider signed with a key it still publishes; None otherwise.
    Its expiry is not checked here (an id_token_hint may have run out)."""
    parts = str(token or "").split(".")
    if len(parts) != 3 or len(token) > 16384:
        return None
    try:
        header = json.loads(unb64(parts[0]))
        claims = json.loads(unb64(parts[1]))
        sig = unb64(parts[2])
    except (ValueError, TypeError):
        return None
    if not isinstance(header, dict) or header.get("alg") != "RS256" or not isinstance(claims, dict):
        return None
    entry = next((k for k in tick(now) if k["kid"] == header.get("kid")), None)
    if entry is None:
        return None
    try:
        _private(entry).public_key().verify(
            sig, f"{parts[0]}.{parts[1]}".encode("ascii"), padding.PKCS1v15(), hashes.SHA256()
        )
    except (InvalidSignature, ValueError):
        return None
    return claims


def reseal() -> int:
    """After a rotation of Kiboto's own secret key: seal the private keys again."""
    with _lock:
        keys = _read()
        for k in keys:
            k["private"] = secret_box.seal(secret_box.unseal(k["private"]))
        if keys:
            _save(keys)
        return len(keys)


def forget() -> None:
    """Drops the opened keys (tests; a restore of the data folder)."""
    with _lock:
        _cache.clear()
