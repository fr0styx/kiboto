#!/usr/bin/env python3
"""
Kiboto - rclone WebDAV & SFTP Auth Proxy.
Authenticates incoming WebDAV/SFTP requests dynamically using:
1. Dedicated SFTP User Store (data/sftp/users.json)
2. Kiboto SQLite User Store (users.db)
No default or legacy admin password is ever accepted (SEC-02). Accounts that
still have to change their password, and usernames locked out after repeated
failures, are refused.
Mounts isolated home directories or designated shares for standard users, and the whole storage for
admins but other people's private folders (OS10-SEC-2).
"""

import hmac
import json
import os
import re
import sqlite3
import sys
import tempfile

# Ensure repository root is on sys.path
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(SCRIPT_DIR))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import logging

from backend import config, helper_access, legacy_names
from backend.fsutil import safe_serve_root
from backend.ignored_errors import ignored
from backend.passwords import verify_password
from backend.services import login_lockout
from backend.users_db import get_user_by_username, smb_has_own_password

logger = logging.getLogger("Kiboto")


def _is_hash(stored: str) -> bool:
    return stored.startswith(("$argon2", "scrypt$")) or bool(re.fullmatch(r"[0-9a-f]{64}", stored))


def _sftp_password_ok(stored: str, password: str) -> bool:
    """Hashed entries are checked as hashes; plain comparison only for entries saved before hashing."""
    if not stored or not password or stored == "********":
        return False  # the mask a password is shown as is never a password (SET-01)
    if _is_hash(stored):
        return verify_password(password, stored)
    return hmac.compare_digest(stored, password)


def _note_failure() -> None:
    """For the SFTP front, which knows the address (NSEC-15): the time of a failed sign-in."""
    path = legacy_names.getenv("KIBOTO_AUTH_FAIL_LOG", "")
    if not path:
        return
    try:
        import time

        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": time.time()}) + "\n")
    except OSError:
        ignored("backend.services.rclone_auth_proxy._note_failure")


def key_data(key: str) -> str:
    """The key itself, the base64 part, from "ssh-ed25519 AAAA... comment" or from "AAAA..." alone:
    rclone hands over only the base64 part, while a person pastes the whole line."""
    parts = key.strip().split()
    if not parts:
        return ""
    blob = parts[1] if len(parts) >= 2 and not parts[0].startswith("AAAA") else parts[0]
    return blob if blob.startswith("AAAA") else ""


def sign_in_ways(argv: list[str]) -> tuple[bool, bool]:
    """(passwords, keys) this sign-in may use. The SFTP front passes "sftp" (E11): then SFTP's own
    setting decides, so passwords can be turned off and only keys sign in. WebDAV takes both."""
    if "sftp" not in argv[1:]:
        return True, True
    path = os.path.join(getattr(config, "DATA_DIR", "/app/data"), "sftp", "config.json")
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        return True, True  # never saved: the defaults, both on
    if not isinstance(cfg, dict):
        return True, True
    return bool(cfg.get("allow_password_auth", True)), bool(cfg.get("allow_pubkey_auth", True))


def combine_upstreams(shares: list[str]) -> str:
    """rclone's combine upstreams for these share folders: "Name=/path" each, quoted (a name may hold
    spaces); a share whose name or path holds a quote or a line break is left out, and two of the same
    name keep the first."""
    return _combine([(os.path.basename(path.rstrip("/")), path) for path in shares])


def _combine(named: list[tuple[str, str]]) -> str:
    seen: set[str] = set()
    parts = []
    for name, path in named:
        if not name or name in seen or any(c in name + path for c in '"\n\r=') or not os.path.isdir(path):
            continue
        seen.add(name)
        parts.append(f'"{name}={path}"')
    return " ".join(parts)


