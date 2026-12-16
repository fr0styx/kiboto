"""Kiboto as a signed native bundle (ADR 0027 option 3).

A release carries, beside its container image, `kiboto-<tag>-native-amd64.tar.zst`: exactly the
files a machine of its own takes out of the image (backend, static, app.py, requirements.lock,
packaging, the build values and the Python packages), packed once in CI from the same build
(scripts/native_bundle.sh). It is about a quarter of the image's download and is not unpacked into
Docker first.

The release's SHA256SUMS lists the bundle, and SHA256SUMS is signed keyless by Kiboto's CI
(SHA256SUMS.sigstore.json, `cosign sign-blob`). A bundle is taken only when that signature verifies
against the Sigstore trust root and was made by .github/workflows/ci.yml of this repository for
exactly the release's own version tag (image_signature.IDENTITY_RE, then the tag itself), and the
downloaded file has the signed checksum. Both are checked before anything of it is unpacked. There is
no setting that skips this: without a bundle that passes, the image is installed as before."""

from __future__ import annotations

import contextlib
import hashlib
import os
import platform
import re
import shutil
import tarfile
from dataclasses import dataclass
from typing import Any

import httpx

from backend import product

ARCH = "amd64"  # Kiboto OS runs on 64-bit PCs; an arm64 machine takes the image
RELEASES = f"https://github.com/{product.GITHUB_REPO}/releases/download"
SUMS = "SHA256SUMS"
SIGNATURE = "SHA256SUMS.sigstore.json"
ABOUT = "native.env"  # in the bundle: PYTHON=<the version its Python packages are for>, IMAGE=<its image>
DOWNLOADS = "downloads"  # under /opt/kiboto: root's, and gone once the version is made ready
MAX_SUMS_BYTES = 64 * 1024
MAX_SIGNATURE_BYTES = 1 << 20
MAX_BUNDLE_BYTES = 2 * 10**9
_VERSION = re.compile(r"^v?([0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4})$")
_SUM_LINE = re.compile(r"^([0-9a-f]{64}) [ *]([^\s/]+)$")


class Refused(ValueError):
    """The bundle is not taken, and nothing of it was unpacked."""


@dataclass(frozen=True)
class Published:
    """A release's bundle for this machine, its checksum read from the release's signed list."""

    tag: str
    name: str
    sha256: str
    identity: str = ""  # who signed the list: Kiboto's CI, for this tag

    @property
    def url(self) -> str:
        return f"{RELEASES}/{self.tag}/{self.name}"


@dataclass(frozen=True)
class Fetched:
    """A downloaded bundle whose checksum matched the signed one."""

    path: str
    sha256: str
    tag: str

    @property
    def version(self) -> tuple[int, ...]:
        return tuple(int(n) for n in self.tag.lstrip("v").split("."))


def tag_of(version: str) -> str:
    """The release tag of a version (2.1.5 or v2.1.5 -> v2.1.5); "" for anything else (main, edge)."""
    m = _VERSION.match(str(version or "").strip())
    return f"v{m.group(1)}" if m else ""


def name_for(tag: str) -> str:
    return f"kiboto-{tag}-native-{ARCH}.tar.zst"


def fits_this_machine() -> bool:
    """A 64-bit PC with zstd to unpack it (Kiboto's install brings zstd; one installed before that
    gets it with its next update, which still takes the image)."""
    return platform.machine().lower() in ("x86_64", "amd64") and shutil.which("zstd") is not None


class ReleaseSigner:
    """Sigstore policy: issued by GitHub Actions to this repository's CI workflow, for exactly this
    release's tag (a signature made for main, or for another version, does not count)."""

    def __init__(self, tag: str) -> None:
        self.tag = tag
        self.identity = ""

    def verify(self, cert: Any) -> None:
        from sigstore.errors import VerificationError
        from sigstore.verify import policy

        from backend.services import image_signature

        policy.OIDCIssuerV2(image_signature.ISSUER).verify(cert)
        uris = image_signature.san_uris(cert)
        ours = [u for u in uris if image_signature.IDENTITY_RE.match(u) and u.endswith(f"@refs/tags/{self.tag}")]
        if not ours:
            said = ", ".join(uris) or "an unknown identity"
            raise VerificationError(f"signed by {said}, not by Kiboto's build service for {self.tag}")
        self.identity = ours[0]


def _fails() -> tuple[type[Exception], ...]:
    """What a signature that does not verify raises: sigstore's errors, a broken bundle."""
    from sigstore.errors import Error as SigstoreError

    return (SigstoreError, ValueError, KeyError, TypeError)


def verify_sums(sums: bytes, signature: bytes, tag: str, verifier: Any = None) -> str:
    """Checks the release's checksum list against its Sigstore signature. Returns the signer's
    identity; Refused when it is not Kiboto's CI for this very tag, or does not verify."""
    from sigstore.models import Bundle

    from backend.services import image_signature

    signer = ReleaseSigner(tag)
    try:
        bundle = Bundle.from_json(signature)
        (verifier or image_signature.trust_verifier()).verify_artifact(input_=sums, bundle=bundle, policy=signer)
    except _fails() as e:
        raise Refused(
            f"the checksums of {tag} are not signed by Kiboto's build service for that release ({e})"
        ) from None
    return signer.identity


