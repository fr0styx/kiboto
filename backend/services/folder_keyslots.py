"""An encrypted shared folder's key and the ways to open it ("slots").

Each folder has one random 32-byte key that never changes: changing a password only wraps the key
again, so no file is rewritten. Each slot holds that key sealed (AES-256-GCM) under a key stretched
from one secret: the folder's password, its recovery key, later a person's own password or a key
sealed to the machine's TPM. The stretching and its settings are stored per slot (Argon2id; scrypt
is read too), so stronger settings can come later without breaking older boxes.

The box is a small JSON text with a version, so it can sit in a file or a ZFS property. What each
slot seals is bound to the folder and the slot (associated data): a slot copied into another
folder's box, or a box given to another folder, opens nothing. A wrong secret and a tampered box
give the same answer, and no secret is ever logged.
"""

from __future__ import annotations

import base64
import json
import secrets
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

VERSION = 1
TOKEN = "kiboto-folderbox"
KEY_BYTES = 32
KINDS = ("password", "recovery", "person", "tpm")
MAX_SLOTS = 32
# Argon2id as OWASP suggests for a key that guards files: 64 MiB, 3 passes
ARGON2 = {"t": 3, "m": 65536, "p": 4}
# what a box may ask for: a box changed by someone else must not make Kiboto spend minutes or GBs
LIMITS = {"t": (1, 10), "m": (8, 1 << 20), "p": (1, 16), "log_n": (10, 20), "r": (1, 16)}


class WrongSecret(ValueError):
    """The password or key is wrong, or the box was changed: the same answer for both."""

    def __init__(self) -> None:
        super().__init__("That password or recovery key is wrong.")


class BadBox(ValueError):
    """Not a folder's key box, or one a newer Kiboto made."""


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _unb64(text: Any) -> bytes:
    try:
        return base64.b64decode(str(text), validate=True)
    except ValueError:
        raise BadBox("The folder's key box is damaged.") from None


def new_folder_key() -> bytes:
    return secrets.token_bytes(KEY_BYTES)


def new_recovery_key() -> str:
    """120 bits a person can copy by hand, written as the pools' and the machine's are."""
    from backend.machine_key import new_recovery_key as made

    return made()


def tidy_recovery_key(typed: str) -> str:
    """What was typed, as the key is written; "" when it cannot be a recovery key."""
    from backend.machine_key import tidy

    return tidy(typed)


def as_gocryptfs(folder_key: bytes) -> str:
    """The key as gocryptfs -masterkey takes it: eight groups of eight hex digits."""
    raw = folder_key.hex()
    return "-".join(raw[i : i + 8] for i in range(0, len(raw), 8))


def _in_limits(kdf: dict[str, Any]) -> dict[str, Any]:
    name = kdf.get("name")
    wanted = ("t", "m", "p") if name == "argon2id" else ("log_n", "r", "p") if name == "scrypt" else None
    if wanted is None:
        raise BadBox("The folder's key box uses a way of stretching passwords this Kiboto doesn't know.")
    for k in wanted:
        low, high = LIMITS[k]
        if type(kdf.get(k)) is not int or not low <= kdf[k] <= high:
            raise BadBox("The folder's key box asks for settings outside what Kiboto allows.")
    if len(_unb64(kdf.get("salt"))) < 16:
        raise BadBox("The folder's key box is damaged.")
    return kdf


def _stretch(secret: str, kdf: dict[str, Any]) -> bytes:
    salt = _unb64(kdf["salt"])
    data = secret.encode("utf-8")
    if kdf["name"] == "argon2id":
        from argon2.low_level import Type, hash_secret_raw

        return hash_secret_raw(data, salt, kdf["t"], kdf["m"], kdf["p"], KEY_BYTES, Type.ID)
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    return Scrypt(salt=salt, length=KEY_BYTES, n=1 << kdf["log_n"], r=kdf["r"], p=kdf["p"]).derive(data)


def _aad(folder_id: str, slot: dict[str, Any]) -> bytes:
    kdf = json.dumps(slot["kdf"], sort_keys=True, separators=(",", ":"))
    parts = (TOKEN, str(VERSION), folder_id, slot["id"], slot["kind"], slot.get("person", ""), kdf)
    return "\x1f".join(parts).encode("utf-8")


