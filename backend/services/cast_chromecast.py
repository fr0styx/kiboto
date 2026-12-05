"""Chromecast and Google TV: the Cast v2 protocol, enough to play a film and control it.

A sender opens TLS to the device (port 8009), and each message is a protocol buffer CastMessage
behind a 4-byte length: source, destination, a namespace and a JSON payload. Kiboto starts
Google's Default Media Receiver (app CC1AD845), LOADs the film's address and sends PLAY, PAUSE,
SEEK, STOP and the device's volume. The message is written and read here by hand (six fields), so
no protocol buffer library is needed.

Each command opens its own connection and closes it after the answer: the receiver keeps playing
without a sender, so nothing has to stay connected while a film plays. The device's certificate
is its own (made by the device; Google's device authentication is not checked), the same as other
open-source senders do; the connection only ever goes to a device found on the home network.
"""

from __future__ import annotations

import json
import logging
import socket
import ssl
import struct
import time
from typing import Any

logger = logging.getLogger("kiboto.cast")
PORT = 8009
APP_ID = "CC1AD845"  # Google's Default Media Receiver
NS_CONNECTION = "urn:x-cast:com.google.cast.tp.connection"
NS_HEARTBEAT = "urn:x-cast:com.google.cast.tp.heartbeat"
NS_RECEIVER = "urn:x-cast:com.google.cast.receiver"
NS_MEDIA = "urn:x-cast:com.google.cast.media"
SENDER, RECEIVER = "sender-0", "receiver-0"
TIMEOUT_S = 6.0
LAUNCH_WAIT_S = 12.0
MAX_MESSAGE = 64 * 1024


class CastError(RuntimeError):
    """The device refused, did not answer, or answered something unexpected."""


# --- the CastMessage protocol buffer ------------------------------------------------------------
def _varint(n: int) -> bytes:
    out = b""
    while True:
        byte = n & 0x7F
        n >>= 7
        if n:
            out += bytes([byte | 0x80])
        else:
            return out + bytes([byte])


def _read_varint(buf: bytes, i: int) -> tuple[int, int]:
    n = shift = 0
    while True:
        if i >= len(buf) or shift > 63:
            raise CastError("broken message")
        b = buf[i]
        n |= (b & 0x7F) << shift
        i += 1
        if not b & 0x80:
            return n, i
        shift += 7


def encode(source: str, dest: str, namespace: str, payload: dict[str, Any]) -> bytes:
    """A CastMessage (protocol_version 0, payload_type STRING) with its length in front."""

    def text(field: int, value: str) -> bytes:
        raw = value.encode("utf-8")
        return _varint(field << 3 | 2) + _varint(len(raw)) + raw

    body = (
        _varint(1 << 3)
        + _varint(0)
        + text(2, source)
        + text(3, dest)
        + text(4, namespace)
        + _varint(5 << 3)
        + _varint(0)
        + text(6, json.dumps(payload, separators=(",", ":")))
    )
    return struct.pack(">I", len(body)) + body


def decode(body: bytes) -> dict[str, Any]:
    """{source, dest, namespace, payload} of a CastMessage (without its length)."""
    fields: dict[int, Any] = {}
    i = 0
    while i < len(body):
        key, i = _read_varint(body, i)
        field, wire = key >> 3, key & 7
        if wire == 0:
            fields[field], i = _read_varint(body, i)
        elif wire == 2:
            size, i = _read_varint(body, i)
            if i + size > len(body):
                raise CastError("broken message")
            fields[field] = body[i : i + size]
            i += size
        else:
            raise CastError("unexpected field")
    if any(not isinstance(fields.get(f, b""), bytes) for f in (2, 3, 4, 6)):
        raise CastError("unexpected field")  # the names and the payload are strings, never numbers
    try:
        payload = json.loads(fields.get(6, b"{}").decode("utf-8")) if 6 in fields else {}
    except ValueError as e:
        raise CastError("unreadable answer") from e
    name = {2: "source", 3: "dest", 4: "namespace"}
    out = {key: fields.get(f, b"").decode("utf-8", "replace") for f, key in name.items()}
    out["payload"] = payload if isinstance(payload, dict) else {}
    return out


