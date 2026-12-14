"""Add a source… (App Center → Settings → Where apps come from, appcv-d): another app catalog by its
address, for administrators.

- HTTPS only, no user name or password in the address; LAN addresses are allowed (a catalog the
  household keeps itself), as the community catalog's fetch allows them.
- What it is is shown before it is added (inspect): its own title, how many apps it lists and a few
  of their names, how many entries were left out, and whether it is signed and by whom. Nothing is
  kept until the administrator presses Add, and Add reads and checks it again.
- Signed catalogs are preferred: a catalog published with a Sigstore bundle beside it
  (`<address>.sigstore.json`, as `cosign sign-blob --bundle` writes it) is verified against the
  Sigstore trust root, as Kiboto's own updates are (image_signature). The signer it names (its
  identity and the issuer of that identity) is shown and kept with the source; every later update
  of that source must verify for the same signer, or it is refused and the apps listed before stay.
  A signature that is there but does not verify stops the add. An unsigned catalog may be added,
  with the warning the page shows.
- Its apps go through the same checks as the community catalog's (app_catalog.normalize_templates):
  nothing a template asks for on the machine is taken from the file, and the install checks each
  app again as it checks Kiboto's own.
- It can be removed; its apps leave the catalog, installed ones keep running.
"""

from __future__ import annotations

import json
import urllib.parse
from collections.abc import Callable
from typing import Any

from backend.config import logger

BUNDLE_SUFFIX = ".sigstore.json"
MAX_BYTES = 20 * 1024 * 1024
MAX_BUNDLE = 1 << 20
SAMPLE = 6
# the issuers whose identities Kiboto can name: GitHub's and GitLab's CI, and people's sign-ins
ISSUERS = (
    "https://token.actions.githubusercontent.com",
    "https://gitlab.com",
    "https://accounts.google.com",
    "https://github.com/login/oauth",
    "https://login.microsoftonline.com",
)
_UA = {"User-Agent": "Kiboto (+https://github.com/fr0styx/kiboto)"}


def https_url(url: str) -> str:
    """The address when it can be added; raises ValueError with the reason."""
    url = (url or "").strip()
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("Add a catalog by its https:// address.")
    if parts.username or parts.password:
        raise ValueError("Leave the user name and password out of the address.")
    if len(url) > 2048:
        raise ValueError("That address is too long.")
    return url


def fetch(url: str, https_only: bool = True, max_bytes: int = MAX_BYTES) -> bytes:
    """The file at the address (redirects checked as every fetch of Kiboto checks them)."""
    from backend.services.safe_fetch import safe_fetch

    if https_only:
        https_url(url)
    status, _hdrs, body = safe_fetch(url, context="lan", headers=_UA, timeout=15, max_bytes=max_bytes)
    if status != 200:
        raise ValueError(f"HTTP {status}")
    return body


def _bundle(url: str) -> dict[str, Any] | None:
    """The Sigstore bundle published beside the catalog, or None when there is none."""
    try:
        raw = fetch(url + BUNDLE_SUFFIX, https_only=False, max_bytes=MAX_BUNDLE)
        doc = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:  # none there (404, too large, not JSON)
        return None
    if isinstance(doc, dict) and str(doc.get("mediaType") or "").startswith("application/vnd.dev.sigstore.bundle"):
        return doc
    return None


def _names(cert: Any) -> list[str]:
    """The identities a signing certificate names: URIs (a CI workflow) and e-mail addresses."""
    from cryptography import x509

    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return []
    return [*san.get_values_for_type(x509.UniformResourceIdentifier), *san.get_values_for_type(x509.RFC822Name)]


def _issuer_ok(cert: Any, issuer: str) -> bool:
    from sigstore.errors import VerificationError
    from sigstore.verify import policy

    for check in (policy.OIDCIssuerV2, policy.OIDCIssuer):  # certificates issued before the v2 field
        try:
            check(issuer).verify(cert)
            return True
        except VerificationError:
            continue
    return False