def _secret_of(kind: str, secret: str) -> str:
    """A recovery key counts as written, whatever spaces or small letters it was typed with."""
    return (tidy_recovery_key(secret) or secret) if kind == "recovery" else secret


def _seal(folder_id: str, folder_key: bytes, kind: str, secret: str, person: str, slot_id: str) -> dict[str, Any]:
    if kind not in KINDS:
        raise ValueError(f"unknown kind of slot: {kind}")
    if not secret:
        raise ValueError("a slot needs a secret")
    kdf = {"name": "argon2id", "salt": _b64(secrets.token_bytes(16)), **ARGON2}
    slot: dict[str, Any] = {"id": slot_id, "kind": kind, "person": person, "kdf": kdf}
    nonce = secrets.token_bytes(12)
    sealed = AESGCM(_stretch(_secret_of(kind, secret), kdf)).encrypt(nonce, folder_key, _aad(folder_id, slot))
    return {**slot, "nonce": _b64(nonce), "ct": _b64(sealed)}


def _parse(box: str) -> dict[str, Any]:
    try:
        data = json.loads(box)
    except (TypeError, ValueError):
        raise BadBox("That is not a folder's key box.") from None
    if not isinstance(data, dict) or data.get("token") != TOKEN:
        raise BadBox("That is not a folder's key box.")
    if data.get("v") != VERSION:
        raise BadBox("This folder's key box was made by a newer Kiboto: update Kiboto to open it.")
    slots = data.get("slots")
    if not isinstance(slots, list) or not slots or len(slots) > MAX_SLOTS:
        raise BadBox("The folder's key box is damaged.")
    for s in slots:
        if not isinstance(s, dict) or s.get("kind") not in KINDS or not isinstance(s.get("kdf"), dict):
            raise BadBox("The folder's key box is damaged.")
        if not isinstance(s.get("id"), str) or not isinstance(s.get("person", ""), str):
            raise BadBox("The folder's key box is damaged.")
        _in_limits(s["kdf"])
    return data


def _dump(slots: list[dict[str, Any]]) -> str:
    return json.dumps({"token": TOKEN, "v": VERSION, "slots": slots}, sort_keys=True, separators=(",", ":"))


def _key_check(folder_key: bytes) -> bytes:
    if not isinstance(folder_key, bytes) or len(folder_key) != KEY_BYTES:
        raise ValueError("a folder key is 32 bytes")
    return folder_key


def create(folder_id: str, folder_key: bytes, password: str, recovery_key: str) -> str:
    """A new box with two slots: the folder's password and its recovery key."""
    _key_check(folder_key)
    if not tidy_recovery_key(recovery_key):
        raise ValueError("that is not a recovery key")
    return _dump(
        [
            _seal(folder_id, folder_key, "password", password, "", "password"),
            _seal(folder_id, folder_key, "recovery", recovery_key, "", "recovery"),
        ]
    )


def create_password_only(owner_id: str, key: bytes, password: str) -> str:
    """A box with one slot, the password, and no recovery key: a locked notebook in Notes
    (notes_locked.py), whose notes are gone with its passphrase, as its owner was told."""
    return _dump([_seal(owner_id, _key_check(key), "password", password, "", "password")])


def _open_slot(folder_id: str, slot: dict[str, Any], secret: str) -> bytes | None:
    try:
        nonce, sealed = _unb64(slot.get("nonce")), _unb64(slot.get("ct"))
        key = AESGCM(_stretch(_secret_of(slot["kind"], secret), slot["kdf"])).decrypt(
            nonce, sealed, _aad(folder_id, slot)
        )
    except (InvalidTag, BadBox, ValueError):
        return None
    return key if len(key) == KEY_BYTES else None


def unwrap_slot(box: str, folder_id: str, secret: str) -> tuple[bytes, str]:
    """(the folder key, the id of the slot that opened it) for any slot's secret; WrongSecret
    otherwise. A TPM slot is opened by its own sealed secret like any other."""
    if not secret:
        raise WrongSecret()
    for slot in _parse(box)["slots"]:
        key = _open_slot(folder_id, slot, secret)
        if key is not None:
            return key, slot["id"]
    raise WrongSecret()


