"""
One-time hardening for installs upgrading to v1.9.2.

Before v1.9.2 a revoked or disabled user's session could turn into a
superadmin session (SEC-01), and WebDAV authentication has been tightened.
Credentials issued before this version can't be trusted, so on the first start
of this version:

- every session and API token is revoked, and sessions.json* is deleted;
- WebDAV is switched off unless it has a dedicated credential, and its
  "no authentication" option is turned off;
- every local admin account must choose a new password at next login.

A marker file in DATA_DIR makes this run once.
"""

import json
import logging
import os
import sqlite3
import time

from backend import config
from backend.fsutil import atomic_write_json

logger = logging.getLogger("Kiboto")

MARKER_NAME = ".security-upgrade-1.9.2"
ADMIN_ROLES = ("superadmin", "admin")


def _marker_path() -> str:
    return os.path.join(config.DATA_DIR, MARKER_NAME)


def _webdav_has_dedicated_credential(cfg: dict) -> bool:
    password = str(cfg.get("password") or "")
    return len(password) >= 8 and password.lower() != "admin"


def _harden_webdav() -> str:
    from backend.services.webdav_engine import get_webdav_engine

    engine = get_webdav_engine()
    cfg = engine.load_config()
    changes = {}
    if not cfg.get("auth_enabled", True):
        changes["auth_enabled"] = True
    if cfg.get("enabled") and not _webdav_has_dedicated_credential(cfg):
        changes["enabled"] = False
    if changes:
        engine.save_config(changes)
    if changes.get("enabled") is False:
        return "disabled"
    return "auth_forced" if changes else "unchanged"


def _revoke_credentials_and_flag_admins() -> dict:
    from backend.users_db import (
        _SESSION_CACHE,
        _SESSION_CACHE_LOCK,
        _TOKEN_CACHE,
        _TOKEN_CACHE_LOCK,
        users_db_session,
    )

    with users_db_session(None) as conn:
        sessions = conn.execute("DELETE FROM sessions").rowcount
        tokens = conn.execute("DELETE FROM api_tokens").rowcount
        placeholders = ",".join("?" for _ in ADMIN_ROLES)
        admins = conn.execute(
            f"UPDATE users SET must_change_password = 1 WHERE role_id IN ({placeholders}) "
            "AND COALESCE(idp_type, 'local') = 'local' AND status = 'active'",
            ADMIN_ROLES,
        ).rowcount
    with _SESSION_CACHE_LOCK:
        _SESSION_CACHE.clear()
    with _TOKEN_CACHE_LOCK:
        _TOKEN_CACHE.clear()
    return {"sessions": sessions, "api_tokens": tokens, "admins_flagged": admins}


def run_once() -> bool:
    """Applies the v1.9.2 hardening if it hasn't run on this install. Returns True if it ran."""
    marker = _marker_path()
    if os.path.exists(marker):
        return False

    from backend.auth import purge_legacy_session_files

    purge_legacy_session_files()
    result = _revoke_credentials_and_flag_admins()
    try:
        result["webdav"] = _harden_webdav()
    except Exception as e:  # never block startup on WebDAV config
        logger.error(f"[SecurityUpgrade] Could not harden WebDAV config: {e}")
        result["webdav"] = f"error: {e}"

    logger.warning(
        "[SecurityUpgrade] v1.9.2 one-time hardening: revoked {sessions} sessions and {api_tokens} API "
        "tokens, {admins_flagged} admin account(s) must set a new password, WebDAV {webdav}.".format(**result)
    )
    try:
        from backend.state import add_event

        msg = (
            "Security update applied: everyone was signed out, API tokens were revoked "
            "and admins must choose a new password."
        )
        if result["webdav"] == "disabled":
            msg += " WebDAV was turned off; re-enable it in Settings if you use it."
        # a new install has nobody to sign out and nothing to revoke: no entry saying so on day one
        if result.get("sessions") or result.get("api_tokens") or result["webdav"] == "disabled":
            add_event("warning", "Security update (v1.9.2)", msg, details=result)
    except Exception as e:
        logger.debug(f"[SecurityUpgrade] Could not record event: {e}")

    try:
        atomic_write_json(marker, {"applied_at": time.time(), **result})  # owner-only (0600)
    except OSError as e:
        logger.error(f"[SecurityUpgrade] Could not write marker {marker}: {e}")
    return True


# ---------------------------------------------------------------------------------------------
# v1.10.2: state left behind by the weaknesses fixed in this release (Batch 0)
# ---------------------------------------------------------------------------------------------
MARKER_1_10_2 = ".security-upgrade-1.10.2"
KNOWLEDGE_ROLES = ("storage_admin", "app_operator", "backup_operator", "share_user")


