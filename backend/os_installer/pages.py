"""What stands on each page of the installer, for the picture (picture.py), as text and for the phone.

A page is a dict: head, sub, step (1 to 4; 0 without), cap and mood (the machine beside the words), blocks,
back, next [words, kind], notes for the text form, and focus: which of its places the next key is for."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from backend.machine_screen import qr
from backend.os_installer import answers as given
from backend.os_installer import words
from backend.os_installer.answers import Answers
from backend.os_installer.disks import Disk

Page = dict[str, Any]
ORDER = ("language", "disk", "name", "check")
STEPS = ("check", "disk", "copy", "start", "restart")
ROWS = 3  # disks shown at once


@dataclass
class State:
    a: Answers = field(default_factory=Answers)
    disks: list[Disk] | None = None  # None: still looking
    chinese: bool = False  # whether this screen can draw it (picture.CHINESE)
    where: str = "language"
    focus: str = "next"
    address: str = ""  # "" without a network
    code: str = ""  # for the phone; "" while that part is off
    phone_off: bool = False  # after too many wrong codes
    phone: bool = False  # a phone is answering
    tried: str = ""  # the few keys to try
    again: dict[str, str] = field(default_factory=dict, repr=False)  # what was typed once more
    reveal: bool = False
    at: str = "check"  # which step of the installation
    copied: float = 0.0  # 0 to 1
    left: int = 10  # seconds until the restart
    why: str = ""  # why it stopped
    stick: str = ""  # how the check of the install stick ended: ok, 11 to 14 (installer.sh); "" while it runs
    erased: bool = False
    screen: bool = False  # these are the machine's own pages, not a phone's

    @property
    def lang(self) -> str:
        """What this page is written in. A phone can choose a language that the machine's screen can't draw."""
        return "en" if self.a.language == "zh" and self.screen and not self.chinese else self.a.language


def t(s: State, key: str, **more: object) -> str:
    return words.say(key, s.lang, **more)


def spoken(s: State) -> list[tuple[str, str]]:
    return [(code, name) for code, name in words.LANGUAGES if code != "zh" or s.chinese]


def chosen(s: State) -> Disk | None:
    return next((d for d in s.disks or [] if d.id and d.id == s.a.disk), None)


def disk_name(d: Disk, lang: str) -> str:
    return f"{d.model or d.id.split('-', 1)[-1] or d.dev}, {words.size(d.size, lang)}"


def on_it(d: Disk, lang: str) -> str:
    """What is on a disk, or why it can't be used."""
    if d.why:
        return (
            words.say("why_pool_named", lang, name=d.label)
            if d.why == "pool" and d.label
            else words.say(f"why_{d.why}", lang)
        )
    if d.has == "files" and d.label:
        return words.say("has_files_named", lang, name=d.label)
    return words.say(f"has_{d.has}", lang)


def where_is(d: Disk, lang: str) -> list[list[Any]]:
    """[words, whether they are in even letters]: where the disk is and the end of its serial number."""
    out: list[list[Any]] = [[d.place, False]] if d.place else []
    if d.serial and d.why != "serial":
        out += [[" · ", False]] if out else []
        before, after = words.say("disk_ends", lang, serial="\0").split("\0")
        out += [[before, False], [d.serial[-4:], True], [after, False]]
    return [part for part in out if part[0]]


def groups(disks: list[Disk]) -> list[list[Disk]]:
    """Disks of the same kind that can't be used for the same reason stand on one line (a pool's members)."""
    out: list[list[Disk]] = []
    for d in disks:
        same = next((g for g in out if d.why in ("pool", "locked") and _kind(g[0]) == _kind(d)), None)
        if same:
            same.append(d)
        else:
            out.append([d])
    return sorted(out, key=lambda g: (bool(g[0].why), not g[0].best))


def _kind(d: Disk) -> tuple[Any, ...]:
    return d.model, d.size, d.why, d.label


