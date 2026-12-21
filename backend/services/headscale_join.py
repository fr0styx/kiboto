"""The NAS joins the private network of its own Headscale server (ADR 0029, batch H3).

The NAS's Tailscale client (Kiboto's `tailscale` container) signs in to https://<name>, the server
on this same machine, as a **tagged** node (`tag:nas`): a single-use key that lasts five minutes,
made on this machine (headscale_api) and handed to Tailscale as a file in its own state folder
(`--auth-key=file:...`), so the key is never in a command line, an environment, a log or an answer;
the file is removed at once and the key expired after use. Tagged nodes do not expire and are no
person's device.

Reaching itself: the container gets `ExtraHosts <name>:127.0.0.1`, so the NAS signs in and relays
over its own loopback with the real certificate, whatever the router does (NAT loopback or not).
Only a container Kiboto made is made again for that (same image, folders, devices and powers; on
Kiboto OS after an admin's password); containerboot then signs in only when signed out
(TS_AUTH_ONCE), so a restart keeps the profile the NAS was switched to. A container someone else
made is left as it is (the router's NAT loopback has to work then), and a Tailscale installed on the
host itself (Unraid's plugin) is never touched: the page shows the one command instead.

An existing Tailscale login is never changed: joining adds a second Tailscale profile (`tailscale
login` always starts a new one), and "Go back to Tailscale" is `tailscale switch` to the one kept,
with its login server and its two kept switches. Before switching, the page lists what stops while
the NAS is on its own server, read from the live state (Funnel share links, the family portal, apps
from anywhere, share invites, the ts.net HTTPS addresses). Nothing here runs unless an administrator
asks; the server being on changes nothing by itself."""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import time
from collections.abc import Callable
from typing import Any

from backend import runtime
from backend.config import logger
from backend.hardware.net import tailscale, tailscale_setup
from backend.services import headscale_api, headscale_server, headscale_state

CONTAINER = "tailscale"
STATE_INSIDE = "/var/lib/tailscale"  # the Tailscale container's state folder (tailscale_setup)
KIBOTO_MADE = "Tailscale Zero-Trust Mesh"  # app.name of the container tailscale_setup makes
TAG = "tag:nas"
HOSTNAME = "kiboto"
KEY_MINUTES = 5
LOGIN_WAIT = "8s"  # below the Docker exec connection's own 10 s
_PROFILE_ID = re.compile(r"^[A-Za-z0-9]{1,32}$")
_KEPT = "own_server"  # in Tailscale's settings (remote_access.json): the profiles Kiboto switches between
# what stops while the NAS is on its own server: Tailscale's own services (ADR 0029, decision 6)
# what Tailscale's container asks of the host (as remote_access asks before it makes one)
TAILSCALE_ASKS = {"Image": "tailscale/tailscale:stable", "HostConfig": {"NetworkMode": "host", "CapAdd": ["NET_ADMIN"]}}
STOPS = ("share_links", "family_portal", "public_apps", "invites", "tsnet_https")


class JoinError(RuntimeError):
    """Why the NAS did not join (or go back), in words the page shows."""

    def __init__(self, message: str, code: str = "join_failed"):
        super().__init__(message)
        self.code = code


def _docker(method: str, path: str, body: Any = None, headers: dict[str, str] | None = None) -> tuple[int, Any]:
    from backend.docker_client import docker_request

    try:
        return docker_request(method, path, body=body, headers=headers)
    except RuntimeError as e:
        raise JoinError(f"Docker can't be reached: {e}", "no_docker") from None


def _inspect() -> dict[str, Any]:
    st, info = _docker("GET", f"/containers/{CONTAINER}/json")
    return info if st == 200 and isinstance(info, dict) else {}


def kind(info: dict[str, Any] | None = None) -> str:
    """container (Kiboto can sign it in), host (a Tailscale of the host's own) or none."""
    info = _inspect() if info is None else info
    if info:
        return "container"
    return "host" if tailscale.installed() else "none"


