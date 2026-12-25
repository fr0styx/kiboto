"""Native Contacts REST API (Wave 1: Contacts app).

Thin JSON interface over `contacts_store.py` (CardDAV SQLite store on the system disk, zero
storage-pool/HDD wakes) and `contacts_app.py` (lossless vCard 3.0/4.0 parsing, duplicate
merging, 30-day Recently Deleted, .vcf import/export, and upcoming birthdays).

Privacy invariants:
- Real signed-in person sessions only (`refuse_unless_person`).
- Guests are refused (403).
- Personal book (`contacts`) is strictly private per user — even admins cannot read others'.
- Shared `household` book: adults/admins read & write; kids read-only (403 on writes/deleted).
- Never logs contact names, emails, phones, addresses, or notes.
"""

from __future__ import annotations

import asyncio
import hashlib
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from backend.auth import (
    AuthenticatedPrincipal,
    get_current_principal,
    refuse_unless_person,
    require_scope,
)
from backend.errors import ApiError
from backend.services import calendar_store as cs
from backend.services import contact_face_photo, vcard
from backend.services import contacts_app as svc
from backend.services import contacts_store as ct

router = APIRouter(prefix="/contacts", tags=["Contacts"])

WRITE = Depends(require_scope("system:config", "shares:user_write"))

BookName = Literal["contacts", "household"]


class TypedValue(BaseModel):
    value: str = Field(default="", max_length=512)
    type: str = Field(default="home", max_length=32)


class AddressItem(BaseModel):
    street: str = Field(default="", max_length=256)
    city: str = Field(default="", max_length=128)
    region: str = Field(default="", max_length=128)
    postal: str = Field(default="", max_length=64)
    country: str = Field(default="", max_length=128)
    type: str = Field(default="home", max_length=32)


class ContactWrite(BaseModel):
    fn: str = Field(default="", max_length=256)
    first_name: str = Field(default="", max_length=128)
    last_name: str = Field(default="", max_length=128)
    nickname: str = Field(default="", max_length=128)
    org: str = Field(default="", max_length=256)
    title: str = Field(default="", max_length=256)
    emails: list[TypedValue] = Field(default_factory=list, max_length=20)
    phones: list[TypedValue] = Field(default_factory=list, max_length=20)
    addresses: list[AddressItem] = Field(default_factory=list, max_length=10)
    urls: list[TypedValue] = Field(default_factory=list, max_length=10)
    birthday: str = Field(default="", max_length=32)
    notes: str = Field(default="", max_length=8192)
    groups: list[str] = Field(default_factory=list, max_length=30)
    if_match: str = Field(default="", max_length=128)
    photo_action: Literal["keep", "set", "remove"] = "keep"
    photo_data_url: str = Field(default="", max_length=720_000)
    # a person in Photos' People to link to: their id, 0 to take the link out, None to leave it
    photos_person: int | None = Field(default=None, ge=0, lt=2**31)


class MergeRequest(BaseModel):
    primary_name: str = Field(..., min_length=1, max_length=180)
    secondary_name: str = Field(..., min_length=1, max_length=180)


class ImportVcfRequest(BaseModel):
    vcf: str = Field(..., min_length=1, max_length=svc.MAX_IMPORT_BYTES)


class ImportCsvRequest(BaseModel):
    csv: str = Field(..., min_length=1, max_length=svc.MAX_IMPORT_BYTES)
    day_first: bool = False


class ImportContactFileRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)
    day_first: bool = False


class BulkContactItem(BaseModel):
    book: BookName
    name: str = Field(..., min_length=1, max_length=255)


class BulkActionRequest(BaseModel):
    action: Literal["delete", "add_group", "remove_group", "copy_to_book", "move_to_book"]
    items: list[BulkContactItem] = Field(..., min_length=1, max_length=200)
    group: str = Field(default="", max_length=64)
    target_book: BookName | None = None


class ExportSelectedRequest(BaseModel):
    items: list[BulkContactItem] = Field(..., min_length=1, max_length=200)


class FavoriteRequest(BaseModel):
    favorite: bool


class GroupRenameRequest(BaseModel):
    old_name: str = Field(..., min_length=1, max_length=64)
    new_name: str = Field(..., min_length=1, max_length=64)
    book: BookName | None = None


class GroupDeleteRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    book: BookName | None = None


def _who_or_403(principal: AuthenticatedPrincipal) -> cs.Who:
    refuse_unless_person(principal)
    who = cs.who_of(principal)
    if not who.uid or who.kind == "guest":
        raise HTTPException(status_code=403, detail="Guests do not have access to Contacts.")
    return who


