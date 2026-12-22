"""Friends' Kiboto F5 (ADR 0028, decision 3): the friend backup code, on the box that backs up.

One code per box: 160 random bits written as 8 groups of 4 Crockford base32 signs and a check group,
shown once (to print or write down), kept sealed here and never sent anywhere. With a friend's box id
(HKDF, distinct labels) it gives, for the backup on that friend's box:

- **the restic password**: added to the backup as a second key beside its own random key, so the code
  opens it on a new box that holds nothing else;
- **the restore proof key**: sent once over the sealed link (`fbk.code`); the friend's box keeps it
  sealed and checks with it that a new box claiming this backup knows the code (an HMAC over the
  pairing's transcript, fed_restore_host);
- **the lookup id**: how the friend's box finds the backup the code belongs to.

The backup's own random key goes into the backup once, as a small version of its own (tag
kiboto-friend-key): whoever opens the backup reads everything in it anyway, and a new box needs that key
for the settings copies sealed with it. A new code (*Make a new code*) adds its key, sends the new proof
and removes the old key; the friend's server only adds, so the old key goes in the next tidy window.

Nothing is made on upgrade or before an administrator makes the code, and only once this box backs up to
a friend's box. Records: data/federation/friend_code.json (this machine's alone)."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from backend import secret_box
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, atomic_write_text, json_locked, read_json
from backend.services import fed_backup_guest, offsite_backup, peer_link
from backend.services.peer_link import LinkError

CODE_FILE = os.path.join(DATA_DIR, peer_link.FED_DIR, "friend_code.json")
SIGNS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford's base32: no I, L, O or U
GROUPS = 8
KEY_TAG = "kiboto-friend-key"  # the backup's own key, kept in it once
KEY_NAME = "recovery.key"
KEY_HOST = "kiboto-friend-code"  # restic's host name of the code's key
NAG_SECS = 7 * 86400  # "not written down yet": told again after a week
_ID = re.compile(r"^[a-f0-9]{16}$")
_KEY_ID = re.compile(r"^[a-f0-9]{8,64}$")
_lock = threading.Lock()


def _spawn(target: Any, name: str, *args: Any) -> None:
    """Setting the code up at friends' boxes runs beside the request (tests/conftest.py keeps it from
    starting for real)."""
    threading.Thread(target=target, args=args, daemon=True, name=name).start()


# --- the code as text --------------------------------------------------------------------------------
def _signs(raw: bytes, count: int) -> str:
    n = int.from_bytes(raw, "big")
    bits = len(raw) * 8
    return "".join(SIGNS[(n >> (bits - 5 * (i + 1))) & 31] for i in range(count))


def _check(raw: bytes) -> str:
    return _signs(hashlib.sha256(b"kiboto-friend-code-v1|" + raw).digest()[:3], 4)


def text_of(raw: bytes) -> str:
    """ABCD-EFGH-... : 8 groups of 4 signs and a check group."""
    signs = _signs(raw, GROUPS * 4) + _check(raw)
    return "-".join(signs[i : i + 4] for i in range(0, len(signs), 4))


def parse(text: str) -> bytes:
    """The code's 20 bytes from what was typed (spaces, dashes and case do not matter; O reads as 0, I
    and L as 1). LinkError "bad_code" for anything else, a mistyped group included."""
    bad = LinkError("bad_code", "That is not a whole friend backup code: check each group of four.")
    body = re.sub(r"[\s\-]", "", str(text or "")).upper().translate(str.maketrans("OIL", "011"))
    if len(body) != (GROUPS + 1) * 4 or any(c not in SIGNS for c in body):
        raise bad
    n = 0
    for c in body[: GROUPS * 4]:
        n = (n << 5) | SIGNS.index(c)
    raw = n.to_bytes(20, "big")
    if not hmac.compare_digest(_check(raw), body[GROUPS * 4 :]):
        raise bad
    return raw


# --- what the code gives for one friend's box ----------------------------------------------------------
def _derive(raw: bytes, friend: str, what: str) -> bytes:
    salt = f"kiboto-fbk-v1|{friend}".encode()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=f"kiboto-friend-code|{what}".encode()).derive(raw)


def restic_password(raw: bytes, friend: str) -> str:
    """The backup's second restic key on that friend's box."""
    return base64.urlsafe_b64encode(_derive(raw, friend, "restic")).decode().rstrip("=")


def proof_key(raw: bytes, friend: str) -> bytes:
    """What that friend's box keeps to check a claim."""
    return _derive(raw, friend, "proof")


