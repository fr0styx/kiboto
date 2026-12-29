"""Everything Help and repair says (services/help_program.py), in one place: from what the checks found to the
page that is drawn (draw.help_page) or written as text (as_text).

It names no person, share, app or serial number and quotes no log: a page may be photographed and sent to
someone. Where nothing here can repair a fault, it says what the person can do today; a line to type only
where that is the one way and was tried on a real machine."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backend.machine_screen import qr, words

Page = dict[str, Any]
BACK = [["Esc", "Back"]]
LINE = ["T", "Command line; Alt+F6 comes back here"]
AGAIN = ["Enter", "Look again"]
PUT_BACK = ["Enter", "Put it back"]
GO_ON = ["Enter", "Go on"]
CHOOSE = "Press a number, or Up, Down and Enter"
MAKE_ROOM = ["apt clean", "journalctl --vacuum-size=200M"]
AUTOMATIC = "Put the network back to automatic"
FORGOT = "I forgot the password"
BEFORE = "Go back to the version before"
WHY, WRONG = "Why the page does not open", "What is wrong on this machine"
CHANGING = "Kiboto is changing its own files"  # an update, going back or the clean-up of the system disk
OFTEN = 3  # systemd started the root service again this often (help_checks.STOPS)


@dataclass
class Facts:
    """What the checks found. kiboto: answers, starting, stopping, stops, silent, stopped, unfinished, unknown."""

    busy: str = ""  # "update" or "packages": software is being changed, so nothing is restarted
    kiboto: str = "answers"
    known: bool = True  # systemd answered: without its word nothing is restarted
    busy_known: bool = True  # and said whether software is being changed
    door: bool = True  # the root service runs, or is on its way
    door_starting: bool = False
    door_settled: bool = True  # it has run for a while since its last start
    door_stops: int = 0
    stopped_at: float = 0.0
    stops: int = 0
    disk: str = "ok"  # full, readonly, unreadable, silent
    free: int = 0
    copies: bool = False  # copies of the system from before updates are kept: they hold deleted files too
    net: str = "ok"  # no_cable, no_address, no_router, silent, unknown
    card: str = ""
    address: str = ""
    router: str = ""
    network: str = ""
    network_set: bool = False  # something is set by hand here that the network can do without
    wall: str = "open"  # off, closed, unknown
    let_in: bool = False  # it lets Kiboto's page in from here because somebody said so on this screen
    may_let_in: bool = False  # it does not, and that can be done here
    port: int = 8082
    short: bool = False  # the address opens without the number too (backend/services/short_address.py)
    scheme: str = "https"
    name: str = ""
    version: str = ""
    # there is a version to go back to; the typed line "keeps" today's people and passwords, or takes "all" back
    back: str = ""
    typed: str = "kiboto revert"  # that line (help_checks.typed_line)
    machines: bool = False  # it puts that day's list of virtual machines back too,
    unlisted: bool = False  # and that of encrypted folders
    before: str = ""  # to this release (its folder's name), and how it is said: 2.1.6
    before_version: str = ""
    before_day: str = "that day"  # whose settings come back
    before_helps: bool = True  # that version has Help and repair too
    current: str = ""  # the release it runs now, by its folder's name
    old: bool = False  # that version is below the lowest one installed without a password (release_floor)
    sealed: bool = False  # there are encrypted shared folders, and that version is from before them
    cut: bool = False  # an update or going back was cut off and is neither finished nor undone


def row(kind: str, name: str, said: str = "", key: str = "") -> Page:
    """kind: ok, warn, now (at work), later (not begun), sel (chosen), plain."""
    return {"is": "row", "kind": kind, "name": name, "words": said, "key": key}


def card(head: str, *lines: str, typed: list[str] | None = None) -> Page:
    return {"is": "card", "head": head, "lines": list(lines), "typed": typed or []}


def field(dots: int, said: str, shown: str = "") -> Page:
    """Where a password is typed: how many letters, or the letters themselves while Tab shows them."""
    return {"is": "field", "dots": dots, "shown": shown, "lines": [said]}


def _page(head: str, blocks: list[Page], foot: Page, **side: Any) -> Page:
    out = {"mood": "look", "light": "a", "title": "", "sub": "", "stamp": "", "under": "", "bays": [], "secret": False}
    return {**out, "head": head, "blocks": blocks, "foot": foot, **side}


def stamp(f: Facts, now: float) -> str:
    """When this was found and on which version: for whoever gets the photo."""
    return f"{words.day(now)}, {words.clock(now)}" + (f". Kiboto {f.version}" if f.version else "")


def _room(f: Facts) -> str:
    return f"{f.free / 1e9:.0f} GB" if f.free >= 10e9 else f"{f.free / 1e9:.1f} GB"


# --- the four checks -----------------------------------------------------------------------------
def kiboto_row(f: Facts) -> Page:
    if f.busy and f.kiboto != "answers":
        if f.busy == "update":
            return row("now", CHANGING, "Its page may be away until that has finished.")
        return row("now", "Debian is installing packages", "Kiboto’s page may be away until that has finished.")
    if f.kiboto == "answers":
        fail = "The page opens, but changes to the machine fail."
        if not f.known:
            return row("warn", "Kiboto’s page opens", "Debian does not say whether its system service runs.")
        if f.door_starting:
            return row("now", "Kiboto’s system service is starting", f"{fail[:-1]} until it runs.")
        if f.door:
            return row("ok", "Kiboto is running")
        if f.door_stops >= OFTEN:
            return row("warn", "Kiboto’s system service does not stay running", fail)
        return row("warn", "Kiboto’s system service is not running", fail)
    stopped = f"It stopped on {words.day(f.stopped_at)} at {words.clock(f.stopped_at)}." if f.stopped_at else ""
    return {
        "starting": row("now", "Kiboto is starting", "Its page can take up to four minutes after a start."),
        "stopping": row("now", "Kiboto is closing", "That can take up to three minutes."),
        "unknown": row(
            "warn", "Kiboto could not be checked", "Its page does not answer, and Debian does not say whether it runs."
        ),
        "stops": row(
            "warn", "Kiboto does not stay running", f"It has stopped {f.stops} times and starts again each time."
        ),
        "silent": row("warn", "Kiboto runs, but its page does not answer"),
        "unfinished": row("warn", "The last update did not finish", "Kiboto waits until it is finished or undone."),
        "stopped": row("warn", "Kiboto is not running", stopped),
    }[f.kiboto]


def disk_row(f: Facts) -> Page:
    return {
        "ok": row("ok", "The system disk has room", f"{_room(f)} free"),
        "full": row("warn", "The system disk is full", f"{_room(f)} free. Kiboto needs room there to work."),
        "readonly": row(
            "warn", "The system disk takes no changes", "Debian does this to protect a disk that has errors."
        ),
        "unreadable": row("warn", "Kiboto’s settings cannot be read", "The system disk may be failing."),
        "silent": row("warn", "The system disk does not answer", "It may be failing."),
    }[f.disk]


def net_row(f: Facts) -> Page:
    set_to = f"This machine is set to {f.address} and looks for the router at {f.router}."
    return {
        "ok": row("ok", "The router answers", f"This machine is {f.address}"),
        "no_router": row(
            "ok", f"This machine is {f.address}", "No router is set, so it is reached from its own network only."
        ),
        "no_cable": row("warn", "No network cable", "Nothing is plugged in, or the device at the other end is off."),
        "no_address": row("warn", "This machine has no address", "No router has given it one."),
        "silent": row("warn", "The router does not answer", set_to),
        "unknown": row("plain", "The network was not checked"),
    }[f.net]


LET_IN = "Only from this network, until the next restart."


def wall_row(f: Facts) -> Page:
    why = (
        "Its rules could not be read for this network." if f.network else "Without a network there is nothing to check."
    )
    return {
        "open": row("ok", "The firewall lets Kiboto’s page in", LET_IN)
        if f.let_in
        else row("ok", "The firewall lets your home in"),
        "off": row("ok", "The firewall is off"),
        "unknown": row("plain", "The firewall was not checked", why),
        "closed": row(
            "warn",
            "The firewall does not let your home in",
            f"This machine’s network, {f.network}, does not count as home.",
        ),
    }[f.wall]


def rows(f: Facts) -> list[Page]:
    return [kiboto_row(f), disk_row(f), net_row(f), wall_row(f)]


def in_order(f: Facts) -> bool:
    """Nothing here explains why the page would not open."""
    return f.kiboto == "answers" and f.net != "unknown" and not [r for r in rows(f) if r["kind"] in ("warn", "now")]


def _minutes(kiboto: str) -> str:
    """How long its restart takes at most: one that hangs is given two and a half minutes to close first."""
    n = {"silent": 7, "unfinished": 10}.get(kiboto, 4)
    return f"This can take up to {words.count(n)} minutes."


def _short(r: Page, f: Facts) -> str:
    return f"{_room(f)} free on the system disk" if r["name"] == "The system disk has room" else r["name"]


# --- pages ---------------------------------------------------------------------------------------
def choice(lines: list[tuple[str, str]], chosen: int) -> list[Page]:
    return [row("sel" if i == chosen else "plain", *line, key=str(i + 1)) for i, line in enumerate(lines)]


def menu(chosen: int = 0, f: Facts | None = None) -> Page:
    """`f` with a version to go back to: only then the last line is there."""
    lines = [
        ("The page does not open", "Looks for the reason and says what to do"),
        (FORGOT, "Gives an administrator a one-time password"),
        (AUTOMATIC, "Undoes a fixed address, bonds and VLANs"),
        ("Restart the machine", "Everyone loses the connection for a few minutes"),
    ]
    if f and f.back:
        lines.append((BEFORE, f"Kiboto {f.before_version}, with its settings of {f.before_day}"))
    return _page(
        "Help and repair",
        choice(lines, chosen),
        {"say": CHOOSE, "right": BACK},
        sub="For when Kiboto’s page does not open, or nobody can sign in.",
        under="None of these touch your files.",
    )


def looking(done: list[Page]) -> Page:
    names = ["Kiboto", "The system disk", "The network", "The firewall"]
    said = ["Asking its page", "", "Asking the router", ""]
    left = [
        row("now" if i == len(done) else "later", names[i], said[i] if i == len(done) else "")
        for i in range(len(done), 4)
    ]
    return _page(
        "Looking for the reason",
        [*done, *left],
        {"right": BACK},
        title="One moment.",
        sub="This only looks. Nothing is changed.",
        under="This takes up to 20 seconds.",
    )


def _site(f: Facts, name: str) -> str:
    """What to type for Kiboto's page, as the first screen says it."""
    return name if f.short else f"{name}:{f.port}"