def admin_upstreams(pool_path: str, username: str, home: str) -> str | None:
    """What an administrator signing in over SFTP or WebDAV is served (OS10-SEC-2): None when the
    storage holds no private folders (all of it, as before); else every top folder of the storage
    under its own name (so the app-folder excludes, written for the storage root, still hold), and
    the administrator's own private folder under their name. A top folder that is the homes folder
    is left out; one that holds it (on Kiboto OS the pool, <pool>/homes) is kept when the server
    hides the homes folder in it (share_homes.hidden_homes), else left out as well. A homes folder
    left on Kiboto OS's system disk is never served. Other people's private folders open only in
    Files, after the administrator's password; "" when nothing is left."""
    from backend.services import share_homes

    if not share_homes.covers(pool_path):
        return None
    named = []
    try:
        with os.scandir(pool_path) as entries:
            for entry in sorted(entries, key=lambda e: e.name.lower()):
                # rclone's local backend skips links: only real folders, as when it served the root
                if not entry.is_dir(follow_symlinks=False) or share_homes.left_on_system_disk(entry.path, pool_path):
                    continue
                if not share_homes.covers(entry.path) or share_homes.hidden_below(entry.path):
                    named.append((entry.name, entry.path))
    except OSError:
        return ""
    name = username.strip().lower()
    if home and os.path.isdir(home) and not share_homes.others_private(home, name):
        taken = {n for n, _ in named}
        named.append((name if name not in taken else f"{name} (home)", os.path.realpath(home)))
    return _combine(named)


SFTP_OWN = "sftp"  # the storage folder holding the own folder of each SFTP account given no folders


def own_folders_root(pool_path: str) -> str:
    """Where the own folders of SFTP accounts go: the storage folder, except on Kiboto OS, where that
    is a folder of the system disk and no shared folder is made there: the pool that holds people's
    private folders, else the first pool; "" while there is no pool (such an account waits for one)."""
    from backend.hardware.pal import system_disk

    if not system_disk.applies():
        return pool_path
    from backend import places

    homes = places.recorded("homes")
    if homes and not system_disk.on_it(homes):
        return os.path.dirname(os.path.normpath(homes))
    return system_disk.first_pool()


def sftp_own_folder(pool_path: str, username: str) -> str:
    """The folder of its own an SFTP account given no folders lands in: <storage or pool>/sftp/<name>;
    "" on Kiboto OS while there is no pool."""
    root = own_folders_root(pool_path)
    return os.path.join(root, SFTP_OWN, username.strip().lower()) if root else ""


def sftp_share_path(share: str, pool_path: str) -> str:
    """The folder an SFTP account's share names: a full path as it is, else inside the storage
    folder. "homes" is the real homes folder (refused as private folders), not a folder of that
    name in the storage folder: on Kiboto OS that was an old empty folder on the system disk."""
    text = str(share or "")
    if text.strip("/").lower() == "homes":
        from backend import places

        return places.homes_root()
    return text if os.path.isabs(text) else os.path.join(pool_path, text)


def sftp_no_folder_root(pool_path: str, entry: dict, person_named_so: bool) -> str:
    """Where an SFTP account given no folders lands. One made since OS10-SEC-3 (`own_folder`) has a
    folder of its own. One made before keeps homes/<name>, where its files are, while no person has
    its name; once a person does, it lands in its own folder instead: it opened that person's
    private folder with a password the administrator chose (OS10-SEC-3). Files are never moved."""
    name = str(entry.get("username") or "")
    if entry.get("own_folder") or person_named_so:
        return sftp_own_folder(pool_path, name)
    from backend import places  # where Kiboto OS keeps homes (C3-7)

    return os.path.join(places.homes_root(), name.strip().lower())


def sftp_folders(shares: list, pool_path: str) -> list[str]:
    """The folders an SFTP account may be served: only those the serve rules allow, and none that
    is, holds or lies inside people's private folders (share_homes.covers, OS10-SEC-3)."""
    from backend.services import share_homes

    found = (safe_serve_root(sftp_share_path(s, pool_path), pool_path) for s in shares)
    return [r for r in found if r and not share_homes.covers(r)]


FRONT_ENV, FRONT_SEP, HOME_PROOF = "KIBOTO_DAV_FRONT", "\x00", "home:"  # as webdav_front's


def front_says(password: str, argv: list[str]) -> tuple[str, bool]:
    """(WebDAV's password without the proof Kiboto's WebDAV front adds to it, whether the front
    judged the sign-in to come from home). rclone listens on loopback, where a local program could
    try passwords the front never counts; without the front's secret (given to rclone's environment
    by the WebDAV engine) the sign-in is refused before any password is checked, so nothing guessed
    there can be right (OS10-SEC-17). The proxy sees no address: "from home" is the front's word,
    carried in that proof, never a header a client could set (OS10-SEC-10). SFTP, and an rclone
    started without the secret, are as before: not from home."""
    secret = legacy_names.getenv(FRONT_ENV, "")
    if not secret or "sftp" in argv[1:]:
        return password, False
    given, sep, proof = password.rpartition(FRONT_SEP)
    if sep and hmac.compare_digest(proof, secret):
        return given, False
    if sep and hmac.compare_digest(proof, HOME_PROOF + secret):
        return given, True
    sys.exit(1)  # not through the front: no guess, nothing counted