def find_id(raw: bytes, friend: str) -> str:
    """How that friend's box finds the backup the code belongs to."""
    return _derive(raw, friend, "find").hex()[:32]


def claim_mac(proof: bytes, said: str, new_box: str) -> str:
    """The proof a new box sends: the pairing's transcript hash and its own id, keyed by the proof key."""
    return hmac.new(proof, f"kiboto-fbk-claim-v1|{said}|{new_box}".encode(), hashlib.sha256).hexdigest()


# --- what is kept --------------------------------------------------------------------------------------
def _load() -> dict[str, Any]:
    data = read_json(CODE_FILE, {})
    return data if isinstance(data, dict) else {}


@json_locked(lambda *a, **k: CODE_FILE)
def _write(fields: dict[str, Any]) -> dict[str, Any]:
    data = {**_load(), **fields}
    os.makedirs(os.path.dirname(CODE_FILE), mode=0o700, exist_ok=True)
    atomic_write_json(CODE_FILE, data)
    return data


def _raw() -> bytes | None:
    sealed = str(_load().get("code") or "")
    if not sealed:
        return None
    try:
        return base64.b64decode(secret_box.unseal(sealed))
    except (secret_box.SecretBoxError, ValueError):
        logger.warning("[Federation] the friend backup code kept here cannot be read")
        return None


def _keep(raw: bytes, gen: int, written: float | None) -> None:
    sealed = secret_box.seal(base64.b64encode(raw).decode())
    _write({"code": sealed, "gen": gen, "made_at": time.time(), "written_at": written, "told_at": None})


def reseal() -> int:
    """After the install's secret key was replaced (key_rotation): the code sealed with the new one."""
    sealed = str(_load().get("code") or "")
    if not secret_box.is_sealed(sealed):
        return 0
    _write({"code": secret_box.seal(secret_box.unseal(sealed))})
    return 1


def _friends() -> list[str]:
    return sorted(str(b["peer"]) for b in fed_backup_guest.status() if b.get("repo"))


def make(actor: str = "") -> dict[str, Any]:
    """A new friend backup code (the first, or one that replaces it): the text, shown this once, the
    sheet's other lines, and each friend's box it is set up at (in the background now)."""
    if not peer_link.friends_enabled():
        raise LinkError("off", "Turn on Friends' Kiboto first.")
    friends = _friends()
    if not friends:
        raise LinkError("no_backup", "Back up to a friend's box first: the code is for those backups.")
    raw = secrets.token_bytes(20)
    gen = int(_load().get("gen") or 0) + 1
    _keep(raw, gen, None)
    peer_link.audit("federation.code_made", f"friend backup code {gen}", actor)
    _spawn(set_up_all, "fed-code-set-up")
    sheet = []
    for peer in friends:
        link = peer_link.link(peer) or {}
        pub = str(link.get("box_pub") or "")
        sheet.append({"name": str(link.get("name") or ""), "fingerprint": peer_link.fingerprint(pub) if pub else ""})
    return {
        "code": text_of(raw),
        "made_at": time.time(),
        "box": peer_link.my_name(),
        "fingerprint": peer_link.fingerprint(),
        "friends": sheet,
    }


def written(actor: str = "") -> None:
    """The owner wrote the code down or printed it: no more reminders."""
    if not _load().get("code"):
        raise LinkError("no_code", "Make a friend backup code first.")
    _write({"written_at": time.time()})
    peer_link.audit("federation.code_written", "the friend backup code was written down", actor)