# --- a connection -------------------------------------------------------------------------------
def _tls(ip: str, port: int, timeout: float) -> Any:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2  # never TLS 1.0 or 1.1, whatever the system's OpenSSL allows
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # the device's own certificate (see the module's note)
    raw = socket.create_connection((ip, port), timeout=timeout)
    try:
        return ctx.wrap_socket(raw)
    except (OSError, ssl.SSLError):
        raw.close()
        raise


class Connection:
    """One TLS connection to a device: request/answer by requestId, heartbeats answered."""

    def __init__(self, ip: str, port: int = PORT, timeout: float = TIMEOUT_S, opener: Any = None):
        self.timeout = timeout
        try:
            self.sock = (opener or _tls)(ip, port, timeout)
        except (OSError, ssl.SSLError) as e:
            raise CastError(f"the device did not answer: {e}") from e
        self._next = 0
        self._buf = b""
        self.connected: set[str] = set()

    def close(self) -> None:
        try:
            for dest in self.connected:
                self.send(NS_CONNECTION, dest, {"type": "CLOSE"})
        except CastError:  # the device went away first; closing the socket is all that is left
            logger.debug("[Cast] the device closed first", exc_info=True)
        finally:
            self.sock.close()

    def __enter__(self) -> Connection:
        self.connect(RECEIVER)
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def send(self, namespace: str, dest: str, payload: dict[str, Any]) -> None:
        try:
            self.sock.sendall(encode(SENDER, dest, namespace, payload))
        except OSError as e:
            raise CastError(f"the device closed the connection: {e}") from e

    def connect(self, dest: str) -> None:
        if dest not in self.connected:
            self.send(NS_CONNECTION, dest, {"type": "CONNECT", "origin": {}})
            self.connected.add(dest)

    def _read(self, n: int, deadline: float) -> bytes:
        while len(self._buf) < n:
            left = deadline - time.monotonic()
            if left <= 0:
                raise CastError("the device did not answer in time")
            self.sock.settimeout(left)
            try:
                chunk = self.sock.recv(65536)
            except TimeoutError as e:
                raise CastError("the device did not answer in time") from e
            except OSError as e:
                raise CastError(f"the device closed the connection: {e}") from e
            if not chunk:
                raise CastError("the device closed the connection")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def receive(self, deadline: float) -> dict[str, Any]:
        """The next message; a PING is answered on the way."""
        while True:
            size = struct.unpack(">I", self._read(4, deadline))[0]
            if size > MAX_MESSAGE:
                raise CastError("the device sent too much")
            msg = decode(self._read(size, deadline))
            if msg["namespace"] == NS_HEARTBEAT and msg["payload"].get("type") == "PING":
                self.send(NS_HEARTBEAT, msg["source"], {"type": "PONG"})
                continue
            return msg

    def request(self, namespace: str, dest: str, payload: dict[str, Any], timeout: float | None = None) -> dict:
        """Sends with a new requestId and returns the answer's payload carrying it."""
        self._next += 1
        rid = self._next
        self.send(namespace, dest, {**payload, "requestId": rid})
        deadline = time.monotonic() + (timeout or self.timeout)
        while True:
            msg = self.receive(deadline)
            if msg["payload"].get("requestId") == rid:
                answer = msg["payload"]
                if answer.get("type") in ("LOAD_FAILED", "LOAD_CANCELLED", "INVALID_REQUEST", "LAUNCH_ERROR"):
                    raise CastError(f"the device said {answer.get('type')}: {answer.get('reason', '')}")
                return answer


# --- what Kiboto does with it -------------------------------------------------------------------
def receiver_status(c: Connection) -> dict[str, Any]:
    return c.request(NS_RECEIVER, RECEIVER, {"type": "GET_STATUS"}).get("status") or {}


def _number(value: Any) -> float:
    """A number the device sent; CastError for anything else (a string, a list)."""
    try:
        return float(value or 0.0)
    except (TypeError, ValueError) as e:
        raise CastError("the device sent something unreadable") from e


def _player(status: Any) -> dict[str, Any] | None:
    apps = status.get("applications") if isinstance(status, dict) else None
    for app in apps if isinstance(apps, list) else []:
        if isinstance(app, dict) and app.get("appId") == APP_ID and app.get("transportId"):
            return app
    return None


