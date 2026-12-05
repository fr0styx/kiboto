"""A copy of the activity on a syslog server (RFC 5424), off until an administrator turns it on.

A record kept only on the NAS can be edited by whoever runs the NAS. A syslog server elsewhere (a
router, a Raspberry Pi, a SIEM) keeps a copy nobody on the NAS can change afterwards. Entries go
over UDP, TCP or TCP with TLS (RFC 5425; the server's certificate is checked unless the
administrator turns that off), one line each in the RFC 5424 format with the entry's fields as
structured data. TCP frames each message with its length (RFC 6587 octet counting).

Sending never holds anything up: entries wait in a bounded queue in memory (never on a disk, so
no drive wakes for it) and a thread sends them; when the server cannot be reached the error is
shown on the settings card, the thread tries again later, and when the queue is full the oldest
entries are dropped and counted.
"""

from __future__ import annotations

import collections
import contextlib
import errno
import socket
import ssl
import threading
import time
from datetime import UTC, datetime
from typing import Any

from backend.ignored_errors import ignored

BUFFER = 2000
TIMEOUT = 5.0
RETRY_MIN, RETRY_MAX = 5.0, 300.0
FACILITY = 13  # log audit (RFC 5424, table 1)
SD_ID = "kiboto@32473"  # 32473: the enterprise number set aside for examples (RFC 5612)
MAX_MSG = 8000
_SEVERITY = {"ok": 6, "warning": 4, "refused": 4, "failed": 3}


def _sd_value(value: Any) -> str:
    """A structured-data value: \\ " and ] are escaped (RFC 5424, 6.3.3). Cut before escaping, so a
    value never ends on a lone backslash, and line breaks go, so a value can't start a forged line
    (OS9-UI-23h)."""
    text = str(value if value is not None else "").replace("\r", " ").replace("\n", " ")[:500]
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("]", "\\]")


def _sd_name(name: str) -> str:
    return "".join(c for c in name if c.isascii() and c.isprintable() and c not in ' =]"')[:32] or "x"


def format_5424(row: dict[str, Any], hostname: str, now: float | None = None) -> bytes:
    """One timeline entry as an RFC 5424 message (without transport framing)."""
    ts = float(row.get("ts") or now or time.time())
    stamp = datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    pri = FACILITY * 8 + _SEVERITY.get(str(row.get("result") or "ok"), 6)
    host = "".join(c for c in (hostname or "-") if c.isascii() and c.isprintable() and c != " ")[:255] or "-"
    msgid = _sd_name(str(row.get("category") or "-"))
    params = {
        "source": row.get("source"),
        "kind": row.get("kind"),
        "person": row.get("person"),
        "address": row.get("address"),
        "device": row.get("device"),
        "trigger": row.get("trigger"),
        "via": row.get("via"),
        "result": row.get("result"),
    }
    for k, v in (row.get("fields") or {}).items():
        params.setdefault(k, v)
    sd = (
        "["
        + SD_ID
        + "".join(f' {_sd_name(k)}="{_sd_value(v)}"' for k, v in params.items() if v not in (None, ""))
        + "]"
    )
    text = str(row.get("text") or "").replace("\r", " ").replace("\n", " ")
    line = f"<{pri}>1 {stamp} {host} kiboto - {msgid} {sd} "
    return line.encode("utf-8") + b"\xef\xbb\xbf" + text.encode("utf-8")[:MAX_MSG]


def error_kind(e: BaseException) -> str:
    """What went wrong sending, as a word the settings card has a sentence for (OS9-UI-23f): the
    system's own error text is English and technical."""
    if isinstance(e, ssl.SSLCertVerificationError):
        return "certificate"
    if isinstance(e, ssl.SSLError):
        return "tls"
    if isinstance(e, socket.gaierror):
        return "no_host"
    if isinstance(e, ConnectionRefusedError):
        return "refused"
    if isinstance(e, TimeoutError):
        return "timeout"
    if isinstance(e, OSError) and e.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH):
        return "unreachable"
    if isinstance(e, ConnectionError):
        return "dropped"
    return "failed"


