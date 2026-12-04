"""The Guacamole protocol, as far as Kiboto speaks it to guacd (ADR 0017).

An instruction is a list of elements, each written as LENGTH.VALUE, separated by "," and ended
by ";": `4.size,4.1024,3.768;`. LENGTH counts Unicode characters (code points), not bytes, which is
what Python's len() counts on a str. The browser's guacamole-common-js wants whole instructions in
each WebSocket message, so what guacd sends is cut at the last complete instruction.
"""

from __future__ import annotations

INTERNAL = ""  # guacamole-common-js's own opcode between itself and the tunnel: the tunnel's id, pings
MAX_ELEMENT = 1 << 20
MAX_ELEMENTS = 128
# what a browser may send on: input, screen size, clipboard and the acknowledgements of what it got.
# Never file uploads or new pipes into the machine (Kiboto turns the RDP drive off anyway).
FROM_BROWSER = {"sync", "mouse", "key", "touch", "size", "clipboard", "blob", "end", "ack", "nop", "disconnect"}
# the RDP settings Kiboto gives guacd; every other parameter guacd asks for stays empty (its default)
RDP_FIXED = {
    "security": "any",
    "ignore-cert": "true",  # the machine's own certificate is made by itself: nothing to check it against
    "resize-method": "display-update",
    "enable-audio-input": "false",
    "enable-drive": "false",
    "enable-printing": "false",
    "enable-sftp": "false",
    "create-drive-path": "false",
    "disable-upload": "true",
    "disable-download": "true",
    "client-name": "Kiboto",
}


class ProtocolError(ValueError):
    """Not the Guacamole protocol, or more than Kiboto takes in one instruction."""


def encode(*elements: object) -> str:
    return ",".join(f"{len(s)}.{s}" for s in (str(e) for e in elements)) + ";"


def first(text: str, pos: int = 0) -> tuple[list[str], int] | None:
    """The instruction starting at `pos` and where the next one starts; None while it is incomplete."""
    out: list[str] = []
    while True:
        dot = text.find(".", pos, pos + 12)
        if dot < 0:
            if len(text) - pos >= 12:
                raise ProtocolError("element length missing")
            return None
        digits = text[pos:dot]
        if not digits.isdigit():
            raise ProtocolError("element length is not a number")
        length = int(digits)
        if length > MAX_ELEMENT or len(out) >= MAX_ELEMENTS:
            raise ProtocolError("instruction too big")
        end = dot + 1 + length
        if end >= len(text):
            return None
        out.append(text[dot + 1 : end])
        if text[end] == ";":
            return out, end + 1
        if text[end] != ",":
            raise ProtocolError("element not ended")
        pos = end + 1


def parse(text: str) -> tuple[list[list[str]], int]:
    """Every whole instruction in `text` and how many characters they take."""
    found: list[list[str]] = []
    pos = 0
    while pos < len(text):
        one = first(text, pos)
        if one is None:
            break
        found.append(one[0])
        pos = one[1]
    return found, pos


class Splitter:
    """Collects guacd's text and hands it on cut at the last whole instruction."""

    def __init__(self) -> None:
        self._rest = ""

    def feed(self, text: str) -> str:
        self._rest += text
        _, used = parse(self._rest)
        whole, self._rest = self._rest[:used], self._rest[used:]
        if len(self._rest) > MAX_ELEMENT + 64:
            raise ProtocolError("instruction too big")
        return whole


def from_browser(text: str) -> tuple[str, list[list[str]]]:
    """What of a browser's message goes on to guacd, and its internal instructions (pings) to answer.
    A message must hold whole instructions only."""
    found, used = parse(text)
    if used != len(text):
        raise ProtocolError("incomplete instruction from the browser")
    passed = [i for i in found if i and i[0] in FROM_BROWSER]
    internal = [i for i in found if i and i[0] == INTERNAL]
    return "".join(encode(*i) for i in passed), internal


def rdp_values(args: list[str], params: dict[str, str]) -> list[str]:
    """The connect instruction's values in the order guacd's `args` asked for them. The first of
    `args` is guacd's protocol version: it is answered with the same."""
    values = []
    for name in args:
        if name.startswith("VERSION_"):
            values.append(name)
        else:
            values.append(str(params.get(name, RDP_FIXED.get(name, ""))))
    return values