def kiboto_made(info: dict[str, Any]) -> bool:
    return ((info.get("Config") or {}).get("Labels") or {}).get("app.name") == KIBOTO_MADE


def _env(info: dict[str, Any]) -> list[str]:
    return [str(e) for e in (info.get("Config") or {}).get("Env") or []]


def has_loopback(info: dict[str, Any], name: str) -> bool:
    """The container reaches the server at its name on this machine, and keeps its profile on restart."""
    hosts = (info.get("HostConfig") or {}).get("ExtraHosts") or []
    return f"{name}:127.0.0.1" in hosts and "TS_AUTH_ONCE=true" in _env(info)


def loopback_body(info: dict[str, Any], name: str, url: str) -> dict[str, Any]:
    """The same container again, with the server's name on loopback. A key in its environment (an
    old TS_AUTHKEY) is left out: it has been used, and the body is shown with the admin's password."""
    hc = info.get("HostConfig") or {}
    env = [
        e for e in _env(info) if not e.startswith(("TS_AUTHKEY=", "TS_AUTH_KEY=", "TS_AUTH_ONCE=", "TS_EXTRA_ARGS="))
    ]
    # used only while signed out: then it signs in to this server, never back to another
    env += ["TS_AUTH_ONCE=true", f"TS_EXTRA_ARGS=--reset --login-server={url}"]
    hosts = [h for h in hc.get("ExtraHosts") or [] if not str(h).endswith(":127.0.0.1")]
    keep = ("NetworkMode", "CapAdd", "Binds", "Devices", "RestartPolicy")
    return {
        "Image": str((info.get("Config") or {}).get("Image") or "tailscale/tailscale:stable"),
        "Env": env,
        "HostConfig": {
            **{k: hc[k] for k in keep if hc.get(k) is not None},
            "ExtraHosts": [*hosts, f"{name}:127.0.0.1"],
        },
        "Labels": dict((info.get("Config") or {}).get("Labels") or {}),
    }


def with_loopback(body: dict[str, Any], name: str) -> dict[str, Any]:
    """A new Tailscale container's create request (tailscale_setup), with the server's name on
    loopback and signing in at start only when signed out."""
    body.setdefault("HostConfig", {})["ExtraHosts"] = [f"{name}:127.0.0.1"]
    env = [e for e in body.get("Env") or [] if not str(e).startswith("TS_AUTH_ONCE=")]
    body["Env"] = [*env, "TS_AUTH_ONCE=true"]
    return body


def _recreate(body: dict[str, Any], sleep: Callable[[float], None]) -> None:
    _docker("POST", f"/containers/{CONTAINER}/stop?t=5")
    _docker("DELETE", f"/containers/{CONTAINER}?force=true")
    st, res = _docker("POST", f"/containers/create?name={CONTAINER}", body=body, headers={"X-Kiboto-Elevated": "1"})
    if st != 201:
        said = res.get("message") if isinstance(res, dict) else res
        raise JoinError(f"Tailscale's container could not be made again: {str(said)[:200]}", "create_failed")
    st, _ = _docker("POST", f"/containers/{CONTAINER}/start")
    if st not in (204, 304):
        raise JoinError("Tailscale's container did not start again.", "start_failed")
    tailscale.changed()
    sleep(2.5)


def _state_dir(info: dict[str, Any]) -> str:
    """Where Kiboto writes into Tailscale's state folder: the host's folder as Kiboto sees it."""
    source = next(
        (str(m.get("Source") or "") for m in info.get("Mounts") or [] if m.get("Destination") == STATE_INSIDE), ""
    )
    if not source:
        return ""
    if not runtime.in_container():
        return source
    best, longest = "", -1
    for ref in runtime.own_container_refs():
        st, me = _docker("GET", f"/containers/{ref}/json")
        if st != 200 or not isinstance(me, dict):
            continue
        for m in me.get("Mounts") or []:
            outside, inside = str(m.get("Source") or "").rstrip("/"), str(m.get("Destination") or "").rstrip("/")
            if (
                outside
                and inside
                and len(outside) > longest
                and (source == outside or source.startswith(outside + "/"))
            ):
                best, longest = inside + source[len(outside) :], len(outside)  # the mount closest to it
        break
    return best