def adopt(raw: bytes, peer: str, key_id: str) -> None:
    """A new box found its backup on a friend's box with the code (fed_restore): the code stays this box's
    own (it was typed from paper, so it is written down), and that backup is set up with it already."""
    data = _load()
    if not data.get("code"):
        _keep(raw, int(data.get("gen") or 0) + 1, time.time())
        gen = int(_load().get("gen") or 1)
    elif _raw() == raw:
        gen = int(data.get("gen") or 0)
    else:  # this box has a code of its own already: it is set up there at the next look, the typed one's key goes
        gen = 0
    fed_backup_guest.set_fields(peer, code_gen=gen, code_key=key_id, key_copied=True)


# --- setting the code up at each friend's box -----------------------------------------------------------
@contextlib.contextmanager
def _password_file(password: str) -> Any:
    """The new password in a file of its own (restic reads it there: never a command line or an environment)."""
    folder = tempfile.mkdtemp(prefix="kiboto-fbk-")
    os.chmod(folder, 0o700)
    path = os.path.join(folder, "new")
    try:
        atomic_write_text(path, password, 0o600)
        yield path
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def key_ids(repo: dict[str, Any]) -> list[dict[str, Any]]:
    """restic's keys of a backup: id, host, whether it opened this time."""
    out = offsite_backup.run_restic(repo, ["key", "list", "--json"], timeout=300)
    try:
        rows = json.loads(out or "[]")
    except ValueError:
        return []
    return [r for r in rows if isinstance(r, dict) and _KEY_ID.match(str(r.get("id") or ""))]


def _add_key(repo: dict[str, Any], password: str) -> str:
    before = {r["id"] for r in key_ids(repo)}
    with _password_file(password) as path:
        args = ["key", "add", "--host", KEY_HOST, "--new-password-file", path]  # gitleaks:allow (a file path)
        offsite_backup.run_restic(repo, args, timeout=300)
    new = [r["id"] for r in key_ids(repo) if r["id"] not in before]
    if len(new) != 1:
        raise offsite_backup.ResticError("The backup did not take the code's key.")
    return new[0]


def _copy_key(rid: str, repo: dict[str, Any]) -> None:
    """The backup's own random key, into the backup once (tag KEY_TAG), so the code alone brings back the
    settings copies sealed with it. The file here is gone again as soon as restic read it."""
    folder = os.path.join(offsite_backup.SETTINGS_DIR, f"{rid}-key")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    try:
        atomic_write_text(os.path.join(folder, KEY_NAME), offsite_backup.recovery_key(rid), 0o600)
        args = ["backup", "--json", "--host", offsite_backup.host_id(), "--tag", KEY_TAG, folder]
        offsite_backup.run_restic(repo, args, timeout=900)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _drop_keys(repo: dict[str, Any], ids: list[str]) -> list[str]:
    """Removes old code keys; those the server refused (it only adds) stay for its tidy window."""
    left = []
    for kid in ids:
        try:
            offsite_backup.run_restic(repo, ["key", "remove", kid], timeout=300)
        except offsite_backup.ResticError as e:
            logger.info("[Federation] an old friend backup code key stays until the tidy window: %s", e)
            left.append(kid)
    return left


def _ready(rec: dict[str, Any] | None, repo: dict[str, Any] | None) -> bool:
    return bool(rec and repo and repo.get("initialized") and not rec.get("seeding") and not rec.get("ended_until"))