def _grant_knowledge_scope() -> int:
    """System roles that use Ask Kib get ai:knowledge:read, now needed to read files over MCP."""
    from backend.users_db import users_db_session

    changed = 0
    with users_db_session(None) as conn:
        for role_id in KNOWLEDGE_ROLES:
            row = conn.execute("SELECT scopes_json FROM roles WHERE id = ? AND is_system = 1", (role_id,)).fetchone()
            if not row:
                continue
            scopes = json.loads(row["scopes_json"] or "[]")
            if "ai:knowledge:read" not in scopes:
                scopes.append("ai:knowledge:read")
                conn.execute("UPDATE roles SET scopes_json = ? WHERE id = ?", (json.dumps(scopes), role_id))
                changed += 1
    return changed


def _revoke_stale_wildcard_tokens() -> int:
    """'Everything' tokens whose owner is no longer a superadmin (they were never capped before)."""
    from backend.users_db import forget_cached_tokens, users_db_session

    revoked = 0
    with users_db_session(None) as conn:
        rows = conn.execute(
            "SELECT t.token_id, t.scopes_json, r.scopes_json AS role_scopes FROM api_tokens t "
            "JOIN users u ON t.user_id = u.id LEFT JOIN roles r ON u.role_id = r.id"
        ).fetchall()
        for row in rows:
            token_scopes = json.loads(row["scopes_json"] or "[]")
            role_scopes = json.loads(row["role_scopes"] or "[]")
            if "*" in token_scopes and "*" not in role_scopes:
                conn.execute("DELETE FROM api_tokens WHERE token_id = ?", (row["token_id"],))
                revoked += 1
    if revoked:
        forget_cached_tokens()
    return revoked


def _seal_backup_passphrases() -> int:
    from backend import secret_box
    from backend.services.backup_engine import BACKUP_JOBS_FILE, get_backup_jobs

    jobs = get_backup_jobs()
    sealed = 0
    for job in jobs:
        value = str(job.get("encryption_password") or "")
        if value and not secret_box.is_sealed(value):
            job["encryption_password"] = secret_box.seal(value)
            sealed += 1
    if sealed:
        atomic_write_json(BACKUP_JOBS_FILE, jobs)
    return sealed


def run_1_10_2_once() -> bool:
    """Cleans up after the Batch 0 fixes once per install. Returns True if it ran."""
    marker = os.path.join(config.DATA_DIR, MARKER_1_10_2)
    if os.path.exists(marker):
        return False
    result: dict = {}
    for key, step in (
        ("roles_granted_knowledge", _grant_knowledge_scope),
        ("wildcard_tokens_revoked", _revoke_stale_wildcard_tokens),
        ("backup_passphrases_sealed", _seal_backup_passphrases),
    ):
        try:
            result[key] = step()
        except Exception as e:  # one failed step must not block startup or the others
            logger.error(f"[SecurityUpgrade] 1.10.2 step {key} failed: {e}")
            result[key] = f"error: {e}"
    try:
        from backend.services.webdav_engine import get_webdav_engine

        get_webdav_engine().ensure_config_defaults()  # turns sign-in back on, resets an unsafe folder
    except Exception as e:
        logger.error(f"[SecurityUpgrade] 1.10.2 WebDAV check failed: {e}")
    logger.warning("[SecurityUpgrade] v1.10.2 one-time cleanup: %s", result)
    try:
        from backend.state import add_event

        msg = (
            "Security update applied. If anyone other than you could manage shares or containers, "
            "review your API tokens and turn two-factor sign-in off and on again to get a new code."
        )
        revoked = result.get("wildcard_tokens_revoked")
        if isinstance(revoked, int) and revoked:
            msg += f" {revoked} API token(s) of accounts that are no longer superadmins were revoked."
        # only an install that had tokens or sealed passphrases to clean up gets the entry
        sealed = result.get("backup_passphrases_sealed")
        if (isinstance(revoked, int) and revoked) or (isinstance(sealed, int) and sealed):
            add_event("warning", "Security update (v1.10.2)", msg, details=result)
    except Exception as e:
        logger.debug(f"[SecurityUpgrade] Could not record event: {e}")
    try:
        atomic_write_json(marker, {"applied_at": time.time(), **result})
    except OSError as e:
        logger.error(f"[SecurityUpgrade] Could not write marker {marker}: {e}")
    return True


MARKER_1_12 = ".security-upgrade-1.12-smb-two-factor"


def run_1_12_once() -> int:
    """1.12 (D11, SEC-28): accounts that already had two-factor sign-in stop reaching SMB with
    their account password; each makes a network share password in People. Returns how many."""
    from backend.users_db import seal_smb_for_existing_two_factor

    n = seal_smb_for_existing_two_factor(os.path.join(config.DATA_DIR, MARKER_1_12))
    if n:
        logger.warning("[SecurityUpgrade] 1.12: %s two-factor account(s) need a network share password", n)
    return n


MARKER_SMB_SECOND_STEP = ".security-upgrade-passkey-smb"
SMB_SEAL_TITLE = "Your shared folders need their own password"
SMB_SEAL_TEXT = (
    "You sign in to Kiboto with a passkey, so your account password no longer opens the shared "
    "folders over the network. Make a shared folders password in Settings, Security, Two-step "
    "sign-in; mapped drives ask for it."
)


