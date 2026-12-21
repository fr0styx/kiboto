"""Built-in HTTPS for every install: the machine's own small certificate authority and the
certificate the web page is served with (owner decision 2 Dec 2026).

At the first start Kiboto makes a certificate authority of its own ("Kiboto <name> local CA", an EC
P-256 key, ten years) and, from it, a certificate for the names and addresses people reach this NAS
by: kiboto.local and the NAS's other .local names, the machine's host name, localhost, and its home
network addresses. That certificate is made again by itself when those change and 30 days before it
runs out (it lasts 390 days, under the 397 browsers accept). Until a device trusts the authority, a
browser says once that the connection is not private; Settings offers the authority's certificate
with the steps to trust it on each kind of device.

The authority is limited by name constraints to names and addresses of a home network (.local, .lan,
.internal, home.arpa, localhost; private, link-local and loopback addresses). The machine's bare
one-label name is not among them: a name constraint also permits every name under it, so a machine
called "dev" or "app" would have let the authority vouch for a whole public top-level domain. The
certificate lists <name>.local instead. A device that trusts it therefore trusts it for this NAS and nothing on the
internet: even its key, should it ever be taken, could not stand in for any public site.

Files, all in DATA_DIR/tls/local (0700, the web process's): ca.key and server.key (0600), ca.crt,
server.crt, local.json (the redirect switch), and spice.key (0600) and spice.crt: the certificate
Remote Viewer sees when it reaches a machine's SPICE through the web port (ADR 0031), its own so
its name stays the same whatever the server certificate's names are. The web process needs server.key to serve HTTPS; the
authority's key sits beside it (see the name constraints above for why that is acceptable)."""

from __future__ import annotations

import contextlib
import datetime as dt
import ipaddress
import os
import socket
import threading
import time
from typing import Any

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, atomic_write_text, locked_json, read_json
from backend.tls_names import PERMITTED_DNS, PERMITTED_NETS, allowed_ip, allowed_name, enabled

LOCAL_DIR = os.path.join(DATA_DIR, "tls", "local")
CA_KEY, CA_CERT = "ca.key", "ca.crt"
SERVER_KEY, SERVER_CERT = "server.key", "server.crt"
SPICE_KEY, SPICE_CERT = "spice.key", "spice.crt"  # Remote Viewer's TLS through the web port (ADR 0031)
SPICE_NAME = "Kiboto SPICE"
STATE = "local.json"
CA_DAYS = 3650
SERVER_DAYS = 390  # browsers refuse a certificate valid for more than 397 days
RENEW_DAYS = 30
_lock = threading.Lock()


def _path(name: str, base: str = "") -> str:
    return os.path.join(base or LOCAL_DIR, name)


def prefs(base: str = "") -> dict[str, Any]:
    data = read_json(_path(STATE, base), {})
    data = data if isinstance(data, dict) else {}
    return {"redirect": bool(data.get("redirect", True))}


def set_redirect(on: bool, base: str = "") -> dict[str, Any]:
    with locked_json(_path(STATE, base)):
        data = read_json(_path(STATE, base), {})
        data = data if isinstance(data, dict) else {}
        data["redirect"] = bool(on)
        os.makedirs(base or LOCAL_DIR, mode=0o700, exist_ok=True)
        atomic_write_json(_path(STATE, base), data)
    return prefs(base)


def _host_label() -> str:
    """The machine's own name, one label, lower case ("" when it has none worth naming)."""
    name = socket.gethostname().split(".", 1)[0].lower()
    return name if name and name.replace("-", "").isalnum() else ""


def wanted_names() -> tuple[list[str], list[str]]:
    """(DNS names, IP addresses) the server certificate should cover, sorted, filtered to what the
    authority may vouch for."""
    from backend.config import SETTINGS

    single = _host_label()
    names = {"localhost", "kiboto.local"}
    if single:
        names.add(f"{single}.local")  # never the bare name: the authority may not vouch for it
    with contextlib.suppress(Exception):  # the name service's names (kiboto.local and earlier ones)
        from backend.services import nas_name

        names |= {f"{n}.local" for n in nas_name.answering_names(nas_name.config())}
    with contextlib.suppress(Exception):  # the apps' own names (app_names.py), when turned on
        from backend.services import app_names_store, nas_name

        names |= {f"{n}.local" for n in app_names_store.local_labels(nas_name.answering_names(nas_name.config())[0])}
    extra = str(getattr(SETTINGS, "tls_extra_names", "") or "")
    names |= {n.strip().lower() for n in extra.split(",") if n.strip()}
    ips = {"127.0.0.1", "::1"}
    with contextlib.suppress(Exception):
        from backend.hardware.net.topology import read_ip

        ips.add(str(read_ip() or ""))
    with contextlib.suppress(Exception):
        from backend.services.mdns_responder import lan_ips

        ips |= set(lan_ips())
    return (
        sorted(n for n in names if allowed_name(n, "")),
        sorted((ip for ip in ips if ip and allowed_ip(ip)), key=lambda s: (":" in s, s)),
    )


