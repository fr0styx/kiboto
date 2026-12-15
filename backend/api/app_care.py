"""The Apps page's own routes (Apps rebuild): a stop somebody saw, the lines of an update job,
notes and the person's arrangement, connecting two apps, a pasted docker run, and the checks
before an install."""

import asyncio
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError, said

router = APIRouter(tags=["Docker Containers & Stacks"])
_NAME = re.compile(r"^[a-zA-Z0-9_.-]{1,128}$")
READ = Depends(require_scope("containers:read", "containers:manage"))  # not system:view: ADR 0010
MANAGE = Depends(require_scope("containers:manage"))


def _name_ok(name: str) -> None:
    if not _NAME.match(name or ""):
        raise HTTPException(status_code=400, detail="Invalid app or container name")


def _person(principal: AuthenticatedPrincipal) -> str:
    return str(getattr(principal, "username", "") or getattr(principal, "user_id", "") or "")


# --- a stop somebody saw ---------------------------------------------------------------------------


def _inspect_or_404(container_id: str) -> dict[str, Any]:
    from backend.services.compose_synthesizer import fetch_container_raw_inspect

    info = fetch_container_raw_inspect(container_id)
    if not info:
        raise HTTPException(status_code=404, detail=f"No container '{container_id}'.")
    return info


def _dismissal(container_id: str, dismiss: bool) -> dict[str, Any]:
    from backend.hardware import docker_condition as dc
    from backend.hardware import docker_stats

    info = _inspect_or_404(container_id)
    name = str(info.get("Name") or "").lstrip("/")
    image = str((info.get("Config") or {}).get("Image") or "")
    if dismiss:
        dc.dismiss(name, image, dc.of_inspect(info).get("finished_at"))
    else:
        dc.undismiss(name, image)
    docker_stats._LAST_DOCKER_POLL = 0.0  # the next list reads the change
    return {"name": name, "condition": dc.of_inspect(info)}


@router.post("/docker/containers/{container_id}/condition/dismiss", dependencies=[MANAGE])
async def post_condition_dismiss(container_id: str) -> dict[str, Any]:
    """This stop needs no warning any more (kept by name and image, so a recreate keeps it); the
    app warns again when it stops again later."""
    _name_ok(container_id)
    return await asyncio.to_thread(_dismissal, container_id, True)


@router.post("/docker/containers/{container_id}/condition/undismiss", dependencies=[MANAGE])
async def post_condition_undismiss(container_id: str) -> dict[str, Any]:
    _name_ok(container_id)
    return await asyncio.to_thread(_dismissal, container_id, False)


# --- update jobs ------------------------------------------------------------------------------------


@router.get("/docker/updates/jobs/{job_id}", dependencies=[READ])
async def get_update_job(job_id: str) -> dict[str, Any]:
    """The lines of an update job (Update all, one app's button, the daily automatic ones):
    {job_id, kind, finished, apps: [{app, status, reason, text_key, params, log_tail}]}."""
    from backend.services.update_runs import report

    found = report(job_id)
    if not found:
        raise HTTPException(status_code=404, detail="No such update job")
    return found


# --- notes and the arrangement ---------------------------------------------------------------------


class NoteIn(BaseModel):
    text: str = Field(default="", max_length=8192)


class LayoutFolder(BaseModel):
    name: str = Field(..., max_length=200)
    apps: list[str] = Field(default_factory=list, max_length=500)


class LayoutIn(BaseModel):
    folders: list[LayoutFolder] = Field(default_factory=list, max_length=100)
    pinned: list[str] = Field(default_factory=list, max_length=500)
    order: list[str] = Field(default_factory=list, max_length=1000)


@router.get("/docker/apps/layout", dependencies=[READ])
async def get_apps_layout(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:  # noqa: B008
    """How this person arranges the Apps page: {folders: [{name, apps}], pinned, order}."""
    from backend.services.app_notes import get_layout

    return await asyncio.to_thread(get_layout, _person(principal))


@router.put("/docker/apps/layout", dependencies=[READ])
async def put_apps_layout(
    req: LayoutIn,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
) -> dict[str, Any]:
    from backend.services.app_notes import set_layout

    return await asyncio.to_thread(set_layout, _person(principal), req.model_dump())


@router.get("/docker/apps/{app_name}/notes", dependencies=[READ])
async def get_app_notes(app_name: str) -> dict[str, Any]:
    """The household's note on an app: {app, text, updated_at, by}."""
    _name_ok(app_name)
    from backend.services.app_notes import get_note

    return await asyncio.to_thread(get_note, app_name)


@router.put("/docker/apps/{app_name}/notes", dependencies=[MANAGE])
async def put_app_notes(
    app_name: str,
    req: NoteIn,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
) -> dict[str, Any]:
    """Keeps a plain-text note (at most 4 KB; empty removes it)."""
    _name_ok(app_name)
    from backend.services.app_notes import NOTE_MAX_BYTES, set_note

    try:
        return await asyncio.to_thread(set_note, app_name, req.text, _person(principal))
    except ValueError as e:
        raise ApiError(413, str(e), "note_too_long", text=said("note_too_long", max=NOTE_MAX_BYTES)) from None


# --- connecting two apps -----------------------------------------------------------------------------


class WireIn(BaseModel):
    to: str = Field(..., min_length=1, max_length=128)
    show_key: bool = False  # the other app's API key in full (masked unless asked)


@router.post("/docker/apps/{app_name}/wire", dependencies=[MANAGE])
async def post_app_wire(app_name: str, req: WireIn) -> dict[str, Any]:
    """Connects an app to another as far as Kiboto can (a network for the two, the address, the
    other app's API key from its own settings file); returns what still needs the person."""
    _name_ok(app_name)
    _name_ok(req.to)
    from backend.services.app_wiring import OwnPart, wire

    try:
        return await asyncio.to_thread(wire, app_name, req.to, req.show_key)
    except OwnPart as e:
        raise HTTPException(status_code=403, detail=str(e)) from None
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e)) from None


