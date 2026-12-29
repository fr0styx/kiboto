"""What waited for a person's quiet time or daily summary goes out (notifcv-a), from the scheduler.

notif_prefs.hold keeps a message for a person's phone (the Kiboto phone app's pushes, or their own ntfy
topic) or e-mail; once its time has come and the person is not in their quiet time, this sends it:
one message as it was, several as one summary in the person's language.
"""

import time
from typing import Any

from backend.config import logger

SHOWN = 10  # titles listed in a summary


def summary(items: list[dict[str, Any]], lang: str) -> tuple[str, str]:
    """(title, body) of what waited: the one message itself, or the titles of several."""
    from backend import i18n

    if len(items) == 1:
        return str(items[0].get("title") or ""), str(items[0].get("body") or "")
    lines = [f"- {i.get('title') or ''}" for i in items[:SHOWN]]
    if len(items) > SHOWN:
        lines.append(i18n.text("alert.held.more", "And {n} more in the bell.", {"n": len(items) - SHOWN}, lang))
    title = i18n.text("alert.held.title", "Alerts that waited for you: {n}", {"n": len(items)}, lang)
    return title, "\n".join(lines)


def _worst(items: list[dict[str, Any]]) -> str:
    from backend.services.notifications import LEVEL_RANK

    return max((str(i.get("level") or "normal") for i in items), key=lambda lv: LEVEL_RANK.get(lv, 0))


def flush(now: float | None = None) -> dict[str, int]:
    """Sends what is due: {username: messages sent}."""
    from backend.services import notif_prefs, notifications, silences, web_push

    now = time.time() if now is None else now
    due = notif_prefs.take_due(now)
    if not due:
        return {}
    cfg = notifications.load_notification_config()
    out: dict[str, int] = {}
    for username, items in due.items():
        user = notif_prefs.user_of(username)
        items = [i for i in items if not silences.holds(user, i.get("mark"), now)]  # silenced while it waited
        lang = notifications.person_language(username)
        ways: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for item in items:
            ways.setdefault((str(item.get("via") or "push"), str(item.get("to") or "")), []).append(item)
        for (via, to), group in ways.items():
            title, body = summary(group, lang)
            level = _worst(group)
            try:
                if via == "push":
                    url = str(group[0].get("url") or "/") if len(group) == 1 else "/"
                    kinds = {str(i.get("kind") or "") for i in group}
                    kind = kinds.pop() if len(kinds) == 1 else ""  # a kid's added phone takes its own kinds only
                    web_push.notify(title, body, level=level, url=url, users=[username], kind=kind, held=True)
                elif via == "ntfy" and to:
                    notifications._dispatch_ntfy({**cfg, "ntfy_topic": to}, title, body, level)
                elif via == "email" and to and cfg.get("smtp_host"):
                    notifications._dispatch_apprise(notifications.mail_only(cfg, to), title, body, level)
                else:
                    continue
                out[username] = out.get(username, 0) + 1
            except (OSError, ValueError, RuntimeError, KeyError, TypeError):
                logger.warning("[Notify] what waited for %s could not be sent", username, exc_info=True)
    return out