class FindSigner:
    """Sigstore policy for a first look: any identity of an issuer Kiboto can name, kept."""

    def __init__(self) -> None:
        self.signer: dict[str, str] | None = None

    def verify(self, cert: Any) -> None:
        from sigstore.errors import VerificationError

        names = _names(cert)
        issuer = next((i for i in ISSUERS if _issuer_ok(cert, i)), "")
        if not names or not issuer:
            raise VerificationError("signed by an identity Kiboto can't name")
        self.signer = {"identity": names[0], "issuer": issuer}


class SameSigner:
    """Sigstore policy for every later update: the signer kept when the source was added."""

    def __init__(self, signer: dict[str, str]) -> None:
        self.identity, self.issuer = str(signer.get("identity") or ""), str(signer.get("issuer") or "")

    def verify(self, cert: Any) -> None:
        from sigstore.errors import VerificationError

        if not self.identity or self.identity not in _names(cert) or not _issuer_ok(cert, self.issuer):
            raise VerificationError(f"not signed by {self.identity or 'the signer kept'}")


def _fails() -> tuple[type[Exception], ...]:
    """What a signature that does not verify raises: sigstore's errors, a broken bundle."""
    from sigstore.errors import Error as SigstoreError

    return (SigstoreError, ValueError, KeyError, TypeError)


def _check(body: bytes, bundle: dict[str, Any], policy: Any) -> None:
    """Verifies the bundle for this file and signer (raises on any problem)."""
    from sigstore.models import Bundle

    from backend.services.image_signature import trust_verifier

    trust_verifier().verify_artifact(input_=body, bundle=Bundle.from_json(json.dumps(bundle)), policy=policy)


def signer_of(url: str, body: bytes) -> dict[str, str] | None:
    """Who signed the file, or None when it is not signed; raises ValueError when a signature is
    there and does not verify."""
    bundle = _bundle(url)
    if bundle is None:
        return None
    find = FindSigner()
    try:
        _check(body, bundle, find)
    except _fails() as e:  # the signature is there and wrong
        logger.warning("[AppCatalog] the signature of %s does not verify: %s", url, e)
        raise ValueError(f"The catalog's signature does not verify: {e}") from None
    return find.signer


def verify_pinned(url: str, body: bytes, signer: dict[str, str]) -> None:
    """An update of a source added signed: refused unless the same signer signed this file."""
    bundle = _bundle(url)
    if bundle is None:
        raise ValueError("The catalog is no longer signed; the apps listed before stay.")
    try:
        _check(body, bundle, SameSigner(signer))
    except _fails() as e:  # the apps listed before stay
        raise ValueError(f"The catalog's signature does not verify: {e}") from None


Normalize = Callable[[str, str, Any], tuple[list[dict[str, Any]], int]]


def inspect(url: str, normalize: Normalize) -> dict[str, Any]:
    """What the catalog at the address is, before it is added; raises ValueError when it can't be
    read or lists no app. `normalize` is app_catalog.normalize_templates (passed in: the catalog
    imports this module). `data` is the parsed file (for add, not for the page)."""
    url = https_url(url)
    body = fetch(url)
    try:
        data = json.loads(body.decode("utf-8", errors="replace"))
    except ValueError:
        raise ValueError("That address does not hold an app catalog (a Portainer template file).") from None
    apps, skipped = normalize("preview", "", data)
    if not apps:
        raise ValueError("That catalog lists no app Kiboto can install.")
    signer = signer_of(url, body)
    host = urllib.parse.urlsplit(url).hostname or url
    title = str((data.get("title") or data.get("name") or "") if isinstance(data, dict) else "").strip()[:80]
    return {
        "url": url,
        "host": host,
        "title": title or host,
        "app_count": len(apps),
        "skipped": skipped,
        "sample": [str(a["name"])[:60] for a in apps[:SAMPLE]],
        "signed": signer is not None,
        "signer": signer,
        "data": data,
    }
