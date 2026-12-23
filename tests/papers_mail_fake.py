"""A small IMAP server for the Papers › From e-mail tests (later-papers): TLS from the first byte or
STARTTLS, LOGIN and AUTHENTICATE PLAIN, LIST, SELECT, UID SEARCH/FETCH/STORE/COPY/MOVE and CREATE,
with every command it was sent written down. It listens on 127.0.0.1 only and holds its mail in
memory; nothing reaches a real mailbox."""

from __future__ import annotations

import base64
import datetime as dt
import ipaddress
import re
import socket
import ssl
import threading
from dataclasses import dataclass, field
from email.message import EmailMessage
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


def make_cert(folder: Path) -> tuple[str, str]:
    """A self-signed certificate for localhost: (certificate file, key file)."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(dt.datetime(2020, 1, 1, tzinfo=dt.UTC))  # fixed: no clock read in tests
        .not_valid_after(dt.datetime(2099, 1, 1, tzinfo=dt.UTC))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_file, key_file = folder / "imap-cert.pem", folder / "imap-key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return str(cert_file), str(key_file)


def mail(
    subject: str, attachments: list[tuple[str, str, bytes]], sender: str = "Harbour Insurance <bills@example.com>"
):
    """A message's bytes: a short text and the attachments (file name, content type, bytes)."""
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = "sam@example.com"
    msg["Subject"] = subject
    msg["Date"] = "Tue, 01 Dec 2026 09:30:00 +0100"
    msg.set_content("Your papers are attached.")
    for name, ctype, data in attachments:
        main, sub = ctype.split("/", 1)
        msg.add_attachment(data, maintype=main, subtype=sub, filename=name)
    return msg.as_bytes()


@dataclass
class Box:
    """What the server holds: folders of [uid, flags, bytes], who may sign in, and what was asked."""

    users: dict[str, str] = field(default_factory=lambda: {"sam@example.com": "app-pass-1234"})
    folders: dict[str, list[list]] = field(default_factory=lambda: {"INBOX": [], "Entw&APw-rfe": []})
    uidvalidity: int = 7
    next_uid: int = 1
    move: bool = True
    size_override: int | None = None
    commands: list[str] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def deliver(self, raw: bytes, folder: str = "INBOX", seen: bool = False) -> int:
        with self.lock:
            uid = self.next_uid
            self.next_uid += 1
            self.folders.setdefault(folder, []).append([uid, {"\\Seen"} if seen else set(), raw])
            return uid

    def flags(self, uid: int, folder: str = "INBOX") -> set[str] | None:
        for m in self.folders.get(folder, []):
            if m[0] == uid:
                return m[1]
        return None


_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|(\([^)]*\))|(\S+)')


def _args(text: str) -> list[str]:
    out = []
    for m in _TOKEN.finditer(text):
        if m.group(1) is not None:
            out.append(m.group(1).replace('\\"', '"').replace("\\\\", "\\"))
        else:
            out.append(m.group(2) or m.group(3))
    return out


