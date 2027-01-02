"""Kiboto's own Headscale server: the sign-in server and relay of the household's own private network
(the owner's decisions of 20 Dec 2026). Off by default; nothing changes on an update.

Turning it on (an administrator, who accepts Let's Encrypt's agreement for the certificate):
1. the Dynamic DNS name must be set up: the server is https://<that name> on port 443;
2. on Kiboto OS an admin's password allows the container (the host's network), asked before anything
   is downloaded (services/elevation_password, the same flow as Tailscale's container);
3. a certificate of its own for exactly that name, with its own key, from Kiboto's DNS-01 client
   (acme_dns): no port has to be open for it, and the web page's key is never mounted;
4. the config for this Headscale version (headscale_config) and a policy that lets nothing reach
   anything yet;
5. the official image, pinned by digest in this Kiboto release, made into a container only now: the
   host's network (real addresses for the relay's STUN, IPv6 without Docker's proxy), every
   capability dropped but binding port 443, a read-only root, no new privileges, 256 MiB, its own
   four folders only (never the Docker socket).

Turning it on does not open the firewall to the outside: the `headscale` service (TCP 443, UDP 3478)
is ticked by the router step of the setup, and only counts while the server is on. Turning it off
unticks it first, then stops the container; its state is kept for next time.

Kiboto reaches the server only from this machine (headscale_api): never with an API key.

When a Kiboto release moves the pin, the server keeps the version it runs until an administrator
updates it: turn_on is then given the pinned upgrade (headscale_upgrade._swap), which keeps the old
container and a copy of its state until the new version answers, and goes back by itself when it
does not (ADR 0029 H5)."""

from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Callable
from typing import Any

from backend import runtime
from backend.config import logger
from backend.fsutil import atomic_write_text
from backend.services import acme_dns, ddns, headscale_api, headscale_config, headscale_copy, headscale_state

VERSION = "0.29.8"
MINOR = "0.29"
IMAGE_REPO = "ghcr.io/juanfont/headscale"
# The 0.29.8 image index (amd64 and arm64) as GHCR serves it: the registry's Docker-Content-Digest for
# the tag 0.29.8 (and v0.29.8), checked on 20 Dec 2026 against the sha256 of the index itself; its
# amd64 manifest is sha256:89c0e4af252427fbc5b36c06dd0cdfe7c0eec660005fd3a80fe3331d78f5568b and arm64
# sha256:0083ca72eb558f55f79d40bcb2a63d9bd287b8618ccef20bf1e180697d175b25 (built 26 Nov 2026, the
# release day). Headscale signs nothing: this pin, inside Kiboto's own signed release, is the trust.
DIGEST = "sha256:f549a444481d7ab0ad8b506a7ee43cadb00001a20fbaec34b56f8ccb136735e0"
IMAGE = f"{IMAGE_REPO}@{DIGEST}"
CONTAINER = headscale_api.CONTAINER
LABEL = "Kiboto remote access server"
RENEW_DAYS = 30
MEMORY = 256 * 1024 * 1024
ELEVATED = {"X-Kiboto-Elevated": "1"}


class HeadscaleError(Exception):
    """What stopped the server from being turned on, in words the page shows."""

    def __init__(self, message: str, code: str = "headscale_failed"):
        super().__init__(message)
        self.code = code


def folders() -> dict[str, str]:
    """Kiboto's own paths of the server's four folders (etc holds the mount point of tls)."""
    home = headscale_state.HOME
    return {k: os.path.join(home, k) for k in headscale_state.FOLDERS}


def _prepare() -> None:
    """The folders, each with its own mode: the server's group (Kiboto's) may read etc and tls and
    write lib and run; nothing for others. The folder above them is Kiboto's alone: the server gets
    its four through its own mounts (Docker makes them), never through this path, so nobody else in
    Kiboto's group (QEMU's user) reaches them."""
    os.makedirs(headscale_state.HOME, mode=0o700, exist_ok=True)
    os.chmod(headscale_state.HOME, 0o700)
    for name, path in folders().items():
        os.makedirs(path, mode=headscale_state.FOLDERS[name], exist_ok=True)
        os.chmod(path, headscale_state.FOLDERS[name])
    os.makedirs(os.path.join(folders()["etc"], "tls"), mode=0o750, exist_ok=True)  # where tls is mounted


