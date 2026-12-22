"""Kiboto's own music server (mkt-s): the household switch and the phone passwords players sign in with.

The switch "Kiboto's own music server" (Settings › Apps › Music, administrators) is off until an
administrator turns it on. While it is off /rest/ answers 404.

A music phone password is a phone password as Calendar's (services/calendar_devices.py) with its own
scope, MUSIC_SCOPE: shown once, listed, removable, gone with a new account password or "Lost phone",
each one made or removed written to the security log by the API. It never opens /dav/ and a calendar
one never opens /rest/; the account password opens neither.

Subsonic players prove the password two ways: sent as it is (p=, or p=enc:<hex>), or as a token,
md5(password + salt) with the salt beside it (t= and s=; the protocol's own, it can't be changed). A
token is taken for the password as shown (with its dashes) and for its letters alone (typed_forms);
a wrong one counts once toward the sign-in wait, however many forms were tried.
A token can only be checked against the password itself, so a copy of each music phone password is
kept sealed with Kiboto's secret key (data/music_phones.json, sealed again on a key rotation) beside
the hash the phone-password table keeps; a copy whose password was removed is never used.

Music keys (music-6): a player that speaks OpenSubsonic's apiKeyAuthentication signs in with a music key
alone (apiKey=, no user name). Each phone gets its own, made and removed in My account › Music beside
the phone passwords, shown once; only its hash is kept (no sealed copy: no token is ever checked against
it). They go with the phone passwords: a new account password and "Lost phone" take them too.

Who may use it: an active person of the household with a phone password or key, never a guest or a
helper; a kid only within their sign-in hours (signin_hours.network_open, as for the network shares).
What a person hears is what their folder rights let them open in the library's folders (readable),
and never a song of someone else's own Music folder (music_folders.heard_by). A kid whose "Hide
explicit" switch is on (Settings › People › Kids' rules, off by default) hears no song tagged explicit.
"""

from __future__ import annotations

import binascii
import hashlib
import hmac
import os
from collections.abc import Callable
from typing import Any

from backend import config, secret_box
from backend.config import logger
from backend.fsutil import atomic_write_json, json_locked, read_json
from backend.services import calendar_devices

SCOPE = calendar_devices.MUSIC_SCOPE
KEY_SCOPE = calendar_devices.KEY_SCOPE  # gitleaks:allow (a scope name, not a key)
NOT_USERS = ("guest", "helper")


def _file() -> str:
    return os.path.join(config.DATA_DIR, "music_phones.json")


def settings() -> dict[str, Any]:
    data = read_json(_file(), {})
    data = data if isinstance(data, dict) else {}
    sealed = data.get("sealed")
    data["sealed"] = sealed if isinstance(sealed, dict) else {}
    return data


