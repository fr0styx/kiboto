"""Whether a catalog app's image is really signed by its maker (P2-4).

The catalog's "Signed image" badge had nothing behind it: `signed` was always None. A catalog entry
whose maker publishes Sigstore signatures now names that signer (`signer`: the certificate identity,
as an anchored pattern, and the OIDC issuer, as `cosign verify --certificate-identity-regexp
--certificate-oidc-issuer` takes them). check() looks for a signature of the exact image digest the
install would pull and verifies it with the sigstore library Kiboto already uses for its own
updates (image_signature): the certificate chain and the transparency log entry against the
Sigstore trust root, the signer against the catalog's, and the signed digest against this one.

Two places a signature lives are read:
- a Sigstore bundle stored as an OCI referrer of the digest (cosign 3, or the fallback tag
  sha256-<hex>), as Kiboto's own images are signed;
- cosign's older `sha256-<hex>.sig` tag: a signed payload naming the digest, with the signature,
  the certificate and the log entry's index in its annotations. The log entry with its inclusion
  proof is read from the public transparency log (Rekor) by that index.

The answer is said, never guessed: verified (only for this digest and this signer), not_signed (no
signature found), mismatch (a signature that does not verify, or from another signer, or for another
image), unreadable (signature parts were found but none could be read: too large to fetch, or a
broken answer; nothing is known, so it is never called a mismatch), unreachable (the registry or the
log could not be reached: nothing is known), unavailable (this system has no sigstore library),
no_signer (the catalog names none). A part too large to read (a provenance attestation hung on the
same digest, say) is skipped without downloading it, and the others are still checked. It runs only when somebody
asks (the install dialog's "Check the signature"), never in the background and never while the
catalog is listed; answers are kept per digest and signer, except "unreachable".
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
from typing import Any

import httpx

from backend.config import logger

TIMEOUT_S = 15.0
REKOR = "https://rekor.sigstore.dev"
NEGATIVE_TTL_S = 6 * 3600  # not signed / no match: asked again after this, in case the maker signs it
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_BUNDLE_PREFIX = "application/vnd.dev.sigstore.bundle"
_EMPTY = "application/vnd.oci.empty.v1+json"
_INDEX = "application/vnd.oci.image.index.v1+json"
_MANIFESTS = (
    "application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json, "
    "application/vnd.oci.image.index.v1+json"
)
_SIG_ANN = "dev.cosignproject.cosign/signature"
_CERT_ANN = "dev.sigstore.cosign/certificate"
_REKOR_ANN = "dev.sigstore.cosign/bundle"
_MAX_BLOB = 1 << 20
_MAX_REFS = 16
_AUTH_RE = re.compile(r'(\w+)="([^"]*)"')
_LOCK = threading.Lock()
_CACHE: dict[str, dict[str, Any]] = {}  # "digest|identity|issuer" -> the answer, with "at"


class Unreachable(Exception):
    """The registry or the transparency log did not answer."""


# --- the catalog's signer ----------------------------------------------------------------------------


def signer_of(app: dict[str, Any] | None) -> dict[str, str] | None:
    """{identity, issuer} the catalog entry declares, or None (none, or not a usable pattern)."""
    raw = (app or {}).get("signer")
    if not isinstance(raw, dict):
        return None
    identity, issuer = str(raw.get("identity") or ""), str(raw.get("issuer") or "")
    if not identity.startswith("^") or not identity.endswith("$") or not issuer.startswith("https://"):
        return None  # an unanchored pattern would let any identity that contains it pass
    try:
        re.compile(identity)
    except re.error:
        return None
    return {"identity": identity, "issuer": issuer}


def available() -> bool:
    """Whether this system can check signatures (the sigstore library is installed)."""
    try:
        import sigstore.verify  # noqa: F401
    except ImportError:
        return False
    return True


class SignerPolicy:
    """Sigstore policy: issued by `issuer` to an identity matching the catalog's pattern."""

    def __init__(self, identity: str, issuer: str):
        self.identity, self.issuer = re.compile(identity), issuer

    def verify(self, cert: Any) -> None:
        from sigstore.errors import VerificationError
        from sigstore.verify import policy

        from backend.services.image_signature import san_uris

        try:
            policy.OIDCIssuerV2(self.issuer).verify(cert)
        except VerificationError:
            policy.OIDCIssuer(self.issuer).verify(cert)  # certificates issued before the v2 field
        uris = san_uris(cert)
        if not any(self.identity.fullmatch(u) for u in uris):
            raise VerificationError(f"signed by {', '.join(uris) or 'an unknown identity'}, not by this app's maker")


