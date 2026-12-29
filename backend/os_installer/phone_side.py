"""What a phone gets to see, and what is taken from it.

The phone's pages are served by a process of their own without any rights (phone.py). It gets a finished view
from here and sends back what was typed; it never says "erase". Everything it sends is checked here as if a
stranger had sent it: a disk only counts when it stands on the page that was shown and can be used, and every
answer goes through the same checks as one typed at the machine."""

from __future__ import annotations

import dataclasses
import hashlib
import hmac
import json
import secrets
from typing import Any

from backend.os_installer import answers as given
from backend.os_installer import pages, words
from backend.os_installer.pages import State, t

View = dict[str, Any]
FIELDS = {
    "language",
    "keyboard",
    "disk",
    "encrypt",
    "passphrase",
    "passphrase2",
    "name",
    "password",
    "password2",
    "sum",
    "do",
}
LONGEST = 128
KEY = secrets.token_bytes(32)  # so that the sum says nothing about the passwords that are part of it


def sum_of(s: State) -> str:
    """Stands for everything the last page is about: the disk as it was shown, and every answer."""
    return hmac.new(KEY, json.dumps(dataclasses.astuple(s.a)).encode(), hashlib.sha256).hexdigest()


def _base(s: State, **more: Any) -> View:
    return {
        "is": "page",
        "lang": s.a.language,
        "step": 0,
        "head": "",
        "sub": "",
        "wrong": "",
        "blocks": [],
        "bays": pages.bays(s),
        **more,
    }


def ask_code(lang: str, wrong: str = "", left: int = 0) -> View:
    """Before the code is right nothing about the machine is told: no disks, no name."""
    say = {"": "", "code": words.say("ph_wrong", lang, n=left), "new": words.say("ph_new", lang)}[wrong]
    head, sub = words.say("ph_code_head", lang), words.say("ph_code_sub", lang)
    return {"is": "code", "lang": lang, "head": head, "sub": sub, "wrong": say, "bays": [], "label": words.say("ph_code", lang),
            "next": [words.say("ph_go", lang), "pri"], "do": "code"}  # fmt: skip


def word(lang: str, which: str) -> View:
    """off: too many wrong codes; other: another phone is at it; taken: answered at the machine now."""
    head = words.say("ph_taken" if which == "taken" else "ph_off_head", lang)
    sub = "" if which == "taken" else words.say(f"ph_{which}", lang)
    return {"is": "word", "lang": lang, "mood": "idle", "head": head, "sub": sub, "bays": [], "again": 15}


def view(s: State, wrong: bool = False) -> View:
    p = pages.PAGES[s.where](s)
    v = _base(
        s,
        step=p["step"],
        head=p["head"],
        sub=p["sub"],
        back=p["back"],
        do=s.where,
        wrong=t(s, "ph_fix") if wrong else "",
    )
    if s.where == "work":
        now = next((said for how, said in p["blocks"][1]["rows"] if how == "now"), "")
        # only once the disk is written to: until then the machine can still have a question or refuse
        leave = {"card": [t(s, "ph_leave"), t(s, "ph_leave_sub", name=s.a.name)]} if s.erased else {}
        return {**v, "is": "work", "pct": p["pct"], "now": now, **leave, "back": "", "again": 5}
    if s.where == "own":
        return {**v, "is": "word", "mood": "unsure", "next": [t(s, "own_go"), "dng"]}
    if s.where in ("done", "stopped", "stuck", "refused"):
        happy = s.where == "done"
        sub = (
            t(s, "ph_done")
            if happy
            else p["sub"]
            if s.where in ("stuck", "refused")
            else p["blocks"][0]["say"] + " " + t(s, "stop_changed")
        )
        out = {**v, "is": "word", "mood": "happy" if happy else "unsure", "sub": sub, "back": ""}
        return (
            {**out, "link": [t(s, "ph_open"), f"http://{s.a.name}.local/"]}
            if happy
            else {**out, **_there(s), "again": 5}
        )
    v["blocks"] = [b for b in p["blocks"] if b["is"] != "phone"]
    if s.where == "language":
        for b in v["blocks"]:
            if b["is"] == "langs":  # a phone draws them all
                b["items"] = [[c, n, c == s.a.language] for c, n in words.LANGUAGES]
            elif b["is"] == "keyboard":
                b.update(at=s.a.keyboard, all=list(words.KEYBOARDS.items()))
        v["blocks"] = v["blocks"][:2]
    elif s.where == "disk" and s.disks is not None:
        rows = pages.rows(s)
        v["blocks"] = [{"is": "disks", "rows": rows, "say": pages.other_way(s)}]
        if any(r["id"] for r in rows):
            crypt: View = {
                "is": "switch",
                "id": "encrypt",
                "icon": "lock",
                "name": t(s, "encrypt"),
                "under": t(s, "encrypt_sub"),
                "on": s.a.encrypt,
            }
            v["blocks"] += [crypt, {"is": "fields", "items": pages.secret(s, "passphrase", t(s, "passphrase_hint"))}]
    elif s.disks is None and s.where == "disk":
        return {**v, "blocks": [{"is": "say", "words": t(s, "disk_looking")}], "again": 2}
    for b in v["blocks"]:  # what was typed never goes back out
        if b["is"] == "fields":
            b["items"] = [
                {**f, "value": "" if f["secret"] else f["value"], "shown": False, "end": "", "under": _under(f)}
                for f in b["items"]
            ]
    if s.where == "disk" and not any(r["id"] for r in pages.rows(s)):
        return {**v, **_there(s)}
    danger = s.where == "check"
    # an older page of the same phone can show other answers: the last one sends back which they were
    v["sum"] = sum_of(s) if danger else ""
    return {**v, "next": [t(s, "erase") if danger else t(s, "next"), "dng" if danger else "pri"]}