def _map_refused(exc: ct.Refused) -> HTTPException | ApiError:
    if exc.status == 412:
        return ApiError(
            409,
            "This contact was changed on another device since you opened it. Reload and try again.",
            "contact_conflict",
        )
    if exc.status == 409:
        return ApiError(409, "A contact with the same ID already exists.", "contact_exists")
    if exc.status == 507:
        return ApiError(507, exc.said[1] or ct.FULL, "contacts_quota_exceeded")
    if exc.status == 413:
        return ApiError(413, "Import file is too large (maximum 10 MB).", "import_too_large")
    if exc.status == 403:
        return HTTPException(status_code=403, detail=exc.said[1] or "You cannot edit this address book.")
    if exc.status == 404:
        return HTTPException(status_code=404, detail="Contact not found.")
    return HTTPException(status_code=400, detail=exc.said[1] or "Invalid contact data.")


def _overview_sync(
    who: cs.Who,
    book: str | None,
    q: str,
    group: str,
    *,
    bday_days: int = 60,
    username: str = "",
    include_photos: bool = False,
) -> dict[str, Any]:
    all_contacts = svc.list_contacts(who, include_photos=include_photos)
    editable_by_book = {b: ct.can_change(who, b) for b in ct.BOOKS}
    counts = {ct.MINE: 0, ct.HOUSEHOLD: 0}
    group_counts: dict[str, int] = {}
    group_editable_counts: dict[str, int] = {}
    for c in all_contacts:
        bk = c["book"]
        counts[bk] = counts.get(bk, 0) + 1
        can_edit_card = editable_by_book.get(bk, False)
        for g in c["groups"]:
            group_counts[g] = group_counts.get(g, 0) + 1
            if can_edit_card:
                group_editable_counts[g] = group_editable_counts.get(g, 0) + 1

    books_out: list[dict[str, Any]] = []
    for b in ct.BOOKS:
        can_edit = editable_by_book[b]
        del_count = 0
        if can_edit:
            try:
                del_count = len(ct.deleted_items(who, b))
            except ct.Refused:
                del_count = 0
        books_out.append(
            {
                "id": b,
                "count": counts.get(b, 0),
                "can_edit": can_edit,
                "deleted_count": del_count,
            }
        )

    filtered = (
        svc.filter_contacts(all_contacts, book=book, query=q, group=group) if (book or q or group) else all_contacts
    )
    cal_store = cs.load()
    groups_sorted = [
        {"name": name, "count": cnt, "editable_count": group_editable_counts.get(name, 0)}
        for name, cnt in sorted(group_counts.items(), key=lambda kv: kv[0].lower())
    ]
    return {
        "books": books_out,
        "contacts": filtered,
        "groups": groups_sorted,
        "upcoming_birthdays": svc.upcoming_birthdays(who, days=bday_days, contacts=all_contacts),
        "carddav_enabled": ct.contacts_on(cal_store),
        "carddav_url": f"/dav/addressbooks/{who.uid}/",
        "carddav_user": username,
        "me": {"kind": who.kind, "admin": who.admin},
        "photo_people": contact_face_photo.enabled(),  # "Use a photo from Photos": people grouping is on
    }


