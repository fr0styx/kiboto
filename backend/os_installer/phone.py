"""The phone's way to the questions: two halves that share nothing but a pair of sockets.

`Phones` belongs to the installer's program. It has the code, counts the tries, knows which phone is let in,
and passes answers on (phone_side.py checks them). `serve` is a process of its own, without any rights: it
speaks HTTPS with the network, turns finished views into pages and hands back what was typed. It never sees
the code, the disks' names that are not on a page, or an answer to an earlier one.

There is no certificate a phone could trust on an install stick, so its browser warns once. The connection is
encrypted all the same: someone who listens learns neither the code nor a password. Someone who can change the
network's traffic could put himself in between; the page beside the code says so (phone_warns). The code is
typed by hand, never part of an address, and after five wrong ones there is another."""

from __future__ import annotations

import hmac
import ipaddress
import json
import os
import secrets
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl

from backend.first_run import ALPHABET
from backend.os_installer import phone_side, stick_imports, words

if TYPE_CHECKING:
    from backend.os_installer.flow import Talk

SIGNS, TRIES, ROUNDS = 6, 5, 3
STARTS = 5
LINE = 64 * 1024
NOBODY = 65534
BODY, SECS, AT_ONCE = 4096, 10.0, 12


def new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(SIGNS))


def at_home(address: str, network: str) -> bool:
    """Whether an address belongs to the machine's own network, and that network to a home."""
    try:
        ip, net = ipaddress.ip_address(address), ipaddress.ip_network(network)
    except ValueError:
        return False
    return ip.version == 4 and ip in net and (ip.is_private or ip.is_link_local) and not ip.is_loopback


class Phones:
    """What the installer's program knows of phones. `answer` gets every word of the process without rights as
    if a stranger had sent it."""

    def __init__(self, talk: Talk, do: Callable[[str], None]) -> None:
        self.talk, self.do = talk, do
        self.token = ""
        self.tries = self.rounds = 0
        self.wrong = False
        self.there = False  # whether a phone can reach the page at all

    def fresh(self) -> None:
        """A new code, unless phones are turned off. Whoever answered from a phone is out."""
        self.token, self.tries, self.wrong = "", 0, False
        s = self.talk.s
        s.phone, s.code = False, new_code() if self.there and not s.phone_off else ""

    def allow(self) -> None:
        """A key at the machine asks for a code: the count of wrong ones begins anew too."""
        self.rounds, self.talk.s.phone_off = 0, False
        self.fresh()

    def screen(self) -> None:
        """A code counts only while the machine's screen shows it: on the first page. Back there it is another."""
        s = self.talk.s
        if s.where != "language":
            s.code = ""
        elif self.there and not (s.code or s.phone or s.phone_off):
            self.fresh()

    def _let_in(self, token: object) -> bool:
        return (
            bool(self.token) and isinstance(token, str) and token.isascii() and hmac.compare_digest(token, self.token)
        )

    def answer(self, asked: Any) -> dict[str, Any]:
        s = self.talk.s
        if not isinstance(asked, dict):
            asked = {}
        lang = asked.get("lang")
        lang = lang if isinstance(lang, str) and lang in dict(words.LANGUAGES) else s.a.language
        if self._let_in(asked.get("token")):
            if "form" in asked:
                what, self.wrong = self.talk.phone(asked["form"])
                self.do(what)
                return {"again": True}
            view, self.wrong = phone_side.view(s, self.wrong), False
            return {"view": view}
        if s.phone_off:
            return {"view": phone_side.word(lang, "off")}
        if s.phone:
            return {"view": phone_side.word(lang, "other")}
        if s.where != "language" or not s.code:
            return {"view": phone_side.word(lang, "taken")}
        if "code" not in asked:
            return {"view": phone_side.ask_code(lang)}
        return self._code(asked["code"], lang)

    def _code(self, typed: object, lang: str) -> dict[str, Any]:
        s = self.talk.s
        said = "".join(ch for ch in typed.upper() if ch.isascii() and ch.isalnum()) if isinstance(typed, str) else ""
        if hmac.compare_digest(said, s.code):
            self.token, s.code, s.phone, self.rounds = secrets.token_urlsafe(32), "", True, 0
            self.talk.go(s.where)
            return {"token": self.token, "again": True}
        self.tries += 1
        if self.tries < TRIES:
            return {"view": phone_side.ask_code(lang, "code", TRIES - self.tries)}
        self.rounds += 1
        if self.rounds < ROUNDS:
            self.fresh()
            return {"view": phone_side.ask_code(lang, "new")}
        s.code, s.phone_off, self.token = "", True, ""
        return {"view": phone_side.word(lang, "off")}


