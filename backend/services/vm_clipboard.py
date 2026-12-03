"""Putting text on a machine's clipboard.

QEMU's guest agent has no clipboard command. What carries a clipboard is QEMU's own vdagent
channel (the machine's "clipboard channel", off unless chosen): with spice-vdagent running in the
guest, text a screen client sends (an RFB ClientCutText) lands on the guest's clipboard, and the
guest's clipboard goes to the screen's clients. Kiboto sends that message itself over the
machine's screen socket, as a short second client (QEMU's screen takes several at once).

Reading the guest's clipboard from here is not offered: QEMU sends it to screen clients only when
it changes, which the console in the browser receives; this module says so (text_key).
"""

from __future__ import annotations

import socket
import struct
from typing import Any

MAX_TEXT = 64 * 1024


class ClipboardError(RuntimeError):
    def __init__(self, text: str, text_key: str, **params: Any):
        super().__init__(text)
        self.text_key = text_key
        self.params = params


def _read(sock: socket.socket, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("the screen closed the connection")
        buf += chunk
    return buf


def _hello(sock: socket.socket) -> None:
    """The RFB greeting as a client without a password (the screen socket is Kiboto's own)."""
    if not _read(sock, 12).startswith(b"RFB 003."):
        raise ConnectionError("not a screen socket")
    sock.sendall(b"RFB 003.008\n")
    count = _read(sock, 1)[0]
    if count == 0:
        raise ConnectionError("the screen refused the connection")
    if 1 not in _read(sock, count):
        raise ConnectionError("the screen asks for a password")
    sock.sendall(b"\x01")
    if struct.unpack(">I", _read(sock, 4))[0] != 0:
        raise ConnectionError("the screen refused the connection")
    sock.sendall(b"\x01")  # shared: the console in the browser stays connected
    _w, _h = struct.unpack(">HH", _read(sock, 4))
    _read(sock, 16)
    (name_len,) = struct.unpack(">I", _read(sock, 4))
    _read(sock, name_len)


def cut_text_message(text: str) -> bytes:
    data = text.replace("\r\n", "\n").encode("latin-1")
    return b"\x06\x00\x00\x00" + struct.pack(">I", len(data)) + data


def set_text(sock_path: str, text: str, timeout: float = 3.0) -> int:
    """Sends text to the machine's clipboard; the bytes sent. ClipboardError when it cannot."""
    if len(text) > MAX_TEXT:
        raise ClipboardError("Up to 64 KB of text at once.", "srv.vmx_clip_too_long")
    try:
        message = cut_text_message(text)
    except UnicodeEncodeError as e:
        raise ClipboardError(
            "The clipboard takes Western European letters only. Use 'Type this text' for the rest.",
            "srv.vmx_clip_charset",
        ) from e
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(sock_path)
        _hello(sock)
        sock.sendall(message)
    except (OSError, ConnectionError) as e:
        raise ClipboardError(f"The machine's screen did not answer: {e}", "srv.vmx_clip_no_screen") from e
    finally:
        sock.close()
    return len(message) - 8