@router.get("/overview")
async def get_contacts_overview(
    book: Annotated[str | None, Query()] = None,
    q: Annotated[str, Query(max_length=200)] = "",
    group: Annotated[str, Query(max_length=100)] = "",
    bday_days: Annotated[int, Query(ge=7, le=366)] = 60,
    include_photos: Annotated[bool, Query()] = False,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Returns address books, filtered contacts, groups, upcoming birthdays, and CardDAV sync status.
    Inline base64 `photo_data_url` is omitted by default (use `photo_url` or `?include_photos=1`)."""
    who = _who_or_403(principal)
    if book and book not in ct.BOOKS:
        raise HTTPException(status_code=400, detail="Unknown address book.")
    return await asyncio.to_thread(
        _overview_sync,
        who,
        book,
        q,
        group,
        bday_days=bday_days,
        username=principal.username,
        include_photos=include_photos,
    )


# ---------- a contact photo from a face in Photos' People ----------


class FacePhotoRequest(BaseModel):
    file_id: int = Field(..., ge=1)


@router.get("/photo-people")
async def get_photo_people(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """The people in Photos' People this person may open photos of ("Use a photo from Photos"): none
    while people grouping is off, none they or the household hid."""
    _who_or_403(principal)
    return await asyncio.to_thread(contact_face_photo.people, principal)


@router.get("/photo-people/{person_id}")
async def get_photo_person_faces(
    person_id: int, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """One person's faces to pick a contact photo from: {file_id, box}, in photos this person may open."""
    _who_or_403(principal)
    return {"faces": await asyncio.to_thread(contact_face_photo.faces, person_id, principal)}


@router.post("/photo-people/{person_id}/photo", dependencies=[WRITE])
async def make_face_photo(
    person_id: int, req: FacePhotoRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """A square contact photo cut around the person's face in one photo (from the small picture Kib's
    index keeps: no drive is woken), as a data: URL to save as the contact's photo. Changes nothing."""
    _who_or_403(principal)
    try:
        url = await asyncio.to_thread(contact_face_photo.photo, person_id, req.file_id, principal)
    except contact_face_photo.NotOffered as exc:
        raise ApiError(404, "That face can't be used here.", "face_not_offered") from exc
    except (OSError, ValueError) as exc:
        raise ApiError(422, "That photo's picture could not be read.", "face_photo_unreadable") from exc
    return {"photo_data_url": url}


@router.post("/bulk", dependencies=[WRITE])
async def bulk_contacts_action(
    req: BulkActionRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Runs a bulk action (delete, add_group, remove_group, copy_to_book, move_to_book) across selected contacts."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return svc.bulk_action(
                who,
                req.action,
                [it.model_dump() for it in req.items],
                group=req.group,
                target_book=req.target_book,
            )
        except ct.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/export-selected", response_model=None)
async def export_selected_contacts(
    req: ExportSelectedRequest,
    raw: Annotated[bool, Query()] = False,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any] | PlainTextResponse:
    """Exports full raw vCards for the selected contacts in caller-authorized address books."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return svc.export_selected_vcf(who, [it.model_dump() for it in req.items])
        except ct.Refused as exc:
            raise _map_refused(exc) from exc

    res = await asyncio.to_thread(_run)
    if raw:
        fname = str(res.get("filename") or "selected-contacts.vcf").replace('"', "")
        return PlainTextResponse(
            content=str(res.get("vcf") or ""),
            media_type="text/vcard; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{fname}"',
                "X-Content-Type-Options": "nosniff",
            },
        )
    return res


@router.post("/groups/rename", dependencies=[WRITE])
async def rename_contact_group(
    req: GroupRenameRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Renames a group across editable address books, losslessly updating CATEGORIES."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return svc.rename_group(who, req.old_name, req.new_name, book=req.book)
        except ct.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/groups/delete", dependencies=[WRITE])
async def delete_contact_group(
    req: GroupDeleteRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Removes a group from contacts across editable address books, losslessly updating CATEGORIES."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return svc.delete_group(who, req.name, book=req.book)
        except ct.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/{book}", status_code=201, dependencies=[WRITE])
async def create_contact(
    book: BookName,
    req: ContactWrite,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Creates a new contact in My Contacts (`contacts`) or shared `household` book."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            uid, vcf_text = svc.build_vcard_text(req.model_dump())
            name = f"{uid}.vcf"
            saved = ct.put(who, book, name, vcf_text.encode("utf-8"), if_none_match="*")
            return {"contact": svc.parse_contact_card({"name": name, "etag": saved.etag, "text": vcf_text}, book)}
        except ct.Refused as exc:
            raise _map_refused(exc) from exc
        except vcard.VCardError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return await asyncio.to_thread(_run)


@router.get("/{book}/deleted")
async def list_deleted_contacts(
    book: BookName,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Lists 30-day Recently Deleted contacts for an editable address book."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            rows = ct.deleted_items(who, book)
        except ct.Refused as exc:
            raise _map_refused(exc) from exc
        items: list[dict[str, Any]] = []
        for row in rows:
            fn = ""
            email = ""
            try:
                parsed = svc.parse_contact_card({"name": row["name"], "etag": "", "text": row["text"]}, book)
                fn = parsed["fn"]
                email = parsed["emails"][0]["value"] if parsed["emails"] else ""
            except vcard.VCardError:
                fn = str(row["name"])
            items.append(
                {
                    "id": int(row["id"]),
                    "book": book,
                    "name": str(row["name"]),
                    "fn": fn or str(row["name"]),
                    "email": email,
                    "deleted_at": float(row["at"]),
                }
            )
        return {"items": items}

    return await asyncio.to_thread(_run)


@router.post("/{book}/deleted/{deleted_id}/restore", dependencies=[WRITE])
async def restore_deleted_contact(
    book: BookName,
    deleted_id: int,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, str]:
    """Restores a contact from Recently Deleted back into the active address book."""
    who = _who_or_403(principal)

    def _run() -> dict[str, str]:
        try:
            ct.restore_deleted(who, book, deleted_id)
            return {"status": "ok"}
        except ct.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.delete("/{book}/deleted/{deleted_id}", dependencies=[WRITE])
async def purge_one_deleted_contact(
    book: BookName,
    deleted_id: int,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Permanently deletes one contact from Recently Deleted."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            removed = ct.purge_deleted(who, book, deleted_id)
            return {"status": "ok", "removed": removed}
        except ct.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.delete("/{book}/deleted", dependencies=[WRITE])
async def empty_deleted_contacts(
    book: BookName,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Permanently empties Recently Deleted for `book`."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            removed = ct.purge_deleted(who, book, None)
            return {"status": "ok", "removed": removed}
        except ct.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.get("/{book}/duplicates")
async def get_duplicate_contacts(
    book: BookName,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Returns likely duplicate contact clusters in `book` for safe review and merging."""
    who = _who_or_403(principal)
    clusters = await asyncio.to_thread(svc.find_duplicates, who, book)
    return {"clusters": clusters}


@router.post("/{book}/merge", dependencies=[WRITE])
async def merge_duplicate_contacts(
    book: BookName,
    req: MergeRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Merges `secondary_name` into `primary_name` and moves secondary to Recently Deleted."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            merged = svc.merge_contacts(who, book, req.primary_name, req.secondary_name)
            return {"contact": merged}
        except ct.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.get("/{book}/export.vcf", response_class=PlainTextResponse)
async def export_contacts_vcf(
    book: BookName,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> PlainTextResponse:
    """Exports all contacts in `book` as a standard `.vcf` vCard file."""
    who = _who_or_403(principal)

    def _run() -> str:
        try:
            return svc.export_vcf(who, book)
        except ct.Refused as exc:
            raise _map_refused(exc) from exc

    content = await asyncio.to_thread(_run)
    filename = "household-contacts.vcf" if book == ct.HOUSEHOLD else "my-contacts.vcf"
    return PlainTextResponse(
        content=content,
        media_type="text/vcard; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/{book}/import", dependencies=[WRITE])
async def import_contacts_vcf(
    book: BookName,
    req: ImportVcfRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Imports one or more vCards from `.vcf` text into `book`."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return svc.import_vcf(who, book, req.vcf)
        except ct.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.get("/{book}/export.csv", response_class=PlainTextResponse)
async def export_contacts_csv(
    book: BookName,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> PlainTextResponse:
    """Exports all contacts in `book` as a UTF-8 `.csv` file with formula-injection protection."""
    who = _who_or_403(principal)

    def _run() -> str:
        try:
            return svc.export_csv(who, book)
        except ct.Refused as exc:
            raise _map_refused(exc) from exc

    content = await asyncio.to_thread(_run)
    filename = "household-contacts.csv" if book == ct.HOUSEHOLD else "my-contacts.csv"
    return PlainTextResponse(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/{book}/import-csv", dependencies=[WRITE])
async def import_contacts_csv(
    book: BookName,
    req: ImportCsvRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Imports contacts from Google Contacts, Outlook, or Generic `.csv` text into `book`."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return svc.import_csv(who, book, req.csv, day_first=req.day_first)
        except ct.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/{book}/import-file", dependencies=[WRITE])
async def import_contacts_from_file(
    book: BookName,
    req: ImportContactFileRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Imports contacts from an existing readable `.vcf` or `.csv` file on the NAS."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        import os

        from backend.config import ALLOWED_BROWSE_ROOTS
        from backend.fsutil import no_link_below, resolve_within
        from backend.services.path_access import check_user_path_access

        if os.path.islink(req.path):
            raise HTTPException(status_code=400, detail="Symbolic links are not allowed.")
        resolved = resolve_within(req.path, ALLOWED_BROWSE_ROOTS)
        if not resolved:
            raise HTTPException(status_code=403, detail="Path is outside allowed folders.")
        matched_root = next((r for r in ALLOWED_BROWSE_ROOTS if resolve_within(req.path, [r]) == resolved), None)
        if not matched_root or not no_link_below(matched_root, req.path):
            raise HTTPException(status_code=400, detail="Symbolic links are not allowed.")
        check_user_path_access(resolved, principal, write=False)
        if not os.path.isfile(resolved):
            raise HTTPException(status_code=404, detail="File not found.")
        try:
            if os.path.getsize(resolved) > svc.MAX_IMPORT_BYTES:
                raise HTTPException(status_code=413, detail="Import file is too large.")
            with open(resolved, "rb") as fh:
                raw_bytes = fh.read(svc.MAX_IMPORT_BYTES + 1)
        except OSError as exc:
            raise HTTPException(status_code=404, detail="File could not be read.") from exc
        if len(raw_bytes) > svc.MAX_IMPORT_BYTES:
            raise HTTPException(status_code=413, detail="Import file is too large.")
        text = raw_bytes.decode("utf-8", errors="replace")
        is_csv = resolved.lower().endswith(".csv")
        try:
            if is_csv:
                return svc.import_csv(who, book, text, day_first=req.day_first)
            return svc.import_vcf(who, book, text)
        except ct.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.get("/{book}/{name}/photo", response_model=None)
async def get_contact_photo(
    book: str,
    name: str,
    s: Annotated[int, Query(ge=32, le=512)] = 96,
    v: Annotated[str | None, Query(max_length=64)] = None,
    if_none_match: Annotated[str | None, Header()] = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """Serves a contact's embedded photo as resized binary WebP (96 or 256 px) with ETag/304 caching."""
    who = _who_or_403(principal)
    bucket = 96 if s <= 96 else 256

    def _run() -> Response:
        try:
            found = svc.get_contact_photo(who, book, name)
        except ct.Refused as exc:
            raise _map_refused(exc) from exc
        except vcard.VCardError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not found:
            raise HTTPException(status_code=404, detail="Contact photo not found.")
        raw, mime_type, ver = found
        etag = f'"{hashlib.blake2b(f"{ver}:{bucket}".encode(), digest_size=12).hexdigest()}"'
        cache = "private, max-age=31536000, immutable" if (v and v == ver) else "private, max-age=86400"
        headers = {"ETag": etag, "Cache-Control": cache, "X-Content-Type-Options": "nosniff"}
        if if_none_match and etag in if_none_match:
            return Response(status_code=304, headers=headers)
        out_bytes, out_mime = svc.render_contact_photo(raw, mime_type, bucket)
        return Response(content=out_bytes, media_type=out_mime, headers=headers)

    return await asyncio.to_thread(_run)


@router.put("/{book}/{name}/favorite")
async def set_contact_favorite(
    book: BookName,
    name: str,
    req: FavoriteRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Toggles a per-user favorite star on any readable contact (including read-only Household for kids)."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            clean_name = svc.safe_card_name(name)
            saved = ct.set_favorite(who, book, clean_name, req.favorite)
            return {"book": book, "name": clean_name, "favorite": saved}
        except ct.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.put("/{book}/{name}", dependencies=[WRITE])
async def update_contact(
    book: BookName,
    name: str,
    req: ContactWrite,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Updates an existing contact while preserving unknown phone/CardDAV vCard properties."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            clean_name = svc.safe_card_name(name)
            key = ct.key_of(who, book)
            if key is None:
                raise ct.Refused(404)
            if not ct.can_change(who, book):
                raise ct.Refused(403, "need-privileges")
            existing = ct.card(key, clean_name)
            if not existing:
                raise ct.Refused(404)
            _uid, vcf_text = svc.build_vcard_text(req.model_dump(), existing_text=str(existing["text"]))
            saved = ct.put(who, book, clean_name, vcf_text.encode("utf-8"), if_match=req.if_match or "")
            return {
                "contact": svc.parse_contact_card(
                    {"name": clean_name, "etag": saved.etag, "text": vcf_text},
                    book,
                    favorite=ct.is_favorite(who, book, clean_name),
                )
            }
        except ct.Refused as exc:
            raise _map_refused(exc) from exc
        except vcard.VCardError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return await asyncio.to_thread(_run)


@router.delete("/{book}/{name}", dependencies=[WRITE])
async def delete_contact(
    book: BookName,
    name: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, str]:
    """Soft-deletes a contact into 30-day Recently Deleted."""
    who = _who_or_403(principal)

    def _run() -> dict[str, str]:
        try:
            clean_name = svc.safe_card_name(name)
            ct.delete(who, book, clean_name)
            return {"status": "ok"}
        except ct.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)
