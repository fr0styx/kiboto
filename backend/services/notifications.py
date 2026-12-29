import json
import os
import sqlite3
import subprocess
import time
import urllib.parse
from typing import Any

import httpx

from backend.ignored_errors import ignored

_http_client: httpx.Client | None = None


def get_http_client() -> httpx.Client:
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.Client(
            timeout=8.0,
            limits=httpx.Limits(max_keepalive_connections=5, max_connections=10),
            # a redirect could lead past the address check (ssrf_guard) to this machine itself
            follow_redirects=False,
        )
    return _http_client


def close_notification_client() -> None:
    global _http_client
    if _http_client is not None and not _http_client.is_closed:
        try:
            _http_client.close()
        except Exception:
            ignored("backend.services.notifications.close_notification_client")
        _http_client = None


from backend import secret_box
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, json_locked, locked_json, read_json
from backend.services import alert_choices, silences

COOLDOWN_S = 1800  # between two alerts of the same key, unless the settings say otherwise
NOTIFICATIONS_FILE = os.path.join(DATA_DIR, "notifications.json")

MASK_PLACEHOLDER = "********"
SECRET_FIELDS = {"smtp_pass", "telegram_bot_token", "ntfy_token", "discord_webhook_url", "webhook_url", "apprise_urls"}

DEFAULT_NOTIFICATION_CONFIG: dict[str, Any] = {
    "enabled": False,
    # pushes to phones with Kiboto: they go also where no service was ever set up, so only a person who turns
    # "Send alerts" off stops them with it (switch_sending)
    "push_enabled": True,
    # Host fallback
    "unraid_notify": True,
    # Discord
    "discord_enabled": False,
    "discord_webhook_url": "",
    # Telegram
    "telegram_enabled": False,
    "telegram_bot_token": "",
    "telegram_chat_id": "",
    # Email / SMTP
    "email_enabled": False,
    "smtp_host": "",
    "smtp_port": 587,
    "smtp_user": "",
    "smtp_pass": "",
    "smtp_tls": True,
    "email_from": "",
    "email_to": "",
    # ntfy
    "ntfy_enabled": False,
    "ntfy_url": "https://ntfy.sh",
    "ntfy_topic": "",
    "ntfy_token": "",
    # Generic Webhook
    "webhook_enabled": False,
    "webhook_url": "",
    # Apprise Raw URLs
    "apprise_enabled": True,
    "apprise_urls": [],
    # Event triggers
    "notify_on_smart": True,
    "notify_on_temp": True,
    "notify_on_fan": True,
    "notify_on_ups": True,
    "notify_on_copy": True,
    "notify_on_container": True,
    "notify_on_backup": True,
    # Drive Health's switch per kind of drive alert, under "All drive alerts" (notify_on_smart)
    "drive_alert_verdict": True,
    "drive_alert_check": True,
    "drive_alert_hot": True,
    "drive_alert_life": True,  # an SSD under 10 % life left (drivecv-c)
    "drive_alert_list": False,  # a drive gone missing or a new one (drivecv-c; off, as its board)
    # Thresholds
    "hdd_temp_threshold": 50,
    "cpu_temp_threshold": 80,
    # Cooldown in seconds per event key (30 minutes default)
    "cooldown_seconds": COOLDOWN_S,
    # Daily digest (Batch 6): critical alerts go out at once, everything else in one summary
    "digest_mode": "off",  # "off" or "daily"
    "digest_hour": 8,
    "weekly_report": True,  # a health summary on Sunday mornings (B12a, FEAT-05)
    "drive_digest": False,  # a drive report on the 1st of the month (services/drive_digest.py)
    "language": "en",  # the language alerts are written in (NUX-3)
}

DIGEST_FILE = os.path.join(DATA_DIR, "notification_digest.json")
OUTBOX_FILE = os.path.join(DATA_DIR, "notification_outbox.json")
# an alert whose channels all failed is tried again after these waits, then given up (REL-22)
RETRY_DELAYS = (60, 300, 900, 3600, 3600, 3600)
OUTBOX_MAX = 200
ROUTES_FILE = os.path.join(DATA_DIR, "notification_routes.json")
URGENT_LEVELS = ("critical", "alert", "error")
ROUTABLE_EVENTS = (
    "smart",
    "storage",
    "temp",
    "fan",
    "ups",
    "copy",
    "container",
    "backup",
    "security",
    "health",
    "camera",
    "general",
)
_LEVEL_RANK = {"info": 0, "normal": 0, "warning": 1, "warn": 1, "critical": 2, "alert": 2, "error": 2}
LEVEL_RANK = _LEVEL_RANK  # how serious each level is (notif_held picks the worst of a summary)

# Drive Health's own alert switches (drivecv-b): each kind of drive alert, told apart by the key
# its sender gives it (drive_alerts.on_verdict, disks._alert_smart_failed,
# drive_alerts.check_temperatures, drive_alerts.on_wear, drive_alerts.check_drive_list). "All
# drive alerts" (notify_on_smart) is above every kind, a drive's heat included; a CPU's heat is
# not a drive alert.
DRIVE_ALERT_KINDS = (
    ("drive_verdict_", "drive_alert_verdict"),
    ("smart_failure_", "drive_alert_check"),
    ("drive_temp_", "drive_alert_hot"),
    ("monlevel:drive_temp:", "drive_alert_hot"),  # the same alert, at levels of the household's own
    ("drive_life_", "drive_alert_life"),
    ("drive_list_", "drive_alert_list"),
)


def drive_alert_off(cfg: dict[str, Any], dedup_key: str) -> str:
    """Why a drive alert is not sent ("<switch>_disabled"), or "" when it goes (or is no drive alert)."""
    for prefix, key in DRIVE_ALERT_KINDS:
        if str(dedup_key or "").startswith(prefix):
            if not cfg.get("notify_on_smart", True):
                return "smart_disabled"
            return "" if cfg.get(key, DEFAULT_NOTIFICATION_CONFIG.get(key, True)) else f"{key}_disabled"
    return ""


# Alert tracking for deduplication: key -> {"last_sent": float, "last_level": str}
_alert_history: dict[str, dict[str, Any]] = {}


def alert_text(alert: str, **params: Any) -> dict[str, Any]:
    """The message keys of alert.<name> (.title and .msg) with their values, for send_notification's
    `text` and an activity-log entry's details (NUX-3)."""
    return {"title_key": f"alert.{alert}.title", "msg_key": f"alert.{alert}.msg", "params": params}


def in_household_language(title: str, message: str, text: dict[str, Any]) -> tuple[str, str]:
    """title and message in alert_language(), from text's keys; unchanged in English."""
    return in_language(title, message, text, alert_language())


def in_language(title: str, message: str, text: dict[str, Any] | None, lang: str) -> tuple[str, str]:
    """title and message in lang, from text's keys ({title_key, msg_key, params}); unchanged in
    English or without keys."""
    if not text or lang == "en":
        return title, message
    from backend import i18n

    params = text.get("params") or {}
    if text.get("title_key"):
        title = i18n.text(str(text["title_key"]), title, params, lang)
    if text.get("msg_key"):
        message = i18n.text(str(text["msg_key"]), message, params, lang)
    return title, message


def alert_language() -> str:
    """The language the household's alerts are written in (NUX-3): English unless set."""
    from backend.i18n import LANGS

    lang = str(load_notification_config().get("language") or "en")
    return lang if lang in LANGS else "en"


def person_language(username: str) -> str:
    """The language a message to one person is written in (OS10-UI-8): the one they chose for their
    notifications (the Notification Center's "Write them in"), else for Kiboto, else the household's."""
    from backend.services.notif_prefs import language_of
    from backend.services.outside_page import person_language as chosen

    return language_of(username) or chosen(username) or alert_language()


