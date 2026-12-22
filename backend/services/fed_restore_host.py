"""Friends' Kiboto F5 (ADR 0028, decision 3): restoring a friend's backup kept here onto their new box
(the box that gives space).

- **The code's proof**: a friend's box that made its friend backup code sends, over the sealed link, the
  lookup id and the restore proof key the code gives for this box (`fbk.code`); both are kept with the
  space given (the key sealed). This box never sees the code and never reads the backup.
- **A restore invite** (*Make a restore invite*, a superadmin with their password): an invite like any
  other (fed_pairing: works once, 24 hours, check numbers read on a call), bound to that friend's space.
  The friend's new box takes it with their code.
- **The claim** (`fbk.claim`, from the new box once both owners confirmed the check numbers): it proves the
  code with an HMAC over the pairing's transcript, keyed by the proof key. When it fits, the space now
  belongs to the new box (fed_backup.move: the same account, folder and server, a lock or an end of the old
  box's lifted), the new box may keep backups here, the old box key is blocked, and the new box gets the
  account's place and sign-in, sealed, as `fbk.open` gives them. Five wrong tries end the restore pairing's
  right to claim; it stays a plain friend until its owner unpairs it."""

from __future__ import annotations

import base64
import hmac
import re
import time
from typing import Any

from backend import secret_box
from backend.services import fed_backup, fed_backup_server, fed_code, fed_pairing, peer_link
from backend.services.peer_link import LinkError

CLAIM_TRIES = 5
CLAIM_SECS = 86400  # a restore pairing claims within a day of being made
_FIND = re.compile(r"^[a-f0-9]{32}$")
_MAC = re.compile(r"^[a-f0-9]{64}$")

NO_CODE = "{box} has not set up a friend backup code here, so it can't be restored with one."


def _op_code(peer: str, args: dict[str, Any], _link: dict[str, Any]) -> dict[str, Any]:
    """A friend's box made (or replaced) its friend backup code: the lookup id and proof key for its space here."""
    rec = fed_backup.given(peer)
    if rec is None or rec.get("deleted"):
        return {"error": fed_backup.NOT_GIVEN.format(box=peer_link.my_name()), "reason": "not_given"}
    find = str(args.get("find") or "")
    try:
        proof = base64.b64decode(str(args.get("proof") or ""), validate=True)
    except ValueError:
        proof = b""
    if not _FIND.match(find) or len(proof) != 32:
        return {"error": "That is not a friend backup code's proof.", "reason": "bad_code"}
    sealed = secret_box.seal(base64.b64encode(proof).decode())
    fed_backup.set_fields(peer, code_find=find, code_proof=sealed, code_at=time.time())
    peer_link.audit("federation.code_kept", f"{rec.get('name')}: a friend backup code", "")
    return {"ok": True}


def restore_invite(peer: str, actor: str = "") -> dict[str, Any]:
    """An invite for the new box of the friend whose space this is (it lost its box): the text to send
    privately, its id and expiry. LinkError "no_code" when that box never set a friend backup code up here."""
    rec = fed_backup.given(peer)
    if rec is None or rec.get("deleted"):
        raise LinkError("not_given", "No space is given to that box here.")
    if not rec.get("code_find"):
        raise LinkError("no_code", NO_CODE.format(box=rec.get("name") or "That box"))
    made = fed_pairing.make_invite(actor, "", keep={"restore_for": peer})
    peer_link.audit("federation.restore_invited", f"{rec.get('name')}: restore invite {made['id'][:6]}", actor)
    return {**made, "for": rec.get("name") or ""}


def _refuse(peer: str, link: dict[str, Any], reason: str, words: str) -> dict[str, Any]:
    tries = int(link.get("claim_tries") or 0) + 1
    fields: dict[str, Any] = {"claim_tries": tries}
    if tries >= CLAIM_TRIES:
        fields.update(restore_for="", pair_said="")  # no more tries: a plain friend now
    peer_link.update(peer, **fields)
    peer_link.audit("federation.restore_refused", f"{link.get('name')}: {reason} ({tries})", "")
    return {"error": words, "reason": reason}