def through_front(password: str, argv: list[str]) -> str:
    """front_says' password alone."""
    return front_says(password, argv)[0]


def _counted_here(argv: list[str]) -> bool:
    """An account's guesses are one budget, whichever door they come through (the web sign-in, the
    WebDAV page, WebDAV, SFTP); a name with no account has its own. Its lock is checked first, and a
    try refused then checks no password: it is no guess, so nothing is counted for it, and nothing
    is reset either (the lock runs out as it was set). WebDAV's wrong passwords are counted by
    Kiboto's WebDAV front, which also sees the ones rclone answers from its own cache without asking
    here; SFTP's are counted here."""
    return "sftp" in argv[1:]


def _account(username: str, db_path: str | None) -> dict | None:
    """The Kiboto account with that name; None when there is none or the account store can't be read
    (a key-only SFTP person, or a store not made yet): the key check below still runs."""
    try:
        return get_user_by_username(username, db_path=db_path)
    except sqlite3.Error:
        return None


def _person_named(username: str, db_path: str | None) -> bool:
    """Whether a person has this name; True when the account store can't be read, so an SFTP
    account made before OS10-SEC-3 is never handed a private folder on a guess."""
    try:
        return get_user_by_username(username.strip().lower(), db_path=db_path) is not None
    except sqlite3.Error:
        return True


def _admin_serves(pool_path: str, username: str, user: dict) -> tuple[str | None, str]:
    """(root, combine upstreams) for an administrator: all of the storage where it holds no private
    folders, else admin_upstreams; refused when nothing is left to serve."""
    from backend import places

    home = str(user.get("home_directory") or os.path.join(places.homes_root(), username.strip().lower()))
    upstreams = admin_upstreams(pool_path, username, home)
    if upstreams is None:
        return pool_path, ""
    if not upstreams:
        print("Nothing to serve but other people's private folders", file=sys.stderr)
        sys.exit(1)
    return None, upstreams