def _docker(method: str, path: str, body: Any = None, headers: dict[str, str] | None = None) -> tuple[int, Any]:
    from backend.docker_client import docker_request

    try:
        return docker_request(method, path, body=body, headers=headers)
    except RuntimeError as e:
        raise HeadscaleError(f"Docker can't be reached: {e}", "no_docker") from None


def _self() -> dict[str, Any]:
    for ref in runtime.own_container_refs():
        code, info = _docker("GET", f"/containers/{ref}/json")
        if code == 200 and isinstance(info, dict):
            return info
    return {}


def _on_host(paths: dict[str, str]) -> dict[str, str]:
    """Where these folders are on the host, for Docker: the same paths on Kiboto OS; Kiboto's own
    mounts in its container on the Companion."""
    if not runtime.in_container():
        return dict(paths)
    from backend.services.iscsi_target import host_path

    me = _self()
    out = {k: host_path(me, p) for k, p in paths.items()}
    missing = [k for k, v in out.items() if not v]
    if missing:
        raise HeadscaleError("Kiboto can't tell where its data folder is on this machine.", "no_host_path")
    return {k: str(v) for k, v in out.items()}


def create_body() -> dict[str, Any]:
    """The container, exactly as it is asked of Docker (and shown with the admin's password)."""
    host = _on_host(folders())
    return {
        "Image": IMAGE,
        "Cmd": ["serve"],
        # root in the container without its powers, in Kiboto's group: it reads etc and tls and writes
        # lib and run through the group, as Kiboto reads what it writes
        "User": f"0:{os.getgid()}",
        "Labels": {"app.name": LABEL, "kiboto.part": "headscale", "kiboto.headscale.version": VERSION},
        "HostConfig": {
            "NetworkMode": "host",
            "CapDrop": ["ALL"],
            "CapAdd": ["NET_BIND_SERVICE"],
            "SecurityOpt": ["no-new-privileges:true"],
            "ReadonlyRootfs": True,
            "Tmpfs": {"/tmp": "rw,noexec,nosuid,size=16m"},
            "Binds": [
                f"{host['etc']}:/etc/headscale:ro",
                f"{host['tls']}:/etc/headscale/tls:ro",
                f"{host['lib']}:/var/lib/headscale",
                f"{host['run']}:/var/run/headscale",
            ],
            "RestartPolicy": {"Name": "unless-stopped"},
            "Memory": MEMORY,
            "PidsLimit": 256,
        },
    }


def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def container(*, strict: bool = False) -> dict[str, Any]:
    """{exists, running, image, version} of the server's container (version: the Headscale version
    Kiboto made it with, from its label; "" when it does not say)."""
    try:
        st, info = _docker("GET", f"/containers/{CONTAINER}/json")
    except HeadscaleError:
        if strict:
            raise
        st, info = 0, None
    # Only a confirmed absence permits a fresh install. Status reads remain best effort.
    if strict and st != 404:
        running = _obj(_obj(info).get("State")).get("Running")
        image = _obj(_obj(info).get("Config")).get("Image")
        if st != 200 or not isinstance(running, bool) or not isinstance(image, str) or not image.strip():
            raise HeadscaleError("Kiboto could not verify the server's container.", "inspect_failed")
    if st != 200 or not isinstance(info, dict):
        return {"exists": False, "running": False, "image": "", "version": ""}
    config = _obj(info.get("Config"))
    labels = _obj(config.get("Labels"))
    return {
        "exists": True,
        "running": bool(_obj(info.get("State")).get("Running")),
        "image": str(config.get("Image") or ""),
        "version": str(labels.get("kiboto.headscale.version") or ""),
    }


