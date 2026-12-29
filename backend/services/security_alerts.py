"""
Security alerts: important audit events are also sent through the configured
notification channels (ntfy, webhooks, Apprise, Unraid), so an admin hears
about them without reading the audit log.

Called from log_security_event(); sending happens on a background thread and
never blocks or breaks the request. Repeats of the same event by the same
actor are collapsed for 10 minutes.
"""

import logging
import threading
from typing import Any, Optional

from backend.ignored_errors import ignored

logger = logging.getLogger("Kiboto")

# event_type -> (title, level)
ALERT_EVENTS: dict[str, tuple] = {
    "auth.lockout": ("Sign-in locked after repeated failures", "warning"),
    "auth.login.blocked": ("Sign-in attempt on a disabled account", "warning"),
    "auth.login.new_device": ("Sign-in from a new device", "normal"),
    "auth.mfa.disabled": ("Two-factor sign-in turned off", "warning"),
    "user.created": ("User account created", "normal"),
    "user.deleted": ("User account deleted", "warning"),
    "user.role.changed": ("User role changed", "warning"),
    "user.password.changed": ("Password changed", "normal"),
    "api_token.created": ("API token created", "warning"),
    "admin.account.disabled": ("Admin account disabled", "warning"),
    "worm_break_glass_delete": ("Protected (WORM) data deleted", "critical"),
    "confirm.netboot.arm": ("A PC was readied to install over the network", "warning"),
    "confirm.storage.pool.create": ("Storage pool created (disks erased)", "warning"),
    "confirm.storage.pool.delete": ("Storage pool disconnected", "critical"),
    "confirm.system.restore": ("Settings restored from a backup", "warning"),
    "confirm.updates.revert": ("Kiboto reverted to a previous version", "warning"),
    "confirm.users.delete": ("User account deleted", "warning"),
    "security.posture.degraded": ("Security posture score dropped", "warning"),
    "boxes.manage_given": ("Another Kiboto box may now see or manage this one", "warning"),  # ADR 0030
}


def _describe(event_type: str, actor: str | None, ip: str | None, details: dict[str, Any]) -> str:
    parts = []
    if actor:
        parts.append(f"by {actor}")
    if ip:
        parts.append(f"from {ip}")
    for key in ("target", "target_user_id", "username", "role", "new_role", "name", "key", "device"):
        if details.get(key):
            parts.append(f"{key.replace('_', ' ')}: {details[key]}")
    return ", ".join(parts) or event_type


def maybe_alert(
    event_type: str,
    status: str,
    actor_username: str | None = None,
    actor_ip: str | None = None,
    details: dict[str, Any] | None = None,
) -> bool:
    """Sends an alert for events in ALERT_EVENTS. Returns True if one was queued."""
    spec = ALERT_EVENTS.get(event_type)
    if not spec or status not in ("success", "blocked", "warning", "failure"):
        return False
    title, level = spec
    message = _describe(event_type, actor_username, actor_ip, details or {})

    def _send():
        try:
            from backend import i18n
            from backend.services import silences
            from backend.services.notifications import send_notification

            # the event's name in the household's language; who and from where are names (NUX-3)
            slug = event_type.replace("auth.", "signin.").replace(".", "_")
            label = i18n.ref(f"alert.security.{slug}", title)
            send_notification(
                f"Kiboto security: {title}",
                message,
                text={"title_key": "alert.security.title", "params": {"what": label}},
                level=level,
                event_type="security",
                dedup_key=f"sec:{event_type}:{actor_username or ''}:{actor_ip or ''}",
                record=False,  # who signed in from where is not for the shared log (sign-ins have their own table)
                # the administrator's own new device, silenced in their bell: no push about it from here either
                mark=silences.signin_mark(silences.NEW_DEVICE, actor_username or "?")
                if event_type == "auth.login.new_device"
                else None,
            )
        except Exception:
            ignored("backend.services.security_alerts.maybe_alert._send")

    threading.Thread(target=_send, name="security-alert", daemon=True).start()
    return True


def _dispatch_security_alert(
    event_type: str,
    status: str,
    actor_username: str | None = None,
    actor_ip: str | None = None,
    details: dict[str, Any] | None = None,
    actor_id: str | None = None,  # the alert names the account, not its id
) -> bool:
    return maybe_alert(event_type, status, actor_username, actor_ip, details)


from backend import users_db as _users_db_for_alerts  # noqa: E402

_users_db_for_alerts.on_security_event(_dispatch_security_alert)
