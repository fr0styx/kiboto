# Kiboto - Docker App Catalog API Router
import asyncio
import hashlib
import json
import re
import threading
import time
from typing import Annotated, Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StringConstraints

from backend.api.pool_first import pool_first
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import logger

router = APIRouter(tags=["Docker App Catalog"])


def _apps_root() -> str:
    """Where a new app keeps its data unless the install says otherwise: the pool an administrator
    picked for new apps, else Kiboto's own place (apps_new_place)."""
    from backend.services.apps_new_place import for_new_apps

    return for_new_apps()


class AppSourceCreateRequest(BaseModel):
    name: str = Field(default="", max_length=80, description="empty: the catalog's own title")
    url: str = Field(min_length=1, max_length=2048)


class AppSourcePreviewRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)


class AppSourceSignerOut(BaseModel):
    identity: str = Field(description="who signed it: a CI workflow's address or an e-mail address")
    issuer: str = Field(description="who vouches for that identity")


class AppSourcePreviewOut(BaseModel):
    url: str
    host: str
    title: str = Field(description="the catalog's own title, or its host")
    app_count: int = Field(description="apps Kiboto can list from it")
    skipped: int = Field(description="entries left out (no image Docker can name)")
    sample: list[str] = Field(description="the first few apps' names")
    signed: bool = Field(description="a Sigstore signature beside it verified")
    signer: AppSourceSignerOut | None = None


class AppSourceToggleRequest(BaseModel):
    enabled: bool


class AppSideloadRequest(BaseModel):
    url: str | None = None
    manifest_content: str | None = None


class AppComposeRequest(BaseModel):
    host_port: int | None = None
    storage_root: str = ""  # empty: where this system keeps apps (default_storage_root)
    container_name: str | None = None
    env_overrides: dict[str, str] | None = None
    volume_overrides: dict[str, str] | None = None
    stack_services: dict[str, Any] | None = None
    share_folders: dict[str, str] | None = None  # FEAT-06: {app folder: share name}
    offered: list[str] | None = Field(default=None, max_length=12)  # the offered shared folders left ticked


class ContainerExecRequest(BaseModel):
    cmd: str


CATALOG_CACHE_TTL_S = 30.0
# Browser must revalidate with If-None-Match so source/sideload/install mutations appear immediately.
CATALOG_CACHE_CONTROL = "private, no-cache"
# Install-only fields omitted by ?view=summary. `share_folders`, `volumes`, and minimal
# `stack_services[*].{volumes,devices}` are preserved because apps-page.js renders reach & stack details from them.
_SUMMARY_OMIT = frozenset(
    {
        "env",
        "credentials",
        "seed_files",
        "after_start",
        "sso",
        "command",
        "volume_owner",
        "sysctls",
        "probe",
        "ask_env",
    }
)
_STACK_SVC_SUMMARY_KEYS = ("volumes", "devices")


def _summary_app(app: Any) -> Any:
    if not isinstance(app, dict):
        return app
    out = {k: v for k, v in app.items() if k not in _SUMMARY_OMIT}
    raw_stack = out.get("stack_services")
    if isinstance(raw_stack, dict):
        out["stack_services"] = {
            name: ({k: svc[k] for k in _STACK_SVC_SUMMARY_KEYS if k in svc} if isinstance(svc, dict) else {})
            for name, svc in raw_stack.items()
        }
    return out


_CATALOG_CACHE_LOCK = threading.Lock()
_CATALOG_CACHE: dict[str, dict[str, Any]] = {
    "full": {"at": -1e9, "body": b"", "etag": ""},
    "summary": {"at": -1e9, "body": b"", "etag": ""},
}


def invalidate_catalog_cache() -> None:
    """Clears the cached `/api/docker/catalog` JSON payloads and ETags."""
    with _CATALOG_CACHE_LOCK:
        for slot in _CATALOG_CACHE.values():
            slot.update(at=-1e9, body=b"", etag="")


