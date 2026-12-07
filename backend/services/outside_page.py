"""Pages for people outside the household (OS9-UI-7): a share link that expired, was used up, was
stopped, or asks for its password. A browser gets a small page in the visitor's language (their
Accept-Language, among Kiboto's five) instead of the API's JSON; the strings are outside.* in the
locale files, copied to backend/locales by frontend/scripts/server-locales.mjs. The send-files page,
a family member's invite, the WebDAV portal and the cloud sign-in on a phone use language() and
say() the same way. A browser that asks for none of the five gets the language the link's maker
chose for Kiboto (their account's language), then English."""

from __future__ import annotations

import html
import sqlite3
from typing import Any

from fastapi.responses import HTMLResponse

from backend import i18n

# the browser's name for the language setting, kept with the account (services/desktop_prefs.py)
LANGUAGE_PREF = "kiboto_language"

_STYLE = (
    "body{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;background:#0b0f14;color:#e5e7eb;display:flex;"
    "min-height:100vh;align-items:center;justify-content:center;margin:0}"
    "main{background:#111827;padding:24px;border-radius:12px;width:min(340px,90vw);line-height:1.5}"
    "h1{font-size:18px;margin:0 0 8px}p{margin:0 0 8px;color:#cbd5e1}.wrong{color:#fca5a5}"
    "input,button{width:100%;box-sizing:border-box;padding:10px;margin-top:10px;border-radius:8px;font:inherit;"
    "border:1px solid #374151;background:#0b0f14;color:#fff}"
    "button{background:#0ea5e9;border:0;font-weight:700;color:#000;cursor:pointer}"
    "@media (prefers-color-scheme: light){body{background:#f2f6fa;color:#13201f}main{background:#fff}"
    "p{color:#33464a}.wrong{color:#b91c1c}input{background:#fff;color:#13201f;border-color:#94a3b8}"
    "button{background:#0a7a70;color:#fff}}"
)

# why a link can't be opened -> (title key, English title, text key, English text)
REASONS: dict[str, tuple[str, str, str, str]] = {
    "missing": (
        "outside.link_missing_title",
        "This link doesn't work",
        "outside.link_missing",
        "It was stopped, or the address is not complete. Ask the person who sent it for a new link.",
    ),
    "expired": (
        "outside.link_expired_title",
        "This link has expired",
        "outside.link_ask_new",
        "Ask the person who sent it for a new link.",
    ),
    "used_up": (
        "outside.link_used_up_title",
        "This link has been used up",
        "outside.link_used_up",
        "It could be downloaded only a set number of times. Ask the person who sent it for a new link.",
    ),
    "gone": (
        "outside.link_gone_title",
        "This link is no longer available",
        "outside.link_ask_new",
        "Ask the person who sent it for a new link.",
    ),
    # OS10-UI-5: these answered raw JSON before
    "locked": (
        "outside.link_locked_title",
        "This link is locked for a while",
        "outside.link_locked",
        "Too many wrong passwords were typed. Try again later, or ask the person who sent it.",
    ),
    "busy": (
        "outside.link_busy_title",
        "Please wait a moment",
        "outside.link_busy",
        "Too many requests reached this link just now. Wait a few minutes, then open it again.",
    ),
    "file_gone": (
        "outside.link_file_gone_title",
        "The shared item is no longer here",
        "outside.link_file_gone",
        "It was moved or deleted. Ask the person who sent it for a new link.",
    ),
    "too_big": (
        "outside.link_too_big_title",
        "This folder is too large to download",
        "outside.link_too_big",
        "Folders over 5 GB can't be downloaded through a link. Ask the person who sent it to share smaller parts.",
    ),
    "age_limit": (
        "outside.link_age_limit_title",
        "This video can't be opened",
        "outside.link_age_limit",
        "It is above the age limit of the person who shared it.",
    ),
}


def language(headers: Any, *makers: str) -> str:
    """The first of Kiboto's languages the visitor's browser asks for; when it asks for none of
    them, the language the first of `makers` (account names: who made the link, who invited) chose
    for Kiboto; English when none of them chose one."""
    for part in str(headers.get("accept-language") or "").split(","):
        code = part.split(";")[0].strip().lower()[:2]
        if code in i18n.LANGS:
            return code
    for name in makers:
        lang = person_language(name)
        if lang:
            return lang
    return "en"


def person_language(username: str) -> str:
    """The language a person chose for Kiboto (kept with their account's desktop settings); "" when
    they chose none, or there is no such account."""
    if not username:
        return ""
    from backend.users_db import get_user_by_username

    try:
        user = get_user_by_username(str(username))
    except (OSError, ValueError, sqlite3.Error):
        return ""
    prefs = (user or {}).get("preferences")
    desktop = prefs.get("desktop") if isinstance(prefs, dict) else None
    chosen = str((desktop or {}).get(LANGUAGE_PREF) or "").strip().strip('"') if isinstance(desktop, dict) else ""
    return chosen if chosen in i18n.LANGS else ""


def say(lang: str, key: str, english: str, **params: Any) -> str:
    """One outside.* string in the page's language, filled in (plain text: escape it for HTML)."""
    return i18n.t(key, english, params or None, lang)


def wants_page(headers: Any) -> bool:
    """A browser opening the link (not the page's own script or an API client)."""
    return "text/html" in str(headers.get("accept") or "")


def _page(lang: str, title: str, body: str, status: int) -> HTMLResponse:
    doc = (
        f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="dark light">'
        f"<title>{html.escape(title)}</title><style>{_STYLE}</style></head><body><main>{body}</main></body></html>"
    )
    return HTMLResponse(doc, status_code=status, headers={"Cache-Control": "no-store"})


def message(lang: str, title: str, text: str, status: int) -> HTMLResponse:
    """A page with a heading and one sentence (both plain text)."""
    return _page(lang, title, f"<h1>{html.escape(title)}</h1><p>{html.escape(text)}</p>", status)


def notice(headers: Any, reason: str, status: int, maker: str = "") -> HTMLResponse:
    """The page for a link that can't be opened (REASONS)."""
    lang = language(headers, maker)
    title_key, title_en, text_key, text_en = REASONS[reason]
    title = i18n.t(title_key, title_en, None, lang)
    return message(lang, title, i18n.t(text_key, text_en, None, lang), status)


def password_form(headers: Any, wrong: bool = False, maker: str = "") -> HTMLResponse:
    """The link's password form; after a wrong password it says so and asks again."""
    lang = language(headers, maker)
    title = i18n.t("outside.link_title", "Shared file", None, lang)
    prompt = i18n.t("outside.pw_prompt", "This shared item is protected by a password.", None, lang)
    label = i18n.t("outside.pw_label", "Password", None, lang)
    button = i18n.t("outside.pw_open", "Open", None, lang)
    said = (
        f'<p class="wrong" role="alert">{html.escape(i18n.t("outside.pw_wrong", "That password is wrong. Try again.", None, lang))}</p>'
        if wrong
        else ""
    )
    body = (
        f'<form method="post"><h1>{html.escape(title)}</h1><p>{html.escape(prompt)}</p>{said}'
        f'<input type="password" name="password" autocomplete="current-password" aria-label="{html.escape(label)}"'
        f' placeholder="{html.escape(label)}" required autofocus>'
        f'<button type="submit">{html.escape(button)}</button></form>'
    )
    return _page(lang, title, body, 401)
