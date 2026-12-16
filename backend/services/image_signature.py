"""
Checks that an update image was signed by this project's CI before it is installed.

CI signs every image digest with cosign, keyless: the signature is a Sigstore bundle
(a DSSE envelope holding an in-toto statement about the digest) with a short-lived
certificate issued to the CI workflow and an entry in the public transparency log.
cosign stores it next to the image as an OCI referrer; GHCR has no referrers API, so
it sits under the fallback tag ``sha256-<digest>``.

An image passes when a bundle for it
- verifies against the Sigstore trust root (certificate chain, transparency log entry),
- was issued by GitHub Actions to .github/workflows/ci.yml of this repository, on main
  or a version tag (the same identity the release notes tell people to check), and
- names exactly this digest as its subject.

A machine Kiboto runs takes only releases: there the signature must be one made for a version
tag (`tags_only`), which waits for the owner's approval in CI, so a push to main alone cannot
sign what such machines install. KIBOTO_ACCEPT_MAIN_BUILDS=1 lets a test machine take main
builds too.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from dataclasses import dataclass

import httpx

from backend import legacy_names, product
from backend.config import logger

REPO = product.IMAGE_REPO
# images also go out under the name from before the rebrand, and were signed by the repository under
# its old name before it was renamed: both count until 2.2 (legacy_names)
REPOS = (product.IMAGE_REPO, legacy_names.OLD_IMAGE_REPO)
REGISTRY = "https://ghcr.io"
ISSUER = "https://token.actions.githubusercontent.com"
IDENTITY_RE = re.compile(
    r"^https://github\.com/(?:"
    + "|".join(re.escape(r) for r in (product.GITHUB_REPO, legacy_names.OLD_GITHUB_REPO))
    + r")/\.github/workflows/ci\.yml@refs/(heads/main|tags/v[0-9][^/\s]*)$"
)
_TAG_RE = re.compile(r"@refs/tags/v[0-9][^/\s]*$")
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_BUNDLE_PREFIX = "application/vnd.dev.sigstore.bundle"
_INDEX = "application/vnd.oci.image.index.v1+json"
_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
_EMPTY = "application/vnd.oci.empty.v1+json"
_MAX_BUNDLE_BYTES = 1 << 20
_MAX_REFERRERS = 16
_VERIFIER_TTL_S = 6 * 3600


class SignatureError(Exception):
    """The image has no valid signature from this project's CI."""


@dataclass
class SignatureResult:
    ok: bool
    reason: str
    identity: str = ""

    def as_dict(self) -> dict:
        return {"verified": self.ok, "reason": self.reason, "identity": self.identity}


# ---------------------------------------------------------------------------
# Download
# ---------------------------------------------------------------------------


def _token(client: httpx.Client, repo: str = REPO) -> str:
    r = client.get(f"{REGISTRY}/token", params={"scope": f"repository:{repo}:pull"})
    r.raise_for_status()
    token = r.json().get("token")
    if not token:
        raise SignatureError("the registry gave no pull token")
    return token


def _manifests_referring_to(client: httpx.Client, headers: dict, digest: str, repo: str = REPO) -> list[dict]:
    """Referrer manifests of a digest: the referrers API, else cosign's fallback tag."""
    r = client.get(f"{REGISTRY}/v2/{repo}/referrers/{digest}", headers={**headers, "Accept": _INDEX})
    if r.status_code == 200:
        found = r.json().get("manifests") or []
        if found:
            return found
    r = client.get(f"{REGISTRY}/v2/{repo}/manifests/{digest.replace(':', '-')}", headers={**headers, "Accept": _INDEX})
    if r.status_code == 404:
        return []
    r.raise_for_status()
    return r.json().get("manifests") or []


def fetch_bundles(digest: str, client: httpx.Client | None = None, repo: str | None = None) -> list[bytes]:
    """The Sigstore bundles stored for an image digest (each checked against its blob digest), from
    the image name given, else the first of REPOS that has any."""
    if repo is not None:
        return _fetch_bundles_in(digest, client, repo)
    last: Exception | None = None
    for name in REPOS:
        try:
            found = _fetch_bundles_in(digest, client, name)
        except (httpx.HTTPError, OSError, ValueError, KeyError, SignatureError) as exc:  # no package (yet), or private
            last = exc
            continue
        if found:
            return found
    if last is not None:
        raise last
    return []


