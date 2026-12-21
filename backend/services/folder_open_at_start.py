"""At start, as root (kiboto-pools.service, after the pools): every encrypted shared folder whose key is
sealed to this machine's TPM (folder_seal) opened, before the file servers start.

What each sealed secret opens is root's own record beside it, checked again as the host door checks
every opening: a ZFS folder by its pool and its name (folder_zfs.unlock_here), a gocryptfs one by its
shape on disk (encrypted_shares.open_sealed_here). A gocryptfs folder opened here stays open while
Kiboto's root service restarts for an update: it belongs to this step, which no update restarts. One
that does not open stays locked, says why, and the others still open. The secret is never printed."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from backend.services import folder_seal

Run = Callable[..., tuple[int, str, str]]


def open_one(folder_id: str, about: dict[str, Any], do: Run | None = None) -> None:
    engine = about.get("engine")
    if engine not in ("zfs", "gocryptfs"):
        raise ValueError("a kind of folder Kiboto does not know")
    secret = folder_seal.unseal_secret(folder_id, do)
    if engine == "zfs":
        from backend.services import folder_zfs

        folder_zfs.unlock_here(str(about.get("pool") or ""), str(about.get("name") or ""), secret)
    else:
        from backend.services import encrypted_shares

        encrypted_shares.open_sealed_here(str(about.get("path") or ""), folder_id, secret)


def open_all(do: Run | None = None) -> dict[str, str]:
    """{folder id: "" when it is open now, else why not}. Nothing when no folder is sealed."""
    from backend.services.encrypted_shares import EncryptedShareError

    done: dict[str, str] = {}
    for fid, about in folder_seal.sealed():
        try:
            open_one(fid, about, do)
            done[fid] = ""
        except (OSError, ValueError, RuntimeError, LookupError, EncryptedShareError) as e:
            done[fid] = str(e)[:200] or e.__class__.__name__
    return done