# ------------------------------------------------------------------------------------- profiles
def profiles() -> list[dict[str, Any]]:
    """Tailscale's profiles on this NAS: {id, tailnet, account, current}. [] when it can't say."""
    code, out = tailscale.run_cli(["switch", "--list", "--json"], timeout=4.0)
    rows: list[dict[str, Any]] = []
    if code == 0:
        try:
            doc = json.loads((out or "").strip() or "[]")
        except ValueError:
            doc = None
        if isinstance(doc, list):
            for p in doc:
                if isinstance(p, dict) and _PROFILE_ID.match(str(p.get("id") or "")):
                    rows.append(
                        {
                            "id": str(p["id"]),
                            "tailnet": str(p.get("tailnet") or ""),
                            "account": str(p.get("account") or p.get("nickname") or ""),
                            "current": bool(p.get("selected")),
                        }
                    )
            return rows
    code, out = tailscale.run_cli(["switch", "--list"], timeout=4.0)  # an older Tailscale: the table
    for line in (out or "").splitlines()[1:] if code == 0 else []:
        cells = line.split()
        if len(cells) >= 3 and _PROFILE_ID.match(cells[0]):
            rows.append(
                {
                    "id": cells[0],
                    "tailnet": cells[1],
                    "account": cells[-1].rstrip("*"),
                    "current": line.rstrip().endswith("*"),
                }
            )
    return rows