def _fits(rec: dict[str, Any], link: dict[str, Any], peer: str, find: str, mac: str) -> bool:
    try:
        proof = base64.b64decode(secret_box.unseal(str(rec.get("code_proof") or "")))
    except (secret_box.SecretBoxError, ValueError):
        return False
    want = fed_code.claim_mac(proof, str(link.get("pair_said") or ""), peer)
    same_find = hmac.compare_digest(find, str(rec.get("code_find") or ""))
    return same_find and hmac.compare_digest(mac, want)


def _op_claim(peer: str, args: dict[str, Any], link: dict[str, Any]) -> dict[str, Any]:
    """The friend's new box proves its friend backup code: the space moves to it (see the module's words)."""
    old = str(link.get("restore_for") or "")
    if not old or link.get("origin") != "friend" or not link.get("pair_said"):
        return {"error": "This box was not paired to restore a backup.", "reason": "not_restore"}
    if time.time() - float(link.get("linked_at") or 0) > CLAIM_SECS:
        peer_link.update(peer, restore_for="", pair_said="")
        return {"error": "The restore pairing ran out. Ask for a new restore invite.", "reason": "expired"}
    rec = fed_backup.given(old)
    if rec is None or rec.get("deleted"):
        return {"error": "That backup is not kept here any more.", "reason": "not_given"}
    find, mac = str(args.get("find") or ""), str(args.get("mac") or "")
    if not _FIND.match(find) or not _MAC.match(mac) or not _fits(rec, link, peer, find, mac):
        return _refuse(peer, link, "bad_code", "That code does not open a backup kept here.")
    pub = str(link.get("box_pub") or "")
    fp = peer_link.fingerprint(pub) if pub else ""
    moved = fed_backup.move(old, peer, str(link.get("name") or ""), fp)
    grants = sorted({*(link.get("grants") or []), fed_backup.NEED})
    peer_link.update(peer, restore_for="", pair_said="", claim_tries=0, grants=grants)
    _block_old(old, rec)
    detail = f"{rec.get('name')}'s backup now belongs to {link.get('name')} ({fp}); the old box key is blocked"
    peer_link.audit("federation.restored", detail, "")
    user = fed_backup_server.user_of(fed_backup.short_of(peer, moved))
    return {
        "path": f"/fed/v1/backup/{user}/",
        "user": user,
        "password": secret_box.unseal(str(moved.get("password") or "")),
        "name": rec.get("name") or "",
        **fed_backup.terms(moved),
    }


def _block_old(old: str, rec: dict[str, Any]) -> None:
    """The lost box's key can never link here again (unpaired at once when it still was)."""
    if peer_link.link(old) is not None:
        fed_pairing.block(old)
    elif rec.get("fingerprint"):
        peer_link.block_fingerprint(str(rec["fingerprint"]), str(rec.get("name") or ""))


peer_link.OPS.update({"fbk.code": (_op_code, fed_backup.NEED), "fbk.claim": (_op_claim, "known")})


def status() -> dict[str, dict[str, Any]]:
    """Per friend's box given space here: whether its friend backup code is set up (when)."""
    out = {}
    for row in fed_backup.status():
        rec = fed_backup.given(str(row["peer"])) or {}
        out[str(row["peer"])] = {
            "name": row.get("name") or "",
            "code": bool(rec.get("code_find")),
            "code_at": rec.get("code_at"),
        }
    return out


def reseal() -> int:
    """After the install's secret key was replaced (key_rotation): the sealed values of the spaces given
    here (each account's password and each friend backup code's proof key) sealed with the new one."""
    count = 0

    def again(rec: dict[str, Any]) -> dict[str, Any]:
        nonlocal count
        out = {}
        for key in ("password", "code_proof"):
            value = str(rec.get(key) or "")
            if secret_box.is_sealed(value):
                out[key] = secret_box.seal(secret_box.unseal(value))
                count += 1
        return out

    for peer, rec in fed_backup.records().items():
        fields = again(rec)
        if fields:
            fed_backup.set_fields(peer, **fields)
    return count