def address(f: Facts) -> Page:
    number = _site(f, f.address)
    name = _site(f, f.name) if f.name else number
    return {
        "is": "address",
        "name": name,
        "or": number if name != number else "",
        "then": f"The browser then shows :{f.port}." if f.short else "",
        "scan": qr.encode(f"{f.scheme}://{number}"),
    }


def fine(f: Facts, now: float) -> Page:
    unsure = f.wall == "unknown"
    passed = [_short(r, f) for r in rows(f)][: 3 if unsure or f.let_in else 4]
    last = card(
        "It still does not open there?",
        "Is your phone on the same network? A guest network or a VPN can be in the way.",
    )
    return _page(
        "Kiboto answers on this machine",
        [address(f), {"is": "passed", "items": passed}, wall_row(f) if f.let_in else last],
        {"left": BACK, "button": ["Enter", "Close it again"]} if f.let_in else {"right": BACK},
        mood="happy",
        light="g",
        title="Three checks are fine." if unsure else "All four checks are fine.",
        sub="The firewall could not be checked." if unsure else "",
        stamp=stamp(f, now),
        under="On your phone or computer, open",
    )


HOME_ROUTER = (
    "Connect this machine to a router that gives out home addresses: they begin with 10, 192.168, or 172.16 to 172.31."
)


def page_let_in(f: Facts, now: float) -> Page:
    """What was asked for on this screen, and that it does not last."""
    return _page(
        "The firewall lets Kiboto’s page in",
        [
            address(f),
            row("warn", "Only until the next restart", "Sign in now: Kiboto then asks which network is home."),
            card("Everything else is as before", "Shared folders and apps stay closed from this network."),
        ],
        {"right": BACK},
        mood="happy",
        light="g",
        title="It worked.",
        stamp=stamp(f, now),
        under="On your phone or computer, open",
    )


def page_closed(f: Facts, now: float) -> Page:
    return _page(
        "The firewall is closed again",
        [row("ok", "Kiboto’s page is closed from this network", "As it was before.")],
        {"right": BACK},
        title="Done.",
        stamp=stamp(f, now),
    )


def wall_not_changed(f: Facts, now: float) -> Page:
    """It could not be done, or something else changed the firewall meanwhile."""
    other = "If another device still opens Kiboto, over Tailscale for example, tick “Kiboto (this page)” there in Settings, Security, Firewall."
    said = (
        "Try it once more. If this stays, restart the machine with 4 in the menu: after that the page is closed again."
        if f.let_in
        else f"Try it once more. {other} Else {HOME_ROUTER[0].lower()}{HOME_ROUTER[1:]}"
    )
    return _page(
        "The firewall was not changed",
        [
            row("warn", "Kiboto could not change it"),
            card("What you can do", said),
        ],
        {"right": BACK},
        mood="unsure",
        title="It did not work.",
        stamp=stamp(f, now),
    )