class FakeImap:
    """Serves `box` on 127.0.0.1 in a thread: tls=True for TLS from the start, False for STARTTLS."""

    def __init__(self, box: Box, cert: tuple[str, str], tls: bool = True):
        self.box, self.tls = box, tls
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(*cert)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.stopping = False
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.stopping = True
        try:
            socket.create_connection(("127.0.0.1", self.port), timeout=1).close()
        except OSError:
            pass
        self.sock.close()
        self.thread.join(timeout=5)

    def _serve(self) -> None:
        while not self.stopping:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            if self.stopping:
                conn.close()
                return
            threading.Thread(target=self._session, args=(conn,), daemon=True).start()

    def _session(self, conn: socket.socket) -> None:
        try:
            if self.tls:
                conn = self.ctx.wrap_socket(conn, server_side=True)
            Session(self, conn).run()
        except (OSError, ssl.SSLError, ValueError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass


class Session:
    def __init__(self, server: FakeImap, conn: socket.socket):
        self.server, self.box, self.conn = server, server.box, conn
        self.file = conn.makefile("rb")
        self.secure = server.tls
        self.signed_in = False
        self.folder = ""

    def send(self, data: bytes | str) -> None:
        self.conn.sendall(data if isinstance(data, bytes) else data.encode())

    def caps(self) -> str:
        caps = "IMAP4rev1 AUTH=PLAIN UIDPLUS" + (" MOVE" if self.box.move else "")
        return caps if self.secure else caps + " STARTTLS"

    def run(self) -> None:
        self.send("* OK [CAPABILITY " + self.caps() + "] fake ready\r\n")
        while True:
            line = self.file.readline()
            if not line:
                return
            text = line.decode("utf-8", "replace").rstrip("\r\n")
            tag, _, rest = text.partition(" ")
            cmd, _, args = rest.partition(" ")
            cmd = cmd.upper()
            with self.box.lock:
                self.box.commands.append(f"{cmd} {args.split(' ')[0] if cmd == 'UID' else ''}".strip())
            if self.handle(tag, cmd, args) == "bye":
                return

    def handle(self, tag: str, cmd: str, args: str) -> str | None:
        if cmd == "CAPABILITY":
            self.send(f"* CAPABILITY {self.caps()}\r\n{tag} OK done\r\n")
        elif cmd == "STARTTLS":
            self.send(f"{tag} OK begin TLS\r\n")
            self.conn = self.server.ctx.wrap_socket(self.conn, server_side=True)
            self.file = self.conn.makefile("rb")
            self.secure = True
        elif cmd == "LOGIN":
            user, password = _args(args)[:2]
            self.login(tag, user, password)
        elif cmd == "AUTHENTICATE":
            self.send("+ \r\n")
            raw = base64.b64decode(self.file.readline().strip())
            _authz, user, password = raw.decode("utf-8").split("\0")
            self.login(tag, user, password)
        elif cmd == "LOGOUT":
            self.send(f"* BYE bye\r\n{tag} OK done\r\n")
            return "bye"
        elif cmd == "NOOP":
            self.send(f"{tag} OK done\r\n")
        elif not self.signed_in:
            self.send(f"{tag} BAD sign in first\r\n")
        elif cmd == "LIST":
            names = sorted(self.box.folders)
            body = "".join(f'* LIST (\\HasNoChildren) "/" "{n}"\r\n' for n in names)
            self.send(f'{body}* LIST (\\Noselect) "/" "[Gmail]"\r\n{tag} OK done\r\n')
        elif cmd in ("SELECT", "EXAMINE"):
            name = _args(args)[0]
            if name not in self.box.folders:
                self.send(f"{tag} NO no such folder\r\n")
                return None
            self.folder = name
            n = len(self.box.folders[name])
            self.send(f"* {n} EXISTS\r\n* OK [UIDVALIDITY {self.box.uidvalidity}] ok\r\n{tag} OK [READ-WRITE] done\r\n")
        elif cmd == "CREATE":
            name = _args(args)[0]
            if name in self.box.folders:
                self.send(f"{tag} NO already there\r\n")
            else:
                self.box.folders[name] = []
                self.send(f"{tag} OK done\r\n")
        elif cmd == "UID":
            self.uid(tag, args)
        else:
            self.send(f"{tag} BAD not here\r\n")
        return None

    def login(self, tag: str, user: str, password: str) -> None:
        if self.box.users.get(user) == password and self.secure:
            self.signed_in = True
            self.send(f"{tag} OK signed in\r\n")
        else:
            self.send(f"{tag} NO [AUTHENTICATIONFAILED] no\r\n")

    def uid(self, tag: str, args: str) -> None:
        sub, _, rest = args.partition(" ")
        sub = sub.upper()
        msgs = self.box.folders.get(self.folder, [])
        if sub == "SEARCH":
            m = re.search(r"UID (\d+):\*", rest)
            low = int(m.group(1)) if m else 1
            hits = [x[0] for x in msgs if x[0] >= low and "\\Seen" not in x[1]]
            if not hits and msgs:  # as servers do: n:* always names the highest message
                top = max(x[0] for x in msgs)
                hits = [top] if "\\Seen" not in next(x for x in msgs if x[0] == top)[1] else []
            self.send(f"* SEARCH {' '.join(str(h) for h in hits)}\r\n{tag} OK done\r\n")
            return
        uid_s, _, what = rest.partition(" ")
        found = [(i, x) for i, x in enumerate(msgs) if str(x[0]) == uid_s]
        if not found:
            self.send(f"{tag} OK nothing\r\n")
            return
        i, msg = found[0]
        if sub == "FETCH" and "RFC822.SIZE" in what:
            reported = len(msg[2]) if self.box.size_override is None else self.box.size_override
            self.send(f"* {i + 1} FETCH (UID {msg[0]} RFC822.SIZE {reported})\r\n{tag} OK done\r\n")
        elif sub == "FETCH":
            part = msg[2]
            m_partial = re.search(r"<(\d+)\.(\d+)>", what)
            suffix = ""
            if m_partial:
                start, count = int(m_partial.group(1)), int(m_partial.group(2))
                part = part[start : start + count]
                suffix = f"<{start}>"
            self.send(f"* {i + 1} FETCH (UID {msg[0]} BODY[]{suffix} {{{len(part)}}}\r\n".encode() + part + b")\r\n")
            self.send(f"{tag} OK done\r\n")
        elif sub == "STORE":
            msg[1].add("\\Seen")
            self.send(f"* {i + 1} FETCH (UID {msg[0]} FLAGS (\\Seen))\r\n{tag} OK done\r\n")
        elif sub in ("COPY", "MOVE"):
            if sub == "MOVE" and not self.box.move:
                self.send(f"{tag} BAD no MOVE here\r\n")
                return
            dest = _args(what)[0]
            if dest not in self.box.folders:
                self.send(f"{tag} NO [TRYCREATE] no such folder\r\n")
                return
            self.box.folders[dest].append([msg[0], set(msg[1]), msg[2]])
            if sub == "MOVE":
                msgs.remove(msg)
            self.send(f"{tag} OK done\r\n")
        else:
            self.send(f"{tag} BAD not here\r\n")


def client_context(cert_file: str) -> ssl.SSLContext:
    """What Kiboto checks the fake server's certificate with: trusts it alone."""
    return ssl.create_default_context(cafile=cert_file)
