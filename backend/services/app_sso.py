"""Generic OpenID Connect / Pocket ID SSO registry for consumer NAS apps (Batch 4.1).

Builds on backend.services.immich_sso so Pocket ID and other OIDC providers can
auto-configure redirect URIs and display guided SSO status across Immich, Jellyfin,
and Nextcloud from one source of truth.

sso-3 adds the catalog side for Kiboto's own provider: each built-in App Center entry may carry an
`sso` block (catalog_sso.SSO_BLOCKS), checked here (problems), with {{sso:*}} placeholders
(fill_sso), redirect templates turned into addresses (expand) and the way an app's server reaches the
issuer (issuer_kind, back_channel). backend.services.sso_apps does the work with them.
"""

from __future__ import annotations

import re
import urllib.parse
from typing import Any

# Per-app OIDC callback templates; `{base}` is replaced with the app's reachable URL (no trailing slash).
APP_SSO_SPECS: dict[str, dict[str, Any]] = {
    "immich": {
        "name": "Immich",
        "auto_configure": True,
        "redirect_templates": [
            "app.immich:///oauth-callback",
            "{base}/auth/login",
            "{base}/user-settings",
        ],
        "scopes": ["openid", "email", "profile"],
    },
    "jellyfin": {
        "name": "Jellyfin",
        "auto_configure": True,
        "redirect_templates": [
            "{base}/sso/OID/redirect/kiboto",
            "{base}/sso/OID/r/kiboto",
        ],
        "scopes": ["openid", "email", "profile"],
    },
    "nextcloud": {
        "name": "Nextcloud",
        "auto_configure": True,
        "redirect_templates": [
            "{base}/apps/user_oidc/code",
            "{base}/index.php/apps/user_oidc/code",
        ],
        "scopes": ["openid", "email", "profile"],
    },
}


def supports_sso(app_id: str) -> bool:
    return (app_id or "").strip().lower() in APP_SSO_SPECS


def redirect_uris(app_id: str, base_url: str) -> list[str]:
    """Return the exact OIDC redirect URIs to register for `app_id` at `base_url`."""
    spec = APP_SSO_SPECS.get((app_id or "").strip().lower())
    if not spec:
        return []
    clean = (base_url or "").strip().rstrip("/")
    out: list[str] = []
    for tpl in spec["redirect_templates"]:
        if "{base}" in tpl:
            if clean:
                out.append(tpl.format(base=clean))
        else:
            out.append(tpl)
    return out


def describe_sso(app_id: str, base_url: str = "", provider_ready: bool = False) -> dict[str, Any]:
    """Structured SSO readiness & redirect URI metadata for one catalog app."""
    key = (app_id or "").strip().lower()
    spec = APP_SSO_SPECS.get(key)
    if not spec:
        return {"supported": False, "auto_configure": False, "provider_ready": False, "redirect_uris": []}
    return {
        "supported": True,
        "app_id": key,
        "name": spec["name"],
        "auto_configure": bool(spec["auto_configure"]),
        "provider_ready": bool(provider_ready),
        "scopes": list(spec["scopes"]),
        "redirect_uris": redirect_uris(key, base_url),
    }


def build_oidc_env(app_id: str, *, issuer: str, client_id: str, client_secret: str) -> dict[str, str]:
    """Return zero-copy-paste OIDC environment variables for supported apps when deploying via starter packs."""
    key = (app_id or "").strip().lower()
    iss = (issuer or "").strip().rstrip("/")
    cid = (client_id or "").strip()
    sec = (client_secret or "").strip()
    if not (iss and cid):
        return {}
    if key == "nextcloud":
        return {
            "KIBOTO_OIDC_ISSUER": iss,
            "KIBOTO_OIDC_CLIENT_ID": cid,
            "KIBOTO_OIDC_CLIENT_SECRET": sec,
        }
    if key == "immich":
        return {
            "OAUTH_ENABLED": "true",
            "OAUTH_ISSUER_URL": iss,
            "OAUTH_CLIENT_ID": cid,
            "OAUTH_CLIENT_SECRET": sec,
            "OAUTH_SCOPE": "openid email profile",
            "OAUTH_AUTO_REGISTER": "true",
        }
    if key == "jellyfin":
        return {
            "KIBOTO_OIDC_ISSUER": iss,
            "KIBOTO_OIDC_CLIENT_ID": cid,
            "KIBOTO_OIDC_CLIENT_SECRET": sec,
        }
    return {}


