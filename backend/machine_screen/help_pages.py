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
MAKE_ROOM = ["apt clean", "journalctl --vacuum-size=200M"]
AUTOMATIC = "Put the network back to automatic"
WHY, WRONG = "Why the page does not open", "What is wrong on this machine"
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
    port: int = 8082
    scheme: str = "https"
    name: str = ""
    version: str = ""
    back: str = ""  # `kiboto revert` can go back: "keeps" today's people and passwords, or takes "all" back


def row(kind: str, name: str, said: str = "", key: str = "") -> Page:
    """kind: ok, warn, now (at work), later (not begun), sel (chosen), plain."""
    return {"is": "row", "kind": kind, "name": name, "words": said, "key": key}


def card(head: str, *lines: str, typed: list[str] | None = None) -> Page:
    return {"is": "card", "head": head, "lines": list(lines), "typed": typed or []}


def field(dots: int, said: str, shown: str = "") -> Page:
    """Where a password is typed: how many letters, or the letters themselves while Tab shows them."""
    return {"is": "field", "dots": dots, "shown": shown, "lines": [said]}


def _page(head: str, blocks: list[Page], foot: Page, **side: Any) -> Page:
    out = {"mood": "look", "light": "a", "title": "", "sub": "", "stamp": "", "under": "", "bays": []}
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
            return row(
                "now", "An update is being installed", "Kiboto’s page is away while it runs, and comes back by itself."
            )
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


def wall_row(f: Facts) -> Page:
    why = (
        "Its rules could not be read for this network." if f.network else "Without a network there is nothing to check."
    )
    return {
        "open": row("ok", "The firewall lets your home in"),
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
def menu(chosen: int = 0) -> Page:
    lines = [
        ("The page does not open", "Looks for the reason and says what to do"),
        (AUTOMATIC, "Undoes a fixed address, bonds and VLANs"),
        ("Restart the machine", "Everyone loses the connection for a few minutes"),
    ]
    return _page(
        "Help and repair",
        [row("sel" if i == chosen else "plain", *line, key=str(i + 1)) for i, line in enumerate(lines)],
        {"say": "Press a number, or Up, Down and Enter", "right": BACK},
        sub="Use this when Kiboto’s page does not open on your phone or computer.",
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


def address(f: Facts) -> Page:
    number = f"{f.address}:{f.port}"
    name = f"{f.name}:{f.port}" if f.name else number
    return {
        "is": "address",
        "name": name,
        "or": number if name != number else "",
        "scan": qr.encode(f"{f.scheme}://{number}"),
    }


def fine(f: Facts, now: float) -> Page:
    unsure = f.wall == "unknown"
    return _page(
        "Kiboto answers on this machine",
        [
            address(f),
            {"is": "passed", "items": [_short(r, f) for r in rows(f)][: 3 if unsure else 4]},
            card(
                "It still does not open there?",
                "Is your phone on the same network? A guest network or a VPN can be in the way.",
            ),
        ],
        {"right": BACK},
        mood="happy",
        light="g",
        title="Three checks are fine." if unsure else "All four checks are fine.",
        sub="The firewall could not be checked." if unsure else "",
        stamp=stamp(f, now),
        under="On your phone or computer, open",
    )


def _advice(f: Facts) -> tuple[Page, Page, str]:
    """What to do about the first fault that stands in the way of the others: (card, foot, what Enter does)."""
    plain = {"left": BACK, "button": AGAIN}
    if f.busy and f.kiboto != "answers":
        what = "the update" if f.busy == "update" else "that"
        return (
            card(
                "Please wait, and leave the machine on",
                f"Nothing can be restarted from here until {what} has finished.",
            ),
            plain,
            "look",
        )
    if f.disk == "full":
        said = "Press T, sign in as root and type both lines. They delete only old packages and logs."
        if f.copies:
            said += " Still full? Copies of the system from before updates hold room too: if Kiboto’s page opens, delete one in Settings, System, Start from before an update."
        return card("Make room first", said, typed=MAKE_ROOM), {"left": [*BACK, LINE], "enter": "look"}, "look"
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
    said = "Connect this machine to a router that gives out home addresses: they begin with 10, 192.168, or 172.16 to 172.31. Or open Kiboto over Tailscale, if you use it, and make this network a home network under Security."
    return card("What you can do", said), plain, "look"


def found(f: Facts, now: float) -> Page:
    """The page for whatever the checks found; `enter` in it is what Enter does there."""
    if in_order(f):
        return {**fine(f, now), "enter": ""}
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
    after = {
        "keeps": "Settings go back to that day; files, people and passwords stay as they are.",
        "all": "Settings, people and passwords go back to that day; files stay as they are.",
    }[f.back]
    said = f"Press T, sign in as root and type the line below (Alt+F6 comes back here). {after}"
    return [card("If that does not help: the version before", said, typed=["kiboto revert"])]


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


def not_now(f: Facts, network: bool = False) -> Page:
    what = "An update is being installed" if f.busy == "update" else "Debian is installing packages"
    return _page(
        "Not now",
        [
            row("now", what),
            card(
                "Please wait, and leave the machine on",
                f"{'The network can’t be changed' if network else 'Nothing can be restarted'} from here until that has finished.",
            ),
        ],
        {"left": BACK, "button": AGAIN},
        title="Nothing was changed." if network else "Nothing was restarted.",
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


def password(
    button: str, dots: int, keyboard: str, shown: str = "", wrong: int | None = None, busy: bool = False
) -> Page:
    """`wrong`: the last one was not right, and so many tries are left. No name is asked for, and none is shown."""
    layout = f"{keyboard} keyboard. " if keyboard else ""
    key = "Tab hides it again." if shown else "Tab shows what you type."
    blocks = [field(dots, "Checking it." if busy else f"{layout}{key}", shown)]
    if wrong is not None:
        left = f"{words.count(wrong)} {'try' if wrong == 1 else 'tries'} left"
        said = f"{left[0].upper()}{left[1:]}. Look at what you type with Tab: the keyboard may have another layout."
        blocks.insert(0, row("warn", "That password is not right", said))
    return _page(
        "Type a password",
        blocks,
        {} if busy else {"left": BACK, "button": ["Enter", button]},
        **({"title": "One moment."} if busy else _untouched("idle" if wrong is None else "unsure")),
        under="An administrator’s password for Kiboto, or the password of root on this machine.",
    )


def wait_for_password(secs: float) -> Page:
    minutes = max(1, -(-int(secs) // 60))
    return _page(
        "Too many wrong passwords",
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