# --- room on a full system disk ------------------------------------------------------------------
def _size(n: float) -> str:
    return f"{n / 1e9:.0f} GB" if n >= 10e9 else f"{n / 1e9:.1f} GB" if n >= 1e8 else f"{n / 1e6:.0f} MB"


def making_room(secs: float) -> Page:
    return _page(
        "Making room",
        [row("now", "Removing old packages and logs", f"{int(secs)} seconds so far")],
        {},
        title="One moment.",
        sub="This page changes by itself.",
        under="This can take a few minutes. Please leave the machine on.",
    )


def room_made(f: Facts, now: float, said: Page) -> Page:
    """The disk has room now. `said`: what root removed (system_disk_clean.make_room)."""
    names = {"packages": "Update packages", "logs": "Old system logs"}
    gone = [row("ok", names[i["id"]], _size(i["bytes"])) for i in said.get("items", []) if i["bytes"] >= 1e6]
    freed = float(said.get("bytes") or 0)
    return _page(
        f"{_size(freed)} came free" if freed >= 1e6 else "The system disk has room again",
        [
            *gone,
            row("ok", "The system disk has room", f"{_size(f.free)} free"),
            card("Does Kiboto’s page open now?", "Look again: if Kiboto does not run yet, it can be started there."),
        ],
        {"left": BACK, "button": AGAIN},
        mood="happy",
        light="g",
        title="It worked.",
        stamp=stamp(f, now),
    )


def still_full(f: Facts, now: float, said: Page) -> Page:
    """What may go from here is gone, and it was not enough."""
    freed, any_gone = float(said.get("bytes") or 0), any(i["count"] for i in said.get("items", []))
    left = f"{_size(f.free)} free. Kiboto needs more room to work."
    if freed >= 1e6:
        what = row("warn", f"{_size(freed)} came free", left)
    elif any_gone and f.copies:
        what = row("warn", "What was removed is still held", "By the copies of the system from before updates.")
    else:
        what = row("warn", "Nothing more could be removed from here", left)
    how = "Press T, sign in as root and type both lines. They also remove packages still to be installed and newer logs. If Kiboto’s page opens, "
    how += (
        "delete a copy in Settings, System, Start from before an update: the copies hold room too."
        if f.copies
        else "look in Settings, System, System disk what else can go."
    )
    return _page(
        "The system disk is still full",
        [what, card("What you can do", how, typed=MAKE_ROOM)],
        {"left": [*BACK, LINE]},
        mood="unsure",
        title="Not enough yet.",
        stamp=stamp(f, now),
    )


def room_takes_long(f: Facts, now: float) -> Page:
    """No word came in all that time: it may still remove files, and what it has removed is gone."""
    how = "If so, it goes on by itself. Leave the machine on and look again later, with Enter here or with 1 in the menu: that shows whether the system disk has room."
    return _page(
        "Making room takes longer than usual",
        [
            row("warn", "The system disk is still full", f"{_size(f.free)} free so far"),
            card("What you can do", how),
        ],
        {"left": BACK, "button": AGAIN},
        mood="unsure",
        title="It may still be at work.",
        stamp=stamp(f, now),
    )


def no_room_made(f: Facts, now: float, why: str = "") -> Page:
    """`why`: system_disk_clean.waits_for, but for an update or Debian at work (not_now); "" without an answer."""
    restart = "Restart the machine with 4 in the menu, then try this again."
    typed = "Try it once more. If this stays, press T, sign in as root and type both lines."
    name, does = {
        "copy": ("This start is from a copy of the system", restart),
        "promote": ("A copy becomes the main system at the next start", restart),
        "offline": ("The packages from the installation are still needed", typed),
        "disk": ("The system disk could not be read just now", typed),
    }.get(why, ("Kiboto could not make room", typed))
    line = does == typed
    return _page(
        "Nothing was removed" if why else "Making room did not work",
        [row("warn", name), card("What you can do", does, typed=MAKE_ROOM if line else [])],
        {"left": [*BACK, LINE]} if line else {"right": BACK},
        mood="unsure",
        title="Nothing was changed." if why else "It did not work.",
        stamp=stamp(f, now),
    )


def _advice(f: Facts) -> tuple[Page, Page, str]:
    """What to do about the first fault that stands in the way of the others: (card, foot, what Enter does)."""
    plain = {"left": BACK, "button": AGAIN}
    if f.busy and f.kiboto != "answers":
        return (
            card(
                "Please wait, and leave the machine on",
                "Nothing can be restarted from here until that has finished.",
            ),
            plain,
            "look",
        )
    if f.disk == "full":
        said = "Removes downloaded update packages that are no longer needed, and old system logs; the last week’s stay. Files, apps, settings and older versions are not touched. Asks for an administrator’s password."
        return card("Make room?", said), {"left": BACK, "button": ["Enter", "Make room"]}, "room"
    if f.disk in ("readonly", "unreadable", "silent"):
        said = "Restart the machine once. If this comes back, the system disk is probably failing. Kiboto can then be installed on a new one, with its settings from a backup."
        return card("What you can do", said), {"left": BACK, "button": ["R", "Restart the machine"]}, ""
    broken = not f.door or f.kiboto not in ("answers", "starting", "stopping")
    if not f.known or (broken and not f.busy_known):
        said = "Look again in a minute. If this stays, press R to restart the machine. Virtual machines and apps are closed first."
        foot = {"left": [*BACK, ["R", "Restart the machine"]], "button": AGAIN}
        return card("What you can do", said), foot, "look"
    if f.kiboto in ("starting", "stopping") or (f.kiboto == "answers" and f.door_starting):
        return card("Give it a moment", "Look again in a few minutes."), plain, "look"
    if f.kiboto == "unfinished":
        return (
            card(
                "Finish it?",
                f"Kiboto finishes the update, or goes back to the version before by itself. {_minutes(f.kiboto)}",
            ),
            {"left": BACK, "button": ["Enter", "Finish it"]},
            "restart",
        )
    if f.kiboto == "answers" and not f.door:
        said = "Kiboto’s page stays open, and your files, apps and virtual machines are left alone."
        return card("Start the system service again?", said), {"left": BACK, "button": ["Enter", "Start it"]}, "restart"
    if f.kiboto != "answers":
        said = f"Your files, apps and virtual machines are left alone. A copy, backup or restore running now is cut short. {_minutes(f.kiboto)}"
        return card("Restart Kiboto?", said), {"left": BACK, "button": ["Enter", "Restart Kiboto"]}, "restart"
    if f.net in ("silent", "no_address") and f.network_set:
        said = "Is the router on, and the cable in? If so, the settings made here may not fit it. The router can give this machine an address instead, and it appears on this screen. Asks for an administrator’s password."
        return card(f"{AUTOMATIC}?", said), {"left": BACK, "button": PUT_BACK}, "network"
    if f.net != "ok" and f.net != "no_router":
        said = {
            "no_cable": "Plug the cable in at both ends, and check that the router or switch is on. A small light beside the socket then comes on. After that, look again.",
            "no_address": "Turn the router off and on again, wait two minutes, then look again. If this machine is on Wi-Fi, plug in a network cable.",
            "unknown": "Look again in a minute.",
            "silent": "Is the router on, and the cable in? If you changed the router, the address set on this machine may no longer fit it.",
        }[f.net]
        return card("What you can do", said), plain, "look"
    if f.may_let_in:
        said = "Only Kiboto’s page, only from this network, until the next restart. Other devices on this network can then open the sign-in page too. Asks for an administrator’s password."
        return card("Let Kiboto’s page in?", said), {"left": BACK, "button": ["Enter", "Let it in"]}, "let_in"
    return card("What you can do", f"{HOME_ROUTER} Or open Kiboto over Tailscale, if you use it."), plain, "look"