def set_up(peer: str) -> bool:
    """Sets this box's code up for its backup on that friend's box (its key, the copy of the backup's own
    key, the proof at the friend's box). True when it is set up; False when it cannot be yet (no code, no
    backup made there yet, a first copy still on a disk, the space ended)."""
    data, raw = _load(), _raw()
    gen = int(data.get("gen") or 0)
    rec = fed_backup_guest.record(peer)
    if raw is None or rec is None:
        return False
    if int(rec.get("code_gen") or 0) == gen:
        return True
    rid = fed_backup_guest.repo_id(peer)
    try:
        repo = offsite_backup.get_repo(rid)
    except KeyError:
        return False
    if not _ready(rec, repo) or peer_link.link(peer) is None:
        return False
    with _lock:
        rec = fed_backup_guest.record(peer) or rec  # as it is now: another look may have set it up meanwhile
        if int(rec.get("code_gen") or 0) == gen:
            return True
        if not rec.get("key_copied"):
            _copy_key(rid, repo)
            fed_backup_guest.set_fields(peer, key_copied=True)
        new = _add_key(repo, restic_password(raw, peer))
        try:
            peer_link.call(peer, "fbk.code", {"find": find_id(raw, peer), "proof": _b64(proof_key(raw, peer))})
        except LinkError:  # the friend's box did not keep it: the key goes again (in its tidy window)
            fed_backup_guest.set_fields(peer, code_drop=[*(rec.get("code_drop") or []), *_drop_keys(repo, [new])])
            raise
        old = [k for k in [*(rec.get("code_drop") or []), rec.get("code_key")] if k and k != new]
        fed_backup_guest.set_fields(peer, code_gen=gen, code_key=new, code_drop=_drop_keys(repo, old))
    peer_link.audit("federation.code_set_up", f"{rec.get('name')}: friend backup code {gen}", "")
    return True


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def set_up_all() -> int:
    """Sets the code up at every friend's box this box backs up to; how many are set up."""
    done = 0
    for peer in _friends():
        try:
            done += 1 if set_up(peer) else 0
        except (LinkError, offsite_backup.ResticError, OSError, ValueError) as e:
            logger.info("[Federation] the friend backup code is not set up at a friend's box yet: %s", e)
    return done


def after_tidy(peer: str, location: str) -> None:
    """fed_backup_guest.AFTER_TIDY: old code keys go in the friend's tidy window (its server deletes then)."""
    rec = fed_backup_guest.record(peer) or {}
    old = list(rec.get("code_drop") or [])
    if not old:
        return
    try:
        repo = {**offsite_backup.get_repo(fed_backup_guest.repo_id(peer)), "location": location}
    except KeyError:
        return
    fed_backup_guest.set_fields(peer, code_drop=_drop_keys(repo, old))


if after_tidy not in fed_backup_guest.AFTER_TIDY:
    fed_backup_guest.AFTER_TIDY.append(after_tidy)


def hourly(now: float | None = None) -> int:
    """The hourly look: the code set up where it is not yet, and a reminder once a week while nobody said
    it was written down. Nothing without a code or while Friends' Kiboto is off."""
    data = _load()
    if not data.get("code") or not peer_link.friends_enabled():
        return 0
    now = time.time() if now is None else now
    if not data.get("written_at") and now - float(data.get("told_at") or 0) >= NAG_SECS:
        _write({"told_at": now})
        _remind()
    return set_up_all()


def _remind() -> None:
    from backend.services.notifications import send_notification
    from backend.state import event_text

    try:
        send_notification(
            "Write down your friend backup code",
            "Nobody said the friend backup code was written down or printed. Without it, a backup on a "
            "friend's box can't be brought back on a new box.",
            level="warning",
            event_type="backup",
            dedup_key="friend_code:unwritten",
            text={
                **event_text("backup_friend_code_unwritten"),
                "kind": "backup_friend_code_unwritten",
                "link": "backup",
            },
        )
    except (OSError, RuntimeError, ValueError):
        logger.debug("[Federation] the reminder was not sent", exc_info=True)


# --- what the page shows -------------------------------------------------------------------------------
def status() -> dict[str, Any]:
    """Whether a code was made and written down, and where it is set up. Never the code."""
    data = _load()
    gen = int(data.get("gen") or 0)
    friends = []
    for b in fed_backup_guest.status():
        if not b.get("repo"):
            continue
        rec = fed_backup_guest.record(str(b["peer"])) or {}
        friends.append(
            {"peer": b["peer"], "name": b.get("name") or "", "ready": bool(gen) and rec.get("code_gen") == gen}
        )
    return {
        "made": bool(data.get("code")),
        "made_at": data.get("made_at") if data.get("code") else None,
        "written": bool(data.get("written_at")),
        "can_make": bool(friends),
        "friends": friends,
    }