class Sender:
    """Sends to one server; one connection is kept open for TCP and TLS."""

    def __init__(self) -> None:
        self.queue: collections.deque[bytes] = collections.deque(maxlen=BUFFER)
        self.cfg: dict[str, Any] = {}
        self.sock: socket.socket | None = None
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.thread: threading.Thread | None = None
        self.stopping = False
        self.retry_at = 0.0
        self.backoff = RETRY_MIN
        self.stats: dict[str, Any] = {
            "sent": 0,
            "dropped": 0,
            "last_error": "",
            "last_error_kind": "",  # what went wrong, for words on the card (error_kind)
            "last_error_at": 0.0,
            "last_ok_at": 0.0,
        }

    # ---- connection

    def _connect(self, cfg: dict[str, Any]) -> socket.socket:
        host, port = str(cfg["host"]), int(cfg["port"])
        if cfg.get("transport") == "udp":
            family = socket.getaddrinfo(host, port, type=socket.SOCK_DGRAM)[0][0]
            sock = socket.socket(family, socket.SOCK_DGRAM)
            sock.settimeout(TIMEOUT)
            sock.connect((host, port))
            return sock
        raw = socket.create_connection((host, port), timeout=TIMEOUT)
        if not cfg.get("tls"):
            return raw
        ctx = ssl.create_default_context()
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2  # never TLS 1.0 or 1.1, whatever the system's OpenSSL allows
        if not cfg.get("verify", True):
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        try:
            return ctx.wrap_socket(raw, server_hostname=host)
        except (OSError, ssl.SSLError):
            raw.close()
            raise

    def _close(self) -> None:
        if self.sock is not None:
            with contextlib.suppress(OSError):  # a socket that is gone is closed enough
                self.sock.close()
        self.sock = None

    def _send_one(self, cfg: dict[str, Any], message: bytes) -> None:
        if self.sock is None:
            self.sock = self._connect(cfg)
        if cfg.get("transport") == "udp":
            self.sock.send(message[:MAX_MSG])
        else:
            self.sock.sendall(str(len(message)).encode() + b" " + message)

    # ---- public

    def configure(self, cfg: dict[str, Any]) -> None:
        with self.lock:
            changed = {k: cfg.get(k) for k in ("host", "port", "transport", "tls", "verify")} != {
                k: self.cfg.get(k) for k in ("host", "port", "transport", "tls", "verify")
            }
            self.cfg = dict(cfg)
            if changed:
                self._close()
                self.retry_at = 0.0
                self.backoff = RETRY_MIN
        if cfg.get("enabled") and cfg.get("host"):
            self._ensure_thread()
        self.wake.set()

    def put(self, message: bytes) -> None:
        if len(self.queue) == self.queue.maxlen:
            self.stats["dropped"] += 1  # the oldest goes: a server that is away for long misses some
        self.queue.append(message)
        self.wake.set()

    def drain(self) -> int:
        """Sends what is queued; returns how many went. On an error the entry stays first in line."""
        sent = 0
        with self.lock:
            cfg = dict(self.cfg)
            if not cfg.get("enabled") or not cfg.get("host") or time.time() < self.retry_at:
                return 0
            while self.queue:
                message = self.queue[0]
                try:
                    self._send_one(cfg, message)
                except (OSError, ssl.SSLError, ValueError) as e:
                    self._close()
                    self.stats["last_error"] = str(e)[:300] or e.__class__.__name__
                    self.stats["last_error_kind"] = error_kind(e)
                    self.stats["last_error_at"] = time.time()
                    self.retry_at = time.time() + self.backoff
                    self.backoff = min(RETRY_MAX, self.backoff * 2)
                    return sent
                self.queue.popleft()
                sent += 1
                self.stats["sent"] += 1
                self.stats["last_ok_at"] = time.time()
                self.stats["last_error"] = ""
                self.stats["last_error_kind"] = ""
                self.backoff = RETRY_MIN
            if cfg.get("transport") == "udp":
                self._close()
        return sent

    def test(self, cfg: dict[str, Any], message: bytes) -> tuple[bool, str, str]:
        """One message on a connection of its own, with the settings given (saved or not):
        (whether it went, the error's own text, its kind)."""
        sender = Sender()
        try:
            sender._send_one(cfg, message)
            return True, "", ""
        except (OSError, ssl.SSLError, ValueError) as e:
            return False, str(e)[:300] or e.__class__.__name__, error_kind(e)
        finally:
            sender._close()

    def status(self) -> dict[str, Any]:
        return {**self.stats, "queued": len(self.queue), "buffer": BUFFER, "retry_at": self.retry_at}

    def stop(self) -> None:
        self.stopping = True
        self.wake.set()
        with self.lock:
            self._close()

    def _ensure_thread(self) -> None:
        if self.thread is not None and self.thread.is_alive():
            return
        self.stopping = False
        self.thread = threading.Thread(target=self._loop, name="syslog-forward", daemon=True)
        self.thread.start()

    def _loop(self) -> None:
        while not self.stopping:
            self.wake.wait(max(1.0, min(RETRY_MAX, self.retry_at - time.time())) if self.retry_at else 30.0)
            self.wake.clear()
            if self.stopping:
                return
            try:
                self.drain()
            except (OSError, ssl.SSLError, ValueError, RuntimeError, TypeError):
                ignored("backend.services.syslog_forward._loop")


SENDER = Sender()