def _write_key(path: str, key: ec.EllipticCurvePrivateKey) -> None:
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    atomic_write_text(path, pem.decode("ascii"), mode=0o600)


def _load_key(path: str) -> ec.EllipticCurvePrivateKey | None:
    try:
        with open(path, "rb") as f:
            key = serialization.load_pem_private_key(f.read(), password=None)
    except (OSError, ValueError):
        return None
    return key if isinstance(key, ec.EllipticCurvePrivateKey) else None


def _load_cert(path: str) -> x509.Certificate | None:
    try:
        with open(path, "rb") as f:
            return x509.load_pem_x509_certificate(f.read())
    except (OSError, ValueError):
        return None


def _make_ca(base: str, now: dt.datetime) -> tuple[ec.EllipticCurvePrivateKey, x509.Certificate]:
    key = ec.generate_private_key(ec.SECP256R1())
    single = _host_label()
    label = f"Kiboto {single or 'NAS'} local CA"
    name = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, label), x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Kiboto")]
    )
    dns = [x509.DNSName(d) for d in PERMITTED_DNS]
    nets = [x509.IPAddress(ipaddress.ip_network(n)) for n in PERMITTED_NETS]
    ski = x509.SubjectKeyIdentifier.from_public_key(key.public_key())
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=CA_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_cert_sign=True,
                crl_sign=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.NameConstraints(permitted_subtrees=[*dns, *nets], excluded_subtrees=None), critical=True)
        .add_extension(ski, critical=False)
        .sign(key, hashes.SHA256())
    )
    _write_key(_path(CA_KEY, base), key)
    atomic_write_text(_path(CA_CERT, base), cert.public_bytes(serialization.Encoding.PEM).decode("ascii"), mode=0o644)
    logger.info("[HTTPS] made this machine's own certificate authority (%s)", label)
    return key, cert


def _make_server(
    base: str,
    ca_key: ec.EllipticCurvePrivateKey,
    ca: x509.Certificate,
    names: list[str],
    ips: list[str],
    now: dt.datetime,
) -> x509.Certificate:
    key = ec.generate_private_key(ec.SECP256R1())
    first = names[0] if names else "kiboto.local"
    if "kiboto.local" in names:
        first = "kiboto.local"
    sans: list[x509.GeneralName] = [x509.DNSName(n) for n in names]
    sans += [x509.IPAddress(ipaddress.ip_address(ip)) for ip in ips]
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, first)]))
        .issuer_name(ca.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=SERVER_DAYS))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_cert_sign=False,
                crl_sign=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectAlternativeName(sans), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    _write_key(_path(SERVER_KEY, base), key)
    # the chain the browser is sent: the server's certificate, then the authority's
    chain = cert.public_bytes(serialization.Encoding.PEM) + ca.public_bytes(serialization.Encoding.PEM)
    atomic_write_text(_path(SERVER_CERT, base), chain.decode("ascii"), mode=0o644)
    logger.info(
        "[HTTPS] certificate for %s made (until %s)", ", ".join([*names, *ips]), cert.not_valid_after_utc.date()
    )
    return cert


def _permits_more(ca: x509.Certificate) -> bool:
    """The authority vouches for more than home-network names: one made before 3 Dec 2026 also
    permitted the machine's bare name, and with it every name under it. Such an authority is made
    again (devices that trusted it trust the new one once more)."""
    try:
        nc = ca.extensions.get_extension_for_class(x509.NameConstraints).value
    except x509.ExtensionNotFound:
        return True
    dns = {g.value for g in nc.permitted_subtrees or [] if isinstance(g, x509.DNSName)}
    return not dns <= set(PERMITTED_DNS)


def _covers(cert: x509.Certificate, names: list[str], ips: list[str]) -> bool:
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return False
    have_dns = set(san.get_values_for_type(x509.DNSName))
    have_ip = {str(a) for a in san.get_values_for_type(x509.IPAddress)}
    return set(names) <= have_dns and set(ips) <= have_ip