def load_notification_config() -> dict[str, Any]:
    cfg = dict(DEFAULT_NOTIFICATION_CONFIG)
    loaded = read_json(NOTIFICATIONS_FILE, {})
    if isinstance(loaded, dict):
        cfg.update(loaded)
    if type(cfg["cooldown_seconds"]) not in (int, float):  # changed by hand: no alert is lost over it
        cfg["cooldown_seconds"] = COOLDOWN_S
    return secret_box.unseal_fields(cfg, SECRET_FIELDS)  # sealed in the file (OS9-SECURITY-11)


def seal_stored() -> int:
    """Once: channel secrets saved in plain text before they were sealed are sealed now."""
    return secret_box.seal_file_fields(NOTIFICATIONS_FILE, SECRET_FIELDS)


def mask_notification_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of the notification config with secrets masked for safe UI display."""
    masked = dict(cfg)
    for field in SECRET_FIELDS:
        val = masked.get(field)
        if val:
            if isinstance(val, list):
                masked[field] = [MASK_PLACEHOLDER if v else "" for v in val]
            else:
                masked[field] = MASK_PLACEHOLDER
    return masked


def unmask_notification_config(new_cfg: dict[str, Any], existing_cfg: dict[str, Any]) -> dict[str, Any]:
    """Restore existing secret values if the caller sent back the MASK_PLACEHOLDER."""
    resolved = dict(new_cfg)
    for field in SECRET_FIELDS:
        val = resolved.get(field)
        if val == MASK_PLACEHOLDER:
            resolved[field] = existing_cfg.get(field, "")
        elif isinstance(val, list):
            exist_list = existing_cfg.get(field, [])
            resolved[field] = [
                exist_list[i] if (i < len(exist_list) and v == MASK_PLACEHOLDER) else v for i, v in enumerate(val)
            ]
    return resolved


@json_locked(lambda *a, **k: NOTIFICATIONS_FILE)
def save_notification_config(cfg: dict[str, Any]) -> None:
    existing = load_notification_config()
    # keys the caller did not send keep their saved value (a field the form doesn't know about
    # is not reset to its default)
    merged = {**existing, **unmask_notification_config(cfg, existing)}
    atomic_write_json(NOTIFICATIONS_FILE, secret_box.seal_fields(merged, SECRET_FIELDS))


def switch_sending(on: bool, by_hand: bool) -> dict[str, bool]:
    """What the switch "Send alerts" (`enabled`) changes for phones, to be saved with it. It was only about e-mail
    and the other services, and is off on every Kiboto that never set one up, whose phones get their pushes all the
    same. So a saved "off" says nothing about them: only somebody who turns the switch itself from on to off
    (`by_hand`, which its page says and no saved form holds) stops them. Turned on, they are told again."""
    if on:  # also when it was on already: an older Kiboto that turned it on left the phones off
        return {"push_enabled": True}
    was = bool(load_notification_config().get("enabled", False))
    return {"push_enabled": False} if was and by_hand else {}


def nobody_is_told(cfg: dict[str, Any]) -> bool:
    """Whether "Send alerts" was turned off for phones too: then no alert leaves Kiboto. What is
    meant for one person (a reminder, a new sign-in, news about them) does not come through here and still goes."""
    return not cfg.get("enabled", False) and not cfg.get("push_enabled", True)


def _a_service_is_set_up(cfg: dict[str, Any]) -> bool:
    """Whether an alert has a service to go to: the senders of _dispatch_shared, as they are set up."""
    from backend.services import unraid_api

    return bool(
        (cfg.get("ntfy_enabled") and cfg.get("ntfy_topic"))
        or (cfg.get("webhook_enabled") and cfg.get("webhook_url"))
        or build_apprise_urls(cfg)
        or (cfg.get("unraid_notify", True) and (_find_unraid_notify() or unraid_api.configured()))
    )


def who_gets(cfg: dict[str, Any], kind: str, level: str) -> dict[str, bool]:
    """Whether an alert of this kind gets to somebody, by the same steps that send it: {services: "Send alerts" is on
    and one is set up, phones: a phone, people: somebody's own ntfy topic or e-mail}. What waits for the end of
    a quiet time counts, and a silence, which is about one card, does not."""
    from backend.services import web_push

    if nobody_is_told(cfg):
        return {"services": False, "phones": False, "people": False}
    return {
        "services": bool(cfg.get("enabled", False)) and _a_service_is_set_up(cfg),
        "phones": bool(cfg.get("push_enabled", True)) and web_push.reaches_a_phone(kind, level),
        "people": bool(_people_who_get(cfg, kind, level)),
    }


def who_is_told(cfg: dict[str, Any]) -> dict[str, bool]:
    """Who gets any of the household's alerts at all, as who_gets says it."""
    told = {"services": False, "phones": False, "people": False}
    for kind in ROUTABLE_EVENTS:
        if kind != "camera":  # only for who may see that camera, and nothing that breaks
            told = {way: yes or told[way] for way, yes in who_gets(cfg, kind, "critical").items()}
    return told


def turn_on(switches: list[str]) -> None:
    """Turns switches of the saved settings on and writes nothing else: a level nobody chose stays the one the
    collector uses without a saved one, so the light bar does not change with a push that is switched on."""
    with locked_json(NOTIFICATIONS_FILE):
        saved = read_json(NOTIFICATIONS_FILE, {}) or {}
        atomic_write_json(NOTIFICATIONS_FILE, {**saved, **dict.fromkeys(switches, True)})


def build_apprise_urls(cfg: dict[str, Any]) -> list[str]:
    """Synthesize structured channel credentials into standard Apprise URL schemas. ntfy and the
    webhook are left out: they have senders of their own (_dispatch_ntfy, _dispatch_webhook), and
    with them here too every alert reached ntfy twice whenever mail, Discord or Telegram was on."""
    urls: list[str] = []

    # 1. Discord
    if cfg.get("discord_enabled") and cfg.get("discord_webhook_url"):
        d_url = cfg.get("discord_webhook_url", "").strip()
        if d_url:
            urls.append(d_url)

    # 2. Telegram: tgram://{bot_token}/{chat_id}
    if cfg.get("telegram_enabled"):
        token = cfg.get("telegram_bot_token", "").strip()
        chat_id = cfg.get("telegram_chat_id", "").strip()
        if token and chat_id:
            # Ensure chat_id has leading '-' or numbers preserved
            urls.append(f"tgram://{token}/{chat_id}")

    # 3. Email / SMTP: mailto://user:pass@host:port?to=recipients&from=sender
    if cfg.get("email_enabled") and cfg.get("smtp_host"):
        host = cfg.get("smtp_host", "").strip()
        port = cfg.get("smtp_port", 587)
        user = urllib.parse.quote_plus(cfg.get("smtp_user", "").strip())
        pwd = urllib.parse.quote_plus(cfg.get("smtp_pass", "").strip())
        auth = f"{user}:{pwd}@" if user and pwd else (f"{user}@" if user else "")
        proto = "mailtos" if cfg.get("smtp_tls", True) else "mailto"
        to_addr = cfg.get("email_to", "").strip()
        from_addr = cfg.get("email_from", "").strip()

        params = []
        if to_addr:
            params.append(f"to={urllib.parse.quote_plus(to_addr)}")
        if from_addr:
            params.append(f"from={urllib.parse.quote_plus(from_addr)}")

        query = f"?{'&'.join(params)}" if params else ""
        urls.append(f"{proto}://{auth}{host}:{port}{query}")

    # 4. Raw Apprise URLs: the dialog's "Enable this channel" was ignored and they always sent (SET-14)
    raw_urls = cfg.get("apprise_urls", []) if cfg.get("apprise_enabled", True) else []
    if isinstance(raw_urls, str):
        raw_urls = [raw_urls]
    for r in raw_urls:
        if isinstance(r, str) and r.strip():
            urls.append(r.strip())

    return urls


def channels_set(cfg: dict[str, Any]) -> bool:
    """Whether any channel would carry an alert: Apprise's, ntfy or the webhook."""
    return bool(
        build_apprise_urls(cfg)
        or (cfg.get("ntfy_enabled") and str(cfg.get("ntfy_topic") or "").strip())
        or (cfg.get("webhook_enabled") and str(cfg.get("webhook_url") or "").strip())
    )


def active_channel_names(cfg: dict[str, Any]) -> list[str]:
    """Human-readable names of currently enabled notification channels (no credentials or URLs)."""
    names: list[str] = []
    if cfg.get("discord_enabled") and str(cfg.get("discord_webhook_url") or "").strip():
        names.append("Discord")
    if (
        cfg.get("telegram_enabled")
        and str(cfg.get("telegram_bot_token") or "").strip()
        and str(cfg.get("telegram_chat_id") or "").strip()
    ):
        names.append("Telegram")
    if cfg.get("email_enabled") and str(cfg.get("smtp_host") or "").strip() and str(cfg.get("email_to") or "").strip():
        names.append("Email")
    if cfg.get("ntfy_enabled") and str(cfg.get("ntfy_topic") or "").strip():
        names.append("ntfy")
    if cfg.get("webhook_enabled") and str(cfg.get("webhook_url") or "").strip():
        names.append("Webhook")
    if cfg.get("apprise_enabled", True) and any(
        isinstance(u, str) and u.strip() for u in (cfg.get("apprise_urls") or [])
    ):
        names.append("Apprise")
    if cfg.get("unraid_notify", True) and _find_unraid_notify():
        names.append("Unraid")
    return names


def _find_unraid_notify() -> str | None:
    candidates = [
        "/usr/local/emhttp/webGui/scripts/notify",
        "/host/usr/local/emhttp/webGui/scripts/notify",
    ]
    for c in candidates:
        if os.path.exists(c) and os.access(c, os.X_OK):
            return c
    return None


def _dispatch_unraid(script: str, title: str, message: str, level: str) -> bool:
    unraid_level = "normal"
    if level in ("warning", "warn"):
        unraid_level = "warning"
    elif level in ("critical", "alert", "error"):
        unraid_level = "alert"

    try:
        subprocess.run(
            [script, "-e", "Kiboto", "-s", title, "-d", message, "-i", unraid_level],
            check=False,
            capture_output=True,
            timeout=5,
        )
        return True
    except Exception as e:
        logger.warning(f"[NOTIFY] Unraid notify failed: {e}")
        return False


def _dispatch_ntfy(cfg: dict[str, Any], title: str, message: str, level: str) -> bool:
    topic = cfg.get("ntfy_topic", "").strip()
    if not topic:
        return False

    base_url = cfg.get("ntfy_url", "https://ntfy.sh").rstrip("/")
    url = f"{base_url}/{topic}"

    priority_map = {
        "normal": "3",
        "info": "3",
        "warning": "4",
        "warn": "4",
        "critical": "5",
        "alert": "5",
        "error": "5",
    }
    priority = priority_map.get(level, "3")

    tags_map = {
        "normal": "information_source",
        "info": "information_source",
        "warning": "warning",
        "warn": "warning",
        "critical": "rotating_light,skull",
        "alert": "rotating_light",
        "error": "x",
    }
    tags = tags_map.get(level, "bell")

    # httpx sends headers as ASCII: a title with any other letter (a degree sign, an umlaut, a
    # share's Chinese name) failed whole and the alert was lost. ntfy takes it as ?title= too.
    title = " ".join(str(title).split())
    headers = {"Priority": priority, "Tags": tags}
    params = None
    if title.isascii():
        headers["Title"] = title
    else:
        params = {"title": title}
    token = cfg.get("ntfy_token", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        client = get_http_client()
        resp = client.post(url, content=message.encode("utf-8"), headers=headers, params=params)
        return resp.status_code in (200, 201, 204)
    except Exception as e:
        logger.warning(f"[NOTIFY] ntfy push failed: {e}")
        return False


def _dispatch_webhook(cfg: dict[str, Any], title: str, message: str, level: str) -> bool:
    url = cfg.get("webhook_url", "").strip()
    if not url:
        return False

    if "discord.com/api/webhooks" in url or "discordapp.com/api/webhooks" in url:
        color_map = {
            "normal": 0x25C2A0,
            "info": 0x25C2A0,
            "warning": 0xF59E0B,
            "warn": 0xF59E0B,
            "critical": 0xEF4444,
            "alert": 0xEF4444,
            "error": 0xEF4444,
        }
        color = color_map.get(level, 0x25C2A0)
        payload = {
            "username": "Kiboto",
            "embeds": [
                {
                    "title": title,
                    "description": message,
                    "color": color,
                    "footer": {"text": "Kiboto Hardware Suite"},
                    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
            ],
        }
    else:
        payload = {
            "event": "kiboto_alert",
            "title": title,
            "message": message,
            "level": level,
            "timestamp": time.time(),
        }

    try:
        client = get_http_client()
        resp = client.post(url, json=payload)
        return resp.status_code in (200, 201, 204)
    except Exception as e:
        logger.warning(f"[NOTIFY] Webhook POST failed: {e}")
        return False


def _dispatch_apprise(cfg: dict[str, Any], title: str, message: str, level: str) -> bool:
    urls = build_apprise_urls(cfg)
    if not urls:
        return False

    import apprise  # loaded by the first message it sends, not by Kiboto's start (backend memory at rest)

    apobj = apprise.Apprise()
    for u in urls:
        try:
            apobj.add(u)
        except Exception as e:
            logger.warning(f"[NOTIFY] Could not add Apprise URL '{u}': {e}")

    if not len(apobj):
        return False

    notify_type = apprise.NotifyType.INFO
    if level in ("warning", "warn"):
        notify_type = apprise.NotifyType.WARNING
    elif level in ("critical", "alert", "error"):
        notify_type = apprise.NotifyType.FAILURE

    try:
        result = apobj.notify(
            body=message,
            title=title,
            notify_type=notify_type,
        )
        return bool(result)
    except Exception as e:
        logger.warning(f"[NOTIFY] Apprise push failed: {e}")
        return False


def send_notification(
    title: str | dict[str, Any],
    message: str = "",
    level: str = "normal",
    event_type: str = "general",
    dedup_key: str = "",
    text: dict[str, Any] | None = None,
    record: bool = True,
    deliver: bool = True,
    url: str = "/",
    entry: dict[str, Any] | None = None,
    mark: dict[str, Any] | None = None,
    ways: dict[str, bool] | None = None,
) -> dict[str, Any]:
    """
    Dispatch a notification to all configured channels with rate limiting and deduplication.
    Supports either positional args (title, message, level) or a single dictionary payload.
    `text` ({title_key, msg_key, params}) writes it in the household's language (NUX-3); the
    English title and message are used as they are when that language is English.

    Every alert is also an entry in the event log (SET-13), whatever channels are set up: a
    caller that writes its own entry for the same thing turns `record` off. With `deliver` off,
    only the entry is written (a job whose own "notify" is off still shows in the log). `url` is
    where a tap on a phone's push leads (a page's own address, "/#/vms/why/<id>").

    Who silenced the alert's card gets no push and no e-mail of it (silences.py); the shared channels
    and everybody else do. A caller that wrote the entry itself, with another level or text than it
    sends, names it in `entry` ({level, details}), so that both are the same alert; `mark` is for one
    that has no entry at all.

    What the household chose for the alert (alert_choices.py) comes first: turned off it is neither written nor
    sent, and History only is only written. `ways` ({phone, email}) are the switches of an alert the household
    made itself: they decide instead of the switch for its kind. Everything that is not a phone goes by `email`.
    """
    if isinstance(title, dict):
        d = title
        title = str(d.get("title", "Kiboto Notification"))
        message = str(d.get("message", ""))
        level = str(d.get("level", "normal"))
        event_type = str(d.get("event_type", d.get("type", "general")))
        dedup_key = str(d.get("dedup_key", ""))
        text = d.get("text") if isinstance(d.get("text"), dict) else None
        record = bool(d.get("record", True))
        deliver = bool(d.get("deliver", True))
        camera = str(d.get("camera") or "")
        url = str(d.get("url") or "/")
        entry = d.get("entry") if isinstance(d.get("entry"), dict) else None
    else:
        camera = ""
    cfg = load_notification_config()
    about = (entry or {}).get("details") or text
    try:
        place, may_send = alert_choices.place_of(about), alert_choices.may_send(about)
    except CHOICE_ERRORS:  # whatever is wrong with the choices, no alert is lost over it
        ignored("backend.services.notifications: the household's choice for an alert; it is told")
        place, may_send = alert_choices.TELL, True
    if place == alert_choices.OFF:
        return {"dispatched": False, "reason": "turned off"}
    if record:
        _record_in_log(str(title), str(message), level, event_type, dedup_key, text, cfg)
    if not deliver or place == alert_choices.HISTORY:
        return {"dispatched": False, "reason": "recorded only"}
    if not may_send:
        return {"dispatched": False, "reason": "not sent"}
    if nobody_is_told(cfg):
        return {"dispatched": False, "reason": "disabled"}
    english = (str(title), str(message))
    mark = mark or silences.mark_of(entry or _log_entry(*english, level, event_type, text))
    if text:
        title, message = in_household_language(str(title), str(message), text)

    # Phones with the app installed get alerts even if no other channel is set up (M1)
    push_on = False
    if cfg.get("push_enabled", True):
        try:
            from backend.services import web_push

            push_on = bool(web_push.subscriptions())
        except Exception:
            logger.debug("notifications: push unavailable", exc_info=True)
    if ways is not None:
        push_on = push_on and ways["phone"]
        cfg = {**cfg, "enabled": bool(cfg.get("enabled", False) and ways["email"])}
    shared_off = not cfg.get("enabled", False) and not push_on

    # Subsystem-specific event toggles
    type_toggle_map = {
        "smart": "notify_on_smart",
        "temp": "notify_on_temp",
        "fan": "notify_on_fan",
        "copy": "notify_on_copy",
        "ups": "notify_on_ups",
        "container": "notify_on_container",
        "backup": "notify_on_backup",
    }
    toggle_key = type_toggle_map.get(event_type)
    if ways is None and toggle_key and not cfg.get(toggle_key, True):
        return {"dispatched": False, "reason": f"{event_type}_disabled"}
    kind_off = drive_alert_off(cfg, dedup_key)
    if kind_off:
        return {"dispatched": False, "reason": kind_off}

    now = time.time()
    cooldown = cfg.get("cooldown_seconds", COOLDOWN_S)

    # Deduplication logic: the cooldown counts from the last alert that got through (REL-22)
    if dedup_key:
        prev = _alert_history.get(dedup_key)
        if prev:
            elapsed = now - prev.get("last_sent", 0)
            prev_level = prev.get("last_level", "normal")
            is_escalation = prev_level in ("normal", "info", "warning", "warn") and level in (
                "critical",
                "alert",
                "error",
            )
            if abs(elapsed) < cooldown and not is_escalation:  # from further ahead: the clock was set back
                return {"dispatched": False, "reason": "cooldown"}
        if _queued(dedup_key):
            return {"dispatched": False, "reason": "queued"}  # already waiting for a retry

    if event_type == "camera":  # only to people who may see that camera (mkt-n): never the shared channels
        sent = _route_to_people(cfg, *english, level, event_type, text=text, camera=camera, mark=mark)
        if push_on:
            sent = sent + _push_camera(str(title), str(message), level, camera, mark)
        if dedup_key and sent:
            _alert_history[dedup_key] = {"last_sent": now, "last_level": level}
        return {"dispatched": bool(sent), "reason": "" if sent else "nobody", "channels": []}

    # Each person's own alerts (Batch 6), whether or not the shared channels are on (REL-6)
    _route_to_people(cfg, *english, level, event_type, text=text, mark=mark, own=ways)
    if shared_off:
        return {"dispatched": False, "reason": "disabled"}

    # Daily digest: only urgent alerts go out now
    if cfg.get("digest_mode") == "daily" and level not in URGENT_LEVELS and (ways is None or ways["email"]):
        _queue_for_digest(str(title), str(message), level, event_type, now)
        return {"dispatched": False, "reason": "digest"}

    res = _dispatch_shared(cfg, str(title), str(message), level, push_on, kind=event_type, url=url, mark=mark)
    if res["dispatched"] or res.get("nobody"):  # sent, or there was nobody to send it to: no failure
        if dedup_key:
            _alert_history[dedup_key] = {"last_sent": now, "last_level": level}
    elif res["channels"]:
        _enqueue(str(title), str(message), level, event_type, dedup_key, now, mark, ways)  # every channel failed
        res["reason"] = "queued for retry"
    return res


# Where an alert's entry leads when its text has no name of its own, by the alert's type (SET-13)
_TYPE_LINKS = {
    "smart": "drives",
    "smart_test_result": "drives",
    "temp": "hardware",
    "fan": "hardware",
    "copy": "cards",
    "media": "cards",
    "ups": "power",
    "container": "apps",
    "backup": "backup",
    "sync": "backup",
    "storage": "storage",
    "security": "settings",
    "system_update": "settings",
    "vm": "vms",
}
_LOG_LEVELS = {"normal": "info", "warn": "warning", "alert": "critical"}
_logged: dict[str, dict[str, Any]] = {}  # dedup key -> when and how seriously it was last written


def _again_too_soon(prev: dict[str, Any] | None, urgent: bool, wait: float, now: float) -> bool:
    """Whether an entry of the same alert is newer than the wait between two, and not a milder one."""
    return bool(prev and abs(now - prev["at"]) < wait and (prev["urgent"] or not urgent))


def held_back(dedup_key: str, level: str, wait: float, now: float) -> bool:
    """Whether an alert under this key would neither be written nor sent now, because one was within
    `wait` seconds: a caller that tells something once must not take it for told."""
    if _again_too_soon(_logged.get(dedup_key), level in ("critical", "alert", "error"), wait, now):
        return True
    sent = (_alert_history.get(dedup_key) or {}).get("last_sent")
    return bool(sent) and abs(now - float(sent)) < wait


def forget_written(start: str) -> None:
    """An alert whose keys begin like this was only written in History, and is wanted in Needs you now: its next
    entry is not one that comes too soon after that."""
    for key in [k for k in list(_logged) if k.startswith(start)]:
        _logged.pop(key, None)


def _log_entry(title: str, message: str, level: str, event_type: str, text: dict[str, Any] | None) -> dict[str, Any]:
    """An alert as the event log has it: {level, title, message, details}."""
    from backend import event_store

    details: dict[str, Any] = {**(text or {}), "alert": event_type}
    kind = event_store.kind_of(details)
    if not event_store.link_of(kind) and _TYPE_LINKS.get(event_type):
        details["link"] = _TYPE_LINKS[event_type]
    shown = "success" if kind.endswith("_ok") else _LOG_LEVELS.get(level, level)
    return {"level": shown, "title": title, "message": message, "details": details}


def _record_in_log(
    title: str, message: str, level: str, event_type: str, dedup_key: str, text: dict[str, Any] | None, cfg: dict
) -> bool:
    """The alert as an entry in the event log: twelve kinds of alert (a failed backup, a degraded
    pool, a stopped sync) reached a phone and left no trace on the NAS. An alert that is raised
    again within its cooldown is not written again, as it is not sent again."""
    from backend.state import add_event

    now = time.time()
    urgent = level in ("critical", "alert", "error")
    if dedup_key:
        if _again_too_soon(_logged.get(dedup_key), urgent, cfg.get("cooldown_seconds", COOLDOWN_S), now):
            return False
        if len(_logged) > 500:
            _logged.clear()
        _logged[dedup_key] = {"at": now, "urgent": urgent}
    e = _log_entry(title, message, level, event_type, text)
    add_event(e["level"], title, message, e["details"])
    return True


def _dispatch_shared(
    cfg: dict[str, Any],
    title: str,
    message: str,
    level: str,
    push_on: bool,
    kind: str = "",
    url: str = "/",
    mark: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Phones, Unraid, ntfy, webhooks and Apprise: {dispatched, channels}, and `nobody` when the phones
    were the only way and none of their people is told (their choices, a silence). `kind` lets each person's
    own choices (notif_prefs) decide whose phone gets the push, and `mark` what they silenced
    (silences.py); `url` is where a tap on it leads."""
    results: dict[str, bool] = {}
    nobody = False

    if push_on:
        try:
            from backend.services import web_push

            sent = web_push.notify(str(title), str(message), level=level, url=url, kind=kind, mark=mark)
            nobody = not sent
            if sent:
                results["push"] = any(200 <= s < 300 for s in sent.values())
        except Exception:
            logger.warning("[Notify] Push dispatch failed", exc_info=True)
            results["push"] = False
    if not cfg.get("enabled", False):
        return {"dispatched": any(results.values()), "channels": results, "nobody": nobody}

    # 1. Unraid native notification: the local notify script, or the Unraid API when
    #    Kiboto runs elsewhere (the Unraid API link, D5)
    if cfg.get("unraid_notify", True):
        unraid_script = _find_unraid_notify()
        if unraid_script:
            results["unraid"] = _dispatch_unraid(unraid_script, title, message, level)
        else:
            from backend.services import unraid_api

            if unraid_api.configured():
                results["unraid"] = unraid_api.notify(title, message, level)

    # 2. Native ntfy & Webhook dispatch if configured
    if cfg.get("ntfy_enabled", False):
        results["ntfy"] = _dispatch_ntfy(cfg, title, message, level)
    if cfg.get("webhook_enabled", False):
        results["webhook"] = _dispatch_webhook(cfg, title, message, level)

    # 3. Apprise multi-channel dispatch (Discord, Telegram, SMTP, Apprise URLs)
    has_apprise_channels = any(
        [
            cfg.get("discord_enabled"),
            cfg.get("telegram_enabled"),
            cfg.get("email_enabled"),
            bool(cfg.get("apprise_urls")),
        ]
    )
    if has_apprise_channels:
        results["apprise"] = _dispatch_apprise(cfg, title, message, level)

    return {"dispatched": any(results.values()), "channels": results, "nobody": nobody and not results}


def test_notification(custom_cfg: dict[str, Any] | None = None, lang: str = "") -> dict[str, Any]:
    """Send an immediate test alert across all configured channels, in `lang` (who pressed Send
    test), else the household's language (OS10-UI-8)."""
    cfg = custom_cfg if custom_cfg is not None else load_notification_config()
    existing = load_notification_config()
    cfg = unmask_notification_config(cfg, existing)
    results = {}

    title, message = in_language(
        "Kiboto test alert",
        "This is a test alert from your Kiboto. Alerts reach you this way.",
        alert_text("test"),
        lang or alert_language(),
    )
    level = "normal"

    if cfg.get("unraid_notify", True):
        script = _find_unraid_notify()
        results["unraid"] = _dispatch_unraid(script, title, message, level) if script else False

    if cfg.get("ntfy_enabled", False):
        results["ntfy"] = _dispatch_ntfy(cfg, title, message, level)
    if cfg.get("webhook_enabled", False):
        results["webhook"] = _dispatch_webhook(cfg, title, message, level)

    # Apprise dispatch for Discord, Telegram, Email, and raw URLs
    has_apprise_channels = any(
        [
            cfg.get("discord_enabled"),
            cfg.get("telegram_enabled"),
            cfg.get("email_enabled"),
            bool(cfg.get("apprise_urls")),
        ]
    )
    if has_apprise_channels:
        results["apprise"] = _dispatch_apprise(cfg, title, message, level)

    return {"status": "ok", "tested_channels": results}


def test_single_channel(channel: str, channel_cfg: dict[str, Any], lang: str = "") -> dict[str, Any]:
    """Test an individual notification channel and return status and latency in ms; the message is
    in `lang`, else the household's language (OS10-UI-8)."""
    existing = load_notification_config()
    full_cfg = unmask_notification_config(channel_cfg, existing)

    t0 = time.perf_counter()
    name = channel.capitalize()
    title, message = in_language(
        f"Kiboto test: {name}",
        f"Kiboto reached {name}.",
        alert_text("test_channel", channel=name),
        lang or alert_language(),
    )
    level = "info"

    success = False
    error_msg = ""

    try:
        if channel == "unraid":
            script = _find_unraid_notify()
            if script:
                success = _dispatch_unraid(script, title, message, level)
            else:
                error_msg = "Unraid notify binary not found (non-Unraid host)."
        elif channel == "discord":
            test_apprise_cfg = {
                "discord_enabled": True,
                "discord_webhook_url": full_cfg.get("discord_webhook_url", ""),
            }
            success = _dispatch_apprise(test_apprise_cfg, title, message, level)
            if not success:
                error_msg = "Discord dispatch failed. Verify webhook URL."
        elif channel == "telegram":
            test_apprise_cfg = {
                "telegram_enabled": True,
                "telegram_bot_token": full_cfg.get("telegram_bot_token", ""),
                "telegram_chat_id": full_cfg.get("telegram_chat_id", ""),
            }
            success = _dispatch_apprise(test_apprise_cfg, title, message, level)
            if not success:
                error_msg = "Telegram dispatch failed. Check bot token and chat ID."
        elif channel in ("email", "smtp"):
            test_apprise_cfg = {
                "email_enabled": True,
                "smtp_host": full_cfg.get("smtp_host", ""),
                "smtp_port": full_cfg.get("smtp_port", 587),
                "smtp_user": full_cfg.get("smtp_user", ""),
                "smtp_pass": full_cfg.get("smtp_pass", ""),
                "smtp_tls": full_cfg.get("smtp_tls", True),
                "email_from": full_cfg.get("email_from", ""),
                "email_to": full_cfg.get("email_to", ""),
            }
            success = _dispatch_apprise(test_apprise_cfg, title, message, level)
            if not success:
                error_msg = "SMTP delivery failed. Verify host, port, credentials, and TLS."
        elif channel == "ntfy":
            success = _dispatch_ntfy(full_cfg, title, message, level)
            if not success:
                error_msg = "ntfy push failed. Verify topic and server URL."
        elif channel == "webhook":
            success = _dispatch_webhook(full_cfg, title, message, level)
            if not success:
                error_msg = "Webhook delivery failed. Verify target URL."
        elif channel in ("apprise", "apprise_raw"):
            raw_urls = full_cfg.get("apprise_urls", [])
            test_apprise_cfg = {"apprise_urls": raw_urls}
            success = _dispatch_apprise(test_apprise_cfg, title, message, level)
            if not success:
                error_msg = "Apprise notification failed. Check URL syntax."
        else:
            error_msg = f"Unknown notification channel '{channel}'."
    except Exception as e:
        from backend.logging_config import one_line

        logger.warning("[Notifications] Test channel %s failed: %s", one_line(channel), one_line(e))
        success = False
        error_msg = f"Failed to send test alert via {channel}."

    t1 = time.perf_counter()
    latency_ms = round((t1 - t0) * 1000)

    return {
        "status": "ok" if success else "error",
        "success": success,
        "latency_ms": latency_ms,
        "message": f"Delivered to {channel} in {latency_ms}ms" if success else error_msg,
    }


# ---------------------------------------------------------------------------
# The outbox: alerts whose channels all failed, tried again with growing waits (REL-22)
# ---------------------------------------------------------------------------
def _outbox() -> list[dict[str, Any]]:
    data = read_json(OUTBOX_FILE, {}) or {}
    items = data.get("items") if isinstance(data, dict) else None
    return items if isinstance(items, list) else []


def _queued(dedup_key: str) -> bool:
    return bool(dedup_key) and any(i.get("dedup_key") == dedup_key for i in _outbox())


@json_locked(lambda *a, **k: OUTBOX_FILE)
def _enqueue(
    title: str,
    message: str,
    level: str,
    event_type: str,
    dedup_key: str,
    now: float,
    mark: Any = None,
    ways: dict[str, bool] | None = None,
) -> None:
    items = _outbox()
    items.append(
        {
            "title": title[:200],
            "message": message[:2000],
            "level": level,
            "event_type": event_type,
            "dedup_key": dedup_key,
            "attempts": 1,
            "first_at": now,
            "next_try": now + RETRY_DELAYS[0],
            "mark": {**mark, "reported": now} if mark else None,
            **({"ways": ways} if ways else {}),
        }
    )
    atomic_write_json(OUTBOX_FILE, {"items": items[-OUTBOX_MAX:]})
    logger.warning("[Notify] '%s' could not be sent on any channel; it is retried in a minute", title)


@json_locked(lambda *a, **k: OUTBOX_FILE)
def retry_outbox(now: float | None = None) -> dict[str, list[str]]:
    """From the scheduler every minute: sends the alerts that are due again."""
    now = now or time.time()
    items = _outbox()
    if not items:
        return {"sent": [], "retry": [], "dropped": []}
    cfg = load_notification_config()
    push_on = False
    if cfg.get("push_enabled", True):
        try:
            from backend.services import web_push

            push_on = bool(web_push.subscriptions())
        except Exception:
            push_on = False
    out: dict[str, list[str]] = {"sent": [], "retry": [], "dropped": []}
    keep = []
    for item in items:
        if 0 < float(item.get("next_try") or 0) - now <= max(RETRY_DELAYS):  # further off: the clock was set back
            keep.append(item)
            continue
        ways: dict[str, bool] = item.get("ways") or {}
        res = _dispatch_shared(
            {**cfg, "enabled": bool(cfg.get("enabled", False) and ways.get("email", True))},
            item["title"],
            item["message"],
            item.get("level", "normal"),
            push_on and ways.get("phone", True),
            kind=item.get("event_type") or "",
            mark=item.get("mark"),
        )
        if res["dispatched"] or res.get("nobody"):  # sent, or whoever it was for silenced it since
            if item.get("dedup_key"):
                _alert_history[item["dedup_key"]] = {"last_sent": now, "last_level": item.get("level")}
            out["sent"].append(item["title"])
            continue
        attempts = int(item.get("attempts") or 1)
        if attempts > len(RETRY_DELAYS) - 1:
            out["dropped"].append(item["title"])
            logger.error("[Notify] Gave up sending '%s' after %s tries", item["title"], attempts + 1)
            try:
                from backend.state import add_event, event_text

                add_event(
                    "error",
                    "An alert could not be sent",
                    f"{item['title']}: every channel failed for hours.",
                    event_text("alert_unsent", title=item["title"]),
                )
            except Exception:
                logger.debug("notifications: could not record the dropped alert", exc_info=True)
            continue
        item["attempts"] = attempts + 1
        item["next_try"] = now + RETRY_DELAYS[attempts]
        keep.append(item)
        out["retry"].append(item["title"])
    atomic_write_json(OUTBOX_FILE, {"items": keep})
    return out


# ---------------------------------------------------------------------------
# Daily digest and per-person routing (Batch 6)
# ---------------------------------------------------------------------------
@json_locked(lambda *a, **k: DIGEST_FILE)
def _queue_for_digest(title: str, message: str, level: str, event_type: str, now: float) -> None:
    data = read_json(DIGEST_FILE, {}) or {}
    items = data.get("items") or []
    items.append({"ts": now, "title": title[:200], "message": message[:500], "level": level, "type": event_type})
    data["items"] = items[-500:]
    atomic_write_json(DIGEST_FILE, data)


def digest_text(items: list[dict[str, Any]]) -> tuple[str, str]:
    by_type: dict[str, int] = {}
    for it in items:
        by_type[it.get("type") or "general"] = by_type.get(it.get("type") or "general", 0) + 1
    summary = ", ".join(f"{n} {t}" for t, n in sorted(by_type.items(), key=lambda x: -x[1]))
    lines = [f"- {time.strftime('%H:%M', time.localtime(it['ts']))} {it['title']}" for it in items[-20:]]
    more = f"\n... and {len(items) - 20} more" if len(items) > 20 else ""
    return f"Kiboto daily summary: {len(items)} alerts", f"{summary}\n\n" + "\n".join(lines) + more


@json_locked(lambda *a, **k: DIGEST_FILE)
def send_digest_if_due(now: float | None = None) -> dict[str, Any]:
    """Called by the scheduler every minute: sends the day's summary at the digest hour."""
    cfg = load_notification_config()
    now = now or time.time()
    if cfg.get("digest_mode") != "daily":
        return {"sent": False, "reason": "off"}
    data = read_json(DIGEST_FILE, {}) or {}
    t = time.localtime(now)
    if t.tm_hour != int(cfg.get("digest_hour", 8)) or now - float(data.get("last_sent") or 0) < 20 * 3600:
        return {"sent": False, "reason": "not due"}
    items = data.get("items") or []
    data["last_sent"] = now
    data["items"] = []
    atomic_write_json(DIGEST_FILE, data)
    if not items:
        return {"sent": False, "reason": "nothing to report"}
    title, body = digest_text(items)
    saved = dict(cfg)
    saved["digest_mode"] = "off"  # send this one through the channels directly
    res = _dispatch_configured(saved, title, body, "normal")
    return {"sent": True, "count": len(items), "channels": res}


def _dispatch_configured(cfg: dict[str, Any], title: str, message: str, level: str) -> dict[str, bool]:
    results: dict[str, bool] = {}
    if not cfg.get("enabled", False):
        return results
    if cfg.get("ntfy_enabled", False):
        results["ntfy"] = _dispatch_ntfy(cfg, title, message, level)
    if cfg.get("webhook_enabled", False):
        results["webhook"] = _dispatch_webhook(cfg, title, message, level)
    if any(
        [
            cfg.get("discord_enabled"),
            cfg.get("telegram_enabled"),
            cfg.get("email_enabled"),
            bool(cfg.get("apprise_urls")),
        ]
    ):
        results["apprise"] = _dispatch_apprise(cfg, title, message, level)
    return results


def get_routes() -> dict[str, dict[str, Any]]:
    return (read_json(ROUTES_FILE, {}) or {}).get("people") or {}


def get_route(username: str) -> dict[str, Any]:
    return get_routes().get(username) or {
        "ntfy_topic": "",
        "email": "",
        "events": ["ups", "security", "backup"],
        "min_level": "warning",
    }


@json_locked(lambda *a, **k: ROUTES_FILE)
def set_route(
    username: str,
    ntfy_topic: str = "",
    email: str = "",
    events: list[str] | None = None,
    min_level: str = "warning",
    allowed: list[str] | None = None,
) -> dict[str, Any]:
    """Saves a person's own route. `allowed` (kinds_for the person's rights) drops every kind they
    may not have sent to them; None allows every kind (callers that checked already)."""
    import re as _re

    topic = (ntfy_topic or "").strip()
    if topic and not _re.fullmatch(r"[A-Za-z0-9_-]{1,64}", topic):
        raise ValueError("An ntfy topic uses letters, digits, - and _.")
    addr = (email or "").strip()
    if addr and (len(addr) > 254 or not _re.fullmatch(r"[^@\s]+@[^@\s.]+(?:\.[^@\s.]+)+", addr)):
        raise ValueError("That doesn't look like an e-mail address.")
    route = {
        "ntfy_topic": topic,
        "email": addr,
        "events": [e for e in (events or []) if e in ROUTABLE_EVENTS and (allowed is None or e in allowed)],
        "min_level": min_level if min_level in ("info", "warning", "critical") else "warning",
    }
    data = read_json(ROUTES_FILE, {}) or {}
    data.setdefault("people", {})[username] = route
    atomic_write_json(ROUTES_FILE, data)
    return route


@json_locked(lambda *a, **k: ROUTES_FILE)
def forget_route(username: str) -> bool:
    """A deleted account's own alert addresses go with it, so a new account with the same name
    doesn't take them over. True when it had some."""
    data = read_json(ROUTES_FILE, {}) or {}
    people = data.get("people") or {}
    if username not in people:
        return False
    people.pop(username)
    atomic_write_json(ROUTES_FILE, data)
    return True


ADMIN_ONLY_EVENTS = ("security",)
# Kinds about the person themself, which anyone may have sent to their own e-mail or ntfy. None of
# the kinds routed today is: each is about the machine (its disks, pools, backups, cameras, apps).
# What is done to a person's own account reaches them through notify_person, whatever their role.
PERSONAL_EVENTS: tuple[str, ...] = ()
SYSTEM_VIEW = "system:view"  # who may see the machine: administrators and the roles given it


def _account(username: str) -> tuple[bool, list[str]]:
    """(active, scopes) of an account; (False, []) when it can't be read."""
    from backend.users_db import get_role, get_user_by_username

    user = get_user_by_username(username) or {}
    role = get_role(str(user.get("role_id") or "")) or {}
    return user.get("status") == "active", list(json.loads(role.get("scopes_json") or "[]"))


def kinds_for(scopes: list[str]) -> list[str]:
    """The kinds a person with these rights may have sent to them: every kind for administrators and
    roles that can see the system, only the kinds about themselves for the others (kids, guests)."""
    from backend.auth import has_scope

    if has_scope(list(scopes or []), SYSTEM_VIEW):
        return list(ROUTABLE_EVENTS)
    return [e for e in ROUTABLE_EVENTS if e in PERSONAL_EVENTS]


def may_receive(username: str, event_type: str) -> bool:
    """Security alerts (sign-in attacks, the ransomware guard) go to admins only (SEC-8); alerts about
    the machine (cameras, storage, backups and the rest) to people who can see the system. Read at
    every send, so a route saved by someone whose role changed since stops getting them."""
    try:
        from backend.auth import has_scope

        active, scopes = _account(username)
        if not active:
            return False
        if event_type in ADMIN_ONLY_EVENTS:
            return has_scope(scopes, "*") or has_scope(scopes, "audit:read")
        return event_type in PERSONAL_EVENTS or has_scope(scopes, SYSTEM_VIEW)
    except Exception:
        logger.debug("notifications: could not check who may get this alert", exc_info=True)
        return False


_MAIL_KEYS = ("smtp_host", "smtp_port", "smtp_user", "smtp_pass", "smtp_tls", "email_from")


def mail_only(cfg: dict[str, Any], to: str) -> dict[str, Any]:
    """The mail settings alone, sending to one address: a message meant for one person goes nowhere
    else. Discord and Telegram were switched off for it, but the household's ntfy topic and webhook
    were not, so they got each person's own alerts too."""
    return {
        **{k: cfg[k] for k in _MAIL_KEYS if k in cfg},
        "email_enabled": True,
        "email_to": to,
        "apprise_enabled": False,
    }


def send_mail(cfg: dict[str, Any], title: str, message: str) -> bool:
    """One e-mail with the mail settings in `cfg` (from mail_only): a code or a note for one person."""
    return bool(_dispatch_apprise(cfg, title, message, "info"))


def notify_person(
    username: str, title: str, message: str, level: str = "warning", text: dict[str, Any] | None = None
) -> bool:
    """Tells one person about something done to their account (B11, SEC-30): on their own alert
    route if they set one, else to their account email when mail is set up. False when neither.
    `text` ({title_key, msg_key, params}) writes it in their language, else the household's (OS10-UI-8)."""
    if not username:
        return False
    title, message = in_language(title, message, text, person_language(username))
    cfg = load_notification_config()
    route = get_routes().get(username) or {}
    email = route.get("email") or ""
    if not email:
        try:
            from backend.users_db import get_user_by_username

            email = (get_user_by_username(username) or {}).get("email") or ""
        except Exception:
            email = ""
    sent = False
    try:
        if route.get("ntfy_topic"):
            sent = bool(_dispatch_ntfy({**cfg, "ntfy_topic": route["ntfy_topic"]}, title, message, level)) or sent
        if email and cfg.get("smtp_host"):
            sent = bool(_dispatch_apprise(mail_only(cfg, email), title, message, level)) or sent
    except Exception:
        logger.warning(f"[Notify] message for {username} failed", exc_info=True)
    return sent


def _people_who_get(
    cfg: dict[str, Any],
    event_type: str,
    level: str,
    mark: dict[str, Any] | None = None,
    own: dict[str, bool] | None = None,
) -> dict[str, dict[str, Any]]:
    """Who gets an alert at an address of their own, and how: {username: ways} (see _route_to_people)."""
    from backend.services import notif_prefs

    out: dict[str, dict[str, Any]] = {}
    rank = _LEVEL_RANK.get(level, 0)
    routes = get_routes()
    for username in [*routes, *(n for n in notif_prefs.people_with_choices() if n not in routes)]:
        r = routes.get(username) or {}
        if rank < _LEVEL_RANK.get(r.get("min_level", "warning"), 1):
            continue
        ways = notif_prefs.ways(username, r, event_type, level)
        if ways is None:  # no choices saved: the kinds their own route names
            if event_type not in r.get("events", []):
                continue
            ways = {"ntfy": (r.get("ntfy_topic") or "", "send"), "email": (r.get("email") or "", "send")}
        ways = {
            via: (to, what)
            for via, (to, what) in ways.items()
            if to
            and what != "drop"
            and (via != "email" or cfg.get("smtp_host"))
            and (own is None or own["email" if via == "email" else "phone"])
        }
        if ways and may_receive(username, event_type) and not silences.quiet_for(username, mark):
            out[username] = ways
    return out


def _route_to_people(
    cfg: dict[str, Any],
    title: str,
    message: str,
    level: str,
    event_type: str,
    text: dict[str, Any] | None = None,
    camera: str | None = None,
    mark: dict[str, Any] | None = None,
    own: dict[str, bool] | None = None,
) -> list[str]:
    """Sends an alert to everyone who asked for this kind, at this level or above, each in their own
    language when the alert has its text keys (OS10-UI-8); title and message are the English. Who
    saved choices in the Notification Center gets it as those say (notif_prefs.ways): their Phone
    and E-mail ticks, and what their quiet time or daily summary holds waits for them. Who silenced what it is about
    (`mark`, silences.py) gets nothing. `own`: an own alert's switches; an ntfy topic is a phone."""
    sent = []
    english = (title, message)
    for username, ways in _people_who_get(cfg, event_type, level, mark, own).items():
        if camera is not None and not _may_see_camera(username, camera):
            continue
        title, message = in_language(*english, text, person_language(username)) if text else english
        try:
            _send_ways(cfg, username, ways, title, message, level, mark)
            sent.append(username)
        except Exception:
            logger.warning(f"[Notify] personal alert for {username} failed", exc_info=True)
    return sent


def _may_see_camera(username: str, camera: str) -> bool:
    """A camera's alert reaches only people who may see that camera (mkt-n, backend/services/camera_access.py)."""
    try:
        from backend.services import camera_access

        return camera_access.may_get_alert(username, camera)
    except (sqlite3.Error, OSError, ValueError):
        logger.debug("notifications: could not check who may see the camera", exc_info=True)
        return False


def _push_camera(title: str, message: str, level: str, camera: str, mark: dict[str, Any] | None = None) -> list[str]:
    """A camera's alert on the phones of people who may see that camera: administrators unless they
    chose otherwise, and the others who ticked Cameras in their Notification Center (their choices,
    quiet time and summary as for every push)."""
    from backend.services import notif_prefs, web_push

    names = sorted({str(s.get("user") or "") for s in web_push.subscriptions()} - {""})
    who = []
    for name in names:
        if not _may_see_camera(name, camera):
            continue
        user = notif_prefs.user_of(name)
        if notif_prefs.saved(user) is not None or (user or {}).get("role_id") in notif_prefs.ADMIN_ROLES:
            who.append(name)
    if not who:
        return []
    try:
        got = web_push.notify(title, message, level=level, users=who, kind="camera", url="/#/cameras", mark=mark)
    except (OSError, ValueError, RuntimeError, sqlite3.Error):
        logger.warning("[Notify] camera push failed", exc_info=True)
        return []
    return who if any(200 <= s < 300 for s in got.values()) else []


def test_person(username: str) -> dict[str, bool]:
    """A test to one person's own ways (Notification Center › Settings › Send me a test): the phones
    with the Kiboto app, their own ntfy topic, their e-mail. {way: delivered}."""
    from backend import i18n
    from backend.services import web_push

    lang = person_language(username)
    title = i18n.text("alert.notif_test.title", "A test from Kiboto", None, lang)
    body = i18n.text("alert.notif_test.msg", "Your notifications reach you here.", None, lang)
    cfg = load_notification_config()
    route = get_routes().get(username) or {}
    out: dict[str, bool] = {}
    try:
        sent = web_push.notify(title, body, users=[username], kind=web_push.TEST)
        if sent:
            out["phone"] = any(200 <= s < 300 for s in sent.values())
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):  # one channel's failure: the others still go
        logger.warning("[Notify] the test push to %s failed", username, exc_info=True)
        out["phone"] = False
    if route.get("ntfy_topic"):
        out["ntfy"] = bool(_dispatch_ntfy({**cfg, "ntfy_topic": route["ntfy_topic"]}, title, body, "info"))
    email = route.get("email") or _account_email(username)
    if email and cfg.get("smtp_host"):
        out["email"] = bool(_dispatch_apprise(mail_only(cfg, email), title, body, "info"))
    return out


def tell_about_me(
    username: str,
    kind: str,
    title: str,
    message: str,
    level: str = "info",
    text: dict[str, Any] | None = None,
    url: str = "/",
    mail_without_choices: bool = False,
) -> bool:
    """News about the person themself (notifcv-b: a folder shared with them, files that came in
    through their upload link): a push to their phones by their Phone tick, and their own ntfy topic
    and e-mail by their choices. Without saved choices the e-mail goes only when the news always
    went by e-mail (`mail_without_choices`, notify_person). True when something went out.
    notifcv-d: it is written into their own bell too, by their In the bell tick (my_news); what they silenced
    (silences.py) is only written there, as read."""
    from backend.services import my_news, notif_prefs, web_push

    if not username:
        return False
    try:
        my_news.add(username, kind, title, message, text)
    except (OSError, ValueError, sqlite3.Error):  # the push and the e-mail still go
        logger.warning("[Notify] the bell line for %s was not written", username, exc_info=True)
    mark = my_news.mark_of(kind, title, message, text)
    if silences.quiet_for(username, mark):
        return False
    words = in_language(title, message, text, person_language(username)) if text else (title, message)
    sent = False
    try:
        res = web_push.notify(words[0], words[1], level=level, url=url, users=[username], kind=kind, mark=mark)
        sent = any(200 <= s < 300 for s in res.values())
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):  # the e-mail still goes
        logger.warning("[Notify] the push to %s failed", username, exc_info=True)
    ways = notif_prefs.ways(username, get_routes().get(username) or {}, kind, level)
    if ways is None:
        return (notify_person(username, title, message, level, text=text) or sent) if mail_without_choices else sent
    try:
        _send_ways(load_notification_config(), username, ways, words[0], words[1], level, mark)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        logger.warning("[Notify] news for %s failed", username, exc_info=True)
        return sent
    return sent or any(to and what != "drop" for to, what in ways.values())


def _account_email(username: str) -> str:
    try:
        from backend.users_db import get_user_by_username

        return str((get_user_by_username(username) or {}).get("email") or "")
    except (sqlite3.Error, OSError):
        return ""


def _send_ways(
    cfg: dict[str, Any],
    username: str,
    ways: dict[str, Any],
    title: str,
    message: str,
    level: str,
    mark: dict[str, Any] | None = None,
) -> None:
    """A person's own ntfy topic and e-mail: sent now, or kept for when their quiet time ends."""
    from backend.services import notif_prefs

    for via, (to, what) in ways.items():
        if not to or what == "drop" or (via == "email" and not cfg.get("smtp_host")):
            continue
        if what != "send":  # "hold": what is about now, and when it may go
            item = {"title": title, "body": message, "level": level, "via": via, "to": to, "mark": mark}
            notif_prefs.hold(username, {**item, **what})
        elif via == "ntfy":
            _dispatch_ntfy({**cfg, "ntfy_topic": to}, title, message, level)
        else:
            _dispatch_apprise(mail_only(cfg, to), title, message, level)


def _disk_notify_dispatch(*args: Any, **kwargs: Any) -> Any:
    return globals()["send_notification"](*args, **kwargs)


def _disk_alert_text(*args: Any, **kwargs: Any) -> Any:
    return alert_text(*args, **kwargs)


from backend.hardware import disks as _disks_for_notif  # noqa: E402
from backend.state import CHOICE_ERRORS

_disks_for_notif.register_notification_hooks(_disk_notify_dispatch, _disk_alert_text)