# --- reading a registry ------------------------------------------------------------------------------


class Registry:
    """A registry's v2 API for one repository, anonymous, with the bearer token it asks for."""

    def __init__(self, client: httpx.Client, registry: str, repo: str):
        self.client, self.repo = client, repo
        self.base = "https://" + ("registry-1.docker.io" if registry in ("docker.io", "index.docker.io") else registry)
        self.headers: dict[str, str] = {}

    def _token(self, challenge: str) -> None:
        if not challenge.lower().startswith("bearer "):
            raise Unreachable("the registry asks for a sign-in")
        fields = dict(_AUTH_RE.findall(challenge))
        realm = fields.get("realm", "")
        if not realm.startswith("https://"):
            raise Unreachable("the registry's sign-in address is not https")
        params = {"scope": fields.get("scope") or f"repository:{self.repo}:pull"}
        if fields.get("service"):
            params["service"] = fields["service"]
        r = self.client.get(realm, params=params)
        r.raise_for_status()
        body = r.json()
        token = body.get("token") or body.get("access_token")
        if not token:
            raise Unreachable("the registry gave no pull token")
        self.headers = {"Authorization": f"Bearer {token}"}

    def get(self, path: str, accept: str = "") -> httpx.Response:
        url = f"{self.base}/v2/{self.repo}/{path}"
        headers = {**self.headers, **({"Accept": accept} if accept else {})}
        r = self.client.get(url, headers=headers)
        if r.status_code == 401 and not self.headers:
            self._token(r.headers.get("WWW-Authenticate", ""))
            r = self.client.get(url, headers={**self.headers, **({"Accept": accept} if accept else {})})
        return r

    def blob(self, digest: str, size: int = 0) -> bytes:
        if not _DIGEST_RE.match(digest) or size > _MAX_BLOB:
            raise ValueError("a signature part is too large or badly named")
        r = self.get(f"blobs/{digest}")
        r.raise_for_status()
        if len(r.content) > _MAX_BLOB or "sha256:" + hashlib.sha256(r.content).hexdigest() != digest:
            raise ValueError("a signature download was corrupted")
        return r.content


def _json(r: httpx.Response) -> dict[str, Any]:
    r.raise_for_status()
    data = r.json()
    return data if isinstance(data, dict) else {}


def _read_part(reg: Registry, layer: dict[str, Any], skipped: list[str] | None) -> bytes | None:
    """One signature part's bytes, or None when it is too large to fetch (never downloaded) or its
    download is broken; why is added to `skipped`, so the other parts are still checked."""
    try:
        return reg.blob(str(layer.get("digest") or ""), int(layer.get("size") or 0))
    except ValueError as exc:
        if skipped is not None:
            skipped.append(str(exc))
        return None


def sigstore_bundles(reg: Registry, digest: str, skipped: list[str] | None = None) -> list[bytes]:
    """Sigstore bundles stored as referrers of the digest (the referrers API, else its fallback tag).
    A part that cannot be read is left out and said in `skipped`."""
    refs: list[dict[str, Any]] = []
    r = reg.get(f"referrers/{digest}", _INDEX)
    if r.status_code == 200:
        refs = list(_json(r).get("manifests") or [])
    if not refs:
        r = reg.get(f"manifests/{digest.replace(':', '-')}", _INDEX)
        if r.status_code not in (404, 400):
            refs = list(_json(r).get("manifests") or [])
    found: list[bytes] = []
    for ref in refs[:_MAX_REFS]:
        kind = str(ref.get("artifactType") or "")
        if (kind and not kind.startswith(_BUNDLE_PREFIX) and kind != _EMPTY) or not _DIGEST_RE.match(
            str(ref.get("digest") or "")
        ):
            continue
        manifest = _json(reg.get(f"manifests/{ref['digest']}", str(ref.get("mediaType") or _MANIFESTS)))
        if (manifest.get("subject") or {}).get("digest") not in (None, digest):
            continue
        for layer in manifest.get("layers") or []:
            if str(layer.get("mediaType") or "").startswith(_BUNDLE_PREFIX):
                part = _read_part(reg, layer, skipped)
                if part is not None:
                    found.append(part)
    return found