# --- the catalog's `sso` block (sso-3): Kiboto's own sign-in for App Center apps --------------------
#
# A built-in template that can sign people in with Kiboto's own provider carries an "sso" block:
#
#   configure        "env" (variables written into the app), "after_start" (commands in its container
#                    once it runs) or "api" (Kiboto calls the app's own admin API, sso-4)
#   redirects        the app's exact callback addresses: "{base}/..." for each address the app is
#                    reached at, or a custom scheme of the app's mobile app (only ever from here)
#   post_logout      where the app may send people after signing out ("{base}/...")
#   env              variables set while Kiboto's sign-in is on; {{sso:*}} below, {{secret:*}}
#   install_env      variables set only when the app is installed with it (never on an app that runs)
#   install_steps    commands run once, at that install (a break-glass administrator)
#   after_start      commands run to connect it (install and switch), each with its own "env" so a
#                    secret is never in a command line; "when": "ca" runs only with Kiboto's own CA
#   undo             commands run when it is turned off, before its variables are put back
#   disconnect_before_replace  the app cannot update an existing sign-in source in place
#   install_credentials  the sign-in shown after an install with it (the app's own administrator)
#   api              which app's API Kiboto talks to (sso-4: "immich", "audiobookshelf")
#   ca               variables given the path of Kiboto's CA (only for the .local issuer)
#   roles            role class (admin, adult, kid, guest) -> the app's role; None: not let in
#   role_claim       a claim of the app's own carrying that role (immich_role, abs_role)
#   role_claim_list  the role claim is a list (["admin"]) rather than a word
#   placeholder_email  the app needs an e-mail: a placeholder when the person's isn't confirmed
#   pkce, refresh    the client is asked for PKCE / given refresh tokens
#   keeps_local_login  the app's own administrator sign-in stays (every block here: True)
#   verified         when the settings were last checked against the app's own docs and source
#
# {{sso:issuer}} {{sso:discovery}} {{sso:authorize}} {{sso:token}} {{sso:userinfo}} {{sso:jwks}}
# {{sso:logout}} {{sso:client_id}} {{sso:client_secret}} {{sso:base}} (the address the app was
# installed or switched at, no trailing slash) {{sso:scheme}} (http or https of it) {{sso:ca}}
# (Kiboto's CA in the container) {{sso:ca_bundle}} (that CA with the usual public ones).

SSO_RE = re.compile(r"\{\{sso:([a-z_]+)\}\}")
SSO_FIELDS = (
    "issuer", "discovery", "authorize", "token", "userinfo", "jwks", "logout",
    "client_id", "client_secret", "base", "scheme", "ca", "ca_bundle",
)  # fmt: skip
CONFIGURE = ("env", "after_start", "api")
APIS = ("immich", "audiobookshelf")
ROLE_CLASSES = ("admin", "adult", "kid", "guest")
CA_DIR = "/kiboto-sso"  # where an app's container finds Kiboto's CA (read-only)
BLOCK_KEYS = frozenset(
    {
        "configure", "redirects", "post_logout", "env", "install_env", "install_steps", "after_start",
        "undo", "install_credentials", "api", "ca", "roles", "role_claim", "role_claim_list",
        "placeholder_email", "pkce", "refresh", "keeps_local_login", "verified", "disconnect_before_replace",
    }
)  # fmt: skip
STEP_KEYS = frozenset({"cmd", "label", "user", "tries", "every", "expect", "timeout", "env", "when"})
SECRETISH = ("{{sso:client_secret}}", "{{secret:")
_SCHEME_RE = re.compile(r"^[a-z][a-z0-9.+-]*://")


def catalog_block(app_id: str) -> dict[str, Any] | None:
    """The `sso` block of a built-in catalog app (None when it has none). Only Kiboto's own
    templates are read: a community source can never bring one."""
    from backend.services.catalog_templates import CURATED_APP_CATALOG

    key = (app_id or "").strip().lower()
    for entry in CURATED_APP_CATALOG:
        if entry.get("id") == key and isinstance(entry.get("sso"), dict):
            return entry["sso"]
    return None


def catalog_apps() -> list[str]:
    from backend.services.catalog_templates import CURATED_APP_CATALOG

    return [str(e["id"]) for e in CURATED_APP_CATALOG if isinstance(e.get("sso"), dict)]


def _steps_problems(where: str, steps: Any) -> list[str]:
    out: list[str] = []
    if not isinstance(steps, list):
        return [f"{where} is not a list"]
    for i, step in enumerate(steps):
        if not isinstance(step, dict) or not step.get("cmd") or not step.get("label"):
            out.append(f"{where}[{i}] needs cmd and label")
            continue
        if set(step) - STEP_KEYS:
            out.append(f"{where}[{i}] has unknown keys {sorted(set(step) - STEP_KEYS)}")
        if any(s in str(c) for c in step["cmd"] for s in SECRETISH):
            out.append(f"{where}[{i}] puts a secret in its command line (give it in env)")
        if step.get("when") not in (None, "ca"):
            out.append(f"{where}[{i}] has an unknown when")
    return out