def found(f: Facts, now: float) -> Page:
    """The page for whatever the checks found; `enter` in it is what Enter does there."""
    if in_order(f):
        return {**fine(f, now), "enter": "close" if f.let_in else ""}
    all_rows = rows(f)
    what, foot, enter = _advice(f)
    wrong = [r for r in all_rows if r["kind"] == "warn"]
    fine_ones = [r for r in all_rows if r["kind"] == "ok"]
    rest = ""
    if wrong and fine_ones and len(wrong) + len(fine_ones) == 4:
        rest = "The other checks are fine." if len(fine_ones) > 1 else "The other check is fine."
    opens = f.kiboto == "answers" and f.net in ("ok", "no_router") and f.wall != "closed"
    return {
        **_page(WRONG if opens else WHY, [*all_rows, what], foot, stamp=stamp(f, now)),
        "mood": "unsure" if wrong else "look",
        "title": "Found it." if wrong else "Nothing to repair now.",
        "sub": rest,
        "enter": enter,
    }


def restarting(f: Facts, secs: float, was: str = "") -> Page:
    """While it is started again; `was` is how Kiboto was before."""
    was = was or f.kiboto
    ready = f.door and not f.door_starting
    door = row("ok", "Kiboto’s system service is running") if ready else row("now", "Starting Kiboto’s system service")
    if was == "answers":
        wait = {"title": "One moment.", "sub": "This page changes by itself."}
        if ready:  # it may stop again at once: no tick before it has run for a while
            door = row("now", "Seeing whether the system service stays")
        return _page("Starting the system service", [row("ok", "Kiboto’s page opens"), door], {}, **wait)
    so_far = f"{int(secs)} seconds so far"
    page = [row("now", "Waiting for Kiboto’s page", so_far)]
    if f.kiboto == "stopping":
        page = [row("now", "Closing Kiboto first", so_far), row("later", "Waiting for Kiboto’s page")]
    return _page(
        "Finishing the update" if was == "unfinished" else "Restarting Kiboto",
        [door, *page],
        {},
        title="One moment.",
        sub="This page changes by itself.",
        under=f"{_minutes(was)} Please leave the machine on.",
    )


def worked(f: Facts, now: float) -> Page:
    return _page(
        "Kiboto answers again",
        [address(f)],
        {"right": BACK},
        mood="happy",
        light="g",
        title="Kiboto is running again.",
        stamp=stamp(f, now),
        under="On your phone or computer, open",
    )


def way_back(f: Facts) -> list[Page]:
    if not f.back:
        return []
    after = "Saved settings go back. New settings may stay. Files, people and passwords stay."
    return [card("If that does not help: the version before", f"Press Esc, then 5 in the menu. {after}")]


ONLY_KIBOTO = (False, True)


def _what_was_done(started: tuple[bool, bool], finishing: bool, secs: float) -> tuple[str, str]:
    """Which services were started again (the system service, Kiboto itself) and what came of it, in two places."""
    minutes = round(secs / 60)
    after = f"{words.count(minutes)} minutes have passed" if minutes > 1 else "it stopped again"
    if started == ONLY_KIBOTO:
        return f"Kiboto was restarted, and {after}.", "Only Kiboto was restarted. Nothing else was changed."
    if started[1]:
        after = after if minutes > 1 else "that did not last"
        said = f"Kiboto and its system service were started again, and {after}."
        return said, "Only these two were started again. Nothing else was changed."
    only = "Only the system service was started again"
    return (
        f"The system service was started again, and {after}.",
        f"{only}: it finishes or undoes the update." if finishing else f"{only}. Nothing else was changed.",
    )


def failed(
    f: Facts, now: float, secs: float, started: tuple[bool, bool] = ONLY_KIBOTO, finishing: bool = False
) -> Page:
    """`started` is what was started again, `finishing` that it was for an update that had not finished."""
    all_rows = rows(f)
    first = kiboto_row(f)
    others = [r for r in all_rows[1:] if r["kind"] == "warn"]
    sub, under = _what_was_done(started, finishing, secs)
    head = "Kiboto still does not answer"
    if f.kiboto == "answers":
        often = f.door_stops >= OFTEN
        head = "The system service does not stay running" if often else "The system service does not start"
    return _page(
        head,
        [
            first,
            *others,
            {"is": "passed", "items": [_short(r, f) for r in all_rows[1:] if r["kind"] == "ok"]},
            card(
                "Try this first: restart the machine",
                "Virtual machines and apps are closed first. This takes a few minutes.",
            ),
            *([] if others else way_back(f)),  # it does not help against those
        ],
        {"left": [*BACK, ["T", "Command line"]], "button": ["R", "Restart the machine"]},
        mood="unsure",
        title="It did not work.",
        sub=sub,
        stamp=stamp(f, now),
        under=under,
    )


def ask_restart() -> Page:
    return _page(
        "Restart the machine?",
        [
            card(
                "What happens",
                "Virtual machines and apps are closed first, then everything starts again.",
                "Your files stay as they are. A copy or a backup running now is cut short.",
            )
        ],
        {"left": [["Esc", "Keep it running"]], "button": ["R", "Restart now"]},
        mood="idle",
        title="Nothing has happened yet.",
        sub="Esc goes back and changes nothing.",
        under="Everyone loses the connection for a few minutes.",
    )


def restart_there() -> Page:
    """While Kiboto answers, its own restart is the better one."""
    return _page(
        "Restart the machine",
        [
            card(
                "Kiboto is running, so let it do this",
                "Go back to the first screen, then press R twice. Kiboto closes virtual machines first, and says so when a copy or a backup is still running.",
            )
        ],
        {"right": [["Esc", "Back to the first screen"]]},
        mood="idle",
        title="Nothing has happened yet.",
        sub="Restarting is on the first screen.",
        under="Everyone loses the connection for a few minutes.",
    )


