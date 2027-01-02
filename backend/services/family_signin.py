"""One family sign-in for the apps (NFEAT-6, D16): Pocket ID, run and filled by Kiboto.

Turned on (confirmed), Kiboto starts Pocket ID in a container of its own, kiboto-id, on port 1411,
with keys it makes and keeps sealed. Passkeys need https, so Pocket ID lives at the NAS's Tailscale
HTTPS address for apps (port 1411 + 10000), which remote access already serves for every app.

Kiboto keeps Pocket ID's people in step with its own: each active Kiboto user gets a Pocket ID account
in the group "kiboto-family" (administrators stay administrators), and a user turned off or removed
in Kiboto is turned off there. Pocket ID has no passwords: "Send a sign-in link" gives a link for
one person that signs them in once (24 hours) so they can add a passkey.

Connecting an app (Immich, Nextcloud, Paperless, Audiobookshelf, Jellyfin) makes it an OIDC client in
Pocket ID with the app's own callback addresses, and shows the issuer, client ID and secret to paste
into the app's sign-in settings, with where to put them.

Who may sign in to a connected app (ADR 0010): an app connected from now on follows "who can open it"
and "who can look after it" in Kiboto (administrators, and the people and groups it is shared with,
app_use.allowed_people): it gets a Pocket ID group of its own (APP_GROUP + its key), kept in step
when its sharing changes and when people are brought up to date. Apps that were connected before
this keep letting the whole family group in, so nobody is locked out: the first look of this version
records them as "family" (mark_connected_apps), and reconnecting such an app keeps that.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
import urllib.error
import urllib.request
from typing import Any

from backend import helper_access, product, runtime, secret_box
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, read_json
from backend.services import tailnet_ports

CONTAINER = "kiboto-id"
IMAGE = "ghcr.io/pocket-id/pocket-id:v2-distroless"  # runs as uid 1000, needs no capability
RUNS_AS = 1000
PORT = 1411
HTTPS_PORT = PORT + tailnet_ports.APP_OFFSET
CONFIG_FILE = os.path.join(DATA_DIR, "family_signin.json")
GROUP = "kiboto-family"
APP_GROUP = "kiboto-app-"  # + the app's key: the people an app connected after ADR 0010 lets in
FAMILY, SHARED = "family", "shared"  # who may sign in to a connected app (modes)
LINK_SECONDS = 24 * 3600
NO_DOCKER = "Docker didn't answer, so the sign-in service can't be started."
_lock = threading.Lock()
_open = urllib.request.urlopen  # Pocket ID on the Docker network or the host port

# OIDC presets: the callback addresses each app expects (relative to its address) and where its settings are
APPS: dict[str, dict[str, Any]] = {
    "immich": {
        "name": "Immich",
        "callbacks": ["auth/login", "user-settings", "app.immich:///oauth-callback"],
        "where": "Immich → Administration → Settings → Authentication Settings → OAuth: turn it on and paste "
        'the issuer URL, client ID and secret; button text "Sign in with Kiboto".',
    },
    "nextcloud": {
        "name": "Nextcloud",
        "callbacks": ["apps/user_oidc/code"],
        "where": 'Nextcloud → Apps: install "OpenID Connect user backend", then Administration settings → '
        "OpenID Connect → Register a provider named Kiboto with the client ID, secret and discovery URL.",
    },
    "paperless": {
        "name": "Paperless-ngx",
        "callbacks": ["accounts/oidc/kiboto/login/callback/"],
        "where": "Paperless-ngx: set PAPERLESS_APPS=allauth.socialaccount.providers.openid_connect and "
        'PAPERLESS_SOCIALACCOUNT_PROVIDERS with provider_id "kiboto", the client ID, secret and server URL '
        "(the issuer), then restart the app.",
    },
    "audiobookshelf": {
        "name": "Audiobookshelf",
        "callbacks": ["auth/openid/callback", "auth/openid/mobile-redirect"],
        "where": "Audiobookshelf → Settings → Authentication → OpenID Connect: paste the issuer URL and press "
        "Auto-populate, then the client ID and secret.",
    },
    "jellyfin": {
        "name": "Jellyfin",
        "callbacks": ["sso/OID/redirect/kiboto"],
        "where": 'Jellyfin: install the SSO-Auth plugin, then add an OpenID provider named "kiboto" with the '
        "issuer URL as endpoint, the client ID and secret.",
    },
}


class SignInError(RuntimeError):
    """Something the owner can act on: no HTTPS yet, Docker or Pocket ID not answering, an app not installed."""


def config() -> dict[str, Any]:
    data = read_json(CONFIG_FILE, {})
    data = data if isinstance(data, dict) else {}
    data.setdefault("users", {})
    data.setdefault("clients", {})
    return data


def _save(data: dict[str, Any]) -> None:
    atomic_write_json(CONFIG_FILE, data)


def _mark(data: dict[str, Any]) -> bool:
    """Once: every app connected before ADR 0010 keeps letting the family group in. True when changed."""
    modes = data.get("modes")
    modes = dict(modes) if isinstance(modes, dict) else {}
    if data.get("modes_marked"):
        data["modes"] = modes
        return False
    for key in data["clients"]:
        modes.setdefault(key, FAMILY)
    data["modes"], data["modes_marked"] = modes, True
    return True


def mark_connected_apps() -> list[str]:
    """The one-time step at the first start of this version; returns the apps that let the family in."""
    with _lock:
        data = config()
        if _mark(data) and data["clients"]:  # nothing connected yet: nothing to keep, no file written
            _save(data)
    return sorted(k for k, m in data["modes"].items() if m == FAMILY and k in data["clients"])


def _docker(method: str, path: str, body: dict | None = None) -> tuple[int, Any]:
    from backend.services.container_mutator import docker_request

    try:
        return docker_request(method, path, body=body)
    except (OSError, RuntimeError):
        logger.debug("[FamilySignIn] Docker did not answer %s %s", method, path, exc_info=True)
        return 0, None


def _self() -> dict[str, Any]:
    from backend.services import nas_name

    return nas_name._self()


def _remote() -> dict[str, Any]:
    from backend.services import remote_access

    return remote_access.status()


def app_url(remote: dict[str, Any] | None = None) -> str:
    """https://<name>:11411 when remote access serves HTTPS, else ""."""
    st = remote if remote is not None else _remote()
    return f"https://{st['name']}:{HTTPS_PORT}" if st.get("https") and st.get("name") else ""


