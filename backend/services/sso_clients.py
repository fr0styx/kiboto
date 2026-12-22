"""The apps that sign people in with Kiboto (OpenID Connect clients), in DATA_DIR/sso/clients.json.

Each client has an id (kiboto-<app>-<6 random>), the SHA-256 of its secret (the secret itself is
shown once, when it is made, and never kept), the exact addresses it may send people back to, the
Kiboto app it is for (whose "who can open it" list, ADR 0010, decides who may sign in) and the one
issuer recorded for it. Redirect addresses are matched exactly, never by prefix or pattern.

An address added by hand is https, or plain http on a private address (the home network, .local,
.home.arpa, the tailnet), with no fragment, no user part and no custom scheme: custom schemes
(app.immich:///...) only ever come from the catalog's own metadata.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import time
import urllib.parse
from typing import Any

from backend import config
from backend.fsutil import atomic_write_json, locked_json, read_json

ID_RE = re.compile(r"^kiboto-[a-z0-9-]{1,40}-[a-z0-9]{6}$")
APP_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
MAX_URIS = 12
MAX_URI = 2048
MAX_NAME = 60
MAX_CLIENTS = 200
_PRIVATE_SUFFIXES = (".local", ".home.arpa", ".lan", ".internal", ".ts.net")
TAILNET4 = ipaddress.ip_network("100.64.0.0/10")


class ClientError(ValueError):
    """A client that can't be kept as sent (the text says why, for an administrator)."""


def _path() -> str:
    return os.path.join(config.DATA_DIR, "sso", "clients.json")


def _read() -> dict[str, dict[str, Any]]:
    data = read_json(_path(), {})
    clients = data.get("clients") if isinstance(data, dict) else None
    return {str(k): v for k, v in (clients or {}).items() if isinstance(v, dict) and ID_RE.match(str(k))}


def _save(clients: dict[str, dict[str, Any]]) -> None:
    atomic_write_json(_path(), {"clients": clients})


def hash_secret(secret: str) -> str:
    return hashlib.sha256(str(secret).encode("utf-8")).hexdigest()


def get(client_id: str) -> dict[str, Any] | None:
    if not ID_RE.match(str(client_id or "")):
        return None
    c = _read().get(client_id)
    return {**c, "client_id": client_id} if c else None


def all_clients() -> list[dict[str, Any]]:
    return [{**c, "client_id": k} for k, c in sorted(_read().items(), key=lambda kv: str(kv[1].get("name") or ""))]


def secret_ok(client: dict[str, Any], given: str) -> bool:
    want = str(client.get("secret_sha256") or "")
    return bool(want) and bool(given) and hmac.compare_digest(want, hash_secret(given))


def redirect_ok(client: dict[str, Any], uri: str) -> bool:
    """An exact match with one of the client's addresses: no prefix, no case folding, no pattern."""
    return bool(uri) and any(hmac.compare_digest(uri, str(u)) for u in client.get("redirect_uris") or [])


def logout_ok(client: dict[str, Any], uri: str) -> bool:
    return bool(uri) and any(hmac.compare_digest(uri, str(u)) for u in client.get("post_logout_uris") or [])


def _private_host(host: str) -> bool:
    host = host.lower().strip("[]")
    if host == "localhost" or host.endswith(_PRIVATE_SUFFIXES):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or (ip.version == 4 and ip in TAILNET4)


def check_uri(uri: Any) -> str:
    """An address an administrator typed, as kept; ClientError when it is not allowed."""
    text = str(uri or "").strip()
    if not text or len(text) > MAX_URI or any(c in text for c in " \t\r\n\\*"):
        raise ClientError("Each address must be a whole https address, with no spaces or wildcards.")
    try:
        parts = urllib.parse.urlsplit(text)
    except ValueError as e:
        raise ClientError("That address could not be read.") from e
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise ClientError("Only https addresses can be added by hand (custom app schemes come from the catalog).")
    if parts.fragment or "#" in text or parts.username or parts.password:
        raise ClientError("An address may not have a # part or a user name in it.")
    if parts.scheme == "http" and not _private_host(parts.hostname):
        raise ClientError("Plain http is only allowed for an address in the home network.")
    return text


def check_uris(values: Any, need_one: bool) -> list[str]:
    values = values if isinstance(values, list) else []
    out: list[str] = []
    for v in values[: MAX_URIS + 1]:
        uri = check_uri(v)
        if uri not in out:
            out.append(uri)
    if len(out) > MAX_URIS:
        raise ClientError(f"At most {MAX_URIS} addresses.")
    if need_one and not out:
        raise ClientError("Add the address the app sends people back to (its redirect or callback address).")
    return out