def not_now(f: Facts, what: str = "") -> Page:
    """`what` was asked for: "network", "forgot", "version", "let_in", "close", "room", or "" for a restart."""
    cannot = {"network": "The network can’t be changed", "forgot": "No password can be reset"}
    cannot["version"] = "You can’t go back a version"
    cannot["let_in"] = cannot["close"] = "The firewall can’t be changed"
    cannot["room"] = "No room can be made"
    going_on = CHANGING if f.busy == "update" else "Debian is installing packages"
    return _page(
        "Not now",
        [
            row("now", going_on),
            card(
                "Please wait, and leave the machine on",
                f"{cannot.get(what, 'Nothing can be restarted')} from here until that has finished.",
            ),
        ],
        {"left": BACK, "button": AGAIN},
        title="Nothing was changed." if what else "Nothing was restarted.",
    )


def going(ok: bool = True, late: bool = False) -> Page:
    hold = "If nothing happens for ten minutes, hold the power button until the machine is off, then turn it on. What is being written at that moment can be lost."
    if ok:  # with a system disk that no longer answers the machine never gets there by itself
        return _page(
            "Restarting the machine",
            [
                row("now", "Closing virtual machines and apps", "Then everything starts again."),
                card("If the screen stays dark", hold),
            ],
            {},
            title="One moment.",
            sub="The screen goes dark in between.",
            under="This takes a few minutes.",
        )
    said = ["Press Ctrl+Alt+Del: the machine then closes everything and starts again."]
    if late:
        said.append(hold)
    return _page(
        "The restart did not begin",
        [card("What you can do", *said)],
        {"right": BACK},
        mood="unsure",
        title="The machine still runs." if late else "Nothing was restarted.",
        sub="It was asked to restart two minutes ago." if late else "",
    )


# --- a password, and the network back to automatic -----------------------------------------------
def _untouched(mood: str = "idle") -> Page:
    return {"mood": mood, "title": "Nothing has happened yet.", "sub": "Esc goes back and changes nothing."}


def _wrong(name: str, left: int, hint: str) -> Page:
    said = f"{words.count(left)} {'try' if left == 1 else 'tries'} left"
    return row("warn", name, f"{said[0].upper()}{said[1:]}. {hint}")


def password(
    button: str,
    dots: int,
    keyboard: str,
    shown: str = "",
    wrong: int | None = None,
    busy: bool = False,
    by: str = "",
    slow: bool = False,
) -> Page:
    """`wrong`: the last one was not right, and so many tries are left. No name is asked for, and none is shown.
    `slow`: what a right one begins takes its time before it answers."""
    layout = f"{keyboard} keyboard. " if keyboard else ""
    key = "Tab hides it again." if shown else "Tab shows what you type."
    checking = "Checking it. This can take a few minutes." if slow else "Checking it."
    blocks = [field(dots, checking if busy else f"{layout}{key}", shown)]
    if wrong is not None:
        hint = "Look at what you type with Tab: the keyboard may have another layout."
        blocks.insert(0, _wrong("That password is not right", wrong, hint))
    return _page(
        "Type a password",
        blocks,
        {} if busy else {"left": BACK, "button": ["Enter", button]},
        **({"title": "One moment."} if busy else _untouched("idle" if wrong is None else "unsure")),
        under=by or "An administrator’s password for Kiboto, or the password of root on this machine.",
        secret=True,
    )