def _fetch_bundles_in(digest: str, client: httpx.Client | None, repo: str) -> list[bytes]:
    own = client is None
    client = client or httpx.Client(timeout=15.0, follow_redirects=True)
    try:
        headers = {"Authorization": f"Bearer {_token(client, repo)}"}
        bundles = []
        for ref in _manifests_referring_to(client, headers, digest, repo)[:_MAX_REFERRERS]:
            # In cosign's fallback index the entry's type is often "empty"; the bundle type is in the manifest
            ref_type = str(ref.get("artifactType", ""))
            if ref_type and not ref_type.startswith(_BUNDLE_PREFIX) and ref_type != _EMPTY:
                continue
            ref_digest = str(ref.get("digest", ""))
            if not _DIGEST_RE.match(ref_digest):
                continue
            r = client.get(
                f"{REGISTRY}/v2/{repo}/manifests/{ref_digest}",
                headers={**headers, "Accept": ref.get("mediaType") or _MANIFEST},
            )
            r.raise_for_status()
            manifest = r.json()
            if (manifest.get("subject") or {}).get("digest") not in (None, digest):
                continue
            for layer in manifest.get("layers") or []:
                blob_digest = str(layer.get("digest", ""))
                if not str(layer.get("mediaType", "")).startswith(_BUNDLE_PREFIX) or not _DIGEST_RE.match(blob_digest):
                    continue
                if int(layer.get("size") or 0) > _MAX_BUNDLE_BYTES:
                    continue
                b = client.get(f"{REGISTRY}/v2/{repo}/blobs/{blob_digest}", headers=headers)
                b.raise_for_status()
                if "sha256:" + hashlib.sha256(b.content).hexdigest() != blob_digest:
                    raise SignatureError("a signature download was corrupted")
                bundles.append(b.content)
        return bundles
    finally:
        if own:
            client.close()


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


def _san_uris(cert) -> list[str]:
    from cryptography import x509

    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return []
    return san.get_values_for_type(x509.UniformResourceIdentifier)


class CiIdentity:
    """Sigstore policy: issued by GitHub Actions to this repository's CI workflow (main or a version
    tag; a version tag only with tags_only)."""

    def __init__(self, tags_only: bool = False):
        self.tags_only = tags_only

    def verify(self, cert) -> None:
        from sigstore.errors import VerificationError
        from sigstore.verify import policy

        policy.OIDCIssuerV2(ISSUER).verify(cert)
        uris = _san_uris(cert)
        ours = [u for u in uris if IDENTITY_RE.match(u)]
        if not ours:
            raise VerificationError(f"signed by {', '.join(uris) or 'an unknown identity'}, not this project's CI")
        if self.tags_only and not any(_TAG_RE.search(u) for u in ours):
            raise VerificationError("signed for the main branch, not for a release: this machine takes only releases")


_verifier_lock = threading.Lock()
_verifier_cache: dict = {"verifier": None, "at": 0.0}


def _verifier():
    """The Sigstore verifier, refreshed every few hours; the built-in trust root when offline."""
    from sigstore.verify import Verifier

    with _verifier_lock:
        if _verifier_cache["verifier"] is not None and time.time() - _verifier_cache["at"] < _VERIFIER_TTL_S:
            return _verifier_cache["verifier"]
        try:
            verifier = Verifier.production()
        except Exception as exc:
            logger.warning(f"[Update] Could not refresh the Sigstore trust root ({exc}); using the built-in copy.")
            verifier = Verifier.production(offline=True)
        _verifier_cache.update(verifier=verifier, at=time.time())
        return verifier


def san_uris(cert) -> list[str]:
    """The URIs a signing certificate names (the signer's identity), for other signature checks."""
    return _san_uris(cert)


def trust_verifier():
    """The Sigstore verifier (refreshed every few hours), for other signature checks."""
    return _verifier()


STATEMENT_TYPE = "https://in-toto.io/Statement/v1"
PREDICATE_TYPE = "https://sigstore.dev/cosign/sign/v1"


def verify_bundle(bundle_json: bytes, digest: str, verifier=None, tags_only: bool = False, policy=None) -> str:
    """Verifies one bundle for a digest. Returns the signer identity; raises on any problem.
    `policy` is the signer to require (a catalog app's maker); this project's CI when None."""
    from sigstore.models import Bundle

    bundle = Bundle.from_json(bundle_json)
    payload_type, payload = (verifier or _verifier()).verify_dsse(bundle, policy or CiIdentity(tags_only))
    if payload_type != "application/vnd.in-toto+json":
        raise SignatureError(f"unexpected signed content ({payload_type})")
    statement = json.loads(payload)
    # SEC-37: only the statement `cosign sign` makes; another signed claim about the same image
    # (an SBOM, a scan result) is not a signature of the image
    if statement.get("_type") != STATEMENT_TYPE or statement.get("predicateType") != PREDICATE_TYPE:
        raise SignatureError(f"unexpected signed statement ({statement.get('predicateType')})")
    want = digest.split(":", 1)[1]
    if not any((s.get("digest") or {}).get("sha256") == want for s in statement.get("subject") or []):
        raise SignatureError("the signature is for a different image")
    uris = _san_uris(bundle.signing_certificate)
    return uris[0] if uris else ""