def bays(s: State) -> list[list[str]]:
    one = chosen(s)
    rest = [d for d in s.disks or [] if d is not one and d.why not in ("stick", "usb")]
    out = [[words.size(d.size).replace(" GB", ""), "drive"] for d in rest][: 7 if one else 8]
    return [*out, [words.size(one.size).replace(" GB", ""), "sys"]] if one else out


def _page(s: State, head: str, sub: str, cap: str, mood: str, blocks: list[Page], **more: Any) -> Page:
    net = ["net", t(s, "net_cable")] if s.address else ["net", t(s, "net_none")]
    base = {"step": 0, "back": "", "next": None, "keys": t(s, "keys"), "light": "a", "pct": None}
    return {**base, "head": head, "sub": sub, "cap": cap, "mood": mood, "bays": bays(s), "net": net,
            "blocks": blocks, "focus": s.focus, "lang": s.lang, **more}  # fmt: skip


def language(s: State) -> Page:
    blocks: list[Page] = [
        {"is": "langs", "items": [[code, name, code == s.a.language] for code, name in spoken(s)]},
        {
            "is": "keyboard",
            "label": t(s, "keyboard"),
            "name": words.KEYBOARDS[s.a.keyboard],
            "try": t(s, "try_keys"),
            "tried": s.tried,
        },
    ]
    if s.phone_off:
        blocks.append(
            {
                "is": "phone",
                "head": t(s, "phone_head"),
                "say": [[t(s, "phone_off"), ""]],
                "note": "",
                "scan": None,
                "text": t(s, "phone_off"),
            }
        )
    elif s.address and s.code:
        said = t(s, "phone_scan", address="\0a\0", code="\0c\0").split("\0")
        put = {"a": [s.address, "address"], "c": [s.code, "code"]}
        blocks.append(
            {
                "is": "phone",
                "head": t(s, "phone_head"),
                "say": [put.get(part, [part, ""]) for part in said if part],
                "note": t(s, "phone_warns"),
                "text": t(s, "phone_open", address=s.address, code=s.code),  # where there is no picture to scan
                "scan": qr.encode(f"https://{s.address}/"),  # never with the code: an address is kept and shown
            }
        )
    return _page(s, t(s, "lang_head"), "", t(s, "lang_cap"), "idle", blocks, step=1, next=[t(s, "next"), "pri"])


def _row(s: State, g: list[Disk]) -> Page:
    d, lang = g[0], s.lang
    many = f"{len(g)} × " if len(g) > 1 else ""
    places = " · ".join(dict.fromkeys(x.place for x in g if x.place))
    under = where_is(d, lang) if len(g) == 1 else [[places, False]]
    under = [*under, [" · ", False]] if under and under[0][0] else []  # nothing known: only what is on it
    kind = "" if not d.why else "dim"
    tag = (
        ("tag_kept", "")
        if d.why
        else ("tag_best", "g")
        if d.best
        else ("tag_erased", "a")
        if d.has != "empty"
        else ("tag_empty", "")
    )
    return {
        "id": d.id if not d.why else "",
        "name": many + disk_name(d, lang),
        "under": [
            *under,
            [on_it(d, lang), False],
            *([[" · ", False], [t(s, "small_recommended"), False]] if not d.why and d.below_recommended else []),
        ],
        "tag": [t(s, tag[0]), tag[1]],
        "kind": "sel" if d.id == s.a.disk and not d.why else kind,
    }


def rows(s: State) -> list[Page]:
    return [_row(s, g) for g in groups(s.disks or [])]