def _catalog_payload(summary: bool = False) -> tuple[bytes, str]:
    variant = "summary" if summary else "full"
    now = time.monotonic()
    with _CATALOG_CACHE_LOCK:
        slot = _CATALOG_CACHE[variant]
        if slot["body"] and (now - float(slot["at"])) < CATALOG_CACHE_TTL_S:
            return slot["body"], slot["etag"]
    from backend.services.app_catalog import get_all_catalog_apps
    from backend.services.app_wiring import with_wires
    from backend.services.catalog_trust import with_trust

    apps = with_wires(with_trust(get_all_catalog_apps()))
    full_body = json.dumps(apps, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    full_etag = f'"{hashlib.blake2b(full_body, digest_size=12).hexdigest()}"'
    slim = [_summary_app(app) for app in apps]
    sum_body = json.dumps(slim, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    sum_etag = f'"{hashlib.blake2b(sum_body, digest_size=12).hexdigest()}"'
    built_at = time.monotonic()
    with _CATALOG_CACHE_LOCK:
        _CATALOG_CACHE["full"].update(at=built_at, body=full_body, etag=full_etag)
        _CATALOG_CACHE["summary"].update(at=built_at, body=sum_body, etag=sum_etag)
    return (sum_body, sum_etag) if summary else (full_body, full_etag)


@router.get("/docker/catalog", dependencies=[Depends(require_scope("containers:read", "containers:manage"))])
async def get_docker_catalog(request: Request, view: str | None = None):
    """Every catalog app, each with `trust` (where it comes from, what it may do) and `wires` (the
    apps it needs or works with); both from what is on this machine, no network call. Pass
    `?view=summary` to omit install-only recipe fields while preserving UI browse, reach, and stack summaries."""
    summary = (view or "").strip().lower() == "summary"
    body, etag = await asyncio.to_thread(_catalog_payload, summary)
    headers = {"ETag": etag, "Cache-Control": CATALOG_CACHE_CONTROL}
    if etag in (request.headers.get("if-none-match") or ""):
        return Response(status_code=304, headers=headers)
    return Response(content=body, media_type="application/json", headers=headers)


@router.get("/docker/catalog/defaults", dependencies=[Depends(require_scope("containers:read", "containers:manage"))])
async def get_catalog_defaults():
    """What the install dialog starts with on this host: where a new app keeps its data (NUX-12; the
    pool an administrator picked for new apps, apps_new_place)."""
    return {"storage_root": await asyncio.to_thread(_apps_root)}


@router.get(
    "/docker/catalog/office-suite/family", dependencies=[Depends(require_scope("users:read", "containers:read"))]
)
async def get_family_dav(request: Request):
    """The family calendar and address book (NFEAT-7): whether the office suite is installed and
    the address phones use, with this server's name as the browser reached it."""
    from backend.services import family_dav

    return await asyncio.to_thread(family_dav.status, request.url.hostname or "")


@router.get(
    "/docker/catalog/office-suite/family/profile",
    dependencies=[Depends(require_scope("users:read", "containers:read"))],
)
async def get_family_dav_profile(request: Request):
    """The family calendar and contacts as a profile an iPhone or iPad installs (NFEAT-7), for the
    office suite's encrypted address only."""
    from fastapi import Response

    from backend.services import family_dav

    try:
        data = await asyncio.to_thread(family_dav.ios_profile_for, request.url.hostname or "")
    except ValueError as e:  # only plain HTTP: no profile that would send the password unencrypted
        raise HTTPException(status_code=409, detail=str(e)) from None
    if data is None:
        raise HTTPException(status_code=404, detail="Install the office suite from the App Catalog first.")
    return Response(
        content=data,
        media_type="application/x-apple-aspen-config",
        headers={"Content-Disposition": 'attachment; filename="Kiboto family.mobileconfig"'},
    )


@router.post("/docker/catalog/office-suite/family", dependencies=[Depends(require_scope("containers:manage"))])
async def post_family_dav():
    """Adds Calendar and Contacts to an office suite installed before they were part of it."""
    from backend.services import family_dav

    try:
        return await asyncio.to_thread(family_dav.add_apps)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


@router.get("/docker/catalog/logo", dependencies=[Depends(require_scope("containers:read", "containers:manage"))])
def get_catalog_logo(url: str, request: Request):
    """An app's logo, fetched once by Kiboto so the browser doesn't ask a third party (SEC-38)."""
    from backend.services import app_catalog, app_logos
    from backend.services.catalog_logos import from_catalog, logo

    # only a logo the catalog or an installed app's label names (the Apps window's icons), never the
    # address as the caller wrote it
    own = from_catalog(url, app_catalog.get_all_catalog_apps) or app_logos.labelled(url)
    found = logo(own) if own else None
    if not found:
        raise HTTPException(status_code=404, detail="No logo.")
    data, ctype = found
    etag = f'"{hashlib.blake2b(data, digest_size=12).hexdigest()}"'
    headers = {"Cache-Control": "private, max-age=604800", "ETag": etag, "X-Content-Type-Options": "nosniff"}
    if etag in (request.headers.get("if-none-match") or ""):
        return Response(status_code=304, headers=headers)
    return Response(content=data, media_type=ctype, headers=headers)


@router.get("/docker/catalog/sources", dependencies=[Depends(require_scope("containers:read", "containers:manage"))])
async def get_docker_catalog_sources():
    from backend.services.app_catalog import get_catalog_sources

    return await asyncio.to_thread(get_catalog_sources)


@router.post(
    "/docker/catalog/sources/preview",
    dependencies=[Depends(require_scope("system:config"))],
    response_model=AppSourcePreviewOut,
)
async def post_docker_catalog_source_preview(req: AppSourcePreviewRequest) -> dict[str, Any]:
    """What the catalog at an HTTPS address is, before it is added (administrators): its title, how
    many apps it lists and a few names, and whether it is signed and by whom. Nothing is kept."""
    from backend.services import catalog_source_add
    from backend.services.app_catalog import normalize_templates

    try:
        seen = await asyncio.to_thread(catalog_source_add.inspect, req.url, normalize_templates)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    except OSError as e:
        raise HTTPException(status_code=502, detail=f"The catalog could not be read: {e}") from None
    return {k: v for k, v in seen.items() if k != "data"}


@router.post("/docker/catalog/sources", dependencies=[Depends(require_scope("system:config"))])
async def post_docker_catalog_sources(req: AppSourceCreateRequest):
    """Adds another app catalog by its HTTPS address (administrators), read and checked again."""
    from backend.services.app_catalog import add_catalog_source

    try:
        res = await asyncio.to_thread(add_catalog_source, req.name, req.url)
        invalidate_catalog_cache()
        return res
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.error(f"[AppCatalog] Failed to add source: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.delete("/docker/catalog/sources/{source_id}", dependencies=[Depends(require_scope("system:config"))])
async def delete_docker_catalog_source(source_id: str):
    if not source_id or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", source_id):
        raise HTTPException(status_code=400, detail="Invalid source ID")

    from backend.services.app_catalog import delete_catalog_source

    try:
        deleted = await asyncio.to_thread(delete_catalog_source, source_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Source not found")
        invalidate_catalog_cache()
        return {"status": "ok", "deleted": True}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.error(f"[AppCatalog] Failed to delete source: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/docker/catalog/sources/{source_id}/sync", dependencies=[Depends(require_scope("containers:manage"))])
async def post_docker_catalog_source_sync(source_id: str):
    if not source_id or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", source_id):
        raise HTTPException(status_code=400, detail="Invalid source ID")

    from backend.services.app_catalog import sync_catalog_source

    try:
        updated = await asyncio.to_thread(sync_catalog_source, source_id)
        invalidate_catalog_cache()
        return {"status": "ok", "source": updated}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except Exception as e:
        logger.error(f"[AppCatalog] Failed to sync source: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/docker/catalog/sources/{source_id}/toggle", dependencies=[Depends(require_scope("containers:manage"))])
async def post_docker_catalog_source_toggle(source_id: str, req: AppSourceToggleRequest):
    if not source_id or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", source_id):
        raise HTTPException(status_code=400, detail="Invalid source ID")

    from backend.services.app_catalog import toggle_catalog_source

    try:
        updated = await asyncio.to_thread(toggle_catalog_source, source_id, req.enabled)
        invalidate_catalog_cache()
        return {"status": "ok", "source": updated}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except Exception as e:
        logger.error(f"[AppCatalog] Failed to toggle source: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post(
    "/docker/catalog/sideload", dependencies=[Depends(require_scope("containers:manage")), Depends(pool_first)]
)
async def post_docker_catalog_sideload(req: AppSideloadRequest):
    """Sideloads an application from a URL (e.g. GitHub raw zett-app.json / compose) or direct manifest content.
    Unraid templates, CasaOS and Umbrel apps (or a GitHub folder of their app stores) are converted and
    marked untested (RES-8)."""
    from backend.services.app_catalog import sideload_app_manifest

    try:
        res = await asyncio.to_thread(sideload_app_manifest, req.url, req.manifest_content)
        invalidate_catalog_cache()
        return res
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.error(f"[AppCatalog] Failed to sideload manifest: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.delete(
    "/docker/catalog/sideload/{app_id}",
    dependencies=[Depends(require_scope("containers:manage"))],
)
async def delete_docker_catalog_sideload(app_id: str = Path(..., min_length=1, max_length=120)):
    """Takes an app added from a link out of the catalog; an installed copy keeps running (E7)."""
    from backend.services.app_catalog import remove_sideloaded_app

    if not await asyncio.to_thread(remove_sideloaded_app, app_id):
        raise HTTPException(status_code=404, detail="That app was not added from a link.")
    invalidate_catalog_cache()
    return {"removed": True}


@router.get(
    "/docker/catalog/{app_id}/resolve", dependencies=[Depends(require_scope("containers:read", "containers:manage"))]
)
async def get_docker_catalog_resolve(app_id: str):
    if not app_id or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", app_id):
        raise HTTPException(status_code=400, detail="Invalid application ID")
    from backend.services.app_catalog import resolve_app_port_conflict

    res = await asyncio.to_thread(resolve_app_port_conflict, app_id)
    if "error" in res:
        raise HTTPException(status_code=404, detail=res["error"])
    return res


@router.post("/docker/catalog/{app_id}/compose", dependencies=[Depends(require_scope("containers:manage"))])
async def post_docker_catalog_compose(app_id: str, req: AppComposeRequest | None = None):
    if not app_id or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", app_id):
        raise HTTPException(status_code=400, detail="Invalid application ID")
    from backend.services.app_catalog import generate_compose_for_app, get_catalog_app, share_folder_paths

    host_port = req.host_port if req else None
    storage_root = (req.storage_root if req else "") or _apps_root()
    container_name = req.container_name if req else None
    env_overrides = req.env_overrides if req else None
    volume_overrides = req.volume_overrides if req else None
    stack_services = req.stack_services if req else None
    if req and req.share_folders:
        picks = req.share_folders
        on_shares, bad = await asyncio.to_thread(lambda: share_folder_paths(get_catalog_app(app_id) or {}, picks))
        if bad:
            raise HTTPException(status_code=400, detail=bad)
        volume_overrides = {**(volume_overrides or {}), **on_shares}
    extra = await asyncio.to_thread(_offered_binds, app_id, req.offered if req else None)
    res = await asyncio.to_thread(
        generate_compose_for_app,
        app_id,
        host_port=host_port,
        storage_root=storage_root,
        container_name=container_name,
        env_overrides=env_overrides,
        volume_overrides=volume_overrides,
        stack_services=stack_services,
        extra_volumes=extra,
    )
    if "error" in res:
        raise HTTPException(status_code=404, detail=res["error"])
    return res


class AppDeployRequest(BaseModel):
    host_port: int | None = None
    storage_root: str = ""  # empty: where this system keeps apps (default_storage_root)
    container_name: str | None = None
    replace_existing: bool = False
    share_folders: dict[str, str] | None = None  # FEAT-06: {app folder: share name}
    offered: list[str] | None = Field(default=None, max_length=12)  # the offered shared folders left ticked
    host: str | None = Field(default=None, max_length=255)  # where the browser reaches the server (COMP-15)
    # values for the env names the app's template asks for (ask_env: a tunnel token); others are ignored
    env: (
        dict[Annotated[str, StringConstraints(max_length=64)], Annotated[str, StringConstraints(max_length=4096)]]
        | None
    ) = Field(default=None, max_length=8)
    # Kiboto OS: an app that asks for full control of the machine (the host's network, NET_ADMIN, a
    # device…) is installed only with an admin's password, checked by the root service too
    current_password: str | None = Field(default=None, max_length=1024)
    mfa_code: str | None = Field(default=None, max_length=64)
    # someone who is not an administrator: the administrator whose password it is (operator_mounts)
    admin_name: str = Field(default="", max_length=128)
    # the install sheet's "Sign in with Kiboto" (sso-3): only an administrator's, only while it is on
    sso: bool | None = None


def _sso_plan(app_id: str, req: AppDeployRequest | None, principal: Any) -> Any:
    """The install's hook that connects the app to Kiboto's sign-in, or None: asked for, by an
    administrator, while the provider is on, for an app that can."""
    if not (req and req.sso and principal.has_scope("system:config")):
        return None
    from backend.services import sso_apps

    return sso_apps.plan_install(app_id, req.host or "", principal.username) if sso_apps.offered(app_id) else None


def _with_sso_after(events: Any, plan: Any) -> Any:
    """The install's events; with Kiboto's sign-in, its commands run before the last one (and an
    install that failed after its client was made gives the client back)."""
    try:
        for event in events:
            if plan is not None and event.get("done") and plan.name:
                from backend.services import sso_apps

                ok = event.get("step") == "success" and event.get("container_name") == plan.name
                yield from sso_apps.after_install(plan, ok)
            yield event
    finally:
        if close := getattr(events, "close", None):
            close()


@router.get(
    "/docker/check_container_name", dependencies=[Depends(require_scope("containers:read", "containers:manage"))]
)
async def get_check_container_name(name: str):
    from backend.services.container_mutator import _docker_request

    clean_name = re.sub(r"[^a-zA-Z0-9_.-]+", "_", name.strip())
    st, c_info = await asyncio.to_thread(_docker_request, "GET", f"/containers/{clean_name}/json")
    exists = st == 200
    running = False
    if exists and isinstance(c_info, dict):
        running = bool(c_info.get("State", {}).get("Running", False))
    return {"name": clean_name, "exists": exists, "running": running}


@router.get(
    "/docker/catalog/{app_id}/share-folders",
    dependencies=[Depends(require_scope("containers:read", "containers:manage"))],
)
async def get_docker_catalog_share_folders(app_id: str):
    """The app's folders that can live on a share (FEAT-06), and the shares to choose from."""
    if not app_id or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", app_id):
        raise HTTPException(status_code=400, detail="Invalid application ID")
    from backend.services.app_catalog import get_catalog_app, share_folder_choices, share_mounts_for_apps

    app = await asyncio.to_thread(get_catalog_app, app_id)
    if not app:
        raise HTTPException(status_code=404, detail="App not found")
    from backend.services.apps_new_place import offers_for

    folders = share_folder_choices(app)
    try:
        mounts = await asyncio.to_thread(share_mounts_for_apps)  # never an encrypted one
    except (OSError, ValueError, RuntimeError, AttributeError):
        mounts = {}
    offered = [
        {k: o[k] for k in ("name", "read_only", "target")} for o in await asyncio.to_thread(offers_for, app, mounts)
    ]
    shares = [{"name": n, "path": p} for n, p in sorted(mounts.items())] if folders else []
    return {"folders": folders, "shares": shares, "offered": offered}


def _offered_binds(app_id: str, picks: list[str] | None) -> list[str]:
    """The binds of the offered shared folders left ticked (appcv-g); 400 for a name not offered."""
    if not picks:
        return []
    from backend.services.app_catalog import get_catalog_app
    from backend.services.apps_new_place import binds_for

    binds, bad = binds_for(get_catalog_app(app_id) or {}, picks)
    if bad:
        raise HTTPException(status_code=400, detail=bad)
    return binds


async def _install_reauth(app_id: str, req: AppDeployRequest | None, principal: Any) -> tuple[Any, Any]:
    """(the person's confirmation, the answer to send instead): an app that needs an admin's
    password on Kiboto OS is asked for it before the install starts (409), as a stack apply is."""
    from backend.api.elevation_auth import reauth_from
    from backend.services import app_catalog, elevation_password, operator_mounts

    if app_id == "ai-pack":
        return None, None
    password = (req.current_password if req else "") or ""
    reauth = (
        await asyncio.to_thread(reauth_from, principal, password, req.mfa_code if req else "", req.admin_name)
        if password and req
        else None
    )
    found = await asyncio.to_thread(_install_folders_need_admin, app_id, req, principal)
    if found and not await asyncio.to_thread(operator_mounts.admin_confirmed, reauth):
        return None, operator_mounts.answer(app_id, found)
    if reauth is not None:
        return reauth, None
    name, reasons = await asyncio.to_thread(app_catalog.password_reasons_for, app_id)
    if reasons:
        return None, elevation_password.answer(name, reasons, getattr(principal, "user_id", "") or "")
    return None, None


def _install_folders_need_admin(app_id: str, req: AppDeployRequest | None, principal: Any) -> list[str]:
    """The folders an install is given (where it keeps its data, the shared folders it is handed)
    that someone who is not an administrator may give only with an administrator's password."""
    if req is None:
        return []
    from backend.services import operator_mounts
    from backend.services.app_catalog import share_mounts

    paths = [req.storage_root] if req.storage_root else []
    if req.share_folders:
        try:
            mounts = share_mounts()
        except (OSError, ValueError, RuntimeError, AttributeError):
            mounts = {}
        paths += [mounts[n] for n in req.share_folders.values() if n in mounts]
    if req.offered:
        from backend.services.apps_new_place import paths_of

        paths += paths_of(_offered_binds(app_id, req.offered))
    return operator_mounts.reasons(principal, paths=paths)


@router.post(
    "/docker/catalog/{app_id}/deploy", dependencies=[Depends(require_scope("containers:manage")), Depends(pool_first)]
)
async def post_docker_catalog_deploy(
    app_id: str,
    req: AppDeployRequest | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
):
    if not app_id or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", app_id):
        raise HTTPException(status_code=400, detail="Invalid application ID")
    reauth, asked = await _install_reauth(app_id, req, principal)
    if asked is not None:
        return asked

    from fastapi.responses import StreamingResponse

    from backend.services import change_record
    from backend.services.app_catalog import get_catalog_app as _catalog_app
    from backend.services.app_catalog import stream_deploy_catalog_app

    change_record.detail(app=str((_catalog_app(app_id) or {}).get("name") or app_id))  # "Installed Jellyfin"

    host_port = req.host_port if req else None
    storage_root = (req.storage_root if req else "") or _apps_root()
    container_name = req.container_name if req else None
    replace_existing = req.replace_existing if req else False
    share_folders = req.share_folders if req else None
    extra = await asyncio.to_thread(_offered_binds, app_id, req.offered if req else None)
    browser_host = (req.host or "") if req else ""
    asked_env = dict(req.env or {}) if req else {}
    sso_plan = await asyncio.to_thread(_sso_plan, app_id, req, principal) if app_id != "ai-pack" else None

    def events():
        if app_id == "ai-pack":  # AI-40: its own installer, with the preset this box gets
            from backend.services import ai_pack

            return ai_pack.stream_install(None, storage_root)
        return _with_sso_after(
            stream_deploy_catalog_app(
                app_id,
                host_port=host_port,
                storage_root=storage_root,
                container_name=container_name,
                replace_existing=replace_existing,
                share_folders=share_folders,
                extra_binds=extra,
                browser_host=browser_host,
                env=asked_env,
                reauth=reauth,
                sso=sso_plan,
            ),
            sso_plan,
        )

    def event_stream():
        from backend.services.app_catalog import get_catalog_app
        from backend.services.jobs import follow

        name = "AI pack" if app_id == "ai-pack" else (get_catalog_app(app_id) or {}).get("name") or app_id
        for event in follow(
            events(), "app_install", f"Installing {name}", title_id="jobs.t.app_install", title_params={"name": name}
        ):
            if event.get("step") == "success" and event.get("container_name"):
                from backend.services import app_access_new

                try:  # the household's defaults for new apps; the minute's look tries again
                    app_access_new.adopt(str(event["container_name"]))
                except (OSError, ValueError) as e:
                    logger.warning("[AppCatalog] the new app's access was not set yet: %s", e)
            yield json.dumps(event) + "\n"

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")


@router.get("/docker/catalog/bundles", dependencies=[Depends(require_scope("docker:read"))])
def get_consumer_bundles() -> dict[str, Any]:
    """Curated 1-click consumer outcome bundles with live install & family sign-in readiness."""
    from backend.services.consumer_bundles import list_bundles

    return {"status": "ok", "bundles": list_bundles()}


@router.post("/docker/catalog/bundles/{bundle_id}/prepare", dependencies=[Depends(require_scope("containers:manage"))])
def prepare_consumer_bundle(
    bundle_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Prepare a multi-app starter pack: create the recommended folder and return the full app queue."""
    from backend.services.consumer_bundles import prepare_bundle

    try:
        res = prepare_bundle(
            bundle_id,
            actor=getattr(principal, "username", "") or "",
            admin_email=getattr(principal, "email", "") or "",
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return {"status": "ok", **res}