def legacy_signatures(reg: Registry, digest: str, skipped: list[str] | None = None) -> list[dict[str, Any]]:
    """cosign's `sha256-<hex>.sig` signatures: [{payload, signature, certificate, log_index}]. A payload
    that cannot be read is left out and said in `skipped`."""
    r = reg.get(f"manifests/{digest.replace(':', '-')}.sig", _MANIFESTS)
    if r.status_code in (404, 400):
        return []
    found = []
    for layer in (_json(r).get("layers") or [])[:_MAX_REFS]:
        ann = layer.get("annotations") or {}
        if not ann.get(_SIG_ANN) or not ann.get(_CERT_ANN):
            continue  # signed with a key, not keylessly by a named maker
        try:
            log_index = int(json.loads(ann.get(_REKOR_ANN) or "{}")["Payload"]["logIndex"])
        except (ValueError, KeyError, TypeError):
            log_index = -1
        payload = _read_part(reg, layer, skipped)
        if payload is None:
            continue
        found.append(
            {
                "payload": payload,
                "signature": str(ann[_SIG_ANN]),
                "certificate": str(ann[_CERT_ANN]),
                "log_index": log_index,
            }
        )
    return found


def rekor_entry(client: httpx.Client, log_index: int) -> dict[str, Any]:
    """The transparency log's entry at `log_index`, with its inclusion proof."""
    if log_index < 0:
        raise ValueError("the signature names no transparency log entry")
    r = client.get(f"{REKOR}/api/v1/log/entries", params={"logIndex": log_index})
    return _json(r)


# --- verifying ---------------------------------------------------------------------------------------


def verify_legacy(sig: dict[str, Any], digest: str, policy: SignerPolicy, entry: dict[str, Any], verifier: Any) -> str:
    """Verifies one cosign `.sig` signature for the digest; returns the signer, raises on any problem."""
    from cryptography import x509
    from sigstore.models import Bundle, TransparencyLogEntry

    from backend.services.image_signature import SignatureError, san_uris

    payload = sig["payload"]
    claimed = ((json.loads(payload).get("critical") or {}).get("image") or {}).get("docker-manifest-digest")
    if claimed != digest:
        raise SignatureError("the signature is for a different image")
    cert = x509.load_pem_x509_certificate(sig["certificate"].encode())
    log_entry = TransparencyLogEntry._from_v1_response(entry)
    bundle = Bundle.from_parts(cert, base64.b64decode(sig["signature"]), log_entry)
    verifier.verify_artifact(payload, bundle, policy)
    uris = san_uris(cert)
    return uris[0] if uris else ""


def _verify_all(
    client: httpx.Client, bundles: list[bytes], legacy: list[dict[str, Any]], digest: str, policy: SignerPolicy
) -> tuple[str, str]:
    """("verified", identity) for the first signature that verifies; else ("mismatch", why)."""
    from sigstore.errors import Error as SigstoreError

    from backend.services import image_signature

    # what one signature that does not verify raises: sigstore's errors, ours, a broken bundle or payload
    fails = (SigstoreError, image_signature.SignatureError, ValueError, KeyError, TypeError)
    verifier = image_signature.trust_verifier()
    problems: list[str] = []
    for bundle in bundles:
        try:
            return "verified", image_signature.verify_bundle(bundle, digest, verifier, policy=policy)
        except fails as exc:
            problems.append(str(exc) or type(exc).__name__)
    for sig in legacy:
        try:
            entry = rekor_entry(client, int(sig.get("log_index", -1)))
        except (httpx.HTTPError, OSError) as exc:
            raise Unreachable(f"the transparency log could not be reached ({exc})") from exc
        except ValueError as exc:
            problems.append(str(exc))
            continue
        try:
            return "verified", verify_legacy(sig, digest, policy, entry, verifier)
        except fails as exc:
            problems.append(str(exc) or type(exc).__name__)
    return "mismatch", "; ".join(problems)[:500]