def problems(block: Any) -> list[str]:
    """What is wrong with an `sso` block ([] when it is fine): the catalog's schema test."""
    if not isinstance(block, dict):
        return ["not a block"]
    out = [f"unknown key {k}" for k in sorted(set(block) - BLOCK_KEYS)]
    if block.get("configure") not in CONFIGURE:
        out.append("configure must be env, after_start or api")
    if block.get("configure") == "api" and block.get("api") not in APIS:
        out.append("api must name one of " + ", ".join(APIS))
    redirects = block.get("redirects")
    if not isinstance(redirects, list) or not redirects:
        out.append("redirects is empty")
    for r in list(redirects or []) + list(block.get("post_logout") or []):
        text = str(r)
        if "{base}" in text and not text.startswith("{base}/"):
            out.append(f"{text}: {{base}} only at the start")
        elif "{base}" not in text and not _SCHEME_RE.match(text):
            out.append(f"{text}: neither {{base}}/... nor a custom scheme")
        elif text.startswith(("http://", "https://", "javascript:", "data:", "file:")):
            out.append(f"{text}: a fixed web address")
    for name in ("env", "install_env"):
        env = block.get(name) or {}
        if not isinstance(env, dict) or not all(isinstance(v, str) for v in env.values()):
            out.append(f"{name} must map names to text")
        for v in env.values() if isinstance(env, dict) else []:
            for field in SSO_RE.findall(str(v)):
                if field not in SSO_FIELDS:
                    out.append(f"{name}: unknown {{{{sso:{field}}}}}")
    for name in ("install_steps", "after_start", "undo"):
        if name in block:
            out += _steps_problems(name, block[name])
    roles = block.get("roles")
    if roles is not None and (not isinstance(roles, dict) or set(roles) != set(ROLE_CLASSES)):
        out.append("roles must name admin, adult, kid and guest")
    if block.get("role_claim") and not roles:
        out.append("role_claim needs roles")
    if block.get("keeps_local_login") is not True:
        out.append("every app keeps its own administrator sign-in (keeps_local_login: True)")
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(block.get("verified") or "")):
        out.append("verified must be a date")
    return out


def fill_sso(value: str, ctx: dict[str, str]) -> str:
    """{{sso:*}} in a value, from `ctx` ("" for a field it does not have)."""
    return SSO_RE.sub(lambda m: str(ctx.get(m.group(1), "")), str(value))


def sso_context(issuer: str, client_id: str, secret: str, base: str, ca: bool) -> dict[str, str]:
    base = (base or "").rstrip("/")
    return {
        "issuer": issuer,
        "discovery": f"{issuer}/.well-known/openid-configuration",
        "authorize": f"{issuer}/authorize",
        "token": f"{issuer}/token",
        "userinfo": f"{issuer}/userinfo",
        "jwks": f"{issuer}/jwks",
        "logout": f"{issuer}/logout",
        "client_id": client_id,
        "client_secret": secret,
        "base": base,
        "scheme": "https" if base.startswith("https://") else "http",
        "ca": f"{CA_DIR}/ca.pem" if ca else "",
        "ca_bundle": f"{CA_DIR}/ca-bundle.pem" if ca else "",
    }


def expand(templates: list[str], bases: list[str]) -> list[str]:
    """The exact addresses of `templates` at each base (a custom scheme once), in order, no repeats."""
    out: list[str] = []
    for tpl in templates or []:
        found = [tpl.replace("{base}", b.rstrip("/")) for b in bases] if "{base}" in tpl else [tpl]
        out += [u for u in found if u not in out]
    return out


def issuer_kind(issuer: str, available: dict[str, str]) -> str:
    """tailnet, home or local: how an app's server reaches this issuer."""
    for kind, value in (available or {}).items():
        if value == issuer:
            return kind
    host = (urllib.parse.urlsplit(issuer).hostname or "").lower()
    if host.endswith(".ts.net"):
        return "tailnet"
    return "local" if host.endswith(".local") else "home"


def back_channel(issuer: str, kind: str) -> list[str]:
    """ExtraHosts for the app's container: the issuer's name at the machine's own address (Docker's
    host-gateway), for the home and .local issuers; the tailnet's name is reached as it is."""
    host = (urllib.parse.urlsplit(issuer).hostname or "").lower()
    if kind == "tailnet" or not host:
        return []
    return [f"{host}:host-gateway"]