def unwrap(box: str, folder_id: str, secret: str) -> bytes:
    return unwrap_slot(box, folder_id, secret)[0]


def slots(box: str) -> list[dict[str, str]]:
    """What opens the folder, without anything secret: [{"id", "kind", "person", "kdf"}]."""
    return [
        {"id": s["id"], "kind": s["kind"], "person": s.get("person", ""), "kdf": s["kdf"]["name"]}
        for s in _parse(box)["slots"]
    ]


def _replace(box: str, folder_id: str, secret: str, slot: dict[str, Any]) -> str:
    key = unwrap(box, folder_id, secret)
    old = [s for s in _parse(box)["slots"] if s["id"] != slot["id"]]
    if len(old) >= MAX_SLOTS:
        raise ValueError("this folder has as many ways to open it as it may")
    return _dump([*old, _seal(folder_id, key, slot["kind"], slot["secret"], slot["person"], slot["id"])])


def _slot_id(kind: str, person: str) -> str:
    return f"person:{person.lower()}" if kind == "person" else kind


def add_slot(box: str, folder_id: str, secret: str, kind: str, new_secret: str, person: str = "") -> str:
    """Another way to open the folder, given one that opens it now. One slot per kind (one per
    person for "person"): adding one again replaces it."""
    if kind == "person" and not person:
        raise ValueError("a person's slot names the person")
    sid = _slot_id(kind, person)
    return _replace(box, folder_id, secret, {"id": sid, "kind": kind, "secret": new_secret, "person": person})


def change_password(box: str, folder_id: str, secret: str, new_password: str) -> str:
    """A new folder password, given the old one or the recovery key (or any slot's secret)."""
    return add_slot(box, folder_id, secret, "password", new_password)


def new_recovery(box: str, folder_id: str, secret: str) -> tuple[str, str]:
    """(the box with a new recovery slot, the new recovery key). The old key opens this box no more,
    but still opens copies of the old box (snapshots, backups): to shut those out too, the folder
    needs a new folder key (zfs change-key) and a new box."""
    key = new_recovery_key()
    return add_slot(box, folder_id, secret, "recovery", key), key


def remove_slot(box: str, folder_id: str, secret: str, slot_id: str) -> str:
    """Takes one way of opening away; the folder's password and its recovery key always stay."""
    if slot_id in ("password", "recovery"):
        raise ValueError("the folder's password and its recovery key always stay")
    unwrap(box, folder_id, secret)
    kept = [s for s in _parse(box)["slots"] if s["id"] != slot_id]
    if len(kept) == len(_parse(box)["slots"]):
        raise KeyError(slot_id)
    return _dump(kept)


def forget_people(box: str, people: list[str]) -> str:
    """The own slots of these people taken out, without a secret: it only ever takes ways in away
    (someone taken off the folder's list once its password was checked, or an account deleted).
    The folder's password and its recovery key always stay."""
    gone = {_slot_id("person", str(p)) for p in people if str(p)}
    data = _parse(box)
    kept = [s for s in data["slots"] if not (s["kind"] == "person" and s["id"] in gone)]
    return box if len(kept) == len(data["slots"]) else _dump(kept)


def drop_slot(box: str, slot_id: str) -> str:
    """The box without one way of opening, asked with no secret: only a slot that adds a way in
    (a TPM's, a person's) can go so, never the folder's password or its recovery key. The box as it
    was when it has no such slot."""
    if slot_id in ("password", "recovery"):
        raise ValueError("the folder's password and its recovery key always stay")
    slots = _parse(box)["slots"]
    kept = [s for s in slots if s["id"] != slot_id]
    return box if len(kept) == len(slots) else _dump(kept)


def has_slot(box: str, slot_id: str) -> bool:
    return any(s["id"] == slot_id for s in _parse(box)["slots"])


def read_box(path: str) -> str:
    """A box kept in a file (gocryptfs whole-share folders keep it beside their files)."""
    with open(path, encoding="utf-8") as f:
        return f.read(64 * 1024)


def write_box(path: str, box: str) -> None:
    """Written whole or not at all, readable by its owner only."""
    from backend.fsutil import atomic_write_text

    _parse(box)
    atomic_write_text(path, box, mode=0o600)