def _network(me: dict[str, Any]) -> str:
    mode = str((me.get("HostConfig") or {}).get("NetworkMode") or "")
    return "" if mode in ("", "default", "bridge", "host") or mode.startswith("container:") else mode


def internal_base(me: dict[str, Any] | None = None) -> str:
    """Where Kiboto reaches Pocket ID: by name on a shared Docker network, else the host port."""
    me = me if me is not None else _self()
    return f"http://{CONTAINER}:{PORT}" if me and _network(me) else f"http://127.0.0.1:{PORT}"


def desired(me: dict[str, Any], data: dict[str, Any], url: str) -> dict[str, Any]:
    from backend.services.hw_helper_container import host_data_dir
    from backend.services.image_ref import pinned

    host = host_data_dir(me)
    want: dict[str, Any] = {
        "Image": pinned(IMAGE),
        "Env": [
            f"APP_URL={url}",
            f"ENCRYPTION_KEY={secret_box.unseal(data['enc_key'])}",
            f"STATIC_API_KEY={secret_box.unseal(data['api_key'])}",
            "APP_NAME=Kiboto sign-in",
            "ALLOW_USER_SIGNUPS=disabled",
            "TRUST_PROXY=true",
        ],
        "ExposedPorts": {f"{PORT}/tcp": {}},
        "HostConfig": {
            "PortBindings": {f"{PORT}/tcp": [{"HostPort": str(PORT)}]},
            "Binds": [f"{host}/pocket-id:/app/data"],
            "RestartPolicy": {"Name": "unless-stopped"},
            "CapDrop": ["ALL"],
            "SecurityOpt": ["no-new-privileges:true"],
        },
    }
    net = _network(me)
    if net:
        want["HostConfig"]["NetworkMode"] = net
    fingerprint = hashlib.sha256(json.dumps(want, sort_keys=True).encode()).hexdigest()[:16]
    want["Labels"] = {
        "app": CONTAINER,
        "managed-by": product.CONTAINER,
        "kiboto.config": fingerprint,
        "net.unraid.docker.webui": f"http://[IP]:[PORT:{PORT}]/",
    }
    return want


