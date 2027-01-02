"""Sign in with Kiboto for App Center apps (sso-3): the catalog's `sso` blocks put to work.

Kiboto's own provider (sso_provider) is off by default. While it is on, an app whose built-in catalog
entry has an `sso` block (app_sso) can be connected to it:

- **At install**, when the install sheet's "Sign in with Kiboto" box is ticked (it is, for supported
  apps, while the provider is on): a client is made for the app, its secret kept in the app's own
  secrets file (appdata/<app>/.kiboto-secrets.json, as its database passwords are) and given to the
  app as {{secret:sso_client_secret}}; the block's variables are written, and its commands run once
  the app runs.
- **On an installed app**, under Who can open it: an administrator turns it on (the app restarts with
  the block's variables) and off. Kiboto remembers what it changed, so turning it off puts every
  variable it touched back as it was and runs the block's undo commands. Nothing happens to an app
  installed before until an administrator does this.

Each app is reached by its own server at the one issuer recorded for its client (sso_provider): the
container is given that name at the machine's own address (Docker's host-gateway) for the home and
.local issuers, and, for the .local one, Kiboto's own CA (name-constrained to home names) in a
read-only folder with the variables the app's runtime reads.

The app's redirect addresses are worked out from where it is reached (the address it was installed
at, the machine's address and names, its own HTTPS name, its tailnet address) and worked out again
when a sign-in comes back to an address that is not on the list (at most every 30 seconds per app):
the match itself stays exact.

The client secret never goes into a command line: commands get it in their own environment.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Generator, Iterator
from contextlib import closing, contextmanager
from typing import Any

from backend import legacy_names
from backend.config import logger
from backend.fsutil import (
    atomic_write_json,
    atomic_write_text,
    child_path,
    held_path,
    is_protected,
    locked_json,
    read_json,
)
from backend.services import app_sso, sso_clients
from backend.services import sso_provider as op
from backend.services.sso_install import (
    SECRET_NAME,
    AppSsoError,
    Plan,
    forget_client,
    install_lock,
    put,
    record,
    records,
    records_path,
)

SECRETS_FILE = ".kiboto-secrets.json"  # app_catalog.APP_MADE_FILE (a file name) gitleaks:allow (no secret)
CA_FOLDER = ".kiboto-sso"
REFRESH_SECS = 30.0
_LAST_REFRESH: dict[str, float] = {}


def record_of_client(client_id: str) -> tuple[str, dict[str, Any]] | None:
    for name, rec in records().items():
        if rec.get("client_id") == client_id:
            return name, rec
    return None


def offered(app_id: str) -> bool:
    """Whether an install of this catalog app may sign in with Kiboto now."""
    return op.enabled() and app_sso.catalog_block(app_id) is not None


# --- the app's secrets file ---------------------------------------------------------------------


def _check_folder(app_dir: str) -> None:
    """Check before client creation and when reopening an installed app's saved settings."""
    from backend.services.samba_engine import FORBIDDEN_PREFIXES

    real = os.path.realpath(app_dir)
    if (
        not os.path.isabs(app_dir)
        or real == os.sep
        or is_protected(real)
        or any(real == p or real.startswith(p + os.sep) for p in FORBIDDEN_PREFIXES)
        or os.path.islink(app_dir)
        or any(
            os.path.islink(child_path(app_dir, leaf))
            for leaf in (SECRETS_FILE, legacy_names.OLD_APP_MADE_FILE, CA_FOLDER)
        )
    ):
        raise AppSsoError("bad_name", "That is not an app's own folder.")


def _secrets_path(app_dir: str) -> str:
    _check_folder(app_dir)
    return legacy_names.moved(app_dir, SECRETS_FILE, legacy_names.OLD_APP_MADE_FILE)


