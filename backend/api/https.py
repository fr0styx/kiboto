"""HTTPS: the built-in HTTPS on the web port (the machine's own certificate, the redirect, the
authority's certificate to trust), and HTTPS at home with Let's Encrypt (audit A9)."""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel

from backend import tls_server, web_front
from backend.auth import get_current_principal, require_scope
from backend.config import SETTINGS, logger
from backend.errors import ApiError
from backend.services import acme_dns, local_tls

router = APIRouter(tags=["Network & Switching"])


class HttpsIn(BaseModel):
    enabled: bool = False
    staging: bool = False
    # turning it on accepts the Let's Encrypt Subscriber Agreement: the person said so (Settings audit)
    accept_terms: bool = False


class BuiltinIn(BaseModel):
    redirect: bool = True


def load_front() -> bool:
    """The web port's TLS context: the machine's own certificate (made or renewed when needed) and
    the Let's Encrypt one for its name when there is one. False when built-in HTTPS is off or no
    certificate could be made (the web port then answers plain HTTP only, as before)."""
    if not local_tls.enabled():
        return False
    made = local_tls.ensure()
    if made.get("error"):
        return False
    web_front.set_redirect(local_tls.prefs()["redirect"])
    st = acme_dns.state()
    cert, key = acme_dns.cert_paths()
    acme = (cert, key, str(st.get("hostname") or "")) if st["enabled"] and os.path.exists(cert) else None
    return web_front.CONTEXTS.load(made["cert"], made["key"], acme, wild=bool(st.get("wildcard")))


def start_tls(app: Any = None) -> bool:
    """The HTTPS listener with the current certificate (called at start and after a change)."""
    st = acme_dns.state()
    cert, key = acme_dns.cert_paths()
    return tls_server.start(app, enabled=st["enabled"], cert=cert, key=key, label=st.get("hostname", ""))


def restart_tls() -> bool:
    tls_server.stop()
    if web_front.serving_tls():
        load_front()  # the web port serves the new Let's Encrypt certificate for its name too
    return start_tls()


def _builtin() -> dict[str, Any]:
    return {**local_tls.status(), "serving": web_front.serving_tls(), "port": int(SETTINGS.port)}


def _out(st: dict[str, Any]) -> dict[str, Any]:
    return {
        **st,
        "port": int(SETTINGS.https_port),
        "serving": tls_server.serving(),
        "days_left": acme_dns.days_left(),
        "builtin": _builtin(),
    }


@router.get("/network/https", dependencies=[Depends(require_scope("system:view"))])
def get_https() -> dict[str, Any]:
    return _out(acme_dns.public_state())


@router.put("/network/https", dependencies=[Depends(require_scope("system:config"))])
def put_https(req: HttpsIn) -> dict[str, Any]:
    """On or off. Turning it on needs `accept_terms`: Kiboto then asks Let's Encrypt for a
    certificate, which accepts its Subscriber Agreement for the household; never silently."""
    if req.enabled and not req.accept_terms:
        raise ApiError(
            400,
            "Turning on HTTPS at home accepts the Let's Encrypt Subscriber Agreement: send accept_terms true.",
            "terms_not_accepted",
            extra={"terms": acme_dns.TERMS},
        )
    st = acme_dns.save(req.enabled, req.staging)
    if req.enabled:
        start_tls()
    else:
        tls_server.stop()
    return _out(st)


@router.put("/network/https/builtin", dependencies=[Depends(require_scope("system:config"))])
def put_builtin(req: BuiltinIn) -> dict[str, Any]:
    """Whether plain requests from other machines are sent on to https:// (HTTPS itself stays on)."""
    local_tls.set_redirect(req.redirect)
    web_front.set_redirect(req.redirect)
    return _builtin()


# any signed-in person: kids and guests trust the NAS on their own devices too, and the certificate
# is public data (OS9-UI-23d)
@router.get("/network/https/ca", dependencies=[Depends(get_current_principal)])
def get_ca(format: str = Query("pem", pattern="^(pem|der)$")) -> Response:
    """This machine's certificate authority, to trust on a device ("Trust this NAS on your devices").
    PEM (.crt) for macOS, iPhone, Android, Linux and Firefox; DER (.cer) for Windows."""
    try:
        body = local_tls.ca_pem() if format == "pem" else local_tls.ca_der()
    except (OSError, ValueError) as e:
        raise HTTPException(status_code=404, detail="This machine has no certificate authority yet.") from e
    name = "kiboto-local-ca." + ("crt" if format == "pem" else "cer")
    kind = "application/x-x509-ca-cert" if format == "pem" else "application/pkix-cert"
    return Response(body, media_type=kind, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/network/https/certificate", dependencies=[Depends(require_scope("system:config"))])
async def get_certificate() -> dict[str, Any]:
    """Asks Let's Encrypt now (about a minute: the DNS record needs time to spread)."""
    st = await asyncio.to_thread(acme_dns.issue)
    if not st["last_error"] and st["enabled"]:
        await asyncio.to_thread(restart_tls)
    return _out(st)


LOCAL_CHECK_SECS = 120  # a new address (a network change, a new DHCP lease) is covered within minutes


async def check_local() -> bool:
    """The machine's own certificate made again when its names or addresses changed or 30 days are
    left, and served at once. True when it changed."""
    if not web_front.serving_tls():
        return False
    try:
        if (await asyncio.to_thread(local_tls.ensure)).get("changed"):
            await asyncio.to_thread(load_front)
            return True
    except (OSError, ValueError) as e:
        logger.warning("The built-in certificate was not renewed: %s", e)
    return False


async def renew_loop() -> None:
    """Every two minutes the machine's own certificate is checked (cheap: names and dates); once an
    hour Let's Encrypt is renewed when 30 days are left (tried at most once a day)."""
    rounds = 0
    while True:
        await asyncio.sleep(LOCAL_CHECK_SECS)
        await check_local()
        rounds += 1
        if rounds % 30:
            continue
        try:
            if acme_dns.renew_due(time.time()):
                st = await asyncio.to_thread(acme_dns.issue)
                if not st["last_error"]:
                    await asyncio.to_thread(restart_tls)
        except (OSError, ValueError, RuntimeError) as e:
            logger.warning("Certificate renewal failed: %s", e)
        await renew_headscale()


async def renew_headscale() -> None:
    """Kiboto's own Headscale server's certificate (its own key, the same DNS check), once a day at
    most when 30 days are left; off, it is never asked for."""
    from backend.services import headscale_server

    try:
        await asyncio.to_thread(headscale_server.renew_if_due, time.time())
    except (OSError, ValueError, RuntimeError) as e:
        logger.warning("The remote access server's certificate was not renewed: %s", e)