def _there(s: State) -> View:
    """Where it goes on when the phone has no more to choose."""
    return {"card": [t(s, "ph_off_head"), t(s, "ph_go_on")]}


def _under(f: View) -> list[str]:
    """A phone gets empty fields, so "strong enough" would stand under nothing."""
    return ["", ""] if f["secret"] and f["under"][1] == "ok" else f["under"]


def clean(form: Any) -> dict[str, str] | None:
    """What the phone's process sent, or None when it is not a form of ours."""
    if not isinstance(form, dict) or not set(form) <= FIELDS or not all(isinstance(v, str) for v in form.values()):
        return None
    # halves of a sign, which no keyboard types and nothing here could write
    odd = any(len(v) > LONGEST or any("\ud800" <= ch <= "\udfff" for ch in v) for v in form.values())
    return None if odd else dict(form)


def take(s: State, form: dict[str, str]) -> str:
    """Puts what one page asked for into the answers: next, back, wrong or stale (it belongs to another page).
    Only the fields of the page that is shown count."""
    do = form.get("do", "")
    if do == "back":
        return "back"
    if do != s.where:
        return "stale"
    return {"language": _language, "disk": _disk, "name": _name, "check": _check}.get(
        do, lambda _s, _f: "next" if do == "own" else "stale"
    )(s, form)


def _check(s: State, form: dict[str, str]) -> str:
    """Only for the disk and the answers that stood on the page the button was on."""
    return "next" if s.a.shown and form.get("sum") == sum_of(s) else "stale"


def _language(s: State, form: dict[str, str]) -> str:
    language, keyboard = form.get("language", ""), form.get("keyboard", "")
    if language not in dict(words.LANGUAGES) or keyboard not in words.KEYBOARDS:
        return "wrong"
    s.a.language, s.a.keyboard = language, keyboard
    return "next"


def _disk(s: State, form: dict[str, str]) -> str:
    one = next((d for d in s.disks or [] if d.id and d.id == form.get("disk") and not d.why), None)
    if one is None:
        return "wrong"
    s.a.disk, s.a.shown, s.a.encrypt = one.id, one.sum, form.get("encrypt") == "1"
    s.a.passphrase = form.get("passphrase", "") if s.a.encrypt else ""
    s.again["passphrase"] = form.get("passphrase2", "") if s.a.encrypt else ""
    return "next" if not s.a.encrypt or pages.whole(s, "passphrase") else "wrong"


def _name(s: State, form: dict[str, str]) -> str:
    s.a.name = form.get("name", "").strip().lower()
    s.a.password, s.again["password"] = form.get("password", ""), form.get("password2", "")
    return "wrong" if given.name_problem(s.a.name) or not pages.whole(s, "password") else "next"