class WirePlanIn(BaseModel):
    to: str = Field(..., min_length=1, max_length=128)


class WireWriteIn(BaseModel):
    to: str = Field(..., min_length=1, max_length=128)
    plan_id: str = Field(..., min_length=8, max_length=64)  # the plan the person confirmed


@router.post("/docker/apps/{app_name}/wire/plan", dependencies=[MANAGE])
async def post_app_wire_plan(app_name: str, req: WirePlanIn) -> dict[str, Any]:
    """What "Connect" would write into which app (P2-6), the API key masked; changes nothing.
    can_write False keeps the copy-these-details view (POST .../wire)."""
    _name_ok(app_name)
    _name_ok(req.to)
    from backend.services import app_wiring, app_wiring_write

    try:
        return await asyncio.to_thread(app_wiring_write.plan, app_name, req.to)
    except app_wiring.OwnPart as e:
        raise HTTPException(status_code=403, detail=str(e)) from None
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e)) from None


@router.post("/docker/apps/{app_name}/wire/write", dependencies=[MANAGE])
async def post_app_wire_write(app_name: str, req: WireWriteIn) -> dict[str, Any]:
    """Writes the confirmed plan into the receiving app through its own API; a failed write changes
    nothing and says why (409 when the plan changed since it was shown, 400 when the app refused)."""
    _name_ok(app_name)
    _name_ok(req.to)
    from backend.services import app_wiring, app_wiring_write

    try:
        return await asyncio.to_thread(app_wiring_write.write, app_name, req.to, req.plan_id)
    except app_wiring_write.Stale as e:
        raise ApiError(409, str(e), "wire_plan_changed") from None
    except app_wiring_write.WriteError as e:
        raise ApiError(400, str(e), "wire_refused") from None
    except app_wiring.OwnPart as e:
        raise HTTPException(status_code=403, detail=str(e)) from None
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e)) from None


# --- a pasted docker run -----------------------------------------------------------------------------


class ConvertIn(BaseModel):
    command: str = Field(..., min_length=1, max_length=16384)


@router.post("/docker/convert/run", dependencies=[MANAGE])
async def post_convert_run(req: ConvertIn) -> dict[str, Any]:
    """A `docker run ...` command as a Compose file: {compose, warnings, service}. The command is
    read, never run."""
    from backend.services.docker_run_convert import ConvertError, convert

    try:
        return convert(req.command)
    except ConvertError as e:
        raise ApiError(400, str(e), "convert_refused", text=said("convert_refused", reason=str(e))) from None


class LinkIn(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048)


@router.post("/docker/convert/link", dependencies=[MANAGE])
async def post_convert_link(req: LinkIn) -> dict[str, Any]:
    """A link's Compose file, for review before it is added: {compose, name, kind, warnings}. An
    Unraid template or a CasaOS or Umbrel app comes back as a Compose file of its main part. The
    link is fetched with the catalog's host checks; nothing is saved or started."""
    from backend.services.link_compose import compose_from_link

    try:
        return await asyncio.to_thread(compose_from_link, req.url)
    except (ValueError, OSError) as e:  # TemplateError, UnsafeURLError, a download that failed
        raise ApiError(400, str(e), "convert_refused", text=said("convert_refused", reason=str(e))) from None


# --- before an install -------------------------------------------------------------------------------


class PrecheckIn(BaseModel):
    host_port: int | None = Field(default=None, ge=1, le=65535)
    storage_root: str = Field(default="", max_length=4096)
    container_name: str | None = Field(default=None, max_length=128)
    env_overrides: dict[str, str] | None = None
    volume_overrides: dict[str, str] | None = None
    stack_services: dict[str, Any] | None = None
    share_folders: dict[str, str] | None = None


@router.post("/docker/catalog/{app_id}/signature", dependencies=[MANAGE])
async def post_catalog_signature(app_id: str) -> dict[str, Any]:
    """Whether the image this catalog app installs is signed by the maker its entry names (P2-4):
    {state, signed, digest, identity, reason}; state verified, not_signed, mismatch, unreadable (a
    signature part could not be read), unreachable, unavailable (this system cannot check) or
    no_signer. Asks the registry only when somebody asks."""
    _name_ok(app_id)
    from backend.services import catalog_signature
    from backend.services.app_catalog import get_catalog_app

    app = await asyncio.to_thread(get_catalog_app, app_id)
    if not app:
        raise HTTPException(status_code=404, detail=f"No catalog app '{app_id}'.")
    return await asyncio.to_thread(catalog_signature.check, app)


@router.post("/docker/catalog/{app_id}/precheck", dependencies=[MANAGE])
async def post_catalog_precheck(app_id: str, req: PrecheckIn | None = None) -> dict[str, Any]:
    """What would stop the install, before anything is pulled: {ok, problems: [{kind, text_key,
    params}]} with kind port_in_use, arch, disk, memory or name_taken."""
    _name_ok(app_id)
    from backend.services.catalog_precheck import precheck

    form = (req or PrecheckIn()).model_dump()
    try:
        return await asyncio.to_thread(precheck, app_id, form)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
