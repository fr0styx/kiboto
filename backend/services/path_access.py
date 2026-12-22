"""Who may read or write which paths (SEC-10). Used by the file API, the AI index and VMs.

Lives in the service layer so services don't import the API (ARCH-2).
"""

import os
from typing import Any

from fastapi import HTTPException

import backend.config as config
from backend.auth import AuthenticatedPrincipal
from backend.fsutil import resolve_within


class _AllowedBrowseRootsProxy:
    """The browsable roots, read from config on every use (settings and tests can change them)."""

    def _get_list(self):
        roots = getattr(config, "ALLOWED_BROWSE_ROOTS", None)
        if roots is not None and not isinstance(roots, _AllowedBrowseRootsProxy):
            return list(roots)
        return ["/mnt/user", "/mnt/remotes"]

    def __iter__(self):
        return iter(self._get_list())

    def __getitem__(self, item):
        return self._get_list()[item]

    def __len__(self):
        return len(self._get_list())

    def __contains__(self, item):
        return item in self._get_list()

    def __bool__(self):
        return bool(self._get_list())

    def __repr__(self):
        return repr(self._get_list())


ALLOWED_BROWSE_ROOTS = _AllowedBrowseRootsProxy()


def _is_files_admin(principal: AuthenticatedPrincipal | None) -> bool:
    return bool(
        principal
        and (
            principal.has_scope("superadmin")
            or principal.has_scope("storage:admin")
            or principal.has_scope("shares:manage")
            or principal.has_scope("*")
        )
    )


def files_admin(principal: AuthenticatedPrincipal | None) -> bool:
    """Whether this account administers files: every folder opens to it (another person's private
    folder after the administrator's own password)."""
    return _is_files_admin(principal)


# guests read and change nothing, their own private folder included (STORAGE-22)
READ_ONLY_ROLES = ("guest",)


def token_folders(principal: Any) -> list[str]:
    """The folders an API token is limited to (COMP-06); empty when it isn't."""
    return list(getattr(principal, "folders", None) or [])


def within_token_folders(path: str, folders: list[str], allow_list: bool = False) -> bool:
    """Inside one of the folders; with allow_list, also a folder above one (to browse down to it)."""
    if not folders:
        return True
    norm = os.path.normpath(str(path or "")).replace("\\", "/")
    if not norm.startswith("/"):
        return False
    for f in folders:
        if norm == f or norm.startswith(f.rstrip("/") + "/"):
            return True
        if allow_list and (norm == "/" or f.startswith(norm.rstrip("/") + "/")):
            return True
    return False


def refuse_others_cloud(req_path: str, principal: AuthenticatedPrincipal) -> None:
    """A person's own cloud accounts (ADR 0021, F10) are theirs alone: not even an admin opens them."""
    from backend.services.remote_meta import others_personal

    raw = str(req_path or "").strip()
    if not raw or not os.path.isabs(raw):
        return
    from backend.services.remote_guard import is_remote

    # a local link may lead into one; a path in a remote is never resolved (a hung mount would hang)
    seen = [raw] if is_remote(raw) else [raw, os.path.realpath(raw)]
    if any(others_personal(p, principal.username or "") for p in seen):
        raise HTTPException(status_code=403, detail="This is another person's own cloud account.")


def check_user_path_access(
    req_path: str, principal: AuthenticatedPrincipal | None, write: bool = False, allow_list: bool = False
) -> None:
    """Non-admins only reach their home and shares granted to them (SEC-10); write needs write access.

    A folder above a granted share (the pool root, "homes") has level "list": it can be
    browsed to reach the share, but it is not readable. Only listing-type callers pass
    allow_list=True; anything that reads, copies, zips or shares content does not.
    An API token limited to folders (COMP-06) reaches nothing else, even an admin's.
    """
    _check_user_path_access(req_path, principal, write, allow_list)
    if write and principal:  # only once allowed: a change in a friend's shared folder names its person (ADR 0028 F6)
        from backend.services import fed_folders_who

        fed_folders_who.note(str(req_path or ""), principal.username or "")