def _ensure_container(data: dict[str, Any], url: str) -> None:
    from backend.services.container_mutator import pull_container_image
    from backend.services.hw_helper_container import host_data_dir

    me = _self()
    if not me and not runtime.native():  # natively Kiboto has no container: Pocket ID's host port
        raise SignInError(NO_DOCKER)
    if not host_data_dir(me):
        raise SignInError("Kiboto's data folder isn't a folder on the host, so Pocket ID can't keep its data there.")
    folder = os.path.join(DATA_DIR, "pocket-id")
    os.makedirs(folder, exist_ok=True)
    from backend.door import chown_app_dir

    if not chown_app_dir(folder, RUNS_AS, RUNS_AS):  # Pocket ID writes its database there as its own user
        logger.info("[FamilySignIn] Could not hand %s to uid %s", folder, RUNS_AS)
    want = desired(me, data, url)
    code, info = _docker("GET", f"/containers/{CONTAINER}/json")
    if code == 200 and isinstance(info, dict):
        if (info.get("Config") or {}).get("Labels", {}).get("kiboto.config") == want["Labels"]["kiboto.config"]:
            if not (info.get("State") or {}).get("Running"):
                _docker("POST", f"/containers/{CONTAINER}/start")
            return
        _docker("POST", f"/containers/{CONTAINER}/stop?t=5")
        _docker("DELETE", f"/containers/{CONTAINER}?force=true")
    try:
        pull_container_image(want["Image"])
    except RuntimeError as e:
        raise SignInError(f"Pocket ID's image couldn't be downloaded: {e}") from None
    created, resp = _docker("POST", f"/containers/create?name={CONTAINER}", want)
    if created not in (200, 201):
        logger.warning("[FamilySignIn] Could not create %s: %s %s", CONTAINER, created, resp)
        raise SignInError("Pocket ID's container could not be created.")
    _docker("POST", f"/containers/{CONTAINER}/start")


def enable(actor: str = "") -> dict[str, Any]:
    """Starts Pocket ID (its keys made once and kept), gives it its HTTPS address, then fills in the family."""
    url = app_url()
    if not url:
        raise SignInError("Passkeys need https: connect Tailscale and turn on HTTPS in Use from anywhere first.")
    with _lock:
        data = config()
        data.setdefault("enc_key", secret_box.seal(secrets.token_urlsafe(32)))
        data.setdefault("api_key", secret_box.seal(secrets.token_urlsafe(32)))
        data["enabled"] = True
        data["people_pending"] = True
        data["app_url"] = url
        _save(data)
        _ensure_container(data, url)
    _publish()
    audit("family_signin.enable", url, actor)
    try:
        sync(actor)
    except SignInError as e:
        logger.info("[FamilySignIn] First sync waits for Pocket ID to start: %s", e)
    return status()


def _publish() -> None:
    from backend.services import remote_access

    try:
        remote_access.publish()
    except remote_access.RemoteAccessError as e:
        logger.info("[FamilySignIn] HTTPS for Pocket ID waits: %s", e)


def disable(actor: str = "") -> dict[str, Any]:
    """Stops and removes the container; Pocket ID's data stays, so turning it on again keeps every passkey."""
    with _lock:
        data = config()
        data["enabled"] = False
        _save(data)
        _docker("POST", f"/containers/{CONTAINER}/stop?t=5")
        _docker("DELETE", f"/containers/{CONTAINER}?force=true")
    audit("family_signin.disable", "", actor)
    return status()


def api(method: str, path: str, body: Any = None, opener: Any = None) -> Any:
    """One call to Pocket ID's API with Kiboto's key."""
    data = config()
    if not data.get("api_key"):
        raise SignInError("Turn on family sign-in first.")
    raw = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{internal_base()}{path}", data=raw, method=method)
    req.add_header("X-API-KEY", secret_box.unseal(data["api_key"]))
    req.add_header("Accept", "application/json")
    if raw is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with (opener or _open)(req, timeout=10) as resp:
            text = resp.read(1 << 20)
    except urllib.error.HTTPError as e:
        if method == "DELETE" and e.code == 404:
            return None  # a previous attempt may already have removed the client
        try:
            detail = str(json.loads(e.read(4096) or b"{}").get("error") or "")
        except (ValueError, OSError):
            detail = ""
        raise SignInError(f"Pocket ID answered {e.code}: {detail or e.reason}") from None
    except (urllib.error.URLError, OSError) as e:
        raise SignInError(f"Pocket ID isn't answering yet: {getattr(e, 'reason', e)}") from None
    try:
        return json.loads(text) if text else None
    except ValueError:
        raise SignInError("Pocket ID sent something that isn't JSON.") from None