def disk(s: State) -> Page:
    if s.disks is None:
        blocks: list[Page] = [{"is": "wait", "words": t(s, "disk_looking")}]
        return _page(
            s, t(s, "disk_head"), t(s, "disk_sub"), t(s, "disk_cap_none"), "look", blocks, step=2, back=t(s, "back")
        )
    disks = rows(s)
    if not any(r["id"] for r in disks):
        head, sub = t(s, "disk_nothing"), t(s, "disk_nothing_sub")
        blocks = [{"is": "disks", "rows": disks[:6], "more": more(s, len(disks) - 6), "say": other_way(s)}]
        again = [t(s, "stop_look"), "pri"]
        return _page(s, head, sub, t(s, "disk_cap_none"), "unsure", blocks, step=2, back=t(s, "back"), next=again)
    seen = 2 if s.a.encrypt else ROWS
    at = next((i for i, r in enumerate(disks) if r["id"] and s.focus == f"disk:{r['id']}"), -1)
    if at < 0:
        at = next((i for i, r in enumerate(disks) if r["kind"] == "sel"), 0)
    first = max(0, min(at - seen + 1 if at >= seen else 0, len(disks) - seen))
    crypt: Page = {
        "is": "switch",
        "id": "encrypt",
        "icon": "lock",
        "name": t(s, "encrypt"),
        "under": t(s, "encrypt_sub"),
        "on": s.a.encrypt,
    }
    blocks = [
        {"is": "disks", "rows": disks[first : first + seen], "more": more(s, len(disks) - seen), "say": other_way(s)},
        crypt,
    ]
    if s.a.encrypt:
        blocks.append({"is": "fields", "items": secret(s, "passphrase", t(s, "passphrase_hint"))})
    cap = t(s, "disk_cap" if chosen(s) else "disk_cap_none")
    ready = chosen(s) is not None and (not s.a.encrypt or whole(s, "passphrase"))
    return _page(
        s,
        t(s, "disk_head"),
        t(s, "disk_sub"),
        cap,
        "look",
        blocks,
        step=2,
        back=t(s, "back"),
        next=[t(s, "next"), "pri" if ready else "no"],
    )


def more(s: State, n: int) -> str:
    return t(s, "disk_more", n=n) if n > 0 else ""


def other_way(s: State) -> str:
    """What this installer refuses and Debian's does: a disk of an earlier Kiboto, of a pool or a locked one."""
    if ours := [d.serial[-4:] for d in s.disks or [] if d.ours]:
        return t(s, "disk_ours", ends=", ".join(ours[:3]))
    return t(s, "disk_other_way") if any(d.why in ("pool", "locked", "unknown") for d in s.disks or []) else ""


def whole(s: State, what: str) -> bool:
    """A password or passphrase that can be used, typed twice the same."""
    said = getattr(s.a, what)
    problem = given.password_problem(said) if what == "password" else given.passphrase_problem(said)
    return not problem and s.again.get(what, "") == said


def secret(s: State, what: str, hint: str = "") -> list[Page]:
    """The two fields of a password or passphrase."""
    said, second = getattr(s.a, what), s.again.get(what, "")
    problem = given.password_problem(said) if what == "password" else given.passphrase_problem(said)
    if not said:
        under = [hint or t(s, "pw_short", n=8), ""]
    elif problem:
        under = [t(s, problem, n=8), "warn"]
    else:
        under = [t(s, "pw_ok"), "ok"]
    same = ["", ""] if not second else [t(s, "pw_same"), "ok"] if second == said else [t(s, "pw_differs"), "warn"]
    end = t(s, "hide" if s.reveal else "show")
    one = {
        "id": what,
        "label": t(s, what),
        "secret": True,
        "value": said,
        "shown": s.reveal,
        "end": end,
        "under": under,
    }
    return [one, {**one, "id": f"{what}2", "label": t(s, "once_more"), "value": second, "end": "", "under": same}]


def name(s: State) -> Page:
    problem = given.name_problem(s.a.name)
    under = [t(s, problem), "warn"] if problem else [t(s, "name_hint", name=s.a.name), ""]
    items = [
        {
            "id": "name",
            "label": t(s, "name"),
            "secret": False,
            "shown": True,
            "value": s.a.name,
            "end": "",
            "under": under,
        }
    ]
    blocks: list[Page] = [
        {"is": "fields", "items": items},
        {"is": "fields", "items": secret(s, "password")},
        {"is": "note", "icon": "screen", "name": t(s, "pw_for"), "under": t(s, "pw_for_sub")},
    ]
    ready = not problem and whole(s, "password")
    return _page(
        s,
        t(s, "name_head"),
        "",
        t(s, "name_cap"),
        "idle",
        blocks,
        step=3,
        back=t(s, "back"),
        next=[t(s, "next"), "pri" if ready else "no"],
    )