def _ddns_name() -> str:
    d = ddns.public_state()
    name = str(d.get("hostname") or "").strip().lower()
    if not name or not d.get("token_set"):
        raise HeadscaleError("Set up Dynamic DNS first: the server is reached at that name.", "needs_name")
    return name


def _params(hostname: str) -> headscale_config.Params:
    from backend.services import nas_name

    try:
        return headscale_config.checked(headscale_config.Params(hostname, nas_name.config()["name"]))
    except headscale_config.ConfigRefused as e:
        raise HeadscaleError(str(e), "bad_name") from None


def cert_paths() -> tuple[str, str]:
    tls = folders()["tls"]
    return os.path.join(tls, "cert.pem"), os.path.join(tls, "key.pem")


def _cert_good(hostname: str, staging: bool, now: float) -> bool:
    st = headscale_state.state()
    cert, key = cert_paths()
    return (
        os.path.exists(cert)
        and os.path.exists(key)
        and st["hostname"] == hostname
        and bool(st["staging"]) == bool(staging)
        and float(st["cert_not_after"] or 0) - now > RENEW_DAYS * 86400
    )


def issue_cert(hostname: str, staging: bool, now: float, http3=None, http=None, sleep=time.sleep) -> str:
    """A certificate of the server's own for exactly this name, through Kiboto's DNS-01 client, with a
    new key the server's group may read. Returns "" or what went wrong (also kept in the state)."""
    kw: dict[str, Any] = {"sleep": sleep}
    if http3 is not None:
        kw["http3"] = http3
    if http is not None:
        kw["http"] = http
    headscale_state.update(cert_last_try=now)
    try:
        chain, key, not_after = acme_dns.order([hostname], staging, **kw)
        os.makedirs(folders()["tls"], mode=0o750, exist_ok=True)
        acme_dns.write_pair(*cert_paths(), chain, key, key_mode=0o640)
    except (RuntimeError, OSError, ValueError, KeyError) as e:
        why = str(e) if isinstance(e, RuntimeError) else "The certificate could not be obtained."
        headscale_state.update(cert_error=why)
        return why
    headscale_state.update(
        hostname=hostname, staging=bool(staging), cert_not_after=not_after, cert_issued_at=now, cert_error=""
    )
    return ""


def write_files(params: headscale_config.Params) -> None:
    """config.yaml for the pinned version, derp.yaml where it reads one, and the policy that lets
    nothing through, only when there is none yet (people's access is written by a later step)."""
    etc = folders()["etc"]
    atomic_write_text(os.path.join(etc, "config.yaml"), headscale_config.render(MINOR, params), mode=0o640)
    derp = headscale_config.derp_file(MINOR)
    if derp is not None:
        atomic_write_text(os.path.join(etc, "derp.yaml"), derp, mode=0o640)
    policy = os.path.join(etc, "policy.hujson")
    if not os.path.exists(policy):
        atomic_write_text(policy, headscale_config.POLICY_NOBODY, mode=0o640)


def pull_image() -> None:
    """The pinned image, downloaded by its digest when it is not here yet (Docker checks the digest)."""
    from backend.services.container_mutator import pull_container_image

    st, _ = _docker("GET", f"/images/{IMAGE}/json")
    if st == 200:
        return
    try:
        pull_container_image(IMAGE, timeout=300.0)
    except RuntimeError as e:
        logger.warning("[Headscale] image pull: %s", e)
    st, _ = _docker("GET", f"/images/{IMAGE}/json")
    if st != 200:
        raise HeadscaleError("The server's image could not be downloaded from ghcr.io.", "pull_failed")


def create_container(body: dict[str, Any]) -> None:
    """The server's container made from this request (allowed with the admin's password before)."""
    st, res = _docker("POST", f"/containers/create?name={CONTAINER}", body=body, headers=ELEVATED)
    if st != 201:
        said = res.get("message") if isinstance(res, dict) else res
        raise HeadscaleError(f"The server's container could not be made: {str(said)[:200]}", "create_failed")