def _check_user_path_access(
    req_path: str, principal: AuthenticatedPrincipal | None, write: bool, allow_list: bool
) -> None:
    if not principal:
        raise HTTPException(status_code=401, detail="Authentication required.")
    folders = token_folders(principal)
    if folders:
        raw = str(req_path or "").strip()
        paths = [raw] + ([os.path.realpath(raw)] if os.path.isabs(raw) else [])
        if not all(within_token_folders(p, folders, allow_list) for p in paths):
            raise HTTPException(status_code=403, detail="This API token is limited to other folders.")
    refuse_others_cloud(req_path, principal)
    _refuse_unlisted_encrypted(req_path, principal)
    if _is_files_admin(principal):
        _refuse_private_without_pass(req_path, principal)
        return
    if write and getattr(principal, "role_id", "") in READ_ONLY_ROLES:
        raise HTTPException(status_code=403, detail="Guests have read-only access, in their own folder too.")
    raw_path = str(req_path or "").strip()
    raw_norm = os.path.normpath(raw_path).replace("\\", "/")
    candidates = [raw_norm]
    # Only resolve symlinks for absolute paths: realpath() on a relative path
    # resolves against the server's working directory, not a browse root.
    if os.path.isabs(raw_path):
        candidates.append(os.path.normpath(os.path.realpath(raw_path)).replace("\\", "/"))
    for candidate_path in candidates:
        parts = [p for p in candidate_path.split("/") if p]
        if parts and parts[0] == "boot":
            raise HTTPException(status_code=403, detail="Access to /boot requires storage:admin privileges.")
        if "appdata" in parts:
            idx_app = parts.index("appdata")
            if idx_app == 0 or (idx_app > 0 and parts[0] == "mnt"):
                raise HTTPException(status_code=403, detail="Access to appdata requires storage:admin privileges.")
        if "homes" in parts:
            idx_homes = parts.index("homes")
            if idx_homes + 1 < len(parts):
                target_user = parts[idx_homes + 1].lower()
                current_user = (principal.username or "").lower()
                if target_user != current_user:
                    raise HTTPException(status_code=403, detail="Access denied to another user home folder.")

    if not raw_path:
        if write:
            raise HTTPException(status_code=403, detail="Choose a folder you can write to.")
        return  # default root listing; entries are filtered by share access
    real = os.path.realpath(raw_path) if os.path.isabs(raw_path) else resolve_within(raw_path, ALLOWED_BROWSE_ROOTS)
    if not real:
        return  # _contained() answers 403/404 for paths outside the roots
    from backend.services.share_access import level_for

    level = level_for(principal.username or "", real)
    if level == "none" or (level == "list" and not allow_list):
        raise HTTPException(status_code=403, detail="You don't have access to this folder.")
    if write and level != "write":
        raise HTTPException(status_code=403, detail="You have read-only access to this folder.")


def _refuse_unlisted_encrypted(req_path: str, principal: AuthenticatedPrincipal) -> None:
    """An open encrypted folder is browsed only by the people on its list, administrators too."""
    from backend.services.encrypted_access import refuse_unlisted

    raw = str(req_path or "").strip()
    path = raw if os.path.isabs(raw) else (resolve_within(raw, ALLOWED_BROWSE_ROOTS) if raw else "")
    refuse_unlisted(principal, path or "")


def _refuse_private_without_pass(req_path: str, principal: AuthenticatedPrincipal) -> None:
    """Another person's private folder opens to an administrator only after their own password, for
    a while per session (FM-25a, services/private_pass)."""
    from backend.services import private_pass

    raw = str(req_path or "").strip()
    path = raw if os.path.isabs(raw) else (resolve_within(raw, ALLOWED_BROWSE_ROOTS) if raw else "")
    owner = private_pass.shut_to(path or "", principal)
    if owner:
        raise private_pass.refusal(owner, raw, principal)


def refuse_private_inside(req_path: str, principal: AuthenticatedPrincipal) -> None:
    """Zipping, copying, moving or archiving a folder that holds the private folders (the homes
    folder, the pool above it, a snapshot of them) asks for each other person's folder first, as if
    it were inside it (FM-1). Listing it stays open; only the names show."""
    from backend.services import private_pass

    raw = str(req_path or "").strip()
    path = raw if os.path.isabs(raw) else (resolve_within(raw, ALLOWED_BROWSE_ROOTS) if raw else "")
    owner = private_pass.shut_inside(path or "", principal)
    if owner:
        raise private_pass.refusal(owner, raw, principal)


def refuse_encrypted_mount(path: str) -> None:
    """An open encrypted folder is locked or taken off in Shares, never deleted, renamed or moved:
    its readable files would go to a Recycle Bin outside the encryption (NREL-2)."""
    from backend.fsutil import is_encrypted_mount

    if path and is_encrypted_mount(os.path.realpath(path)):
        raise HTTPException(
            status_code=400,
            detail="This is an encrypted folder. Lock it or take it off in Shares -> Encrypted folders instead.",
        )


# Unraid's system shares; Kiboto's own installs keep the same names at a pool's top
SYSTEM_FOLDERS = ("appdata", "system", "domains", "isos")