# --- the check ---------------------------------------------------------------------------------------


def digest_of(app: dict[str, Any]) -> str:
    """The digest the install pulls, without asking the internet: the catalog's pin or the image's own
    digest ("" when only a tag is known)."""
    from backend.services.image_ref import pinned

    image = str(app.get("image") or "")
    ref = pinned(image) if app.get("source_id") == "builtin" else image
    digest = ref.split("@", 1)[1] if "@" in ref else ""
    return digest if _DIGEST_RE.match(digest) else ""


def _key(digest: str, signer: dict[str, str]) -> str:
    return f"{digest}|{signer['identity']}|{signer['issuer']}"


def _kept(digest: str, signer: dict[str, str]) -> dict[str, Any] | None:
    with _LOCK:
        hit = _CACHE.get(_key(digest, signer))
    if not hit or (hit["state"] != "verified" and time.time() - hit["at"] > NEGATIVE_TTL_S):
        return None
    return {k: v for k, v in hit.items() if k != "at"}


def cached(app: dict[str, Any]) -> dict[str, Any] | None:
    """The last answer for this app's pinned digest and signer, if one is kept (no network)."""
    signer, digest = signer_of(app), digest_of(app)
    return _kept(digest, signer) if signer and digest else None


def _answer(state: str, digest: str = "", identity: str = "", reason: str = "") -> dict[str, Any]:
    signed = {"verified": True, "not_signed": False, "mismatch": False}.get(state)
    return {"state": state, "signed": signed, "digest": digest, "identity": identity, "reason": reason}


def _resolve_digest(app: dict[str, Any]) -> str:
    from backend.services.docker_updates import query_remote_registry_v2_manifest

    found = query_remote_registry_v2_manifest(str(app.get("image") or ""), timeout=TIMEOUT_S)
    return found if found and _DIGEST_RE.match(found) else ""


def _unreadable(app: dict[str, Any], digest: str, why: str) -> dict[str, Any]:
    """Signature parts were there but none could be read: nothing is known (not a mismatch), and the
    answer is not kept, so the next "Check the signature" asks again."""
    logger.info("[Catalog] The signature of %s could not be read: %s", app.get("id"), why)
    return _answer("unreadable", digest, reason=f"a signature part could not be read ({why})"[:300])


def check(app: dict[str, Any], client: httpx.Client | None = None) -> dict[str, Any]:
    """Whether the image this app installs is signed by the maker its catalog entry names. Never raises."""
    signer = signer_of(app)
    if not signer:
        return _answer("no_signer")
    if not available():
        return _answer("unavailable", reason="this system cannot check signatures (no sigstore library)")
    digest = digest_of(app) or _resolve_digest(app)
    if not digest:
        return _answer("unreachable", reason="the registry did not say which image the tag is")
    hit = _kept(digest, signer)
    if hit:
        return hit
    from backend.services.image_ref import split_ref

    registry, repo, _tag, _ = split_ref(str(app.get("image") or ""))
    own = client is None
    http = client or httpx.Client(timeout=TIMEOUT_S, follow_redirects=True)
    try:
        reg = Registry(http, registry, repo)
        skipped: list[str] = []
        bundles, legacy = sigstore_bundles(reg, digest, skipped), legacy_signatures(reg, digest, skipped)
        if not bundles and not legacy and skipped:
            return _unreadable(app, digest, "; ".join(skipped))
        if not bundles and not legacy:
            answer = _answer("not_signed", digest, reason="no signature was found for this image")
        else:
            state, said = _verify_all(http, bundles, legacy, digest, SignerPolicy(signer["identity"], signer["issuer"]))
            answer = _answer(state, digest, said if state == "verified" else "", "" if state == "verified" else said)
    except (httpx.HTTPError, OSError, Unreachable) as exc:
        logger.info("[Catalog] The signature of %s could not be checked: %s", app.get("id"), exc)
        return _answer("unreachable", digest, reason=f"the registry could not be reached ({exc})"[:300])
    except ValueError as exc:  # a broken answer from the registry: no signature that can be read
        return _unreadable(app, digest, str(exc))
    finally:
        if own:
            http.close()
    with _LOCK:
        _CACHE[_key(digest, signer)] = {**answer, "at": time.time()}
    return answer