def _current(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return next((r for r in rows if r["current"]), {})


def _kept() -> dict[str, Any]:
    data = tailscale.settings().get(_KEPT)
    return data if isinstance(data, dict) else {}


def _keep(**changes: Any) -> dict[str, Any]:
    data = {**_kept(), **changes}
    tailscale.update_settings(**{_KEPT: data})
    return data


def _own_profile(rows: list[dict[str, Any]]) -> dict[str, Any]:
    kept = str(_kept().get("own_profile") or "")
    domain = headscale_state.own_domain()
    return next((r for r in rows if r["id"] == kept), next((r for r in rows if domain and r["tailnet"] == domain), {}))


# ------------------------------------------------------------------------------- what stops
def what_stops() -> list[dict[str, Any]]:
    """Tailscale's own services and whether each is in use right now (one id each, STOPS). A part
    that can't be read counts as not in use; the page names all five anyway."""
    used: dict[str, bool] = dict.fromkeys(STOPS, False)
    from backend.services import family_access, family_portal, remote_access, tailnet_ports

    with contextlib.suppress(OSError, ValueError, RuntimeError):
        rows = tailnet_ports.public_now() or []
        used["share_links"] = any(r["owner"] == "share_links" for r in rows)
        used["public_apps"] = any(r["owner"] in ("public_app", "kiboto") for r in rows)
    with contextlib.suppress(OSError, ValueError):
        used["family_portal"] = family_portal.is_on()
    with contextlib.suppress(OSError, ValueError, RuntimeError):
        used["invites"] = bool(family_access.status().get("has_key"))
    with contextlib.suppress(OSError, ValueError, RuntimeError):
        used["tsnet_https"] = bool(remote_access.status().get("https"))
    return [{"id": k, "in_use": used[k]} for k in STOPS]


# ----------------------------------------------------------------------------------- status
def status() -> dict[str, Any]:
    """What the join step shows: the server, how Tailscale is here, whether the NAS is on its own
    network, the profile it can go back to, and what stops when it switches."""
    url = headscale_state.own_url()
    server = headscale_server.status()
    info = _inspect() if url else {}
    how = kind(info) if url else "none"
    rows = profiles() if how == "container" else []
    current, own, kept = _current(rows), _own_profile(rows), _kept()
    joined = bool(own) and current.get("id") == own.get("id") and headscale_state.is_own(tailscale.login_server())
    back = next((r for r in rows if r["id"] == kept.get("back_profile")), {})
    on_other = bool(current) and not joined
    name = headscale_state.state()["hostname"]
    return {
        "server": server["state"],
        "url": url,
        "tailscale": how,
        "kiboto_made": kiboto_made(info) if info else False,
        "loopback": has_loopback(info, name) if info else False,
        "joined": joined,
        "own_profile": own.get("id", ""),
        "back": {"id": back["id"], "tailnet": back["tailnet"], "login_server": str(kept.get("back_login_server") or "")}
        if back and joined
        else None,
        "stops": what_stops() if on_other and not tailscale.login_server() else [],
        "command": f"tailscale login --login-server={url} --hostname={HOSTNAME}" if how == "host" else "",
    }


def _audit(event: str, actor: str, ip: str, **details: Any) -> None:
    import sqlite3

    from backend.users_db import log_security_event

    try:
        log_security_event(event, "success", actor_username=actor or None, actor_ip=ip or None, details=details)
    except (OSError, ValueError, TypeError, sqlite3.Error):
        logger.debug("[Headscale] could not write the security log", exc_info=True)


# ------------------------------------------------------------------------------------- join
def _sign_in(url: str, info: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    """Signs the container's Tailscale in to this server with a tagged single-use key, passed as a
    file in Tailscale's own state folder: `login` (a new profile, the old one kept) or, where no
    profile exists yet, `up --reset`."""
    folder = _state_dir(info)
    if not folder or not os.path.isdir(folder):
        raise JoinError("Kiboto can't reach Tailscale's folder on this machine.", "no_state_dir")
    api = headscale_api.adapter(headscale_server.MINOR)
    try:
        key = api.create_key(tags=[TAG], minutes=KEY_MINUTES)
    except (headscale_api.HeadscaleApiError, ValueError) as e:
        raise JoinError(str(e), "no_key") from None
    name = f".kiboto-join-{secrets.token_hex(8)}"
    path = os.path.join(folder, name)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(key["key"])
        verb = ["login"] if rows else ["up", "--reset"]
        code, out = tailscale.run_cli(
            [
                *verb,
                f"--login-server={url}",
                f"--auth-key=file:{STATE_INSIDE}/{name}",
                f"--hostname={HOSTNAME}",
                "--accept-dns=false",
                f"--timeout={LOGIN_WAIT}",
            ],
            timeout=12.0,
        )
    except OSError:
        raise JoinError("Kiboto can't write to Tailscale's folder on this machine.", "no_state_dir") from None
    finally:
        with contextlib.suppress(OSError):
            os.unlink(path)
        if key.get("id"):  # single use anyway; gone at once either way
            with contextlib.suppress(headscale_api.HeadscaleApiError, ValueError):
                api.expire_key(str(key["id"]))
    if code != 0:
        last = (out or "").strip().splitlines()[-1:] or [""]
        raise JoinError(
            "This NAS could not sign in to its own server" + (f": {last[0][:200]}" if last[0] else "."), "login_failed"
        )


def _deploy(url: str, name: str, reauth: Any) -> None:
    from backend.services import elevation_password

    asks = elevation_password.needs([TAILSCALE_ASKS])
    if asks and reauth is None:  # asked before anything changes or downloads
        raise elevation_password.PasswordNeeded(asks)
    before = tailscale.login_server()
    tailscale.set_login_server(url)

    def before_create(body: dict[str, Any]) -> None:
        with_loopback(body, name)  # the very body Docker gets, and the one the password allows
        elevation_password.allow([body], reauth)

    try:
        res = tailscale_setup.deploy_tailscale_container(hostname=HOSTNAME, before_create=before_create)
    except (elevation_password.PasswordNeeded, OSError, RuntimeError, ValueError):  # refused: as before
        tailscale.set_login_server(before)
        raise
    if res.get("status") == "error":
        tailscale.set_login_server(before)
        raise JoinError(str(res.get("message") or "Tailscale could not start."), "deploy_failed")


def join(
    reauth: Any = None, actor: str = "", ip: str = "", sleep: Callable[[float], None] = time.sleep
) -> dict[str, Any]:
    """Puts the NAS on its own server's network (see the module's text). Raises JoinError, or
    elevation_password.PasswordNeeded / PasswordRefused when its container is made (again)."""
    from backend.services import elevation_password

    url = headscale_state.own_url()
    if not url or headscale_server.status()["state"] != "running":
        raise JoinError("Start the server first.", "server_off")
    name = headscale_state.state()["hostname"]
    info = _inspect()
    how = kind(info)
    if how == "host":
        raise JoinError(
            "Tailscale here is the host's own program: sign it in by hand with the command shown.", "by_hand"
        )
    if how == "none":
        _deploy(url, name, reauth)
        info = _inspect()
    elif kiboto_made(info) and not has_loopback(info, name):
        body = loopback_body(info, name, url)
        elevation_password.allow([body], reauth)  # before anything changes
        _recreate(body, sleep)
        info = _inspect()
    elif not (info.get("State") or {}).get("Running"):
        _docker("POST", f"/containers/{CONTAINER}/start")
        sleep(2.0)
    rows = profiles()
    current, own = _current(rows), _own_profile(rows)
    if own and current.get("id") == own["id"] and headscale_state.is_own(tailscale.login_server()):
        return status()
    back = current if current and current.get("id") != own.get("id") else {}
    if back:
        _keep(back_profile=back["id"], back_login_server=tailscale.login_server())
    if own:
        code, out = tailscale.run_cli(["switch", own["id"]], timeout=8.0)
        if code != 0:
            raise JoinError("Tailscale did not switch to this server's profile.", "switch_failed")
    else:
        try:
            _sign_in(url, info, rows)
        except JoinError:
            if back:  # `login` left the old profile: back to it, as before
                tailscale.run_cli(["switch", back["id"]], timeout=8.0)
            raise
    now = _current(profiles())
    _keep(own_profile=now.get("id", ""))
    tailscale.set_login_server(url)
    tailscale.changed()
    _audit("headscale.nas_joined", actor, ip, server=name, kept_profile=bool(back))
    logger.info("[Headscale] this NAS joined its own server at %s", name)
    return status()


def go_back(actor: str = "", ip: str = "") -> dict[str, Any]:
    """Back to the Tailscale profile kept when the NAS joined (`tailscale switch`), with its login
    server and its two kept switches."""
    kept = _kept()
    back = str(kept.get("back_profile") or "")
    if not _PROFILE_ID.match(back) or not any(r["id"] == back for r in profiles()):
        raise JoinError("There is no earlier Tailscale sign-in to go back to.", "no_back")
    code, _out = tailscale.run_cli(["switch", back], timeout=8.0)
    if code != 0:
        raise JoinError("Tailscale did not switch back.", "switch_failed")
    tailscale.set_login_server(str(kept.get("back_login_server") or ""))
    tailscale.changed()
    tailscale.reapply_kept()
    _audit("headscale.nas_back", actor, ip, profile=back)
    logger.info("[Headscale] this NAS went back to its earlier Tailscale sign-in")
    return status()


def after_server_off(actor: str = "", ip: str = "") -> bool:
    """When the server is turned off while the NAS is on it: back to the kept profile, if there is
    one (else the NAS stays signed in to a server that is off). True when it went back."""
    kept = _kept()
    own = str(kept.get("own_profile") or "")
    if not own or not kept.get("back_profile") or _current(profiles()).get("id") != own:
        return False
    try:
        go_back(actor, ip)
    except JoinError as e:
        logger.warning("[Headscale] did not go back to Tailscale: %s", e)
        return False
    return True