def run_passkey_smb_once() -> list[str]:
    """OS10-SEC-5: people who already had a passkey as their second step stop reaching SMB with
    their account password, as a code's owners did in 1.12; each is told (their own alert route or
    mail) and makes a shared folders password in Security. Returns their names."""
    from backend.services.notifications import alert_text, notify_person
    from backend.users_db import seal_smb_for_existing_passkeys

    people = seal_smb_for_existing_passkeys(os.path.join(config.DATA_DIR, MARKER_SMB_SECOND_STEP))
    for name in people:
        # in the person's own language (A11-UX-15: the last notice that went out in English only)
        notify_person(name, SMB_SEAL_TITLE, SMB_SEAL_TEXT, text=alert_text("smb_seal"))
    if people:
        logger.warning("[SecurityUpgrade] %s passkey account(s) need a shared folders password", len(people))
    return people


MARKER_2_0_2 = ".security-upgrade-2.0.2-family-shares"


def run_2_0_2_once() -> list[str]:
    """2.0.2 (decision B2): on an install upgraded from an earlier version, kids and guests who
    could still open every shared folder get only the folders shared with them, as the security
    check's fix does, and an alert names them. Runs once: a later choice to open folders to them
    is kept. Returns the people it changed."""
    marker = os.path.join(config.DATA_DIR, MARKER_2_0_2)
    if os.path.exists(marker):
        return []
    from backend.services import safe_defaults_advisor

    people: list[str] = []
    try:
        finding = safe_defaults_advisor.family_share_finding()
        if finding:
            people = sorted(p for p in str(finding["params"]["people"]).split(", ") if p)
            safe_defaults_advisor.close_family_shares()
            from backend.state import add_event, event_text

            add_event(
                "warning",
                "Kids and guests: only the folders you share",
                f"Kiboto 2.0.2 closed the default that let kids and guests open every shared folder. "
                f"{', '.join(people)} now open only the folders shared with them; share a folder with "
                f"them in Shared folders.",
                event_text("family_shares_closed", people=", ".join(people)),
            )
            logger.warning("[SecurityUpgrade] 2.0.2: kids and guests now open only shared folders: %s", people)
    except (OSError, ValueError, KeyError, RuntimeError):
        logger.warning(
            "[SecurityUpgrade] 2.0.2: family share defaults not changed; trying at the next start", exc_info=True
        )
        return []
    atomic_write_json(marker, {"at": time.time(), "people": people})
    return people


MARKER_ACTIVITY_FILES = ".security-upgrade-activity-files"


def run_activity_files_once(db_path: str | None = None) -> bool:
    """Storage admins read file changes in shared folders only (9 Dec answers): on an install from
    before, Kiboto's own Storage admin role trades audit:read (everyone's sign-ins, devices and
    addresses) for activity:files. Runs once, so a household that gives the role audit:read again
    keeps that choice. True when the role was changed now."""
    marker = os.path.join(config.DATA_DIR, MARKER_ACTIVITY_FILES)
    if os.path.exists(marker):
        return False
    from backend.users_db import forget_cached_tokens, users_db_session

    changed = False
    try:
        with users_db_session(db_path) as conn:
            row = conn.execute("SELECT scopes_json FROM roles WHERE id = 'storage_admin' AND is_system = 1").fetchone()
            scopes = json.loads(row["scopes_json"] or "[]") if row else []
            if "audit:read" in scopes:
                scopes = [s for s in scopes if s != "audit:read"]
                if "activity:files" not in scopes:
                    scopes.append("activity:files")
                conn.execute("UPDATE roles SET scopes_json = ? WHERE id = 'storage_admin'", (json.dumps(scopes),))
                changed = True
    except (sqlite3.Error, ValueError, OSError):
        logger.warning("[SecurityUpgrade] Storage admins' activity right not changed; trying at the next start")
        return False
    if changed:
        forget_cached_tokens()  # cached tokens carry the role's old scopes
        logger.info("[SecurityUpgrade] Storage admins now read file changes in shared folders only.")
    atomic_write_json(marker, {"at": time.time(), "changed": changed})
    return changed


def end_forever_tokens_at_start() -> int:
    """Every token ends (at most a year after it was made): tokens made before that get an end a
    year from now, and the owner is told once how many. Later starts find none and say nothing."""
    from backend.users_db import TOKEN_MAX_DAYS, end_forever_tokens

    try:
        count = end_forever_tokens()
    except (OSError, RuntimeError, ValueError, sqlite3.Error):
        logger.warning(
            "[SecurityUpgrade] Tokens without an end were not changed; trying at the next start", exc_info=True
        )
        return 0
    if count:
        from backend.state import add_event, event_text

        add_event(
            "warning",
            "Tokens now end",
            f"{count} token(s) for scripts and apps never ended. Each now ends in {TOKEN_MAX_DAYS} days "
            "unless it is used: a token in use renews itself.",
            event_text("tokens_given_an_end", count=count, days=TOKEN_MAX_DAYS),
        )
        logger.warning("[SecurityUpgrade] %d token(s) without an end now end in %d days", count, TOKEN_MAX_DAYS)
    return count