def refuse_system_folder(path: str) -> None:
    """Files never deletes, renames or moves a mounted drive, pool or remote (its folder in /mnt),
    the system's folders at a pool's top (appdata, system, domains and isos: every app's
    settings, Docker's disk, the virtual machines' disks), a folder that holds Kiboto's own data,
    or the homes folder. Renaming appdata stopped every app and Kiboto itself at once. What is
    inside them, and copying from them, stay as they were."""
    if not path:
        return
    from backend.fsutil import protected_dirs

    real = os.path.realpath(path).rstrip(os.sep) or os.sep
    parts = real.split(os.sep)
    top = len(parts) == 4 and parts[1] == "mnt" and parts[3].lower() in SYSTEM_FOLDERS
    holds_ours = any(d == real or d.startswith(real + os.sep) for d in protected_dirs())
    from backend.fsutil import ENCRYPTED_HIDDEN_NAMES
    from backend.services.private_pass import holds_homes

    # the files of encrypted folders inside it: moved or deleted, nobody could open those again
    if any(os.path.isdir(os.path.join(real, n)) for n in ENCRYPTED_HIDDEN_NAMES):
        raise HTTPException(
            status_code=403,
            detail="This folder holds the files of encrypted folders, so it is not deleted, renamed or moved here.",
        )
    # the homes folder, or one above it: everyone's private folders would go along (FM-1)
    if top or holds_ours or holds_homes(path) or os.path.ismount(real):
        raise HTTPException(
            status_code=403,
            detail="This is one of the system's own folders, or a drive. It can't be deleted, renamed or moved here.",
        )


def without_folders(principal: Any) -> Any:
    """The same principal without its folder limit, to apply the other rules on their own."""
    return AuthenticatedPrincipal({**getattr(principal, "raw_data", {}), "folders": []})


def who_key(principal: Any) -> tuple:
    """Everything about a request's principal that what it may read depends on, for a view kept
    for that principal alone (A11-PERF): the whole sign-in it came with (account, role, scopes, a
    token and its folders, tickets, sign-in hours...), the folders Kib was told to skip, and which
    of other people's private folders its session opened, as of now (FM-25a)."""
    import json

    from backend.services import private_pass

    raw = getattr(principal, "raw_data", None)
    return (
        str(getattr(principal, "username", "") or "").lower(),
        str(getattr(principal, "role_id", "") or ""),
        tuple(sorted(str(x) for x in (getattr(principal, "scopes", None) or ()))),
        tuple(getattr(principal, "folders", None) or ()),
        tuple(getattr(principal, "kib_skip", None) or ()),
        json.dumps(raw, sort_keys=True, default=repr) if isinstance(raw, dict) else repr(principal),
        private_pass.from_request(principal),
        tuple(sorted(private_pass.open_owners(principal))),
    )


def indexed_path_checker(principal: AuthenticatedPrincipal | None, write: bool = False) -> Any:
    """Read access (with write, write access) for file paths taken from the AI index, without
    touching the disks.

    Same rules as check_user_path_access, applied to the stored canonical path, with the
    user's share grants loaded once. Returns a function path -> bool (cached per path).
    """
    if not principal:
        return lambda _path: False
    folders = token_folders(principal)
    if folders:
        inner = indexed_path_checker(without_folders(principal), write)
        return lambda path: within_token_folders(path, folders) and inner(path)
    if _is_files_admin(principal):
        from backend.services import private_pass

        # another person's private folder stays out until its password was given (FM-25a)
        return lambda path: not private_pass.shut_to(path, principal, resolve=False)
    if write and getattr(principal, "role_id", "") in READ_ONLY_ROLES:
        return lambda _path: False
    from backend import places
    from backend.services.share_access import file_level, grants_for

    username = (principal.username or "").lower()
    grants = grants_for(username) if username else []
    homes = places.homes_roots(resolve=False)  # once, and without touching a disk
    cache: dict[str, bool] = {}
    levels = ("write",) if write else ("read", "write")

    def level_of(name: str, path: str, held: list[tuple[str, str]]) -> str:
        return file_level(name, path, held, homes)

    def readable(path: str) -> bool:
        ok = cache.get(path)
        if ok is None:
            ok = cache[path] = _indexed_readable(path, username, grants, level_of, levels)
        return ok

    return readable


def _indexed_readable(
    path: str,
    username: str,
    grants: list[tuple[str, str]],
    file_level: Any,
    levels: tuple[str, ...] = ("read", "write"),
) -> bool:
    norm = os.path.normpath(str(path or "")).replace("\\", "/")
    if not username or not norm.startswith("/"):
        return False
    parts = [p for p in norm.split("/") if p]
    if parts and parts[0] == "boot":
        return False
    if "appdata" in parts:
        idx_app = parts.index("appdata")
        if idx_app == 0 or parts[0] == "mnt":
            return False
    if "homes" in parts:
        idx_homes = parts.index("homes")
        if idx_homes + 1 < len(parts) and parts[idx_homes + 1].lower() != username:
            return False
    return file_level(username, norm, grants) in levels


def user_can_access_path(req_path: str, principal: AuthenticatedPrincipal | None, allow_list: bool = False) -> bool:
    try:
        check_user_path_access(req_path, principal, allow_list=allow_list)
        return True
    except HTTPException:
        return False