def _others(s: State, most: int) -> list[list[str]]:
    one, lang = chosen(s), s.lang
    rest = groups([d for d in s.disks or [] if d is not one and d.why != "stick"])
    out = [[(f"{len(g)} × " if len(g) > 1 else "") + disk_name(g[0], lang), on_it(g[0], lang)] for g in rest]
    if len(out) > most:
        out = [*out[: most - 1], [t(s, "and_more", n=sum(len(g) for g in rest[most - 1 :])), ""]]
    return out or [["", t(s, "no_others")]]


def gone(s: State, one: Disk) -> Page:
    lang = s.lang
    has = t(s, "nothing_on_it") if one.has == "empty" else t(s, "all_goes", has=on_it(one, lang))
    said = has[:1].upper() + has[1:]
    if one.below_recommended:
        said = f"{said} · {t(s, 'small_recommended')}"
    return {
        "head": t(s, "gone"),
        "name": disk_name(one, lang),
        "under": where_is(one, lang),
        "say": said,
    }


def check(s: State) -> Page:
    one, lang = chosen(s), s.lang
    if one is None:
        return disk(s)
    spoken_is = dict(words.LANGUAGES)[lang] if lang == s.a.language else "Chinese"
    language_is = f"{spoken_is} · {words.KEYBOARDS[s.a.keyboard]}"
    rows = [
        ["language", t(s, "row_lang"), language_is],
        ["disk", t(s, "row_crypt"), t(s, "crypt_on" if s.a.encrypt else "crypt_off")],
        ["name", t(s, "row_name"), t(s, "row_name_is", name=s.a.name)],
    ]
    blocks: list[Page] = [
        {"is": "both", "gone": gone(s, one), "kept": {"head": t(s, "kept"), "rows": _others(s, 3)}},
        {"is": "summary", "rows": rows, "change": t(s, "change")},
        {"is": "say", "words": t(s, "power_cut")},
    ]
    return _page(
        s,
        t(s, "check_head"),
        "",
        t(s, "check_cap"),
        "unsure",
        blocks,
        step=4,
        back=t(s, "back"),
        next=[t(s, "erase"), "dng"],
    )


def work(s: State) -> Page:
    at = STEPS.index(s.at) if s.at in STEPS else 0
    share = {"check": 0.03, "disk": 0.1, "copy": 0.15 + 0.45 * s.copied, "start": 0.65, "restart": 1.0}[STEPS[at]]
    if s.at == "start":
        share += 0.33 * min(1.0, s.copied)
    names = {k: t(s, f"s_{k}") for k in STEPS}
    if s.at == "copy" and s.copied:
        names["copy"] += f", {int(s.copied * 100)} %"
    rows = [["done" if i < at else "now" if i == at else "later", names[k]] for i, k in enumerate(STEPS)]
    blocks: list[Page] = [{"is": "bar", "share": share}, {"is": "steps", "rows": rows}]
    return _page(
        s, t(s, "work_head"), t(s, "work_sub"), t(s, "work_cap"), "down", blocks, keys=t(s, "details"), pct=share
    )


def done(s: State) -> Page:
    blocks: list[Page] = [
        {"is": "open", "scan": qr.encode(f"http://{s.address}/") if s.address else None, "lead": t(s, "done_open"),
         "name": f"{s.a.name}.local", "or": s.address, "then": t(s, "done_code")},
    ]  # fmt: skip
    other = ["off", t(s, "off_instead")]
    head, sub = t(s, "done_head"), t(s, "done_sub", n=s.left)
    return _page(
        s, head, sub, t(s, "done_cap"), "happy", blocks, light="g", other=other, next=[t(s, "restart_now"), "pri"]
    )