def checksums(text: bytes) -> dict[str, str]:
    """SHA256SUMS as `sha256sum` writes it: {file name: checksum}. Lines of any other form are left out."""
    out: dict[str, str] = {}
    for line in text.decode("utf-8", "replace").splitlines():
        m = _SUM_LINE.match(line.strip())
        if m:
            out[m.group(2)] = m.group(1)
    return out


def _small(client: httpx.Client, url: str, limit: int) -> bytes | None:
    """A small file of a release; None when the release does not have it."""
    with client.stream("GET", url) as r:
        if r.status_code == 404:
            return None
        r.raise_for_status()
        body = b""
        for chunk in r.iter_bytes():
            body += chunk
            if len(body) > limit:
                raise Refused(f"{url.rsplit('/', 1)[-1]} is larger than such a file can be")
        return body


def published(version: str, client: httpx.Client | None = None, verifier: Any = None) -> Published | None:
    """The native bundle of a release for this machine, with its signed checksum. None when there
    is none to take: not a release version, not a machine it is for, a release that does not exist
    or is from before the bundle. Refused when the release lists one but its checksums are not signed
    as they must be; httpx.HTTPError when GitHub could not be asked."""
    tag = tag_of(version)
    if not tag or not fits_this_machine():
        return None
    own = client is None
    client = client or httpx.Client(timeout=30.0, follow_redirects=True)
    try:
        sums = _small(client, f"{RELEASES}/{tag}/{SUMS}", MAX_SUMS_BYTES)
        if sums is None:
            return None
        name = name_for(tag)
        sha = checksums(sums).get(name)
        if not sha:
            return None
        signature = _small(client, f"{RELEASES}/{tag}/{SIGNATURE}", MAX_SIGNATURE_BYTES)
        if signature is None:
            raise Refused(f"{tag} lists a native bundle, but its checksums carry no signature")
        identity = verify_sums(sums, signature, tag, verifier)
        return Published(tag, name, sha, identity)
    finally:
        if own:
            client.close()


def _sha256_of(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def forget(path: str) -> None:
    with contextlib.suppress(FileNotFoundError):
        os.remove(path)
    with contextlib.suppress(FileNotFoundError):
        os.remove(path + ".tar")


def fetch(found: Published, folder: str, client: httpx.Client | None = None) -> Fetched:
    """Downloads the bundle into `folder` (root's own), checking its size as it comes and its
    checksum against the signed one at the end. Refused, with nothing left behind, when either
    does not hold or the download fails."""
    os.makedirs(folder, mode=0o700, exist_ok=True)
    path = os.path.join(folder, found.name)
    forget(path)  # one left by a try that was cut short
    own = client is None
    client = client or httpx.Client(timeout=60.0, follow_redirects=True)
    digest = hashlib.sha256()
    size = 0
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as f, client.stream("GET", found.url) as r:
            r.raise_for_status()
            for chunk in r.iter_bytes(1 << 20):
                size += len(chunk)
                if size > MAX_BUNDLE_BYTES:
                    raise Refused(f"the native bundle of {found.tag} is larger than a bundle can be")
                digest.update(chunk)
                f.write(chunk)
        if digest.hexdigest() != found.sha256:
            raise Refused(f"the native bundle of {found.tag} does not have the checksum its release signed")
    except Refused:
        forget(path)
        raise
    except (httpx.HTTPError, OSError) as e:
        forget(path)
        raise Refused(f"the native bundle of {found.tag} could not be downloaded ({e})") from None
    finally:
        if own:
            client.close()
    return Fetched(path, found.sha256, found.tag)


def unpack(bundle: Fetched, dest: str, run: Any) -> None:
    """Unpacks a fetched bundle into `dest`: its checksum once more first (nothing is unpacked from a
    file that is not the one checked), then zstd, then tar with only plain files and folders inside
    `dest` (no links out of it, no devices, no owners of the archive's)."""
    if _sha256_of(bundle.path) != bundle.sha256:
        raise Refused("the native bundle changed after its checksum was checked")
    plain = bundle.path + ".tar"
    try:
        code, said = run(["zstd", "-d", "-q", "-f", "-o", plain, "--", bundle.path], timeout=900)
        if code != 0:
            raise Refused(f"the native bundle could not be unpacked ({said})")
        os.makedirs(dest, exist_ok=True)
        with tarfile.open(plain) as tar:
            tar.extractall(dest, filter="data")
    except (tarfile.TarError, OSError) as e:
        raise Refused(f"the native bundle could not be unpacked ({e})") from None
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.remove(plain)


def about(dest: str) -> dict[str, str]:
    """What the unpacked bundle says of itself (native.env), and the file gone from `dest`."""
    path = os.path.join(dest, ABOUT)
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read(4096)
    except OSError:
        return {}
    os.remove(path)
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