def _create(body: dict[str, Any], old: dict[str, Any]) -> None:
    if old["exists"]:  # made from another pinned image without the upgrade's way back: made again
        _docker("POST", f"/containers/{CONTAINER}/stop?t=10")
        _docker("DELETE", f"/containers/{CONTAINER}?force=true")
    pull_image()
    create_container(body)


Swap = Callable[[dict[str, Any], headscale_config.Params], None]


def turn_on(
    reauth: Any = None,
    staging: bool = False,
    now: float | None = None,
    swap: Swap | None = None,
    *,
    upgrade_only: bool = False,
    **acme: Any,
) -> dict[str, Any]:
    """Turns the server on (see the module's text). `reauth`: an admin's password, which Kiboto OS asks
    for before the container is made. `swap(body, params)`: how a container of another pinned version
    is replaced (headscale_upgrade._swap: it writes the files, makes and starts the new one, and goes
    back when it does not answer); without it that container is made again. Raises HeadscaleError, or
    PasswordNeeded / PasswordRefused."""
    # Decide whether a server exists only after any earlier swap or restore has finished.
    if not headscale_copy.LOCK.acquire(timeout=headscale_copy.WAIT_SECS):
        raise HeadscaleError("The server is busy. Try again in a minute.", "busy")
    try:
        if upgrade_only:
            state = headscale_state.state()
            if not state["enabled"]:
                raise HeadscaleError("Turn the server on first.", "headscale_off")
            staging = bool(state["staging"])
        old = container(strict=True)
        if upgrade_only and (not old["exists"] or old["image"] == IMAGE):
            raise HeadscaleError("The server already runs the version this Kiboto brings.", "up_to_date")
        return _turn_on(reauth, staging, now, swap, old, **acme)
    finally:
        headscale_copy.LOCK.release()


def _turn_on(
    reauth: Any, staging: bool, now: float | None, swap: Swap | None, old: dict[str, Any], **acme: Any
) -> dict[str, Any]:
    from backend.services import elevation_password

    now = time.time() if now is None else now
    hostname = _ddns_name()
    params = _params(hostname)
    fresh = not old["exists"] or old["image"] != IMAGE
    body = create_body() if fresh else None
    if body is not None:
        elevation_password.allow([body], reauth)  # before the certificate and the download
    _prepare()
    if not _cert_good(hostname, staging, now):
        why = issue_cert(hostname, staging, now, **acme)
        if why:
            headscale_state.update(last_error=why)
            raise HeadscaleError(why, "cert_failed")
    if body is not None and old["exists"] and swap is not None:
        swap(body, params)  # the pinned upgrade: the old one is kept until the new one answers
    else:
        _write_and_start(params, body, old)
    headscale_state.update(enabled=True, hostname=hostname, staging=bool(staging), last_error="")
    _reload_firewall()  # a `headscale` tick kept from before counts again now
    logger.info("[Headscale] on at %s (%s)", hostname, VERSION)
    return status()


def _write_and_start(params: headscale_config.Params, body: dict[str, Any] | None, old: dict[str, Any]) -> None:
    write_files(params)
    if body is not None:
        _create(body, old)
    # a running server reads its files again only when it starts
    action = "restart?t=10" if body is None and old["running"] else "start"
    st, _ = _docker("POST", f"/containers/{CONTAINER}/{action}")
    if st not in (204, 304):
        headscale_state.update(last_error="The server did not start.")
        raise HeadscaleError("The server did not start.", "start_failed")


def _close_outside() -> None:
    """The firewall's `headscale` tick off (the outside no longer reaches 443 and 3478)."""
    from backend.services import firewall

    fw = firewall.state()
    if not fw["outside"].get("headscale"):
        return
    try:
        firewall.save(fw["enabled"], {"headscale": False})
    except (OSError, ValueError, RuntimeError) as e:  # the rule stays out anyway: it counts only while on
        logger.warning("[Headscale] the firewall tick was not cleared: %s", e)