def _slug(app: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", app.lower()).strip("-")[:40]
    return s or "app"


def add(
    name: str,
    app: str,
    redirect_uris: list[str],
    issuer: str,
    *,
    post_logout_uris: list[str] | None = None,
    public: bool = False,
    placeholder_email: bool = False,
    refresh: bool = False,
    by: str = "",
    now: float | None = None,
) -> tuple[dict[str, Any], str]:
    """Keeps a new client; returns it and its secret ("" for a public client), shown this once."""
    name = " ".join(str(name or "").split())[:MAX_NAME]
    if not name:
        raise ClientError("Give the app a name.")
    if not APP_RE.match(str(app or "")):
        raise ClientError("Pick which Kiboto app this is, so its sharing decides who may sign in.")
    uris = check_uris(redirect_uris, need_one=True)
    after = check_uris(post_logout_uris or [], need_one=False)
    secret = "" if public else secrets.token_urlsafe(32)
    entry = {
        "name": name,
        "app": app,
        "redirect_uris": uris,
        "post_logout_uris": after,
        "public": bool(public),
        "secret_sha256": hash_secret(secret) if secret else "",
        "issuer": str(issuer),
        "placeholder_email": bool(placeholder_email),
        "refresh": bool(refresh),
        "source": "manual",
        "made_by": str(by or ""),
        "made_at": time.time() if now is None else now,
    }
    return {**entry, "client_id": _keep(app, entry)}, secret


def _keep(app: str, entry: dict[str, Any]) -> str:
    """Stores a new client under a new id (kiboto-<app>-<6 random>) and returns the id."""
    with locked_json(_path()):
        clients = _read()
        if len(clients) >= MAX_CLIENTS:
            raise ClientError("Too many apps are connected already.")
        client_id = f"kiboto-{_slug(app)}-{secrets.token_hex(3)}"
        while client_id in clients:
            client_id = f"kiboto-{_slug(app)}-{secrets.token_hex(3)}"
        clients[client_id] = entry
        _save(clients)
    return client_id


CUSTOM_SCHEME = re.compile(r"^[a-z][a-z0-9.+-]{1,40}:/{0,3}[A-Za-z0-9._~/-]*$")


def catalog_uris(values: list[str]) -> list[str]:
    """The addresses a catalog app's client is given: each one an administrator could type (https,
    or http at home), or a custom scheme of the app's own mobile app, which only the catalog's own
    metadata brings. Addresses that are neither are left out (an address the app was installed at
    that is not a home address, say), never kept."""
    out: list[str] = []
    for value in values[: MAX_URIS * 4]:
        text = str(value or "")
        scheme = text.split(":", 1)[0].lower()
        if (
            scheme not in ("http", "https")
            and CUSTOM_SCHEME.match(text)
            and scheme not in ("javascript", "data", "file")
        ):
            ok = text
        else:
            try:
                ok = check_uri(text)
            except ClientError:
                continue
        if ok not in out:
            out.append(ok)
    return out[: MAX_URIS * 4]


def add_catalog(
    name: str,
    app: str,
    catalog_id: str,
    redirect_uris: list[str],
    issuer: str,
    *,
    post_logout_uris: list[str] | None = None,
    extra: dict[str, Any] | None = None,
    by: str = "",
    now: float | None = None,
) -> tuple[dict[str, Any], str]:
    """A client for an app the App Center installed (sso-3): always confidential (with a secret,
    returned this once), its addresses from the catalog and the app's own addresses. `extra`: the
    catalog's placeholder_email, refresh, pkce and per-app role claim (sso-4)."""
    uris = catalog_uris(redirect_uris)
    if not uris or not APP_RE.match(str(app or "")):
        raise ClientError("The app has no address a sign-in can come back to.")
    more = extra or {}
    secret = secrets.token_urlsafe(32)
    entry = {
        "name": " ".join(str(name or app).split())[:MAX_NAME],
        "app": app,
        "redirect_uris": uris,
        "post_logout_uris": catalog_uris(post_logout_uris or []),
        "public": False,
        "secret_sha256": hash_secret(secret),
        "issuer": str(issuer),
        "placeholder_email": bool(more.get("placeholder_email")),
        "refresh": bool(more.get("refresh")),
        "pkce": bool(more.get("pkce")),
        "source": "catalog",
        "catalog_id": str(catalog_id),
        "made_by": str(by or ""),
        "made_at": time.time() if now is None else now,
    }
    for key in ("roles", "role_claim", "role_claim_list"):
        if more.get(key):
            entry[key] = more[key]
    return {**entry, "client_id": _keep(app, entry)}, secret


MOVED_EXTRA = ("placeholder_email", "refresh", "roles", "role_claim", "role_claim_list")


def add_moved(
    name: str,
    app: str,
    preset: str,
    redirect_uris: list[str],
    issuer: str,
    *,
    extra: dict[str, Any] | None = None,
    by: str = "",
    now: float | None = None,
) -> tuple[dict[str, Any], str]:
    """A client for an app moved from Pocket ID that its administrator sets up by hand (sso-5): always
    confidential (the secret is returned this once), its addresses the ones the app had there, which
    come from Kiboto's own presets (so the app's own mobile scheme may be one of them). `extra`: the
    catalog block's placeholder e-mail, refresh and role claim, when Kiboto has one for the app."""
    uris = catalog_uris(redirect_uris)
    if not uris or not APP_RE.match(str(app or "")):
        raise ClientError("The app has no address a sign-in can come back to.")
    more = extra or {}
    secret = secrets.token_urlsafe(32)
    entry: dict[str, Any] = {
        "name": " ".join(str(name or app).split())[:MAX_NAME],
        "app": app,
        "redirect_uris": uris,
        "post_logout_uris": [],
        "public": False,
        "secret_sha256": hash_secret(secret),
        "issuer": str(issuer),
        "source": "pocket_id",
        "preset": str(preset),
        "made_by": str(by or ""),
        "made_at": time.time() if now is None else now,
    }
    entry.update({k: more[k] for k in MOVED_EXTRA if more.get(k)})
    entry.setdefault("placeholder_email", False)
    entry.setdefault("refresh", False)
    return {**entry, "client_id": _keep(app, entry)}, secret


def add_gate(app: str, redirect_uris: list[str], issuer: str, now: float | None = None) -> dict[str, Any]:
    """The client Kiboto's own sign-in in front of an app (header sign-in, sso-7) uses: confidential
    with a secret nobody keeps (only Kiboto's own process exchanges its codes, with PKCE), a refresh
    chain that is the sign-in's life, its addresses the app's own as Kiboto knows them."""
    uris = [u for u in catalog_uris(redirect_uris) if u.startswith(("https://", "http://"))]
    if not uris or not APP_RE.match(str(app or "")):
        raise ClientError("The app has no address a sign-in can come back to.")
    entry = {
        "name": " ".join(str(app).split())[:MAX_NAME],
        "app": app,
        "redirect_uris": uris,
        "post_logout_uris": [],
        "public": False,
        "secret_sha256": hash_secret(secrets.token_urlsafe(32)),
        "issuer": str(issuer),
        "placeholder_email": False,
        "refresh": True,
        "pkce": True,
        "source": "gate",
        "made_by": "",
        "made_at": time.time() if now is None else now,
    }
    return {**entry, "client_id": _keep(app, entry)}


def set_redirects(client_id: str, redirect_uris: list[str], post_logout_uris: list[str]) -> bool:
    """A catalog client's addresses again, worked out from where its app is reached now (exact, as
    ever); the same for the client of Kiboto's sign-in in front of an app (sso-7). False when the
    client is gone or is neither."""
    uris = catalog_uris(redirect_uris)
    with locked_json(_path()):
        clients = _read()
        c = clients.get(client_id)
        if not c or c.get("source") not in ("catalog", "gate") or not uris:
            return False
        after = catalog_uris(post_logout_uris)
        if c.get("redirect_uris") == uris and c.get("post_logout_uris") == after:
            return False
        c["redirect_uris"], c["post_logout_uris"] = uris, after
        _save(clients)
        return True


def new_secret(client_id: str) -> str:
    """A new secret for a confidential client (the old one stops at once); "" when there is none."""
    with locked_json(_path()):
        clients = _read()
        c = clients.get(client_id)
        if not c or c.get("public"):
            return ""
        secret = secrets.token_urlsafe(32)
        c["secret_sha256"] = hash_secret(secret)
        c["rekeyed_at"] = time.time()
        _save(clients)
        return secret


def set_issuer(client_id: str, issuer: str) -> bool:
    with locked_json(_path()):
        clients = _read()
        if client_id not in clients:
            return False
        clients[client_id]["issuer"] = str(issuer)
        _save(clients)
        return True


def remove(client_id: str) -> dict[str, Any] | None:
    with locked_json(_path()):
        clients = _read()
        gone = clients.pop(client_id, None)
        if gone is not None:
            _save(clients)
        return gone


def shown(client: dict[str, Any]) -> dict[str, Any]:
    """A client as an administrator's page shows it: never the secret or its hash."""
    return {
        "client_id": client.get("client_id", ""),
        "name": client.get("name", ""),
        "app": client.get("app", ""),
        "redirect_uris": list(client.get("redirect_uris") or []),
        "post_logout_uris": list(client.get("post_logout_uris") or []),
        "public": bool(client.get("public")),
        "placeholder_email": bool(client.get("placeholder_email")),
        "refresh": bool(client.get("refresh")),
        "issuer": client.get("issuer", ""),
        "source": client.get("source", "manual"),
        "catalog_id": client.get("catalog_id", ""),
        "made_at": client.get("made_at"),
    }