def wait_for_password(secs: float, code: bool = False) -> Page:
    minutes = max(1, -(-int(secs) // 60))
    return _page(
        "Too many wrong tries" if code else "Too many wrong passwords",
        [
            row("warn", f"The next try is in {words.count(minutes)} minute{'s' if minutes > 1 else ''}"),
            card("Until then", "Looking for the reason and restarting need no password."),
        ],
        {"right": BACK},
        **{**_untouched("unsure"), "sub": ""},
    )


def _count(n: int, one: str, more: str) -> str:
    return one if n == 1 else f"{words.count(n)} {more}"


def _gone(plan: Page) -> str:
    """What the reset takes away, as one sentence (hardware/net/automatic.py says what there is)."""
    said = {
        "addresses": lambda n: _count(n, f"the fixed address {plan.get('address') or ''}".strip(), "fixed addresses"),
        "bonds": lambda n: _count(n, "the bond", "bonds"),
        "vlans": lambda n: _count(n, "the VLAN", "VLANs"),
        "bridges": lambda n: _count(n, "the bridge for virtual machines", "bridges for virtual machines"),
        "routes": lambda n: _count(n, "a further route", "further routes"),
        "dns": lambda _n: "the DNS servers",
        "sizes": lambda _n: "the packet size",
        "v6": lambda _n: "the IPv6 setting",
    }
    parts = [say(plan[key]) for key, say in said.items() if plan.get(key)]
    text = ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1] if parts else "nothing"
    return f"{text[0].upper()}{text[1:]}."


def ask_network(plan: Page) -> Page:
    lines = [_gone(plan)]
    if plan.get("bridges"):
        lines.append("Virtual machines on the bridge have no network until it is made again in Kiboto.")
    return _page(
        f"{AUTOMATIC}?",
        [
            card("What goes", *lines),
            card(
                "What comes",
                "The router gives this machine an address, and it appears on this screen.",
                "If no router answers within 90 seconds, the settings from before come back by themselves.",
            ),
        ],
        {"left": BACK, "button": PUT_BACK},
        **_untouched(),
        under="Everyone loses the connection for a moment.",
    )


def no_network(why: str, address: str = "") -> Page:
    """Why there is nothing to put back; nothing was changed. `why` as hardware/net/automatic.py says it."""
    is_now = f"This machine is {address}." if address else "The router has given this machine no address yet."
    head, name, said = {
        "automatic": ("The network is automatic already", "Nothing is set by hand here", is_now),
        "other": (
            "Not from here",
            "Another program runs this machine’s network",
            "Kiboto leaves its settings alone. Change them in that program.",
        ),
        "no_cable": (
            "First a network cable",
            "No network cable",
            "Without one no router can give an address. Plug it in at both ends, then try again.",
        ),
        "trial": (
            "Not now",
            "A change to the network is being tried",
            "It is kept or undone within five minutes. Try again after that.",
        ),
        "unknown": ("Not now", "The network settings could not be read", "Look at the system disk with 1 in the menu."),
    }[why]
    kind = {"automatic": "ok", "trial": "now"}.get(why, "warn")
    return _page(
        head,
        [row(kind, name, said)],
        {"right": BACK},
        mood="look" if kind != "warn" else "unsure",
        title="Nothing was changed.",
        sub="The page still does not open? Press Esc, then 1." if why == "automatic" else "",
    )


def network_at_work(secs: float, address: str = "") -> Page:
    asked = row("now", "Waiting for the router", f"{int(secs)} seconds so far")
    if address:
        asked = row("now", "Seeing whether the router answers", f"This machine is {address} now.")
    return _page(
        "Putting the network back",
        [row("ok", "The settings made here are set aside"), asked],
        {},
        title="One moment.",
        sub="This page changes by itself.",
        under="This takes up to 90 seconds.",
    )


def network_done(f: Facts, now: float) -> Page:
    said = "What still uses the old address needs this one: bookmarks, shared folders, a rule in the router."
    return _page(
        "The network is automatic",
        [address(f), card("Was the address another one before?", said)],
        {"right": BACK},
        mood="happy",
        light="g",
        title="It worked.",
        sub="The router gave this machine its address.",
        stamp=stamp(f, now),
        under="On your phone or computer, open",
    )


def network_undone(f: Facts, now: float, began: bool = True) -> Page:
    """Without a router that answers, or when it could not be begun: everything is as before."""
    if began:
        name = "No router answered"
        said = "Is the router on? Is the cable in one of its sockets for home devices? Then try again."
        head = "The settings from before are back"
    else:
        name = "The settings could not be changed"
        said = "Look for the reason with 1 in the menu: the system disk may be full or failing. If the connection is gone, it comes back within two minutes."
        head = "The network is as it was"
    return _page(
        head,
        [row("warn", name), card("What you can do", said)],
        {"right": BACK},
        mood="unsure",
        title="It did not work.",
        sub="Nothing was changed for good.",
        stamp=stamp(f, now),
    )


# --- a one-time password for an administrator ----------------------------------------------------
ANOTHERS = "The password of root on this machine, or another administrator’s for Kiboto."
SOMEBODY = "Use the password of root on this machine, or ask another administrator to type theirs."


def begin_forgot() -> Page:
    return _page(
        "Get back in without the password",
        [
            card(
                "Who can do this",
                "Somebody with the password of root on this machine, or another administrator of Kiboto with theirs.",
            ),
            card(
                "What comes",
                "One administrator gets a one-time password, shown on this screen. "
                "Files and encrypted folders stay as they are.",
            ),
        ],
        {"left": BACK, "button": GO_ON},
        **_untouched(),
    )


def code(typed: str, wrong: int | None = None, busy: bool = False) -> Page:
    said = "Checking it." if busy else "Six numbers from the authenticator app, or one of the recovery codes."
    blocks = [field(0, said, typed)]
    if wrong is not None:
        blocks.insert(0, _wrong("That code is not right", wrong, "Wait for the next code in the app."))
    return _page(
        "Type a code",
        blocks,
        {} if busy else {"left": BACK, "button": GO_ON},
        **({"title": "One moment."} if busy else _untouched("idle" if wrong is None else "unsure")),
        under="Your account asks for a second step, so this does too.",
        secret=True,
    )


def who(names: list[str], chosen: int = 0, more: bool = False) -> Page:
    under = "Other people get a new one from an administrator, in Kiboto."
    return _page(
        "Who gets a new password?",
        choice([(name, "") for name in names], chosen),
        {"say": CHOOSE, "right": BACK},
        **_untouched(),
        under=f"These are the first {words.count(len(names))} administrators. {under}" if more else under,
    )


def ask_forgot(name: str, second: bool) -> Page:
    """`second`: they have a second sign-in step, and the next page asks about it."""
    blocks = [
        card(
            "What goes",
            f"The old password of {name}. Phones, computers and apps that are signed in as {name} have to sign in "
            "again, and network drives may ask for the new one.",
        ),
        card("What stays", "All files, folders and settings."),
    ]
    if second:
        blocks.append(
            card(
                "Next: the phone or security key",
                f"The next page asks whether {name} lost it. A yes also takes away the authenticator, its recovery "
                f"codes and all passkeys of {name}. Nobody else’s.",
            )
        )
    return _page(
        f"A one-time password for {name}?",
        blocks,
        {"left": BACK, "button": GO_ON if second else ["Enter", "Make it"]},
        **_untouched(),
    )


def lost(name: str, chosen: int = 0) -> Page:
    lines = [
        ("No, it is still there", "Kiboto goes on asking for it after the password"),
        ("Yes, it is lost", "Takes away the authenticator, its recovery codes and all passkeys"),
    ]
    return _page(
        "Did you also lose your phone or security key?",
        choice(lines, chosen),
        {"say": CHOOSE, "right": BACK},
        **_untouched(),
        under=f"{name} signs in with a second step.",
    )


def making(name: str) -> Page:
    return _page(
        "Making a one-time password",
        [row("now", f"Setting it for {name}")],
        {},
        title="One moment.",
        sub="This page changes by itself.",
    )


def made(f: Facts, now: float, name: str, given: str, second: str, whole: bool) -> Page:
    """The one-time password. `second`: "" they have no second step, "kept" or "gone". Not `whole`: root's own copy
    of it was not written, or still has the second step."""
    closes = "It is shown only once: it goes with Esc, on another screen, and after ten minutes."
    blocks = [card("Write it down now", closes, typed=[given])]
    if not whole:
        blocks += [
            row("warn", "One thing is missing", "Signing in works, but changes to the machine itself may be refused."),
            card("What you can do", "Do this once more from the menu. The next password then counts everywhere."),
        ]
    else:
        if second == "gone":
            said = "Turn them on again in Security after signing in."
            blocks.append(row("ok", "The second step and the passkeys are gone", said))
        elif second:
            blocks.append(row("ok", "The second step is as before", "Kiboto asks for it after the password."))
        at = f"Open {_site(f, f.name) if f.name else 'Kiboto’s page'} and sign in with it."
        blocks.append(card("Then sign in", f"{at} Kiboto asks for a password of your own."))
    return _page(
        f"One-time password for {name}",
        blocks,
        {"right": [["Esc", "I have written it down"]]},
        mood="happy" if whole else "unsure",
        light="g" if whole else "a",
        title="It worked." if whole else "Almost.",
        stamp=stamp(f, now),
        secret=True,
    )


_NOT_MADE = {  # help_guard.Guard's words for it: head, row, what to do, title
    "failed": (
        "The password is as it was",
        "No new password was made",
        "Look for the reason with 1 in the menu: the system disk may be full or failing. Then try again.",
        "It did not work.",
    ),
    "unknown": (
        "No one-time password",
        "It is not known whether the old password still counts",
        "Look for the reason with 1 in the menu, then do this once more. The next one-time password counts either way.",
        "It did not work.",
    ),
    "away": (
        "The one-time password is gone from here",
        "Somebody went to another screen",
        "If nobody has written it down, do this once more from the menu.",
        "It is shown only once.",
    ),
    "key": (
        "This needs somebody else",
        "Your account asks for a security key, and this screen can’t",
        SOMEBODY,
        "Nothing was changed.",
    ),
    "off": (
        "This needs somebody else",
        "Your account is not an active administrator in Kiboto",
        SOMEBODY,
        "Nothing was changed.",
    ),
    "own": (
        "This needs somebody else",
        "Nobody can take away their own second step here",
        f"{SOMEBODY} With No instead, Kiboto goes on asking for it.",
        "Nothing was changed.",
    ),
    "nobody": (
        "Not from here",
        "No administrator has a password of Kiboto’s own",
        "They sign in through another service. Change the password there.",
        "Nothing was changed.",
    ),
}


def not_made(why: str) -> Page:
    head, name, said, title = _NOT_MADE.get(why, _NOT_MADE["failed"])
    return _page(head, [row("warn", name), card("What you can do", said)], {"right": BACK}, mood="unsure", title=title)


def too_late() -> Page:
    return _page(
        "That took too long",
        [
            row("now", "Type the password again", "It counts for one minute."),
            card("Why", "So that nobody can go on from here when you have left the machine."),
        ],
        {"left": BACK, "button": ["Enter", "Type it again"]},
        title="Nothing has happened.",
        sub="Everything is as it was.",
    )


# --- back to the version before -------------------------------------------------------------------
def ask_version(f: Facts) -> Page:
    """What goes comes first: that cannot be undone from here, nor in Kiboto."""
    lost = "Settings, shared folders, virtual machines’ settings, calendar, contacts, photo albums and chats with Kib go back where saved. New settings may stay."
    blocks = [row("warn", f"Changes since {f.before_day} can be lost", lost)]
    if f.old or f.sealed:  # one warning: of a third one a small screen shows the name alone (draw._tight)
        faults = "may have security faults that were fixed since"
        locked = "can’t open encrypted folders until the next update"
        said = f"It {', and '.join([locked] * f.sealed + [faults] * f.old)}."
        blocks.append(row("warn", f"Kiboto {f.before_version} is an old version", said))
    goes = "" if f.before_helps else f" Kiboto {f.before_version} does not have this menu."
    blocks += [
        card(
            "Stays as it is today",
            "All files and photos, people, passwords and new virtual machines. Apps and virtual machines that run now keep running.",
        ),
        card(
            "Meanwhile",
            f"Kiboto’s page is away for a few minutes. A copy or a backup running now is cut short.{goes}",
        ),
    ]
    under = f"This machine runs Kiboto {f.version}." if f.version else ""
    head = f"Go back to Kiboto {f.before_version}?"
    return _page(head, blocks, {"left": BACK, "button": GO_ON}, under=under, **_untouched())


def going_back(f: Facts, there: bool, secs: float, late: bool = False) -> Page:
    """`there`: that version is the current one now, and starts since `secs`."""
    if there:
        first = row("ok", f"The settings of {f.before_day} are back")
        so_far = f"{int(secs)} seconds" if secs < 120 else f"{words.count(int(secs // 60))} minutes"
        then = row("now", f"Starting Kiboto {f.before_version}", f"{so_far[0].upper()}{so_far[1:]} so far")
    else:
        first = row("now", f"Putting back the settings of {f.before_day}")
        then = row("later", f"Starting Kiboto {f.before_version}")
    leave = card("Please leave the machine on", "You can leave this screen: it goes on without it.")
    if late:
        leave = card(
            "This takes longer than usual",
            "Leave the machine on and look again later. If this page is still here in an hour, press Ctrl+Alt+Del: the machine restarts, and Kiboto then finishes this or returns to the version from before.",
        )
    return _page(
        f"Going back to Kiboto {f.before_version}",
        [first, then, leave],
        {"left": [["Esc", "First screen"]]},
        title="It is still at work." if late else "One moment.",
        sub="This page changes by itself.",
        under="" if late else "This takes a few minutes.",
    )


def gone_back(f: Facts, now: float, people: bool) -> Page:
    """`people`: that day's passwords are back too."""
    blocks = [address(f)]
    if people:
        blocks.append(
            row("warn", "That day’s people and passwords are back too", "Sign in with the password of that day.")
        )
    blocks.append(
        card(
            "Kiboto does not update itself",
            f"The newer version waits in Settings, System, Updates. What was set since {f.before_day} does not come back with it.",
        )
    )
    return _page(
        f"Kiboto {f.before_version} runs again",
        blocks,
        {"right": [["Esc", "Back to the first screen"]]},
        mood="happy",
        light="g",
        title="It worked.",
        stamp=stamp(f, now),
        under="On your phone or computer, open",
    )


def _no_version(head: str, block: Page, said: str, title: str = "Nothing was changed.", **side: Any) -> Page:
    return _page(
        head, [block, card("What you can do", said)], {"right": BACK}, **{"mood": "unsure", "title": title, **side}
    )


def not_gone_back(f: Facts, now: float) -> Page:
    """It was undone: the machine has the version and the settings from before."""
    return _no_version(
        "Going back did not work",
        row("ok", f"This machine has Kiboto {f.version} as before", "With today’s settings."),
        f"Look with 1 in the menu whether its page opens, and whether the system disk is full. Else Kiboto {f.before_version} does not start here any more.",
        "It did not work.",
        stamp=stamp(f, now),
    )


def another_version(f: Facts, now: float, runs: str, helps: bool, line: str = "") -> Page:
    """Neither the version that was asked for nor the one from before: `runs`, "" when it can't be told. `helps`: it has this menu; else `line`,
    what to type there."""
    said = "If a password does not work, try the one of an earlier day. If Kiboto’s page opens, a newer version waits in Settings, System, Updates."
    if not runs:
        said = "Restart the machine with 4 in the menu, then look with 1 whether Kiboto’s page opens."
    elif helps:
        said += " If it does not open, press H on the first screen."
    elif line:
        said += " If it does not open, write this line down: it is not shown again. Then press Alt+F6 on the first screen, sign in as root and type it."
    page = _no_version(
        "Another version runs now" if runs else "Going back did not work",
        row(
            "warn",
            f"This machine has Kiboto {runs}, not {f.before_version}"
            if runs
            else "It is not known which version of Kiboto this machine has now",
            "Its settings can be those of another day too.",
        ),
        said,
        "This is not what was asked for.",
        stamp=stamp(f, now),
    )
    if not runs:
        return page
    if line and not helps:
        page["blocks"][-1]["typed"] = [line]
    return {**page, "foot": {"right": [["Esc", "Back to the first screen"]]}}


def half_back(f: Facts, now: float) -> Page:
    return _no_version(
        "This stopped halfway",
        row(
            "warn",
            f"Going back to Kiboto {f.before_version} is not finished",
            "Kiboto’s page may stay closed until it is.",
        ),
        "Use 1 in the menu. It says whether the system disk is full, and there Enter lets Kiboto finish this or return to the version from before.",
        "It did not work.",
        stamp=stamp(f, now),
    )


def _by_hand(f: Facts, when: str, line: str, after: str = "") -> Page:
    """The typed command, with what it puts back; where none works (help_checks.typed_line) another try."""
    if not f.typed:
        return card("What you can do", f"{when}, restart the machine and try once more.")
    back = ["people", "passwords"] * (f.back == "all") + ["virtual machines"] * f.machines
    back += ["list of encrypted folders"] * f.unlisted
    lost = ""
    if back:
        *most, last = back
        said = f"{', '.join(most)} and {last}" if most else last
        gone = ": one encrypted since then can’t be opened any more" if f.unlisted else ""
        lost = f" It puts back that day’s {said}{gone}."
    return card("What you can do", f"{when}, press T, sign in as root and type {line}.{lost}{after}", typed=[f.typed])


def version_not_begun(f: Facts) -> Page:
    """The typed command is run by the version before, where that one can: the way out when this one is broken."""
    when = "Look for the reason with 1 in the menu, then try this once more. If it still does not start"
    return _page(
        "Going back could not start",
        [row("ok", "Kiboto is as it was"), _by_hand(f, when, "this line")],
        {"left": [*BACK, LINE]} if f.typed else {"right": BACK},
        mood="unsure",
        title="Nothing was changed.",
    )


def version_locked(waits: bool) -> Page:
    """Without the data key the chats could not be saved first."""
    said = (
        "The security chip doesn’t open Kiboto’s key just now. After a few power cuts it locks itself, for minutes to a"
        " few hours, and then opens by itself. Leave the machine on, and try again later."
        if waits
        else "The security chip or the system disk is not the one Kiboto’s key was made for. In Kiboto, type the recovery"
        " key under Settings, Storage, Drive care. Then try again. If Kiboto’s page does not open, use 1 in the menu first."
    )
    return _no_version("Going back could not start", row("ok", "Kiboto is as it was"), said)


def version_no_answer(f: Facts) -> Page:
    """It may have begun, and be at work still. Or this version is too broken to begin it."""
    # two builds of one version say the same beside the date
    same = not f.version or f.before_version.startswith(f"{f.version} (")
    if not f.before_helps:  # a version without this menu takes it away (screen_unit.help_goes)
        said = f"Leave the machine on. If this menu closes by itself, Kiboto {f.before_version} is taking over."
        still = "nothing has changed" if same else f"it still says {f.version} beside the date"
        said += f" If {still} in a few minutes"
    elif same:
        said = "Leave the machine on, and look again in a few minutes. If nothing has changed by then"
    else:
        said = f"Leave the machine on, and look again in a few minutes: the version beside the date then says {f.before_version}. If it still says {f.version}"
    said = "Write the line below down. " * bool(f.typed) + said
    return _page(
        "No answer",
        [
            row("warn", "It is not known whether going back began"),
            _by_hand(f, said, "the line", " Alt+F6 comes back here."),
        ],
        {"left": [*BACK, *[["T", "Command line"]] * bool(f.typed)], "button": AGAIN},
        mood="unsure",
        title="It may still begin.",
    )


def version_cut_off() -> Page:
    said = "Use 1 in the menu: Kiboto then finishes it, or returns to the version from before."
    return _no_version("Not now", row("warn", "An update or going back was cut off"), said)


def version_no_disk(f: Facts) -> Page:
    """Going back would stop halfway there, with Kiboto closed."""
    how = "how to make room" if f.disk == "full" else "what to do about it"
    said = f"Use 1 in the menu: it says {how}. Then try this again."
    return _no_version("Not now", disk_row(f), said)


def no_version() -> Page:
    """The menu has no line for it then: it went while the menu was open."""
    said = "Kiboto keeps the version from before an update. If the page does not open, look for the reason with 1 in the menu."
    return _page(
        "No version to go back to",
        [card("None is kept on this machine", said)],
        {"right": BACK},
        title="Nothing was changed.",
    )


# --- the same page as text -----------------------------------------------------------------------
_PLAIN = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "…": "...", "–": "-"})
LINES = 24
_MARKS = {"ok": "[ok]", "warn": "[!!]", "now": "[..]", "later": "[  ]"}