def read_secrets(app_dir: str) -> dict[str, str]:
    data = read_json(_secrets_path(app_dir), {}) if app_dir else {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def _write_secret(app_dir: str, name: str, value: str) -> None:
    path = _secrets_path(app_dir)
    with locked_json(path):
        data = read_secrets(app_dir)
        if value:
            data[name] = value
        else:
            data.pop(name, None)
        atomic_write_json(path, data)  # owner-only (0600)


# --- addresses ----------------------------------------------------------------------------------


def bases(name: str, port: int, scheme: str, host: str) -> list[str]:
    """Where the app is reached: the address it was installed or switched at, the machine's own
    address and names at its port, its own HTTPS name (when on) and its tailnet address."""
    from backend.services.app_after_start import valid_host

    out: list[str] = []

    def add(url: str) -> None:
        url = str(url or "").rstrip("/")
        if url and url not in out:
            out.append(url)

    if valid_host(host) and port:
        add(f"{scheme}://{host}:{port}")
    try:
        from backend.hardware.network import read_ip

        if (ip := read_ip()) and port:
            add(f"{scheme}://{ip}:{port}")
        from backend.services import nas_name

        for nas in nas_name.answering_names(nas_name.config()):
            add(f"{scheme}://{nas}.local:{port}")
    except (OSError, ValueError, RuntimeError, KeyError, IndexError):
        logger.debug("[SSO apps] the machine's own addresses are not known", exc_info=True)
    try:
        from backend.services import app_names

        named = app_names.view(name)
        for url in named["addresses"] if named.get("on") else []:
            add(url)
    except (OSError, ValueError, RuntimeError, KeyError, IndexError):
        logger.debug("[SSO apps] no own name", exc_info=True)
    try:
        from backend.services import remote_access

        for app in (remote_access.status().get("addresses") or {}).get("apps") or []:
            if app.get("name") == name:
                add(app.get("url", ""))
    except (OSError, ValueError, RuntimeError, KeyError):
        logger.debug("[SSO apps] no tailnet address", exc_info=True)
    return out


def addresses_of(block: dict[str, Any], rec: dict[str, Any], name: str) -> tuple[list[str], list[str]]:
    found = bases(name, int(rec.get("port") or 0), str(rec.get("scheme") or "http"), str(rec.get("host") or ""))
    return app_sso.expand(block.get("redirects") or [], found), app_sso.expand(block.get("post_logout") or [], found)


def refresh(client: dict[str, Any], now: float | None = None) -> bool:
    """A catalog app's addresses worked out again (a sign-in came back to one not on its list);
    True when they changed. At most every 30 seconds per app."""
    now = time.time() if now is None else now
    client_id = str(client.get("client_id") or "")
    if client.get("source") != "catalog" or now - _LAST_REFRESH.get(client_id, 0.0) < REFRESH_SECS:
        return False
    _LAST_REFRESH[client_id] = now
    found = record_of_client(client_id)
    block = app_sso.catalog_block(str(client.get("catalog_id") or ""))
    if found is None or block is None:
        return False
    uris, after = addresses_of(block, found[1], found[0])
    return sso_clients.set_redirects(client_id, uris, after)


# --- the way back to the issuer -----------------------------------------------------------------


def _ca_files(app_dir: str) -> bool:
    """Kiboto's CA (ca.pem) and it with the usual public ones (ca-bundle.pem) in the app's folder."""
    try:
        import certifi

        from backend.services import local_tls

        ours = local_tls.ca_pem().decode("ascii")
        with open(certifi.where(), encoding="ascii") as f:
            public = f.read()
    except (OSError, ValueError, UnicodeDecodeError):
        logger.warning("[SSO apps] Kiboto's CA could not be handed to the app")
        return False
    folder = child_path(app_dir, CA_FOLDER)
    # A container may use another UID. It can open the two public certificates by
    # name through its read-only mount, but it need not list or change the folder.
    os.makedirs(folder, mode=0o711, exist_ok=True)
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fchmod(fd, 0o711)
        dest = held_path(fd, folder)
        atomic_write_text(os.path.join(dest, "ca.pem"), ours, mode=0o644)
        atomic_write_text(os.path.join(dest, "ca-bundle.pem"), public.rstrip("\n") + "\n" + ours, mode=0o644)
    finally:
        os.close(fd)
    return True


def channel(block: dict[str, Any], issuer: str, app_dir: str) -> dict[str, Any]:
    """What the app's container needs to reach the issuer: ExtraHosts, a read-only CA folder and
    the variables naming it (only for the .local issuer and only when the CA could be written)."""
    kind = app_sso.issuer_kind(issuer, op.available())
    ca = kind == "local" and bool(block.get("ca") or block.get("after_start")) and _ca_files(app_dir)
    env: dict[str, str] = {}
    if ca:
        for var in block.get("ca") or []:
            env[str(var)] = (
                f"{app_sso.CA_DIR}/ca.pem" if var == "NODE_EXTRA_CA_CERTS" else f"{app_sso.CA_DIR}/ca-bundle.pem"
            )
    binds = [f"{os.path.join(app_dir, CA_FOLDER)}:{app_sso.CA_DIR}:ro"] if ca else []
    return {"hosts": app_sso.back_channel(issuer, kind), "binds": binds, "env": env, "ca": bool(ca), "kind": kind}


def _extra(block: dict[str, Any]) -> dict[str, Any]:
    keys = ("placeholder_email", "refresh", "pkce", "roles", "role_claim", "role_claim_list")
    return {k: block[k] for k in keys if k in block}


def _app_name(app_id: str) -> str:
    from backend.services.catalog_templates import CURATED_APP_CATALOG

    return next((str(e.get("name")) for e in CURATED_APP_CATALOG if e.get("id") == app_id), app_id)


# --- at install ---------------------------------------------------------------------------------


def _log_connected(name: str, rec: dict[str, Any]) -> None:
    user = {"username": rec["by"]} if rec["by"] else None
    op.log("sso.app.connected", "success", user, app=name, client_id=rec["client_id"])


def plan_install(app_id: str, host: str, by: str = "") -> Plan:
    """See Plan."""

    def plan(app: dict[str, Any], app_dir: str, name: str, port: int, secrets_map: dict[str, str]) -> dict[str, Any]:
        block = app_sso.catalog_block(app_id)
        issuer = op.issuer_now() if op.enabled() else ""
        if block is None or not issuer:
            logger.info("[SSO apps] %s installed without Kiboto's sign-in (provider off or no issuer)", name)
            return {}
        _check_folder(app_dir)
        scheme = str(app.get("webui_scheme") or "http")
        rec = {"app_id": app_id, "port": int(port), "scheme": scheme, "host": host, "app_dir": app_dir}
        rec["base"] = _base(name, rec)
        uris, after = addresses_of(block, rec, name)
        old = record(name)
        way = channel(block, issuer, app_dir)
        client, secret = sso_clients.add_catalog(
            str(app.get("name") or app_id), name, app_id, uris, issuer, post_logout_uris=after, extra=_extra(block), by=by
        )  # fmt: skip
        hook.client_id = client["client_id"]
        hook.previous = old
        hook.previous_secret = secrets_map.get(SECRET_NAME)
        hook.candidate = rec
        rec["client_id"] = hook.client_id
        secrets_map[SECRET_NAME] = secret  # kept with the app's other secrets by the install
        ctx = app_sso.sso_context(issuer, client["client_id"], "{{secret:" + SECRET_NAME + "}}", rec["base"], way["ca"])
        env = {k: app_sso.fill_sso(v, ctx) for k, v in {**(block.get("env") or {}), **(block.get("install_env") or {})}.items()}  # fmt: skip
        rec.update(client_id=client["client_id"], issuer=issuer, on=False, installing=True, installed_with=True, ca=way["ca"], at=time.time(), by=by)  # fmt: skip
        rec.update(env_set=dict.fromkeys(block.get("env") or {}) | dict.fromkeys(way["env"]), hosts=way["hosts"], binds=way["binds"])  # fmt: skip
        out: dict[str, Any] = {"env": {**env, **way["env"]}, "hosts": way["hosts"], "binds": way["binds"]}
        if block.get("install_credentials"):
            out["credentials"] = dict(block["install_credentials"])
        return out

    hook = Plan(plan, _log_connected)
    return hook


def _pending_install(plan: Plan) -> dict[str, Any] | None:
    """An interrupted install can leave a working client marked as installing under the same name."""
    rec = record(plan.name)
    if plan.client_id and rec and rec.get("installing") and rec.get("client_id") == plan.client_id:
        return rec
    return None


def after_install(plan: Plan, succeeded: bool) -> Iterator[dict[str, Any]]:
    """Finish only this install's client. Plan.finish handles unpublished clients."""
    name = plan.name
    with locked_json(records_path()):
        rec = _pending_install(plan)
        if not rec:
            return
        if not succeeded:
            forget_client(plan.client_id)
            put(name, None)
            return
    block = app_sso.catalog_block(str(rec.get("app_id") or "")) or {}
    # A progress event may suspend setup until after a replacement. Recheck ownership
    # before each resume and exclude swaps through the API writes or container commands.
    # Never hold the apps.json lock over I/O, or the install lock over a progress yield.
    lock = install_lock(name)
    # Closing a progress stream must leave the same client available for Turn on to retry.
    unfinished = ["Sign-in setup was interrupted."]
    try:
        with closing(_connect(block, name, rec, install=True)) as setup:
            while True:
                # A paused replacement needs a streaming worker to finish or roll back.
                if not lock.acquire(timeout=1):
                    yield {"step": "sso", "percent": 97, "message": f"Waiting for {name}...", "done": False}
                    continue
                try:
                    if not _pending_install(plan):
                        return
                    event = next(setup)
                except StopIteration as done:
                    unfinished = done.value
                    break
                except AppSsoError as e:
                    unfinished = [str(e)]
                    break
                finally:
                    lock.release()
                yield event
    finally:
        with locked_json(records_path()):
            pending = _pending_install(plan)
            if pending:
                pending.update(on=True, installing=False, unfinished=unfinished)
                put(name, pending)
    if not pending:
        return
    yield {"step": "sso", "percent": 99, "message": SAID["on"].format(app=name), "sso": {"on": True, "unfinished": unfinished}, "done": False}  # fmt: skip


def _clear_secret(app_dir: str, name: str) -> None:
    if not app_dir or os.path.islink(app_dir) or not os.path.isdir(app_dir):
        return
    try:
        if SECRET_NAME in read_secrets(app_dir):
            _write_secret(app_dir, SECRET_NAME, "")
    except (AppSsoError, OSError):
        logger.debug("[AppSSO] %s: could not clear saved client secret", name, exc_info=True)


def app_removed(name: str, by: str = "") -> bool:
    """The app was removed (or is gone): its client and every sign-in it gave end, and Kiboto forgets
    what it changed in it (there is nothing left to put back). True when it had Sign in with Kiboto."""
    with locked_json(records_path()):
        rec = record(name)
        if not rec:
            return False
        put(name, None)
        _clear_secret(str(rec.get("app_dir") or ""), name)
    forget_client(str(rec.get("client_id") or ""))
    logger.info("[AppSSO] %s is gone: its Sign in with Kiboto client was removed", name)
    op.log("sso.app.off", "success", {"username": by} if by else None, app=name, client_id=rec.get("client_id"))
    return True


SAID = {
    "on": "{app} signs people in with Kiboto.",
    "step": "{label}...",
}


# --- the commands and API calls that connect the app --------------------------------------------


def _filled_steps(steps: list[dict[str, Any]], ctx: dict[str, str], ca: bool) -> list[dict[str, Any]]:
    out = []
    for step in steps or []:
        if step.get("when") == "ca" and not ca:
            continue
        out.append(
            {
                **step,
                "cmd": [app_sso.fill_sso(c, ctx) for c in step["cmd"]],
                "env": {k: app_sso.fill_sso(v, ctx) for k, v in (step.get("env") or {}).items()},
            }
        )
    return out


def _base(name: str, rec: dict[str, Any]) -> str:
    """The address the app is told it is at: where it was installed or switched from, else the
    first of its addresses ("" when none is known)."""
    found = bases(name, int(rec.get("port") or 0), str(rec.get("scheme") or "http"), str(rec.get("host") or ""))
    return found[0] if found else ""


def _context(rec: dict[str, Any], secrets: dict[str, str]) -> dict[str, str]:
    return app_sso.sso_context(str(rec["issuer"]), str(rec["client_id"]), secrets.get(SECRET_NAME, ""), str(rec.get("base") or ""), bool(rec.get("ca")))  # fmt: skip


def _connect(block: dict[str, Any], name: str, rec: dict[str, Any], install: bool) -> Generator[dict[str, Any], None, list[str]]:  # fmt: skip
    """Runs what connects the app (its steps, or its API); returns the labels that did not finish."""
    secrets = read_secrets(str(rec.get("app_dir") or ""))
    ctx = _context(rec, secrets)
    if block.get("configure") == "api":
        return (yield from _connect_api(block, name, rec, ctx, secrets))
    steps = (block.get("install_steps") or []) if install else []
    steps = _filled_steps(steps + list(block.get("after_start") or []), ctx, bool(rec.get("ca")))
    return (yield from _run(steps, name, rec, secrets))


def _check_owner(name: str, rec: dict[str, Any], *, require_client: bool = True) -> None:
    current = record(name) or {}
    if current.get("client_id") != rec["client_id"] or (require_client and not sso_clients.get(rec["client_id"])):
        raise AppSsoError("bad_client", "The app's sign-in client is no longer available.", 409)


def _connect_api(block: dict[str, Any], name: str, rec: dict[str, Any], ctx: dict[str, str], secrets: dict[str, str]) -> Iterator[dict[str, Any]]:  # fmt: skip
    from backend.services import sso_app_api

    def keep(key: str, value: str) -> None:
        _check_owner(name, rec)
        _write_secret(rec["app_dir"], key, value)

    try:
        return (
            yield from sso_app_api.connect(
                str(block.get("api")), name, rec, ctx, secrets, block, keep, check_owner=lambda: _check_owner(name, rec)
            )
        )
    except sso_app_api.AppApiError as e:
        raise AppSsoError(e.code, str(e), 409) from e


def _keeper(rec: dict[str, Any]) -> Callable[[str, str], None]:
    app_dir = str(rec.get("app_dir") or "")
    return lambda key, value: _write_secret(app_dir, key, value)


def _run(
    steps: list[dict[str, Any]], name: str, rec: dict[str, Any], secrets: dict[str, str], *, undo: bool = False
) -> Iterator[dict[str, Any]]:
    if not steps:
        return []
    from backend.services import app_after_start

    unfinished = yield from app_after_start.run_steps(
        {"after_start": steps, "source_id": "builtin"},
        name,
        secrets,
        str(rec.get("host") or ""),
        int(rec.get("port") or 0),
        sleep=_pause,
        check_owner=lambda: _check_owner(name, rec, require_client=not undo),
    )
    return list(unfinished or [])


def _pause(secs: float) -> None:
    time.sleep(secs)


def _drain(gen: Iterator[dict[str, Any]]) -> Any:
    """Runs a generator to its end and returns what it returned."""
    while True:
        try:
            next(gen)
        except StopIteration as stop:
            return stop.value


# --- an installed app: Who can open it › Sign in with Kiboto ------------------------------------


def _inspect(name: str) -> dict[str, Any]:
    import http.client
    import urllib.parse

    from backend import docker_client

    path = f"/containers/{urllib.parse.quote(name, safe='')}/json"
    try:
        status, info = docker_client.request("GET", path, timeout=4.0)
    except (docker_client.DockerUnavailable, http.client.HTTPException) as e:
        raise AppSsoError("docker_unavailable", "Docker is not responding. Try again.", 503) from e
    if status == 404:
        raise AppSsoError("not_found", "That app is not here.", 404)
    if status == 200 and isinstance(info, dict) and info:
        return info
    raise AppSsoError("docker_unavailable", "Docker could not inspect that app. Try again.", 503)


def _catalog_entry(info: dict[str, Any]) -> dict[str, Any] | None:
    from backend.services.app_wiring import catalog_id_of
    from backend.services.catalog_templates import CURATED_APP_CATALOG

    app_id = catalog_id_of(str((info.get("Config") or {}).get("Image") or ""), CURATED_APP_CATALOG)
    return next((e for e in CURATED_APP_CATALOG if e.get("id") == app_id and isinstance(e.get("sso"), dict)), None)


def _host_port(entry: dict[str, Any], info: dict[str, Any]) -> int:
    from backend.services.app_wiring import container_port

    inner = container_port(entry, info)
    bound = ((info.get("HostConfig") or {}).get("PortBindings") or {}).get(f"{inner}/tcp") or []
    try:
        return int(bound[0]["HostPort"])
    except (IndexError, KeyError, TypeError, ValueError):
        return int(entry.get("default_port") or 0)


def _app_dir(entry: dict[str, Any], info: dict[str, Any], name: str) -> str:
    """The app's own folder: the one its template's folders are in, else where apps are put."""
    from backend.services.apps_new_place import folder_of

    targets = set((entry.get("volumes") or {}).values())
    try:
        for bind in (info.get("HostConfig") or {}).get("Binds") or []:
            src, _, rest = str(bind).partition(":")
            if rest.split(":", 1)[0] not in targets or not os.path.isabs(src):
                continue
            # A volume may be a shared library. Its parent is not the app's
            # settings folder. Only accept the catalog layout <root>/<app>/<volume>.
            folder = os.path.dirname(src.rstrip("/"))
            if os.path.basename(folder) == name:
                return child_path(os.path.dirname(folder), name)
        return folder_of(name)
    except ValueError as exc:
        raise AppSsoError("bad_name", "That is not an app's name.") from exc


def state(name: str) -> dict[str, Any]:
    """Whether this app can sign in with Kiboto, and whether it does."""
    rec = record(name) or {}
    try:
        entry = _catalog_entry(_inspect(name))
    except AppSsoError:
        entry = None
    app_id = str(rec.get("app_id") or (entry or {}).get("id") or "")
    client = sso_clients.get(str(rec.get("client_id") or "")) if rec else None
    return {
        "name": name,
        "supported": bool(app_id and app_sso.catalog_block(app_id)),
        "provider_on": op.enabled(),
        "on": bool(rec.get("on")) and client is not None,
        "unfinished": list(rec.get("unfinished") or []),
        "client_id": (client or {}).get("client_id", ""),
        "issuer": (client or {}).get("issuer", ""),
        "redirect_uris": list((client or {}).get("redirect_uris") or []),
        "app_name": _app_name(app_id) if app_id else name,
    }


def preview(name: str, host: str = "") -> dict[str, Any]:
    """What Turn on would do, changing nothing (sso-5's Move): whether Kiboto can write the app's own
    settings ("" in `why`) and the addresses its client would get. An app set up through its API
    needs the administrator Kiboto made (its password in the app's secrets file)."""
    out: dict[str, Any] = {"writes": False, "why": "", "redirect_uris": [], "app_id": ""}
    try:
        info = _inspect(name)
    except AppSsoError as e:
        return {**out, "why": e.code}
    entry = _catalog_entry(info)
    block = (entry or {}).get("sso")
    if not entry or not isinstance(block, dict):
        return {**out, "why": "unsupported"}
    from backend.services.app_after_start import valid_host

    rec = {"port": _host_port(entry, info), "scheme": str(entry.get("webui_scheme") or "http"), "host": valid_host(host)}  # fmt: skip
    try:
        app_dir = _app_dir(entry, info, name)
        _check_folder(app_dir)
    except AppSsoError as e:
        return {**out, "why": e.code, "app_id": entry["id"]}
    from backend.services import sso_app_api

    if block.get("configure") == "api" and not read_secrets(app_dir).get(sso_app_api.ADMIN_PW_NAME):
        return {**out, "why": "app_admin", "app_id": entry["id"]}
    uris, _after = addresses_of(block, rec, name)
    return {**out, "writes": True, "redirect_uris": uris, "app_id": entry["id"]}


def _env_with(current: list[str], wanted: dict[str, str]) -> tuple[list[str], dict[str, str | None]]:
    """The container's variables with `wanted` set (in place where it had them, else added), and
    what each touched one was before (None: it was not there)."""
    before: dict[str, str | None] = dict.fromkeys(wanted)
    out = []
    for item in current:
        key, eq, value = item.partition("=")
        if eq and key in wanted:
            before[key] = value
            out.append(f"{key}={wanted[key]}")
        else:
            out.append(item)
    out += [f"{k}={v}" for k, v in wanted.items() if before[k] is None]
    return out, before


def _env_back(current: list[str], before: dict[str, Any]) -> list[str]:
    """The container's variables with the ones Kiboto set put back as they were."""
    out = []
    for item in current:
        key, eq, _ = item.partition("=")
        if eq and key in before:
            if before[key] is not None:
                out.append(f"{key}={before[key]}")
        else:
            out.append(item)
    return out


def _recreate(name: str, info: dict[str, Any], env: list[str], binds: list[str], hosts: list[str]) -> None:
    from backend.services import container_mutator

    try:
        container_mutator.recreate_container(
            name, env=env, binds=binds, extra_hosts=hosts, grace_period_seconds=5.0, starting_ok=True
        )
    except (ValueError, RuntimeError, OSError) as e:
        raise AppSsoError("restart_failed", f"The app could not be restarted with the change: {e}", 409) from e


@contextmanager
def _switch(name: str) -> Iterator[None]:
    # A streamed replacement can own the lock between progress events. Never tie up
    # workers waiting for it. Synchronous switches can keep it through their own I/O.
    lock = install_lock(name)
    if not lock.acquire(blocking=False):
        raise AppSsoError("installing", "The app is still being set up. Try again when it finishes.", 409)
    try:
        yield
    finally:
        lock.release()


def turn_on(name: str, host: str, by: str = "") -> dict[str, Any]:
    """Connects an installed app: its client, its variables (it restarts), then its commands."""
    with _switch(name):
        return _turn_on(name, host, by)


def _turn_on(name: str, host: str, by: str) -> dict[str, Any]:
    if not op.enabled():
        raise AppSsoError("sso_off", "Turn on sign-in to apps first.", 409)
    old = record(name)
    if old and old.get("installing"):
        raise AppSsoError("installing", "The app is still being set up. Try again when it finishes.", 409)
    if old and old.get("on"):
        if not sso_clients.get(str(old.get("client_id"))):
            raise AppSsoError("bad_client", "The app's sign-in client is no longer available.", 409)
        if old.get("unfinished"):
            block = app_sso.catalog_block(str(old.get("app_id") or "")) or {}
            _finish_switch(name, old, block)
        return state(name)
    info = _inspect(name)
    entry = _catalog_entry(info)
    block = (entry or {}).get("sso")
    if not entry or not isinstance(block, dict):
        raise AppSsoError("unsupported", "This app can't sign in with Kiboto.")
    issuer = op.issuer_now()
    if not issuer:
        raise AppSsoError("no_issuer", "There is no HTTPS address for apps to reach yet.", 409)
    from backend.services.app_after_start import valid_host

    rec: dict[str, Any] = {
        "app_id": entry["id"], "port": _host_port(entry, info), "scheme": str(entry.get("webui_scheme") or "http"),
        "host": valid_host(host), "app_dir": _app_dir(entry, info, name), "issuer": issuer, "at": time.time(), "by": by,
    }  # fmt: skip
    _check_folder(rec["app_dir"])
    rec["base"] = _base(name, rec)
    uris, after = addresses_of(block, rec, name)
    try:
        client, secret = sso_clients.add_catalog(entry["name"], name, entry["id"], uris, issuer, post_logout_uris=after, extra=_extra(block), by=by)  # fmt: skip
    except sso_clients.ClientError as e:
        raise AppSsoError("bad_client", str(e)) from e
    rec["client_id"] = client["client_id"]
    _write_secret(rec["app_dir"], SECRET_NAME, secret)
    way = channel(block, issuer, rec["app_dir"])
    rec["ca"] = way["ca"]
    secrets = read_secrets(rec["app_dir"])
    ctx = _context(rec, secrets)
    from backend.services.app_after_start import fill as fill_values

    wanted = {k: fill_values(app_sso.fill_sso(v, ctx), {}, secrets) for k, v in (block.get("env") or {}).items()}
    wanted.update(way["env"])
    config_ = info.get("Config") or {}
    host_cfg = info.get("HostConfig") or {}
    env, before = _env_with(list(config_.get("Env") or []), wanted)
    binds = [b for b in way["binds"] if b not in (host_cfg.get("Binds") or [])]
    hosts = [h for h in way["hosts"] if h not in (host_cfg.get("ExtraHosts") or [])]
    rec.update(env_before=before, binds=binds, hosts=hosts, on=False)
    try:
        if wanted or binds or hosts:
            _recreate(name, info, env, list(host_cfg.get("Binds") or []) + binds, list(host_cfg.get("ExtraHosts") or []) + hosts)  # fmt: skip
    except AppSsoError:
        forget_client(client["client_id"])
        _write_secret(rec["app_dir"], SECRET_NAME, "")
        raise
    rec["on"] = True
    put(name, rec)
    try:
        _finish_switch(name, rec, block)
    except AppSsoError:
        if (record(name) or {}).get("client_id") == rec["client_id"]:
            _turn_off(name, by)
        raise
    op.log("sso.app.on", "success", {"username": by} if by else None, app=name, client_id=client["client_id"])
    return state(name)


def _finish_switch(name: str, rec: dict[str, Any], block: dict[str, Any]) -> None:
    """Under the install lock, recheck ownership at each resume and before saving.
    A removed app can lose its record even while a command or API call is in flight."""

    with closing(_connect(block, name, rec, install=bool(rec.get("installed_with")))) as setup:
        while True:
            _check_owner(name, rec)
            try:
                next(setup)
            except StopIteration as done:
                rec["unfinished"] = done.value
                break
    with locked_json(records_path()):
        _check_owner(name, rec)
        put(name, rec)


def disconnect_client(client_id: str, by: str) -> None:
    """Resolve the client and discard an unpublished candidate atomically with Plan.commit."""
    with locked_json(records_path()):
        found = record_of_client(client_id)
        if found is None:
            forget_client(client_id)
            return
    name, _ = found
    with _switch(name):
        # A replacement may have won the lock after the lookup. Never disconnect its client.
        if (record(name) or {}).get("client_id") != client_id:
            forget_client(client_id)
            return
        try:
            _turn_off(name, by)
        except AppSsoError as e:
            if e.code != "not_found":
                raise
            app_removed(name, by)


def turn_off(name: str, by: str = "") -> dict[str, Any]:
    """Disconnects the app: its undo commands (or its API), every variable Kiboto set put back as it
    was (it restarts), and its client and every sign-in it was given are gone."""
    with _switch(name):
        return _turn_off(name, by)


def _turn_off(name: str, by: str) -> dict[str, Any]:
    rec = record(name)
    if not rec:
        return state(name)
    info = _inspect(name)
    block = app_sso.catalog_block(str(rec.get("app_id") or "")) or {}
    secrets = read_secrets(str(rec.get("app_dir") or ""))
    if block.get("configure") == "api":
        from backend.services import sso_app_api

        sso_app_api.disconnect(str(block.get("api")), name, rec, secrets, _keeper(rec))
    elif block.get("undo"):
        # Cleanup needs the same app record but no credentials, even after revocation.
        steps = _filled_steps(block["undo"], _context(rec, {}), bool(rec.get("ca")))
        if _drain(_run(steps, name, rec, {}, undo=True)) and block.get("disconnect_before_replace"):
            _inspect(name)  # A missing app can still be forgotten by the provider.
            raise AppSsoError("disconnect_failed", "The app could not remove Kiboto's sign-in. Try again.", 409)
    host_cfg = info.get("HostConfig") or {}
    before = rec.get("env_before") or dict.fromkeys(rec.get("env_set") or {})
    env = _env_back(list((info.get("Config") or {}).get("Env") or []), before)
    binds = [b for b in host_cfg.get("Binds") or [] if b not in (rec.get("binds") or [])]
    hosts = [h for h in host_cfg.get("ExtraHosts") or [] if h not in (rec.get("hosts") or [])]
    if env != list((info.get("Config") or {}).get("Env") or []) or binds != list(host_cfg.get("Binds") or []) or hosts != list(host_cfg.get("ExtraHosts") or []):  # fmt: skip
        _recreate(name, info, env, binds, hosts)
    forget_client(str(rec.get("client_id") or ""))
    _write_secret(str(rec.get("app_dir") or ""), SECRET_NAME, "")
    put(name, None)
    op.log("sso.app.off", "success", {"username": by} if by else None, app=name, client_id=rec.get("client_id"))
    return state(name)