def ensure_player(c: Connection) -> str:
    """The Default Media Receiver's transport id, started first when another app runs."""
    app = _player(receiver_status(c))
    if app is None:
        deadline = time.monotonic() + LAUNCH_WAIT_S
        status = c.request(NS_RECEIVER, RECEIVER, {"type": "LAUNCH", "appId": APP_ID}, timeout=LAUNCH_WAIT_S)
        app = _player(status.get("status") or {})
        while app is None and time.monotonic() < deadline:
            msg = c.receive(deadline)
            if msg["namespace"] == NS_RECEIVER:
                app = _player(msg["payload"].get("status") or {})
        if app is None:
            raise CastError("the player did not start on the device")
    transport = str(app["transportId"])
    c.connect(transport)
    return transport


def load(c: Connection, url: str, content_type: str, title: str, start: float, live: bool) -> dict[str, Any]:
    transport = ensure_player(c)
    media = {
        "contentId": url,
        "contentType": content_type,
        "streamType": "LIVE" if live else "BUFFERED",
        "metadata": {"metadataType": 0, "title": title[:200]},
    }
    answer = c.request(
        NS_MEDIA,
        transport,
        {"type": "LOAD", "media": media, "autoplay": True, "currentTime": max(0.0, start)},
        timeout=20.0,
    )
    return _media_state(answer)


def _media_state(answer: dict[str, Any]) -> dict[str, Any]:
    entries = answer.get("status") or []
    if not isinstance(entries, list) or not entries or not isinstance(entries[0], dict):
        return {"state": "idle", "position": 0.0, "duration": None, "media_session": None}
    st = entries[0]
    raw_media = st.get("media")
    media: dict[str, Any] = raw_media if isinstance(raw_media, dict) else {}
    return {
        "state": str(st.get("playerState") or "IDLE").lower(),
        "position": _number(st.get("currentTime")),
        "duration": _number(media.get("duration")) or None,
        "media_session": st.get("mediaSessionId"),
        "idle_reason": st.get("idleReason"),
    }


def media_status(c: Connection) -> tuple[str, dict[str, Any]]:
    app = _player(receiver_status(c))
    if app is None:
        return "", {"state": "stopped", "position": 0.0, "duration": None, "media_session": None}
    transport = str(app["transportId"])
    c.connect(transport)
    return transport, _media_state(c.request(NS_MEDIA, transport, {"type": "GET_STATUS"}))


def command(c: Connection, action: str, value: float | None = None) -> dict[str, Any]:
    """play, pause, seek (seconds), stop on the film now playing."""
    transport, state = media_status(c)
    sid = state.get("media_session")
    if not transport or sid is None:
        raise CastError("nothing is playing on the device")
    payload: dict[str, Any] = {"type": action.upper(), "mediaSessionId": sid}
    if action == "seek":
        payload["currentTime"] = max(0.0, float(value or 0.0))
        payload["resumeState"] = "PLAYBACK_START" if state["state"] == "playing" else "PLAYBACK_PAUSE"
    return _media_state(c.request(NS_MEDIA, transport, payload))


def volume(c: Connection, level: float | None = None, muted: bool | None = None) -> dict[str, Any]:
    """Sets the device's volume (0 to 1) or mute; returns {level, muted}."""
    if level is not None or muted is not None:
        vol: dict[str, Any] = {"level": max(0.0, min(1.0, float(level)))} if level is not None else {"muted": muted}
        status = c.request(NS_RECEIVER, RECEIVER, {"type": "SET_VOLUME", "volume": vol}).get("status") or {}
    else:
        status = receiver_status(c)
    v = status.get("volume") if isinstance(status, dict) else None
    v = v if isinstance(v, dict) else {}
    return {"level": _number(v["level"]) if v.get("level") is not None else None, "muted": bool(v.get("muted"))}


def quit_player(c: Connection) -> None:
    """Ends the Default Media Receiver (the TV goes back to its home screen)."""
    app = _player(receiver_status(c))
    if app is not None and app.get("sessionId"):
        c.request(NS_RECEIVER, RECEIVER, {"type": "STOP", "sessionId": app["sessionId"]})


def plays_video(txt: dict[str, str]) -> bool:
    """The device has a screen: bit 0 of its capabilities ("ca"); audio-only speakers lack it."""
    try:
        return bool(int(txt.get("ca") or "1") & 1)
    except ValueError:
        return True