def stopped(s: State) -> Page:
    """Right before the first write the disk was not as it was shown."""
    one, lang = chosen(s), s.lang
    why = (
        t(s, f"stop_{s.why}")
        if s.why in ("gone", "other", "marks", "others", "again")
        else t(s, "stop_why", why=words.say(f"why_{s.why or 'unknown'}", lang))
    )
    row = {
        "head": t(s, "stop_disk"),
        "name": disk_name(one, lang) if one else "",
        "under": where_is(one, lang) if one else [],
        "say": why[:1].upper() + why[1:],
    }
    blocks: list[Page] = [{"is": "warned", **row}]
    other = ["off", t(s, "stop_off")]
    return _page(
        s,
        t(s, "stop_head"),
        t(s, "stop_changed"),
        t(s, "stop_cap"),
        "unsure",
        blocks,
        other=other,
        next=[t(s, "stop_look"), "pri"],
    )


def stuck(s: State) -> Page:
    said = t(s, "stuck_damaged" if s.why == "damaged" else "stuck_erased" if s.erased else "stuck_whole")
    blocks: list[Page] = [{"is": "warned", "head": said, "name": "", "under": [], "say": ""}]
    other = ["off", t(s, "stop_off")]
    return _page(
        s, t(s, "stuck_head"), t(s, "stuck_sub"), "", "unsure", blocks, other=other, next=[t(s, "see_details"), "pri"]
    )


def refused(s: State) -> Page:
    """The install stick is not one to install from."""
    which = s.stick if s.stick in ("11", "12", "13") else "13"
    blocks: list[Page] = [{"is": "warned", "head": t(s, "st_same"), "name": "", "under": [], "say": ""}]
    return _page(s, t(s, f"st_{which}_head"), t(s, f"st_{which}"), "", "unsure", blocks, next=[t(s, "stop_off"), "pri"])


def own(s: State) -> Page:
    """An install image somebody built: whoever stands here decides, and "Switch off" is the first choice."""
    blocks: list[Page] = [{"is": "warned", "head": t(s, "st_same"), "name": "", "under": [], "say": ""}]
    other = ["off", t(s, "stop_off")]
    return _page(s, t(s, "own_head"), t(s, "own_say"), "", "unsure", blocks, other=other, next=[t(s, "own_go"), "dng"])


def phone_there(s: State) -> Page:
    """While a phone answers: which question it is at, and from the last one on which disk it chose."""
    at = ORDER.index(s.where)
    steps = [["done" if i < at else "here" if i == at else "later", t(s, f"q_{q}")] for i, q in enumerate(ORDER)]
    blocks: list[Page] = [{"is": "steps", "rows": steps}]
    one = chosen(s)
    if s.where == "check" and one:
        blocks.append({"is": "gone", **gone(s, one)})
    return _page(s, t(s, "phone_there"), t(s, "phone_take"), t(s, "phone_cap"), "look", blocks, step=at + 1, keys="")


PAGES = {"language": language, "disk": disk, "name": name, "check": check, "work": work, "done": done,
         "stopped": stopped, "stuck": stuck, "refused": refused, "own": own}  # fmt: skip


def page(s: State) -> Page:
    """What the machine's own screen shows."""
    s = replace(s, screen=True)
    return phone_there(s) if s.phone and s.where in ORDER else PAGES[s.where](s)


def places(p: Page) -> list[str]:
    """What can be reached with Tab, in this order."""
    out: list[str] = []
    for b in p["blocks"]:
        kind = b["is"]
        if kind == "langs":
            out += [f"lang:{code}" for code, _name, _on in b["items"]]
        elif kind == "keyboard":
            out += ["keyboard", "try"]
        elif kind == "disks":
            out += [f"disk:{r['id']}" for r in b["rows"] if r["id"]]
        elif kind == "switch":
            out.append(b["id"])
        elif kind == "fields":
            out += [i["id"] for i in b["items"]]
        elif kind == "summary":
            out += [f"change:{r[0]}" for r in b["rows"]]
    if p["back"]:
        out.append("back")
    if p.get("other"):
        out.append(p["other"][0])
    if p["next"] and p["next"][1] != "no":
        out.append("next")
    return out