def ensure(
    base: str = "", now: float | None = None, wanted: tuple[list[str], list[str]] | None = None
) -> dict[str, Any]:
    """The authority and the server certificate, made or made again when needed. Returns
    {"changed": bool, "cert": path, "key": path}. Never raises for a disk that can't be written:
    {"error": ...} instead, and HTTPS stays off."""
    base = base or LOCAL_DIR
    when = dt.datetime.fromtimestamp(time.time() if now is None else now, dt.UTC)
    with _lock:
        try:
            os.makedirs(base, mode=0o700, exist_ok=True)
            with contextlib.suppress(OSError):
                os.chmod(base, 0o700)
            ca_key, ca = _load_key(_path(CA_KEY, base)), _load_cert(_path(CA_CERT, base))
            changed = False
            if (
                ca_key is None
                or ca is None
                or ca.not_valid_after_utc - when < dt.timedelta(days=RENEW_DAYS)
                or _permits_more(ca)
            ):
                ca_key, ca = _make_ca(base, when)
                changed = True
            names, ips = wanted if wanted is not None else wanted_names()
            server = _load_cert(_path(SERVER_CERT, base))
            stale = (
                server is None
                or _load_key(_path(SERVER_KEY, base)) is None
                or server.issuer != ca.subject
                or server.not_valid_after_utc - when < dt.timedelta(days=RENEW_DAYS)
                or not _covers(server, names, ips)
            )
            if changed or stale:
                _make_server(base, ca_key, ca, names, ips, when)
                changed = True
        except (OSError, ValueError) as e:
            logger.warning("[HTTPS] the built-in certificate could not be made: %s", e)
            return {"changed": False, "error": str(e), "cert": "", "key": ""}
    return {"changed": changed, "cert": _path(SERVER_CERT, base), "key": _path(SERVER_KEY, base)}


def _spice_leaf(
    base: str, ca_key: ec.EllipticCurvePrivateKey, ca: x509.Certificate, now: dt.datetime
) -> x509.Certificate:
    key = ec.generate_private_key(ec.SECP256R1())
    builder = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, SPICE_NAME)]))
        .issuer_name(ca.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=SERVER_DAYS))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
    )
    cert = builder.sign(ca_key, hashes.SHA256())
    _write_key(_path(SPICE_KEY, base), key)
    chain = cert.public_bytes(serialization.Encoding.PEM) + ca.public_bytes(serialization.Encoding.PEM)
    atomic_write_text(_path(SPICE_CERT, base), chain.decode("ascii"), mode=0o644)
    logger.info("[HTTPS] SPICE certificate made (until %s)", cert.not_valid_after_utc.date())
    return cert


def _issued_by(cert: x509.Certificate, ca: x509.Certificate) -> bool:
    try:
        cert.verify_directly_issued_by(ca)
    except (ValueError, TypeError, InvalidSignature):
        return False
    return True


def ensure_spice(base: str = "", now: float | None = None) -> dict[str, Any]:
    """The SPICE certificate (no names, CN "Kiboto SPICE"), from the machine's own authority; made
    again when the authority changed or 30 days before it runs out. {"cert", "key"} or {"error"}
    (no authority yet: built-in HTTPS makes it at start)."""
    base = base or LOCAL_DIR
    when = dt.datetime.fromtimestamp(time.time() if now is None else now, dt.UTC)
    with _lock:
        try:
            ca_key, ca = _load_key(_path(CA_KEY, base)), _load_cert(_path(CA_CERT, base))
            if ca_key is None or ca is None:
                return {"error": "no certificate authority yet", "cert": "", "key": ""}
            leaf = _load_cert(_path(SPICE_CERT, base))
            if (
                leaf is None
                or _load_key(_path(SPICE_KEY, base)) is None
                or not _issued_by(leaf, ca)
                or leaf.not_valid_after_utc - when < dt.timedelta(days=RENEW_DAYS)
            ):
                _spice_leaf(base, ca_key, ca, when)
        except (OSError, ValueError) as e:
            logger.warning("[HTTPS] the SPICE certificate could not be made: %s", e)
            return {"error": str(e), "cert": "", "key": ""}
    return {"cert": _path(SPICE_CERT, base), "key": _path(SPICE_KEY, base)}


def ca_pem(base: str = "") -> bytes:
    with open(_path(CA_CERT, base), "rb") as f:
        return f.read()


def ca_der(base: str = "") -> bytes:
    return x509.load_pem_x509_certificate(ca_pem(base)).public_bytes(serialization.Encoding.DER)


def status(base: str = "") -> dict[str, Any]:
    """What the Settings card shows (no key material)."""
    cert = _load_cert(_path(SERVER_CERT, base))
    ca = _load_cert(_path(CA_CERT, base))
    out: dict[str, Any] = {"enabled": enabled(), "ready": bool(cert and ca), **prefs(base)}
    if cert is not None:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        out["names"] = [
            *san.get_values_for_type(x509.DNSName),
            *(str(a) for a in san.get_values_for_type(x509.IPAddress)),
        ]
        out["valid_until"] = cert.not_valid_after_utc.timestamp()
    if ca is not None:
        out["ca_name"] = ca.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value
        out["ca_fingerprint"] = ca.fingerprint(hashes.SHA256()).hex(":").upper()
        out["ca_valid_until"] = ca.not_valid_after_utc.timestamp()
    return out