def main():
    try:
        raw = sys.stdin.read()
        if not raw:
            sys.exit(1)
        req = json.loads(raw)
    except Exception:
        sys.exit(1)

    username = str(req.get("user") or "").strip()
    passwords_ok, keys_ok = sign_in_ways(sys.argv)
    password = str(req.get("pass") or "") if passwords_ok else ""
    password, from_home = front_says(password, sys.argv)
    public_key = str(req.get("public_key") or "").strip() if keys_ok else ""

    if not username:
        sys.exit(1)

    lock_key = login_lockout.name_key(username)
    db_path = os.environ.get("USERS_DB_PATH") or getattr(config, "USERS_DB_PATH", None)
    account = _account(username, db_path)
    # checked first (see _counted_here); a lock from outside does not hold for what the WebDAV front
    # let in from home. SFTP has no address here: every lock holds for it
    if login_lockout.door_wait(username, from_home=from_home) > 0:
        sys.exit(1)
    counted_here = _counted_here(sys.argv)

    pool_path = getattr(config, "POOL_PATH", "/mnt/user")
    authenticated = False
    is_admin = False
    is_read_only = False
    target_root = None
    upstreams = ""  # an account with several folders: rclone's combine backend, one folder each

    # 1. Check dedicated SFTP User Store (data/sftp/users.json)
    sftp_users_file = os.path.join(getattr(config, "DATA_DIR", "/app/data"), "sftp", "users.json")
    if os.path.exists(sftp_users_file):
        try:
            with open(sftp_users_file, encoding="utf-8") as f:
                sftp_users = json.load(f)
            if isinstance(sftp_users, list):
                for u in sftp_users:
                    if u.get("username", "").strip().lower() == username.lower() and u.get("enabled", True):
                        if _sftp_password_ok(str(u.get("password") or ""), password):
                            authenticated = True
                        u_key = key_data(str(u.get("pubkey") or ""))
                        if u_key and u_key == key_data(public_key):
                            authenticated = True
                        if authenticated:
                            is_read_only = bool(u.get("read_only", False))
                            # only folders the serve rules allow; an account left with none is refused
                            shares = sftp_folders(list(u.get("shares") or []), pool_path)
                            if u.get("shares") and not shares:
                                authenticated = False
                                break
                            if len(shares) == 1:
                                target_root = shares[0]
                            elif len(shares) > 1:
                                # a folder of links to the shares showed empty: rclone's local
                                # backend skips links (C3-6). Each share is an upstream of combine.
                                upstreams = combine_upstreams(shares)
                                if not upstreams:
                                    authenticated = False
                                    break
                            else:
                                target_root = sftp_no_folder_root(pool_path, u, _person_named(username, db_path))
                                # no pool yet for its own folder: refused, never the whole storage
                                authenticated = bool(target_root)
                            break
        except Exception:
            ignored("backend.services.rclone_auth_proxy.main")

    # 2. Check user in SQLite users.db
    if not authenticated:
        user = account
        # WebDAV and SFTP have no second-factor step, so accounts with two-factor sign-in (a code,
        # or a passkey: OS10-SEC-5) use a dedicated SFTP/WebDAV account instead of their password.
        if (
            user
            and user.get("status") == "active"
            and not user.get("must_change_password")
            and user.get("role_id") != helper_access.ROLE  # helpers never open files (mkt-g)
            and not smb_has_own_password(user, db_path=db_path)
        ):
            if password and verify_password(password, user.get("password_hash", "")):
                from backend.signin_hours import allowed, from_json

                if not allowed(from_json(user.get("signin_hours_json") or "")):
                    # outside the account's sign-in hours (COMP-13, NSEC-7): refused, but the right
                    # password isn't a failed sign-in, so the address isn't blocked
                    sys.exit(1)
                authenticated = True
                is_admin = user.get("role_id") in ("superadmin", "storage_admin")
                is_read_only = user.get("role_id") == "guest"
                if is_admin:
                    target_root, upstreams = _admin_serves(pool_path, username, user)
                else:
                    target_root = user.get("home_directory") or os.path.join(pool_path, "homes", username.lower())

    if not authenticated:
        if counted_here:
            login_lockout.door_failure(username, bool(account))
        _note_failure()
        sys.exit(1)
    login_lockout.clear(lock_key)

    if upstreams:
        if is_read_only:
            # rclone has no read-only switch for a backend here, and combine can't hold read-only
            # unions: a read-only account gets one folder (it could not sign in at all before)
            print("A read-only account is given one folder only", file=sys.stderr)
            sys.exit(1)
        sys.stdout.write(json.dumps({"type": "combine", "upstreams": upstreams, "_root": ""}))
        sys.stdout.flush()
        sys.exit(0)

    # 4. Resolve root path safely: never the data folder or a folder holding it (SEC-20). A folder
    # that is missing is refused, never made here: a plain folder at a home_directory that may be
    # stale would miss the dataset, limit and snapshots ensure_home gives a home (OS9-FILESMEDIA-16).
    # Never all of the storage instead, and not a failed sign-in.
    root = target_root or pool_path
    if not os.path.isdir(root):
        print(
            f"Sign-in refused for {username}: the folder {root} does not exist. "
            "Open the person in Kiboto's People page to make their home folder again.",
            file=sys.stderr,
        )
        sys.exit(1)
    chroot_base = os.path.join(tempfile.gettempdir(), "kiboto-sftp-chroot")
    if not root.startswith(chroot_base + os.sep) and safe_serve_root(root, pool_path) is None:
        if counted_here:
            login_lockout.door_failure(username, bool(account))
        sys.exit(1)

    # 5. Output rclone backend configuration. rclone's proxy knows no "_read_only" (a true there
    # refused the sign-in, text was ignored): a read-only account gets a union whose only folder is
    # read-only (one folder twice: a union needs two), which lists and reads and refuses every write
    backend_config: dict[str, object] = {"type": "local", "_root": root}
    if is_read_only:
        if '"' in root:
            sys.exit(1)
        backend_config = {"type": "union", "upstreams": f'"{root}:ro" "{root}:ro"', "_root": "/"}
    sys.stdout.write(json.dumps(backend_config))
    sys.stdout.flush()
    sys.exit(0)


if __name__ == "__main__":
    main()
