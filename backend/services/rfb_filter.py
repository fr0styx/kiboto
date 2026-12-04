"""What a shared screen's viewer may send to the machine (ADR 0016): the browser's half of the RFB
(VNC) stream read message by message, so a "view" link passes on only screen requests and a
"control" link keys and pointer too. noVNC's own view-only flag is not trusted: the filter sits in
Kiboto's console proxy.

Never passed on a shared screen: the viewer's clipboard into the machine, power buttons (xvp),
QEMU's sound messages, and an exclusive connection (it would push the machine's owner off the
screen). In "view", the extended clipboard is not even offered, so the machine's clipboard does not
reach the viewer either. A message this filter does not know closes the connection: a guess could
let input through.
"""

from __future__ import annotations

import struct

VIEW = "view"
CONTROL = "control"
MODES = (VIEW, CONTROL)

EXTENDED_CLIPBOARD = -1063131698  # 0xC0A1E5CE as a signed 32-bit encoding number
XVP = -309
QEMU_AUDIO = -259
_NEVER_OFFERED = {XVP, QEMU_AUDIO}
# extended clipboard actions (high byte of the flags): the viewer may ask for the machine's text,
# never offer its own (notify, provide)
_CLIP_CAPS, _CLIP_REQUEST, _CLIP_PEEK = 1 << 24, 1 << 25, 1 << 26
_CLIP_ASKS = _CLIP_CAPS | _CLIP_REQUEST | _CLIP_PEEK
MAX_MESSAGE = 1 << 20  # a longer clipboard message closes the connection instead of filling memory

_FIXED = {0: 20, 3: 10, 4: 8, 5: 6, 150: 10, 250: 4}  # SetPixelFormat, FBUpdateRequest, Key, Pointer, …
_SCREEN_ONLY = {0, 3, 150, 248}  # pixel format, update requests, continuous updates, fences
_INPUT = {4, 5, 251}  # key, pointer, the guest's screen size


class RfbRefused(ValueError):
    """The viewer sent something a shared screen does not carry: the connection is closed."""


def _message_length(buf: bytes | bytearray) -> int | None:
    """The whole message's length at the start of `buf`, None until enough of it has arrived."""
    kind = buf[0]
    if kind in _FIXED:
        return _FIXED[kind]
    head = {2: 4, 6: 8, 248: 9, 251: 8, 255: 2}.get(kind)
    if head is None:
        raise RfbRefused(f"unknown message {kind}")
    if len(buf) < head:
        return None
    if kind == 2:
        return 4 + 4 * struct.unpack(">H", bytes(buf[2:4]))[0]
    if kind == 6:
        return 8 + abs(struct.unpack(">i", bytes(buf[4:8]))[0])
    if kind == 248:
        return 9 + buf[8]
    if kind == 251:
        return 8 + 16 * buf[6]
    return _qemu_length(buf)


def _qemu_length(buf: bytes | bytearray) -> int | None:
    if buf[1] == 0:  # extended key event
        return 12
    if buf[1] != 1:
        raise RfbRefused(f"unknown QEMU message {buf[1]}")
    if len(buf) < 4:
        return None
    op = struct.unpack(">H", bytes(buf[2:4]))[0]
    if op in (0, 1):
        return 4
    if op == 2:
        return 10
    raise RfbRefused(f"unknown QEMU audio message {op}")


def _encodings(msg: bytes, mode: str) -> bytes:
    count = struct.unpack(">H", msg[2:4])[0]
    kept = []
    for i in range(count):
        enc = struct.unpack(">i", msg[4 + 4 * i : 8 + 4 * i])[0]
        if enc in _NEVER_OFFERED or (mode == VIEW and enc == EXTENDED_CLIPBOARD):
            continue
        kept.append(enc)
    return msg[:2] + struct.pack(">H", len(kept)) + b"".join(struct.pack(">i", e) for e in kept)


def _clipboard_ask(msg: bytes) -> bool:
    """An extended clipboard message that only asks for the machine's text (control links)."""
    length = struct.unpack(">i", msg[4:8])[0]
    if length >= 0 or len(msg) < 12:
        return False
    flags = struct.unpack(">I", msg[8:12])[0]
    return flags & 0xFF000000 != 0 and flags & 0xFF000000 & ~_CLIP_ASKS == 0


def decide(msg: bytes, mode: str) -> bytes:
    """What of one whole message goes on to the machine: itself, a rewritten copy or nothing."""
    kind = msg[0]
    if kind == 2:
        return _encodings(msg, mode)
    if kind in _SCREEN_ONLY:
        return msg
    if kind in _INPUT or (kind == 255 and msg[1] == 0):
        return msg if mode == CONTROL else b""
    if kind == 6:
        return msg if mode == CONTROL and _clipboard_ask(msg) else b""
    return b""  # xvp (power), QEMU audio


class ClientFilter:
    """Feed it what the browser sends; it answers what may go on to the machine."""

    def __init__(self, mode: str):
        if mode not in MODES:
            raise ValueError(mode)
        self.mode = mode
        self._buf = bytearray()
        self._stage = "version"

    def feed(self, data: bytes) -> bytes:
        self._buf.extend(data)
        out = bytearray()
        while self._buf:
            n = self._next_length()
            if n is None or len(self._buf) < n:
                break
            if n > MAX_MESSAGE:
                raise RfbRefused("message too long")
            msg = bytes(self._buf[:n])
            del self._buf[:n]
            out += self._pass(msg)
        if len(self._buf) > MAX_MESSAGE:
            raise RfbRefused("message too long")
        return bytes(out)

    def _next_length(self) -> int | None:
        if self._stage == "version":
            return 12
        if self._stage in ("security", "init"):
            return 1
        n = _message_length(self._buf)
        if n is not None and n > MAX_MESSAGE:
            raise RfbRefused("message too long")
        return n

    def _pass(self, msg: bytes) -> bytes:
        if self._stage == "version":
            if not (msg.startswith(b"RFB 003.") and msg.endswith(b"\n")) or msg[8:11] < b"007":
                raise RfbRefused("only RFB 3.7 and later")  # 3.3 lets the server pick, unseen here
            self._stage = "security"
            return msg
        if self._stage == "security":
            if msg != b"\x01":  # QEMU's screen socket asks for no password
                raise RfbRefused("unexpected security type")
            self._stage = "init"
            return msg
        if self._stage == "init":
            self._stage = "messages"
            return b"\x01"  # shared, always: an exclusive viewer would push the owner off
        return decide(msg, self.mode)