class Door:
    """The process without rights: started when the machine has an address at home, again when that changes."""

    def __init__(
        self,
        phones: Phones,
        say: Callable[[str], None],
        where: Callable[[], tuple[str, str]],
        ports: tuple[int, int] = (443, 80),
    ) -> None:
        self.phones, self.say, self.where, self.ports = phones, say, where, ports
        self.at = ("", "")
        self.process: subprocess.Popen[bytes] | None = None
        self.ours: socket.socket | None = None
        self.rest = b""
        self.starts = 0

    def fileno(self) -> int:
        return self.ours.fileno() if self.ours else -1

    def tick(self) -> None:
        """Every few seconds: the address, and whether the process is still there."""
        at = self.where()
        self.phones.talk.s.address = at[0]
        at = at if at_home(*at) else ("", "")
        ended = self.process is not None and self.process.poll() is not None
        if at == self.at and not ended and (self.process or not self.phones.there):
            return
        self.close()
        self.starts = self.starts + 1 if at == self.at else 1
        self.at = at
        self.phones.there = bool(at[0]) and self.starts <= STARTS
        if self.phones.there:
            self.open()
        self.phones.fresh()

    def open(self) -> None:
        self.ours, theirs = socket.socketpair()
        self.ours.settimeout(1.0)
        code = stick_imports() + f"from backend.os_installer.phone import serve; serve({theirs.fileno()})"
        # a new program, not a copy of this one: nothing that was typed is in its memory. Started here, not by
        # the root service (ADR 0006): on the install stick there is none, and the installed Kiboto never comes here
        self.process = subprocess.Popen(
            [sys.executable, "-I", "-c", code, *self.at, *map(str, self.ports), str(os.getpid())],
            cwd="/",
            pass_fds=[theirs.fileno()],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,  # this program's own is the machine's screen
            start_new_session=True,
        )
        theirs.close()

    def close(self) -> None:
        if self.process:
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait()
        if self.ours:
            self.ours.close()
        self.process = self.ours = None
        self.rest = b""

    def read(self) -> None:
        """What the process says, one line for each question; each gets one line back. Only trouble with the
        process itself ends here: an error while an answer is taken over ends this program, as one typed at the
        machine does, and the screen says so. Else it would show "Installing Kiboto" and nothing would go on."""
        if not self.ours:
            return
        try:
            got = self.ours.recv(LINE)
        except OSError:
            got = b""
        self.rest += got
        if not got or len(self.rest) > LINE:  # it ended, or says too much
            self._again()
        while self.ours and b"\n" in self.rest:
            line, self.rest = self.rest.split(b"\n", 1)
            try:
                asked = json.loads(line)
            except (ValueError, RecursionError):
                asked = None
            said = json.dumps(self.phones.answer(asked)).encode() + b"\n"
            try:
                self.ours.sendall(said)
            except OSError:
                self._again()

    def _again(self) -> None:
        self.say("the phone's part ended and starts again")
        self.close()


# --- the process without rights