@json_locked(lambda *a, **k: _file())
def _update(change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    data = settings()
    change(data)
    atomic_write_json(_file(), data)
    return data


def is_on() -> bool:
    """The household switch (read from the data folder only)."""
    return bool(settings().get("on"))


def set_on(on: bool, actor: str = "") -> bool:
    _update(lambda d: d.update(on=bool(on), changed_by=actor))
    return bool(on)


# --- conversions (music-4) ------------------------------------------------------------------------

FORMATS = ("mp3", "opus", "aac", "m4a")  # what a person may choose for converted songs
CAP_CHOICES_MB = (256, 512, 1024, 2048)  # what an administrator may keep of conversions


def preferred_format(user_id: str) -> str:
    """The person's own format for converted songs, or "" (MP3, which every player plays)."""
    chosen = settings().get("formats")
    value = chosen.get(str(user_id)) if isinstance(chosen, dict) and user_id else None
    return value if value in FORMATS else ""


def set_preferred_format(user_id: str, fmt: str) -> str:
    """Keeps the person's choice ("" or "mp3" for the default); ValueError for another format."""
    if fmt and fmt not in FORMATS:
        raise ValueError("Choose MP3, Opus, AAC or M4A.")

    def change(data: dict[str, Any]) -> None:
        chosen = data.get("formats")
        chosen = chosen if isinstance(chosen, dict) else {}
        if fmt and fmt != "mp3":
            chosen[str(user_id)] = fmt
        else:
            chosen.pop(str(user_id), None)
        data["formats"] = chosen

    _update(change)
    return fmt if fmt != "mp3" else ""


def conv_cap_mb() -> int:
    """The administrator's cap for kept conversions in MB, or 0 (the default, 2 GB)."""
    value = settings().get("conv_cap_mb")
    return value if isinstance(value, int) and value in CAP_CHOICES_MB else 0


def set_conv_cap_mb(mb: int) -> int:
    if mb not in CAP_CHOICES_MB:
        raise ValueError("Choose 256 MB, 512 MB, 1 GB or 2 GB.")
    _update(lambda d: d.update(conv_cap_mb=int(mb)))
    return mb


# --- Hide explicit, per kid -------------------------------------------------------------------------

KID = "kid"


def hiding_explicit() -> list[str]:
    """The kids' account ids whose music leaves out songs tagged explicit (none until set)."""
    ids = settings().get("hide_explicit")
    return sorted(str(i) for i in ids) if isinstance(ids, list) else []


def set_hide_explicit(user_id: str, on: bool) -> bool:
    def change(data: dict[str, Any]) -> None:
        ids = {str(i) for i in data.get("hide_explicit") or [] if str(i)}
        if on:
            ids.add(str(user_id))
        else:
            ids.discard(str(user_id))
        data["hide_explicit"] = sorted(ids)

    _update(change)
    return bool(on)


def hides_explicit(person: dict[str, Any]) -> bool:
    """Whether this person's music leaves out explicit songs: a kid whose switch an adult turned on.
    A person who is no longer a kid hears everything again."""
    uid = str(person.get("user_id") or "")
    return str(person.get("role_id") or "") == KID and bool(uid) and uid in hiding_explicit()


# --- online extras, per person (music-8) ----------------------------------------------------------


def extras_people() -> list[str]:
    """The account ids of the people who turned online extras on (nobody until they do)."""
    ids = settings().get("extras")
    return sorted(str(i) for i in ids) if isinstance(ids, list) else []


def set_extras(user_id: str, on: bool) -> bool:
    def change(data: dict[str, Any]) -> None:
        ids = {str(i) for i in data.get("extras") or [] if str(i)}
        if on:
            ids.add(str(user_id))
        else:
            ids.discard(str(user_id))
        data["extras"] = sorted(ids)

    _update(change)
    return bool(on)


def may_have_extras(role_id: str) -> bool:
    """Online extras are never for kids, guests or helpers."""
    return may_use(role_id) and role_id != KID


def extras_on(person: dict[str, Any]) -> bool:
    """Whether this person's players get online extras: they turned them on and are not a kid (a person
    who becomes a kid loses them at once, whatever the list says)."""
    uid = str(person.get("user_id") or "")
    return bool(uid) and may_have_extras(str(person.get("role_id") or "")) and uid in extras_people()


# --- phone passwords --------------------------------------------------------------------------------


def may_use(role_id: str) -> bool:
    return bool(role_id) and role_id not in NOT_USERS


def owners(ids: set[str]) -> dict[str, str]:
    """music-7: the user names of these accounts that are still active people of the household who may use
    the music server (a shared playlist of a removed or disabled account is no one's to show)."""
    from backend.users_db import get_user_by_id

    out: dict[str, str] = {}
    for user_id in sorted(ids):
        user = get_user_by_id(user_id)
        if user and user.get("status") == "active" and may_use(str(user.get("role_id") or "")):
            out[user_id] = str(user.get("username") or "")
    return out


def make(user_id: str, name: str) -> tuple[str, dict[str, Any]]:
    """A new music phone password, shown this once; its sealed copy is kept for token sign-ins."""
    words, item = calendar_devices.make(user_id, name, scope=SCOPE)
    sealed = secret_box.seal(calendar_devices.canonical(words))  # the same letters the hash holds
    _update(lambda d: d["sealed"].update({item["token_id"]: sealed}))
    return words, item


def listing(user_id: str) -> list[dict[str, Any]]:
    return calendar_devices.listing(user_id, scope=SCOPE)


def remove(user_id: str, token_id: str) -> bool:
    went = calendar_devices.remove(user_id, token_id, scope=SCOPE)
    if went:
        _update(lambda d: d["sealed"].pop(str(token_id), None))
    return went


def make_key(user_id: str, name: str) -> tuple[str, dict[str, Any]]:
    """A new music key for one player, shown this once (only its hash is kept)."""
    return calendar_devices.make_key(user_id, name)


def keys(user_id: str) -> list[dict[str, Any]]:
    return calendar_devices.listing(user_id, scope=KEY_SCOPE)


def remove_key(user_id: str, token_id: str) -> bool:
    return calendar_devices.remove(user_id, token_id, scope=KEY_SCOPE)


def _plain(given: str) -> str:
    """p= as sent: the password, or enc: and its bytes in hex."""
    if given[:4].lower() != "enc:":
        return given
    try:
        return binascii.unhexlify(given[4:]).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return ""


def _by_token(username: str, token: str, salt: str) -> str:
    """The person's music phone password whose md5(password + salt) is the token, else ""."""
    from backend.users_db import get_user_by_username

    user = get_user_by_username(username) if username and len(salt) >= 6 and len(token) == 32 else None
    if not user:
        return ""
    sealed = settings()["sealed"]
    for item in listing(str(user["id"])):
        value = sealed.get(item["token_id"])
        if not value:
            continue
        try:
            letters = secret_box.unseal(value)
        except secret_box.SecretBoxError:
            logger.warning("[Music] a phone password's copy could not be opened (was the secret key changed?)")
            continue
        for typed in typed_forms(letters):
            # Subsonic's token is md5 by the protocol: a phone password opens only the music server
            digest = hashlib.md5((typed + salt).encode("utf-8"), usedforsecurity=False).hexdigest()
            if hmac.compare_digest(digest, token.lower()):
                return letters
    return ""


def typed_forms(letters: str) -> tuple[str, ...]:
    """What a person may type into a player for a music phone password kept as these letters: the password as My
    account shows it (groups of four joined by dashes, calendar_devices.new_password) and the letters alone. Both
    are lower case as shown, so no other case is tried. A player's token is md5 of what was typed."""
    size = calendar_devices.GROUP_LEN
    shown = "-".join(letters[i : i + size] for i in range(0, len(letters), size))
    return (shown, letters) if shown != letters else (letters,)


def check(username: str, given: str = "", token: str = "", salt: str = "") -> dict[str, Any] | None:
    """The person a player signs in as, or None: a guest, a helper, a kid outside their hours, an
    account password, a calendar phone password or a removed one all get None."""
    words = _by_token(username, token, salt) if token else _plain(given)
    return _allowed(calendar_devices.check(username, words, scope=SCOPE) if words else None)


def check_key(key: str) -> dict[str, Any] | None:
    """The person a player signs in as with a music key (OpenSubsonic apiKey), or None, as check."""
    return _allowed(calendar_devices.check_key(key))


def _allowed(person: dict[str, Any] | None) -> dict[str, Any] | None:
    if person is None or not may_use(str(person.get("role_id") or "")):
        return None
    from backend.signin_hours import network_open
    from backend.users_db import get_user_by_username

    if not network_open(get_user_by_username(str(person["username"]))):
        return None
    return person


def principal(person: dict[str, Any]) -> Any:
    """The person as the rest of Kiboto asks about them: their role's scopes, through a token (so
    another person's private folder stays shut, as for calendar phones)."""
    from backend.auth import AuthenticatedPrincipal

    return AuthenticatedPrincipal(
        user_id=person.get("user_id", ""),
        username=person.get("username", ""),
        role_id=person.get("role_id", ""),
        scopes=list(person.get("role_scopes") or []),
        is_api_token=True,
        token_id=person.get("token_id", ""),
    )


def readable(person: dict[str, Any]) -> Callable[[str], bool]:
    """Whether the person may open a path: their folder rights, from the path's words (no disk is read),
    and never a song of someone else's own Music folder (music-6).
    For a kid with Hide explicit on, a song tagged explicit is never one they may open (stream,
    download, cover, star, scrobble, bookmarks, playlists)."""
    from backend.services import calendar_files, music_folders

    folder_rights = calendar_files.readable_by(principal(person))
    own = music_folders.heard_by(person)  # music-6: someone else's own Music folder never

    def rights(path: str) -> bool:
        return own(path) and folder_rights(path)

    if not hides_explicit(person):
        return rights
    from backend.services import music_library

    explicit = music_library.explicit_paths()
    return lambda path: path not in explicit and rights(path)


def forget_copies_of_gone() -> int:
    """Copies whose phone password went (a new account password, Lost phone) are dropped; how many."""
    from backend.users_db import users_db_session

    with users_db_session(None, readonly=True) as conn:
        alive = {str(r["token_id"]) for r in conn.execute("SELECT token_id FROM api_tokens")}
    gone = [t for t in settings()["sealed"] if t not in alive]

    def drop(data: dict[str, Any]) -> None:
        for t in gone:
            data["sealed"].pop(t, None)

    if gone:
        _update(drop)
    return len(gone)


_LAST = {"at": 0.0}


def due(now: float) -> bool:
    """Every SCAN_EVERY_S, and when the nightly full scan comes (music-5), while the household switch is
    on (read from the data folder only)."""
    from backend.services import music_watch
    from backend.services.music_library import SCAN_EVERY_S

    if (now - _LAST["at"] < SCAN_EVERY_S and not music_watch.night(now)) or not is_on():
        return False
    _LAST["at"] = now
    return True


def tick(now: float | None = None) -> None:
    """The scheduler's round: the library brought in line (music-5: the full scan at night, else the walk
    when due; sleeping drives wait), the change watch started, and copies of removed phone passwords
    dropped. (The scheduler also trims the kept conversions: music_stream.trim_conversions.)"""
    from backend.services import music_watch

    music_watch.look(now)
    forget_copies_of_gone()