def _all(path: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    page = 1
    while page < 50:
        got = api("GET", f"{path}?pagination[page]={page}&pagination[limit]=100") or {}
        items = got.get("data") or []
        out += [i for i in items if isinstance(i, dict)]
        total_pages = int(((got.get("pagination") or {}).get("totalPages")) or 1)
        if page >= total_pages or not items:
            return out
        page += 1
    return out


def _group_id() -> str:
    for g in _all("/api/user-groups"):
        if g.get("name") == GROUP:
            return str(g["id"])
    made = api("POST", "/api/user-groups", {"name": GROUP, "friendlyName": "Kiboto family"})
    return str((made or {}).get("id") or "")


def _account(user: dict[str, Any]) -> dict[str, Any]:
    name = str(user.get("display_name") or user.get("username") or "")
    first, _, last = name.partition(" ")
    body: dict[str, Any] = {
        "username": str(user.get("username") or "")[:50],
        "displayName": name[:100],
        "firstName": first[:50] or str(user.get("username") or "")[:50],
        "lastName": last[:50],
        "isAdmin": str(user.get("role_id") or "") == "admin",
        "disabled": user.get("status") != "active",
    }
    if user.get("email"):
        body["email"] = str(user["email"])
    return body


def _sync_people(data: dict[str, Any], accounts: dict[str, dict[str, Any]]) -> None:
    # Active membership and identity ownership have different lifetimes. Migrate the
    # old active map before removing anyone, and keep bindings across disabling/deletion.
    known = data["users"]
    if not data.get("people_pending") or "identities" not in data:
        data.setdefault("identities", dict(known))
        data["people_pending"] = True
        _save(data)
    identities = data["identities"]
    theirs = {str(u["id"]): u for u in _all("/api/users") if u.get("id")}
    names = {str(u.get("username")).casefold(): pid for pid, u in theirs.items()}
    # Reduce privileges by confirmed identity before any rename, collision check or grant.
    # Keep the remote profile intact so even a conflicting rename cannot prevent demotion.
    active = {uid: body for uid, body in accounts.items() if not body["disabled"]}
    kept = {uid: pid for uid, pid in known.items() if uid in active}
    removed = False
    reduction_error = None
    for uid, pid in identities.items():
        current = theirs.get(pid)
        if not current:
            continue
        disable = uid not in active and not current.get("disabled")
        demote = current.get("isAdmin") and not active.get(uid, {}).get("isAdmin")
        if not disable and not demote:
            continue
        removed = removed or disable
        body = {**_strip(current), "isAdmin": False, "disabled": disable or bool(current.get("disabled"))}
        try:
            api("PUT", f"/api/users/{pid}", body)
        except SignInError as exc:
            reduction_error = exc  # finish the other reductions, then leave the sync pending
    group = _group_id()
    if not group:
        raise SignInError("Pocket ID didn't make the family group.")
    if kept != known or removed:
        api("PUT", f"/api/user-groups/{group}/users", {"userIds": list(kept.values())})
        data["users"] = kept
        _save(data)
    if reduction_error is not None:
        raise reduction_error
    mapping: dict[str, str] = {}
    for uid, body in active.items():
        pid = identities.get(uid)
        # A name can flag a collision but never proves ownership of existing passkeys.
        name = body["username"].casefold()
        if name in names and names[name] != pid:
            raise SignInError("That username is already in use in Pocket ID. Choose a different username in Kiboto.")
        if pid in theirs:
            api("PUT", f"/api/users/{pid}", body)
        else:
            made = api("POST", "/api/users", body) or {}
            pid = str(made.get("id") or "")
            if not pid or pid in identities.values():
                raise SignInError("Pocket ID didn't make a new account.")
            identities[uid] = pid
            _save(data)  # a later profile or group write can fail
        names[name] = pid
        mapping[uid] = pid
    api("PUT", f"/api/user-groups/{group}/users", {"userIds": list(mapping.values())})
    data["users"] = mapping
    data["group"] = group
    data["people_pending"] = False


def _sync(actor: str, *, changed_only: bool) -> None:
    from backend.users_db import list_users

    with _lock:
        data = config()
        if not data.get("enabled") or not data.get("api_key"):
            if changed_only:
                return
            raise SignInError("Turn on family sign-in first.")
        _mark(data)
        _retry_deletes(data, actor)
        accounts = {str(u["id"]): _account(u) for u in list_users() if u.get("role_id") != helper_access.ROLE}
        stamp = hashlib.sha256(json.dumps(accounts, sort_keys=True).encode()).hexdigest()
        people = not changed_only or data.get("people_pending") or data.get("people_stamp") != stamp
        if people:
            try:
                _sync_people(data, accounts)
            except SignInError:
                _follow_apps(data, changed_only=True)  # still remove access while grants wait
                raise
            data["people_stamp"] = stamp
            _save(data)
        _bind_existing(data)
        done = _follow_apps(data, changed_only=changed_only)
        if _pending(data):
            raise SignInError("Pocket ID has not applied all app access changes. Kiboto will retry automatically.")
    if people or done:
        audit("family_signin.sync", f"{len(data['users'])} people", actor)


def sync(actor: str = "") -> dict[str, Any]:
    """Bring people and all shared apps up to date now. Only a complete sync is a success."""
    _sync(actor, changed_only=False)
    return status()


def reconcile() -> None:
    """Retry incomplete writes and pick up group edits or people changes missed during a restart."""
    try:
        _sync("automatic", changed_only=True)
    except (OSError, RuntimeError, ValueError, KeyError, sqlite3.Error):
        logger.warning("[FamilySignIn] Pocket ID changes are still pending")


def _strip(user: dict[str, Any]) -> dict[str, Any]:
    keep = ("username", "email", "firstName", "lastName", "displayName", "isAdmin", "locale")
    return {k: user[k] for k in keep if k in user and user[k] is not None}


def sign_in_link(user_id: str, actor: str = "") -> dict[str, Any]:
    """A link that signs this person in to Pocket ID once (24 hours), to add a passkey there."""
    data = config()
    pid = data["users"].get(user_id)
    if not pid:
        sync(actor)
        pid = config()["users"].get(user_id)
    if not pid:
        raise SignInError("That person isn't an active Kiboto user.")
    got = api("POST", f"/api/users/{pid}/one-time-access-token", {"ttl": LINK_SECONDS}) or {}
    token = str(got.get("token") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,128}", token):
        raise SignInError("Pocket ID didn't make a sign-in link.")
    audit("family_signin.link", user_id, actor)
    return {"url": f"{data.get('app_url') or app_url()}/lc/{token}", "expires_in": LINK_SECONDS}


def _immich_proxy_port(url: str) -> int | None:
    """Discovery can reorder servers after publication. Only trust the callback's live Serve route."""
    from backend.services import remote_access

    address = re.fullmatch(r"https://([\w.-]+:([1-9][0-9]{0,4}))/", url)
    if not address or int(address[2]) > 65535:
        return None
    host_port, port = address.groups()
    code, doc = remote_access._json(["serve", "status", "--json"])
    tcp, web = doc.get("TCP"), doc.get("Web")
    if code or not isinstance(tcp, dict) or not isinstance(web, dict):
        return None
    listener, site = tcp.get(port), web.get(host_port)
    if not isinstance(listener, dict) or listener.get("HTTPS") is not True or not isinstance(site, dict):
        return None
    # A more specific route could send one of the two web callbacks elsewhere.
    handlers = site.get("Handlers")
    if not isinstance(handlers, dict) or set(handlers) != {"/"} or not isinstance(handlers["/"], dict):
        return None
    target = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/?", str(handlers["/"].get("Proxy")))
    return int(target[1]) if target and int(target[1]) <= 65535 else None


def _image_name(raw: Any) -> str:
    return str(raw or "").rsplit("/", 1)[-1].split("@")[0].split(":")[0]


def _immich_owner(url: str) -> str:
    """Resolve the dedicated address against live Docker bindings, never cached names or stack labels."""
    from backend.services import app_access, app_access_store

    port = _immich_proxy_port(url)
    if not port:
        return ""
    code, rows = _docker("GET", "/containers/json")
    if code != 200 or not isinstance(rows, list):
        return ""
    owners = []
    for row in rows:
        if row.get("State") != "running":
            continue
        # Remote access forwards to 127.0.0.1 on the published port, not the HTTPS port.
        bindings = [
            p
            for p in row.get("Ports") or []
            if p.get("PublicPort") == port
            and p.get("Type", "tcp") == "tcp"
            and p.get("IP", "") in ("", "0.0.0.0", "127.0.0.1")
        ]
        if not bindings:
            continue
        if any(p.get("PrivatePort") != 2283 for p in bindings):
            return ""
        image = _image_name(row.get("Image"))
        name = str((row.get("Names") or [""])[0]).lstrip("/")
        if (
            image != "immich-server"
            or not app_access_store.NAME.fullmatch(name)
            or app_access.is_kiboto({"name": name})
        ):
            return ""
        owners.append(name)
    return owners[0] if len(owners) == 1 else ""


def _targets(remote: dict[str, Any], data: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """Keep the callback and its container together. Never pick between installations by list order."""
    addrs = remote.get("addresses") or {}
    bound = data.get("app_names", {})
    targets = {}
    for key in APPS:
        if key == "immich":
            # A generic app name must never substitute for proof of the dedicated callback's owner.
            url = str(addrs.get("immich") or "").rstrip("/") + "/"
            owner = _immich_owner(url)
            if not owner:
                continue
            choices = {(owner, url)}
        else:
            choices = {
                (str(app["name"]), str(app["url"]).rstrip("/") + "/")
                for app in addrs.get("apps") or []
                if key in str(app.get("name") or "").lower() and app.get("url")
            }
        if bound.get(key):
            choices = {pair for pair in choices if pair[0] == bound[key]}
        if len(choices) == 1:
            targets[key] = choices.pop()
    return targets


def _callbacks(key: str, url: str) -> list[str]:
    return [c if "://" in c else url + c for c in APPS[key]["callbacks"]]


def _bind_existing(data: dict[str, Any], name: str | None = None) -> None:
    """Migrate a shared client only when Pocket ID confirms the one available callback owner."""
    names = data.setdefault("app_names", {})
    missing = [
        k for k in data["clients"] if not names.get(k) and data["modes"].get(k) == SHARED and _matches_app(k, "", name)
    ]
    if not missing:
        return
    targets = _targets(_remote(), data)
    for key in missing:
        target_name, url = targets.get(key, ("", ""))
        if not target_name or not url.startswith("https://"):
            continue
        try:
            client = api("GET", f"/api/oidc/clients/{data['clients'][key]}")
        except SignInError:
            logger.warning("[FamilySignIn] Pocket ID has not confirmed the callback owner for %s", key)
            continue
        if not isinstance(client, dict) or client.get("launchURL") != url:
            continue
        registered = client.get("callbackURLs")
        if (
            isinstance(registered, list)
            and all(isinstance(c, str) for c in registered)
            and sorted(registered) == sorted(_callbacks(key, url))
        ):
            names[key] = target_name
            _save(data)


def installed_apps(remote: dict[str, Any] | None = None) -> dict[str, str]:
    """The preset apps that run here, with their address in the tailnet ({key: url ending in /})."""
    targets = _targets(remote if remote is not None else _remote(), config())
    return {key: url for key, (_, url) in targets.items()}


def connect_app(key: str, actor: str = "") -> dict[str, Any]:
    """Makes the app an OIDC client of Pocket ID for the family group; the secret is shown this once."""
    if key not in APPS:
        raise SignInError("Kiboto has no sign-in preset for that app.")
    with _lock:
        return _connect_app(key, actor)


def _connect_app(key: str, actor: str) -> dict[str, Any]:
    data = config()
    _mark(data)
    name, url = _targets(_remote(), data).get(key, ("", ""))
    # A client awaiting deletion can still use the preset's group.
    for cid, pending in data.get("pending_deletes", {}).items():
        if pending == key and data.get("pending_names", {}).get(cid) != name:
            raise SignInError("Wait for Pocket ID to disconnect the previous app first.")
    if not url:
        raise SignInError(f"{APPS[key]['name']} isn't running here.")
    if not url.startswith("https://"):
        raise SignInError(f"{APPS[key]['name']} needs its HTTPS address first: Use from anywhere → Turn on HTTPS.")
    preset = APPS[key]
    callbacks = _callbacks(key, url)
    old = data["clients"].get(key)
    if old:
        # Keep the existing connection tracked if its replacement cannot revoke it.
        api("DELETE", f"/api/oidc/clients/{old}")
    client = (
        api(
            "POST",
            "/api/oidc/clients",
            {
                "name": preset["name"],
                "callbackURLs": callbacks,
                "isPublic": False,
                "pkceEnabled": False,
                "isGroupRestricted": True,
                "launchURL": url,
            },
        )
        or {}
    )
    cid = str(client.get("id") or "")
    if not cid:
        raise SignInError("Pocket ID didn't make the client.")
    secret = str((api("POST", f"/api/oidc/clients/{cid}/secrets", {}) or {}).get("secret") or "")
    mode = data["modes"].get(key, SHARED) if old else SHARED  # reconnecting keeps who it let in
    data["clients"][key] = cid
    data.setdefault("app_names", {})[key] = name
    data["modes"][key] = mode
    if mode == FAMILY and data.get("group"):
        api("PUT", f"/api/oidc/clients/{cid}/allowed-user-groups", {"userGroupIds": [data["group"]]})
    elif mode == SHARED:
        _follow(data, key, [] if data.get("people_pending") else _members(data, name))
    _save(data)
    issuer = data.get("app_url") or app_url()
    audit("family_signin.connect", preset["name"], actor)
    return {
        "app": key,
        "name": preset["name"],
        "issuer": issuer,
        "discovery": f"{issuer}/.well-known/openid-configuration",
        "client_id": cid,
        "client_secret": secret,
        "callbacks": callbacks,
        "where": preset["where"],
    }


def _retry_deletes(data: dict[str, Any], actor: str) -> None:
    """Delete only the original client ID. A newer connection may use the same preset."""
    pending = data.get("pending_deletes", {})
    for cid, key in list(pending.items()):
        try:
            api("DELETE", f"/api/oidc/clients/{cid}")
        except SignInError:
            logger.warning("[FamilySignIn] Pocket ID revocation for %s is still pending", key)
            continue
        del pending[cid]
        data.get("pending_names", {}).pop(cid, None)
        _save(data)
        audit("family_signin.disconnect", key, actor)


def disconnect_app(key: str, actor: str = "") -> dict[str, Any]:
    with _lock:
        data = config()
        cid = data["clients"].pop(key, None)
        if not cid:
            raise KeyError(key)
        _mark(data)
        data["modes"].pop(key, None)
        data.get("synced_members", {}).pop(key, None)
        data.setdefault("pending_deletes", {})[cid] = key
        data.setdefault("pending_names", {})[cid] = data.get("app_names", {}).pop(key, "")
        _save(data)
        _retry_deletes(data, actor)
    return status()


# --- who may sign in to an app connected after ADR 0010 ------------------------------------------------


def _matching_names(key: str) -> set[str]:
    from backend.services import app_access

    return {
        str(row["name"])
        for row in app_access._containers()
        if (key in str(row.get("name") or "").lower() or row.get("stack") == key)
        and not app_access.is_kiboto(row)
        and row.get("name")
        and (row.get("stack") != key or row.get("primary_port"))
    }


def app_name(key: str) -> str:
    """Use the callback owner's exact access record even if an identically named preset appears."""
    data = config()
    if key in data.get("app_names", {}) or data.get("modes", {}).get(key) == SHARED:
        return data.get("app_names", {}).get(key, "")
    if key == "immich":
        return _targets(_remote(), data).get(key, ("", ""))[0]
    names = _matching_names(key)
    return names.pop() if len(names) == 1 else ""


def _app_group(key: str) -> str:
    name = f"{APP_GROUP}{key}"
    for g in _all("/api/user-groups"):
        if g.get("name") == name:
            return str(g["id"])
    made = api("POST", "/api/user-groups", {"name": name, "friendlyName": f"Kiboto: {APPS[key]['name']}"})
    return str((made or {}).get("id") or "")


def _members(data: dict[str, Any], name: str) -> list[str]:
    from backend.services import app_use

    return sorted({data["users"][i] for i in app_use.allowed_people(name) if i in data["users"]})


def _follow(data: dict[str, Any], key: str, members: list[str]) -> None:
    """Only remember a membership after both the group and its client restriction were written."""
    cid = data["clients"][key]
    groups = data.setdefault("app_groups", {})
    gid = groups.get(key) or _app_group(key)
    if not gid:
        raise SignInError("Pocket ID didn't make the app's group.")
    groups[key] = gid
    api("PUT", f"/api/user-groups/{gid}/users", {"userIds": members})
    api("PUT", f"/api/oidc/clients/{cid}/allowed-user-groups", {"userGroupIds": [gid]})
    data.setdefault("synced_members", {})[key] = members


def _is_immich_live(name: str) -> bool:
    code, live = _docker("GET", "/containers/json")
    return (
        code == 200
        and isinstance(live, list)
        and any(
            _image_name(c.get("Image")) == "immich-server" and str((c.get("Names") or [""])[0]).lstrip("/") == name
            for c in live
        )
    )


def _is_candidate(key: str, name: str) -> bool:
    from backend.services import app_access

    if not name:
        return False
    row = next((r for r in app_access._containers() if r.get("name") == name), None)
    if app_access.is_kiboto(row or {"name": name}):
        return False
    if key in name.lower():
        return True
    if row is not None and (
        (row.get("stack") == key and row.get("primary_port"))
        or (key == "immich" and _image_name(row.get("image")) == "immich-server")
    ):
        return True
    return key == "immich" and _is_immich_live(name)


def _matches_app(key: str, bound: str, name: str | None) -> bool:
    return name is None or (bound == name if bound else _is_candidate(key, name))


def _pending(data: dict[str, Any], name: str | None = None) -> set[str]:
    """Compare live permissions with the last completed writes, including edits before a restart."""
    pending_names = data.get("pending_names", {})
    pending = {
        key
        for cid, key in data.get("pending_deletes", {}).items()
        if _matches_app(key, str(pending_names.get(cid) or ""), name)
    }
    if data.get("enabled"):
        app_names = data.get("app_names", {})
        for key in data["clients"]:
            current = str(app_names.get(key) or "")
            if not _matches_app(key, current, name):
                continue
            shared = data.get("modes", {}).get(key) == SHARED
            if data.get("people_pending") or (
                shared and (not current or data.get("synced_members", {}).get(key) != _members(data, current))
            ):
                pending.add(key)
    return pending


def app_pending(name: str) -> bool:
    return bool(_pending(config(), name))


def _follow_apps(data: dict[str, Any], name: str | None = None, *, changed_only: bool = False) -> list[str]:
    done = []
    confirmed = data.setdefault("synced_members", {})
    app_names = data.get("app_names", {})
    for key in data["clients"]:
        if data["modes"].get(key) != SHARED:
            continue
        # While the callback owner is unconfirmed, allow only administrators.
        current = str(app_names.get(key) or "")
        if not _matches_app(key, current, name):
            continue
        members = _members(data, current)
        if data.get("people_pending"):
            # Only subtract from a previously confirmed list. An unconfirmed list
            # may have been partly written, so its safe intersection is empty.
            members = sorted(set(members).intersection(confirmed.get(key, [])))
        if (changed_only or data.get("people_pending")) and confirmed.get(key) == members:
            continue
        # A partial write can change access even if the next edit restores the old list.
        # Forget the previous confirmation durably before either PUT.
        if key in confirmed:
            del confirmed[key]
            _save(data)
        else:
            # A missing or recreated Pocket ID group can itself be the reason the last PUT failed.
            data.get("app_groups", {}).pop(key, None)
        try:
            _follow(data, key, members)
        except SignInError:
            logger.warning("[FamilySignIn] Pocket ID access for %s is still pending", key)
            continue
        _save(data)
        if current and not data.get("people_pending"):
            done.append(key)
    return done


def follow_shared_app(name: str) -> list[str]:
    """After a local sharing change, return only apps successfully updated in Pocket ID."""
    with _lock:
        data = config()
        if not data.get("enabled") or not data.get("api_key"):
            return []
        _mark(data)
        _bind_existing(data, name)
        return _follow_apps(data, name)


def status() -> dict[str, Any]:
    data = config()
    remote = _remote()
    running = False
    if data.get("enabled"):
        code, info = _docker("GET", f"/containers/{CONTAINER}/json")
        running = code == 200 and isinstance(info, dict) and bool((info.get("State") or {}).get("Running"))
    apps = {key: url for key, (_, url) in _targets(remote, data).items()}
    pending = _pending(data)
    revoking = set(data.get("pending_deletes", {}).values())
    return {
        "enabled": bool(data.get("enabled")),
        "running": running,
        "url": data.get("app_url") or "",
        "https_ready": bool(app_url(remote)),
        "people": len(data["users"]),
        "sync_pending": bool(pending or (data.get("enabled") and data.get("people_pending"))),
        "apps": [
            {
                "key": k,
                "name": APPS[k]["name"],
                "connected": k in data["clients"],
                "sync_pending": k in pending,
                "revocation_pending": k in revoking,
                "url": apps.get(k, ""),
                # who may sign in: the whole family (connected before ADR 0010), or whom it is shared with
                "lets_in": (data.get("modes") or {}).get(k, FAMILY) if k in data["clients"] else "",
            }
            for k in APPS
            if k in apps or k in data["clients"] or k in revoking
        ],
    }


def reseal() -> int:
    """After a key rotation: seal Pocket ID's keys again."""
    with _lock:
        data = config()
        n = 0
        for k in ("enc_key", "api_key"):
            if data.get(k):
                data[k] = secret_box.seal(secret_box.unseal(data[k]))
                n += 1
        if n:
            _save(data)
    return n


def audit(event: str, detail: str, actor: str) -> None:
    from backend.users_db import log_security_event

    try:
        log_security_event(event, "success", actor_username=actor or None, details={"what": detail})
    except (OSError, ValueError, TypeError, sqlite3.Error):
        logger.debug("[FamilySignIn] could not write the security log", exc_info=True)