def certificate(address: str) -> tuple[bytes, bytes]:
    """(certificate, key), made at this start and never written to a disk."""
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Kiboto installer")])
    now = datetime.datetime.now(datetime.UTC)
    made = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=2))  # a phone's clock and the machine's need not agree
        .not_valid_after(now + datetime.timedelta(days=30))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(address))]), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256())
    )
    plain = serialization.NoEncryption()
    return made.public_bytes(serialization.Encoding.PEM), key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, plain
    )


def _tls(address: str) -> Any:
    import os
    import ssl

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    made = certificate(address)
    if sys.platform == "linux":
        fd = os.memfd_create("k")
        path = f"/proc/self/fd/{fd}"
    else:  # not on the install stick: a test on another system
        import tempfile

        fd, path = tempfile.mkstemp()
    try:
        os.write(fd, made[1] + made[0])
        context.load_cert_chain(path)
    finally:
        os.close(fd)
        if not path.startswith("/proc"):
            os.unlink(path)
    return context


def drop() -> None:
    """Nobody's rights from here on, and no way back to more."""
    import ctypes
    import os
    import resource

    if os.geteuid() == 0:
        if sys.platform != "linux":
            raise OSError("rights can only be given up on Linux")
        os.setgroups([])
        os.setresgid(NOBODY, NOBODY, NOBODY)
        os.setresuid(NOBODY, NOBODY, NOBODY)
        if ctypes.CDLL(None).prctl(38, 1, 0, 0, 0):  # PR_SET_NO_NEW_PRIVS
            raise OSError("rights could not be given up")
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