def _wrap(text: str, room: int) -> list[str]:
    lines = [""]
    for word in text.split():
        if lines[-1] and len(lines[-1]) + 1 + len(word) > room:
            lines.append(word)
        else:
            lines[-1] = f"{lines[-1]} {word}".strip()
    return lines


def as_text(st: Page, now: float, wide: int = 80) -> str:
    """The page for a console that shows no picture: 80 letters wide, plain letters only."""
    room = wide - 4
    top = st["stamp"] or f"{words.day(now)}, {words.clock(now)}"
    out = ["", "Kiboto".ljust(room - len(top)) + top, st["head"], "-" * len(st["head"])]
    for said in (f"{st['title']} {st['sub']}".strip(), st["under"]):
        out += _wrap(said, room) if said else []
    out.append("")
    for b in st["blocks"]:
        if b["is"] == "row":
            mark = b["key"] or _MARKS.get(b["kind"], "")
            pad = " " * (len(mark) + 2 if mark else 0)
            out += ["", f"{mark}  {b['name']}" if b["key"] else f"{mark}  {b['name']}".strip()]
            out += [pad + line for line in _wrap(b["words"], room - len(pad))] if b["words"] else []
        elif b["is"] == "address":
            out += ["", f"    {b['name']}", *([f"    or {b['or']}"] if b["or"] else [])]
            out += [f"    {b['then']}"] if b["then"] else []
        elif b["is"] == "field":
            out += ["", f"    > {(b['shown'] or '*' * b['dots'])[8 - room :]}_", "", *(f"    {t}" for t in b["lines"])]
        elif b["is"] == "passed":
            out += ["", *(f"[ok]  {t}" for t in b["items"])]
        else:
            out += ["", b["head"], *(f"  {line}" for t in b["lines"] for line in _wrap(t, room - 2))]
            out += [f"      {t}" for t in b["typed"]]
    foot = st["foot"]
    keys = [*foot.get("left", []), *([foot["button"]] if "button" in foot else [])]
    if "say" in foot:
        keys = [["T", "Command line"], *foot["right"]]
        out += ["", "", "Press a number.".ljust(room - 27) + "   ".join(f"{k}  {t}" for k, t in keys)]
    elif keys or foot.get("right"):
        out += ["", "", "   ".join(f"{k}  {t}" for k, t in [*keys, *foot.get("right", [])])]
    if len(out) > LINES:  # without the empty lines, so that nothing leaves the screen
        out = [line for line in out if line]
    return "\n".join(f"  {line}".rstrip() for line in out).translate(_PLAIN) + "\n"