def verify_image(digest: str, tags_only: bool = False, bundle_path: str = "") -> SignatureResult:
    """Whether CI signed this image digest (for a version tag, with tags_only). Never raises.
    When `bundle_path` points to a local Sigstore bundle file, verifies completely offline."""
    if not _DIGEST_RE.match(str(digest or "")):
        return SignatureResult(False, "no image digest to check")
    if bundle_path:
        try:
            with open(bundle_path, "rb") as f:
                bundles = [f.read()]
        except OSError as exc:
            return SignatureResult(False, f"could not read offline signature bundle ({exc})")
    else:
        try:
            bundles = fetch_bundles(digest)
        except Exception as exc:
            return SignatureResult(False, f"could not download the signature ({exc})")
    if not bundles:
        return SignatureResult(False, "the image has no signature")
    try:
        verifier = _verifier()
    except Exception as exc:
        return SignatureResult(False, f"could not load the Sigstore trust root ({exc})")
    problems = []
    for bundle_json in bundles:
        try:
            identity = verify_bundle(bundle_json, digest, verifier, tags_only)
            return SignatureResult(True, "signed by this project's CI", identity)
        except Exception as exc:
            problems.append(str(exc) or type(exc).__name__)
    return SignatureResult(False, "the signature did not verify: " + "; ".join(problems))


IMAGE_REPOS = ("ghcr.io/" + product.IMAGE_REPO, "ghcr.io/" + legacy_names.OLD_IMAGE_REPO)
_LOCAL_REF = re.compile(r"^[a-z0-9][a-z0-9./:_-]{0,255}(?:@sha256:[0-9a-f]{64})?$")


def local_digests(image: str) -> list[str]:
    """The registry digests of a local image that belong to Kiboto's repository."""
    from backend.services import docker_client

    st, img = docker_client.request("GET", f"/images/{image}/json")
    if st != 200 or not isinstance(img, dict):
        return []
    return [d.split("@", 1)[1] for d in img.get("RepoDigests") or [] if d.split("@", 1)[0] in IMAGE_REPOS]


def pinned_ref(image: str, digest: str) -> str:
    """`image` named by the digest that was checked (repo@sha256:…), so what is unpacked is the image
    that passed, not whatever carries the tag a moment later (A14); `image` itself when its
    repository is not Kiboto's."""
    name = image.split("@", 1)[0]
    head, _, last = name.rpartition("/")
    repo = f"{head}/{last.split(':', 1)[0]}" if head else last.split(":", 1)[0]
    return f"{repo}@{digest}" if repo in IMAGE_REPOS and digest.startswith("sha256:") else image


def must_be_an_image_name(image: str) -> None:
    """ValueError unless `image` is an image's name (a repository, a tag, a digest), nothing more."""
    if not _LOCAL_REF.match(image or "") or ".." in image:
        raise ValueError("Not updating: that is not an image name.")


def install_allowed(image: str) -> str:
    """The host door's own check before it installs an image (ADR 0006): a downloaded image from
    Kiboto's repository and, unless this machine's settings say otherwise (UPDATE_SIGNATURES),
    signed by its CI, for a release on a machine Kiboto runs. Returns the digest; ValueError says
    why not."""
    must_be_an_image_name(image)
    digests = local_digests(image)
    if not digests:
        raise ValueError("Not updating: the image is not a downloaded one from Kiboto's repository.")
    digest = image.split("@", 1)[1] if "@" in image else digests[0]
    if digest not in digests:
        raise ValueError("Not updating: the image is not from Kiboto's repository.")
    if signature_mode() in ("off", "warn"):
        return digest
    result = verify_image(digest, releases_only())
    if not result.ok:
        raise ValueError(f"Not updating: the image's signature could not be verified ({result.reason}).")
    return digest


def signature_mode() -> str:
    """How an update's signature is checked here: UPDATE_SIGNATURES, except on a machine that takes
    only releases. There a setting of "warn" or "off" would let one line in a settings file make the
    root service install any image of the repository, so it is not taken (a test machine says
    KIBOTO_ACCEPT_MAIN_BUILDS, and is then not such a machine)."""
    from backend import config

    return "enforce" if releases_only() else config.UPDATE_SIGNATURES


def releases_only() -> bool:
    """Whether this machine takes only images signed for a release: a machine Kiboto runs, unless
    KIBOTO_ACCEPT_MAIN_BUILDS is set (a test machine)."""
    from backend import config, runtime

    return runtime.managed_host() and not config.ACCEPT_MAIN_BUILDS


def main(argv: list[str]) -> int:
    """`python -m backend.services.image_signature [--tags-only] sha256:<digest>`: 0 when this
    project's CI signed it (for a release, with --tags-only), 1 when not, saying why."""
    tags_only = "--tags-only" in argv
    argv = [a for a in argv if a != "--tags-only"]
    if len(argv) != 2:
        print("usage: python -m backend.services.image_signature [--tags-only] sha256:<digest>")
        return 2
    result = verify_image(argv[1], tags_only)
    print(result.reason + (f" ({result.identity})" if result.identity else ""))
    return 0 if result.ok else 1


if __name__ == "__main__":
    import sys

    raise SystemExit(main(sys.argv))