class Line:
    """Questions to the installer's program, one after the other."""

    def __init__(self, sock: socket.socket) -> None:
        self.sock, self.lock, self.rest = sock, threading.Lock(), b""

    def ask(self, what: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            self.sock.sendall(json.dumps(what).encode() + b"\n")
            while b"\n" not in self.rest:
                got = self.sock.recv(LINE)
                if not got:
                    raise ConnectionError
                self.rest += got
            line, self.rest = self.rest.split(b"\n", 1)
        return json.loads(line)


def handler(address: str, port: int, network: str, line: Line) -> Any:
    import base64
    import hashlib
    import os
    from http.server import BaseHTTPRequestHandler

    from backend.machine_screen.draw import BRAND
    from backend.os_installer import phone_pages

    def read(path: str) -> bytes:
        with open(os.path.join(BRAND, path), "rb") as f:
            return f.read()

    files = {
        "/font.ttf": ("font/ttf", read("fonts/AtkinsonHyperlegibleNext.ttf")),
        "/mono.ttf": ("font/ttf", read("fonts/AtkinsonHyperlegibleMono.ttf")),
        "/logo.png": ("image/png", read("screen/lockup.png")),
    }
    style = base64.b64encode(hashlib.sha256(phone_pages.CSS.encode()).digest()).decode()
    policy = f"default-src 'none'; style-src 'sha256-{style}'; img-src 'self'; font-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    own = {address, f"{address}:{port}"} if port == 443 else {f"{address}:{port}"}

    class Page(BaseHTTPRequestHandler):
        timeout = SECS
        server_version, sys_version = "Kiboto", ""

        def log_message(self, *_: object) -> None:
            """Nothing: neither who asked nor what."""

        def _send(self, code: int, kind: str, body: bytes, **more: str) -> None:
            self.send_response(code)
            for name, value in {
                "Content-Type": kind,
                "Content-Length": str(len(body)),
                "Content-Security-Policy": policy,
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "same-origin",
                "Cache-Control": "no-store" if kind.startswith("text") else "private, max-age=3600",
                "Connection": "close",
                **{k.replace("_", "-"): v for k, v in more.items()},
            }.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def _ours(self) -> bool:
            if at_home(self.client_address[0], network) and self.headers.get("Host", "") in own:
                return True
            self._send(403, "text/plain", b"")
            return False

        def _asked(self) -> dict[str, Any]:
            token = ""
            for part in self.headers.get("Cookie", "").split(";"):
                name, _, value = part.strip().partition("=")
                token = value if name == "__Host-k" else token
            wanted = [
                part.split(";")[0].strip()[:2].lower() for part in self.headers.get("Accept-Language", "").split(",")
            ]
            return {"token": token[:64], "lang": next((x for x in wanted if x in dict(words.LANGUAGES)), "en")}

        def _reply(self, said: dict[str, Any]) -> None:
            if "view" in said:
                self._send(200, "text/html; charset=utf-8", phone_pages.html(said["view"]).encode())
                return
            more = (
                {"Set_Cookie": f"__Host-k={said['token']}; Path=/; Secure; HttpOnly; SameSite=Strict"}
                if "token" in said
                else {}
            )
            self._send(303, "text/plain", b"", Location="/", **more)

        def do_GET(self) -> None:
            if not self._ours():
                return
            if self.path in files:
                self._send(200, *files[self.path])
            elif self.path == "/":
                self._reply(line.ask(self._asked()))
            else:
                self._send(404, "text/plain", b"")

        def do_POST(self) -> None:
            if not self._ours():
                return
            size = self.headers.get("Content-Length", "")
            origin = self.headers.get("Origin", "")
            if (
                self.path != "/"
                or origin not in {f"https://{h}" for h in own}
                or not size.isdigit()
                or int(size) > BODY
            ):
                self._send(400, "text/plain", b"")
                return
            try:
                form = dict(parse_qsl(self.rfile.read(int(size)).decode(), keep_blank_values=True, max_num_fields=12))
            except ValueError:
                self._send(400, "text/plain", b"")
                return
            asked = self._asked()
            if form.get("do") == "code":
                asked["code"] = form.get("code", "")[:32]
            else:
                asked["form"] = form
            self._reply(line.ask(asked))

    class Away(BaseHTTPRequestHandler):
        """The address without "https": only the way to the encrypted one."""

        timeout = SECS
        server_version, sys_version = "Kiboto", ""

        def log_message(self, *_: object) -> None:
            pass

        def do_GET(self) -> None:
            home = at_home(self.client_address[0], network)
            self.send_response(302 if home else 403)
            if home:
                self.send_header("Location", f"https://{address}{'' if port == 443 else f':{port}'}/")
            self.send_header("Content-Length", "0")
            self.end_headers()

    return Page, Away


def serve(fd: int) -> None:
    import os
    import ssl
    from http.server import ThreadingHTTPServer

    address, network, secure, plain = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
    room = threading.BoundedSemaphore(AT_ONCE)
    line = Line(socket.socket(fileno=fd))
    page, away = handler(address, secure, network, line)

    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def server_bind(self) -> None:
            socketserver.TCPServer.server_bind(self)  # HTTPServer's own asks the network for a name first

        context: ssl.SSLContext | None = None

        def process_request(self, request: Any, client_address: Any) -> None:
            if not room.acquire(blocking=False):  # as many at once as a home has, no more
                self.shutdown_request(request)
                return
            super().process_request(request, client_address)

        def process_request_thread(self, request: Any, client_address: Any) -> None:
            try:
                request.settimeout(SECS)
                if self.context:
                    request = self.context.wrap_socket(
                        request, server_side=True
                    )  # here, so that a slow one holds up nobody
                super().process_request_thread(request, client_address)
            except OSError:  # a browser that does not like the certificate, or one that went away
                self.shutdown_request(request)
            finally:
                room.release()

        def handle_error(self, request: Any, client_address: Any) -> None:
            if isinstance(sys.exc_info()[1], ConnectionError):
                return
            print(f"kiboto: phone: {type(sys.exc_info()[1]).__name__}", file=sys.stderr, flush=True)

    first, second = Server((address, secure), page), Server((address, plain), away)
    first.context = _tls(address)
    drop()
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    for server in (first, second):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    while os.getppid() == int(sys.argv[5]):  # it ends with the installer's program, also when that ended before this
        time.sleep(1)