def _reload_firewall() -> None:
    from backend.services import firewall

    try:
        firewall.keep_current()
    except (OSError, ValueError, RuntimeError) as e:  # its own watch loads it again within 15 minutes
        logger.warning("[Headscale] the firewall was not reloaded: %s", e)


def turn_off() -> dict[str, Any]:
    """Closes the firewall first, then stops the container; everything is kept for next time."""
    with headscale_copy.LOCK:
        _close_outside()
        headscale_state.update(enabled=False)
        if container()["running"]:
            _docker("POST", f"/containers/{CONTAINER}/stop?t=10")
        logger.info("[Headscale] off")
        return status()


def reload() -> bool:
    """Tells the running server to read its access rules again (SIGHUP; a refused file leaves the old
    rules in force). True when Docker passed the signal on."""
    try:
        st, _ = _docker("POST", f"/containers/{CONTAINER}/kill?signal=SIGHUP")
    except HeadscaleError:
        return False
    return st == 204


def _days_left(st: dict[str, Any], now: float) -> int:
    na = float(st["cert_not_after"] or 0)
    return int((na - now) // 86400) if na else 0


def status(now: float | None = None) -> dict[str, Any]:
    """off, missing, stopped, starting (the container runs, the server does not answer yet) or running."""
    now = time.time() if now is None else now
    st = headscale_state.state()
    c = container()
    if not st["enabled"]:
        word = "off"
    elif not c["exists"]:
        word = "missing"
    elif not c["running"]:
        word = "stopped"
    else:
        word = "running" if headscale_api.adapter(MINOR).ping() else "starting"
    return {
        "state": word,
        "enabled": st["enabled"],
        "hostname": st["hostname"],
        "version": VERSION,
        "image": IMAGE,
        "current_image": c["image"] == IMAGE if c["exists"] else None,
        # the version its container runs, and whether this Kiboto pins another one (Update, H5)
        "running_version": c["version"] if c["exists"] else "",
        "update": bool(c["exists"] and c["image"] != IMAGE),
        "upgrade": st["upgrade"] if isinstance(st["upgrade"], dict) else {},
        "copy": {"at": st["copy_at"], "error": st["copy_error"]},
        "restore_error": st["restore_error"],
        "cert": {"days_left": _days_left(st, now), "error": st["cert_error"], "staging": st["staging"]},
        "outside": _outside_ticked(),
        "ports": {"tcp": [headscale_config.PORT], "udp": [headscale_config.STUN_PORT]},
        "last_error": st["last_error"],
    }


def _outside_ticked() -> bool:
    from backend.services import firewall

    return bool(firewall.state()["outside"].get("headscale"))


def public_now() -> bool:
    """For the exposure summary: the server is on and its container runs (cheap: no call into it)."""
    return headscale_state.is_on() and container()["running"]


def renew_if_due(now: float | None = None, **acme: Any) -> bool:
    """Once a day at most: the certificate again when 30 days are left, then the server restarted to
    read it (0.29 reads it at start; a ~2 s pause of sign-ins, tunnels keep running). True when renewed."""
    if not headscale_copy.LOCK.acquire(blocking=False):
        return False  # retry at the next scheduled check
    try:
        now = time.time() if now is None else now
        st = headscale_state.state()
        if not st["enabled"] or now - float(st["cert_last_try"] or 0) < 86400:
            return False
        if float(st["cert_not_after"] or 0) - now >= RENEW_DAYS * 86400:
            return False
        if issue_cert(st["hostname"], st["staging"], now, **acme):
            return False
        with contextlib.suppress(HeadscaleError):
            _docker("POST", f"/containers/{CONTAINER}/restart?t=10")
        return True
    finally:
        headscale_copy.LOCK.release()
