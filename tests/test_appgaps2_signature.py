"""P2-4: the "Signed image" badge stands on a real check. The image digest the install pulls is looked
up in its registry (a Sigstore bundle referrer, or cosign's `sha256-<hex>.sig` tag), verified with the
sigstore library against the signer the catalog names, and the answer is said as found: verified,
not signed, does not match, could not be reached, or "this system can't check". Registries and the
transparency log are fakes here (httpx.MockTransport); nothing reaches the internet."""

import base64
import datetime
import hashlib
import json

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from backend.services import catalog_signature as cs
from backend.services import catalog_trust, image_signature

DIGEST = "sha256:" + "ab" * 32
OTHER = "sha256:" + "cd" * 32
HEX = DIGEST.split(":", 1)[1]
ISSUER = "https://token.actions.githubusercontent.com"
IDENTITY = r"^https://github\.com/maker/app/\.github/workflows/release\.yml@refs/tags/v[0-9][0-9A-Za-z.-]*$"
SIGNER = {"identity": IDENTITY, "issuer": ISSUER}
APP = {"id": "app", "image": f"ghcr.io/maker/app:1@{DIGEST}", "source_id": "src", "signer": SIGNER}
PAYLOAD = json.dumps(
    {"critical": {"identity": {"docker-reference": "ghcr.io/maker/app"}, "image": {"docker-manifest-digest": DIGEST}}}
).encode()
PAYLOAD_DIGEST = "sha256:" + hashlib.sha256(PAYLOAD).hexdigest()
BUNDLE = b'{"mediaType": "application/vnd.dev.sigstore.bundle.v0.3+json"}'
BUNDLE_DIGEST = "sha256:" + hashlib.sha256(BUNDLE).hexdigest()
REAL_AVAILABLE = cs.available


class Registry:
    """A registry that wants a bearer token, with whatever signatures a test gives it."""

    def __init__(self, sig_layers=None, referrers=None, rekor=None):
        self.sig_layers, self.referrers, self.rekor = sig_layers, referrers, rekor
        self.asked: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url, path = str(request.url), request.url.path
        self.asked.append(path)
        if url.startswith("https://ghcr.io/token"):
            assert request.url.params["scope"] == "repository:maker/app:pull"
            return httpx.Response(200, json={"token": "t0k"})
        if path.startswith("/api/v1/log/entries"):
            return httpx.Response(200, json=self.rekor or {})
        if request.headers.get("Authorization") != "Bearer t0k":
            return httpx.Response(
                401, headers={"WWW-Authenticate": 'Bearer realm="https://ghcr.io/token",service="ghcr.io"'}
            )
        if path == f"/v2/maker/app/referrers/{DIGEST}":
            return httpx.Response(200, json={"manifests": self.referrers or []})
        if path == f"/v2/maker/app/manifests/sha256-{HEX}":
            return httpx.Response(404)
        if path == f"/v2/maker/app/manifests/sha256-{HEX}.sig":
            if self.sig_layers is None:
                return httpx.Response(404)
            return httpx.Response(200, json={"layers": self.sig_layers})
        if path == "/v2/maker/app/manifests/sha256:" + "ee" * 32:
            layer = {"mediaType": "application/vnd.dev.sigstore.bundle.v0.3+json", "digest": BUNDLE_DIGEST, "size": 9}
            return httpx.Response(200, json={"subject": {"digest": DIGEST}, "layers": [layer]})
        if path == f"/v2/maker/app/blobs/{PAYLOAD_DIGEST}":
            return httpx.Response(200, content=PAYLOAD)
        if path == f"/v2/maker/app/blobs/{BUNDLE_DIGEST}":
            return httpx.Response(200, content=BUNDLE)
        return httpx.Response(404)


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


SIG_LAYER = {
    "mediaType": "application/vnd.dev.cosign.simplesigning.v1+json",
    "digest": PAYLOAD_DIGEST,
    "size": len(PAYLOAD),
    "annotations": {
        "dev.cosignproject.cosign/signature": base64.b64encode(b"sig").decode(),
        "dev.sigstore.cosign/certificate": "-----BEGIN CERTIFICATE-----\n...",
        "dev.sigstore.cosign/bundle": json.dumps({"SignedEntryTimestamp": "x", "Payload": {"logIndex": 4242}}),
    },
}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(cs, "available", lambda: True)
    monkeypatch.setattr(image_signature, "_verifier", lambda: "VERIFIER")  # trust_verifier() asks it
    monkeypatch.setattr(cs, "_resolve_digest", lambda app: pytest.fail("no tag lookup when the digest is known"))


def test_only_an_anchored_signer_with_an_https_issuer_counts():
    assert cs.signer_of(APP) == SIGNER
    assert cs.signer_of({"signer": {"identity": "maker/app", "issuer": ISSUER}}) is None  # would match anything
    assert cs.signer_of({"signer": {"identity": IDENTITY, "issuer": "http://x"}}) is None
    assert cs.signer_of({"signer": {"identity": "^(unclosed$", "issuer": ISSUER}}) is None
    assert cs.signer_of({"signer": "yes"}) is None and cs.signer_of(None) is None


def test_no_signer_and_no_library_are_said_never_guessed(monkeypatch):
    assert cs.check({"id": "x", "image": "x:1"}) == {
        "state": "no_signer",
        "signed": None,
        "digest": "",
        "identity": "",
        "reason": "",
    }
    monkeypatch.setattr(cs, "available", lambda: False)
    res = cs.check(APP)
    assert res["state"] == "unavailable" and res["signed"] is None


def test_the_library_is_found_when_installed():
    assert REAL_AVAILABLE() is True  # sigstore is in requirements.txt (the image has it)


def test_an_image_without_a_signature_is_not_signed_and_the_answer_is_kept(monkeypatch):
    reg = Registry()
    res = cs.check(APP, _client(reg))
    assert (res["state"], res["signed"], res["digest"]) == ("not_signed", False, DIGEST)
    assert f"/v2/maker/app/manifests/sha256-{HEX}.sig" in reg.asked
    again = Registry()
    assert cs.check(APP, _client(again)) == res and again.asked == []  # kept per digest and signer


def test_a_cosign_signature_that_verifies_gives_the_badge_for_that_digest_only(monkeypatch):
    seen = {}

    def verify(sig, digest, policy, entry, verifier):
        seen.update(sig=sig, digest=digest, policy=policy, entry=entry, verifier=verifier)
        return "https://github.com/maker/app/.github/workflows/release.yml@refs/tags/v1.0.0"

    monkeypatch.setattr(cs, "verify_legacy", verify)
    reg = Registry(sig_layers=[SIG_LAYER], rekor={"uuid1": {"logIndex": 4242}})
    res = cs.check(APP, _client(reg))
    assert res["state"] == "verified" and res["signed"] is True and res["identity"].endswith("@refs/tags/v1.0.0")
    assert seen["sig"]["payload"] == PAYLOAD and seen["sig"]["log_index"] == 4242
    assert seen["entry"] == {"uuid1": {"logIndex": 4242}} and seen["verifier"] == "VERIFIER"
    assert seen["policy"].issuer == ISSUER and seen["digest"] == DIGEST
    # the catalog shows it, from what was kept, without asking anyone
    trust = catalog_trust.trust_of(APP)
    assert (trust["signed"], trust["signature"], trust["signer"]) == (True, "verified", True)
    assert trust["signature_digest"] == DIGEST  # the install dialog names the image that was checked
    other = catalog_trust.trust_of({**APP, "image": f"ghcr.io/maker/app:2@{OTHER}"})
    assert other["signed"] is None and other["signature"] is None and other["signature_digest"] is None


def test_a_signature_that_does_not_verify_is_a_mismatch(monkeypatch):
    def verify(*_a, **_kw):
        raise image_signature.SignatureError("signed by https://github.com/evil/x, not by this app's maker")

    monkeypatch.setattr(cs, "verify_legacy", verify)
    res = cs.check(APP, _client(Registry(sig_layers=[SIG_LAYER], rekor={"u": {}})))
    assert res["state"] == "mismatch" and res["signed"] is False and "evil" in res["reason"]
    assert catalog_trust.trust_of(APP)["signature"] == "mismatch"


def test_a_key_signed_or_unlogged_signature_is_no_keyless_match(monkeypatch):
    keyed = {**SIG_LAYER, "annotations": {"dev.cosignproject.cosign/signature": "c2ln"}}
    assert cs.check(APP, _client(Registry(sig_layers=[keyed])))["state"] == "not_signed"
    cs._CACHE.clear()
    unlogged = {**SIG_LAYER, "annotations": {**SIG_LAYER["annotations"], "dev.sigstore.cosign/bundle": "{}"}}
    res = cs.check(APP, _client(Registry(sig_layers=[unlogged])))
    assert res["state"] == "mismatch" and "no transparency log entry" in res["reason"]


def test_a_sigstore_bundle_referrer_is_verified_against_the_catalogs_signer(monkeypatch):
    got = {}

    def verify_bundle(bundle, digest, verifier=None, tags_only=False, policy=None, **_kw):
        got.update(bundle=bundle, digest=digest, policy=policy)
        return "https://github.com/maker/app/.github/workflows/release.yml@refs/tags/v2"

    monkeypatch.setattr(image_signature, "verify_bundle", verify_bundle)
    ref = {"artifactType": "application/vnd.dev.sigstore.bundle.v0.3+json", "digest": "sha256:" + "ee" * 32}
    res = cs.check(APP, _client(Registry(referrers=[ref])))
    assert res["state"] == "verified" and got["bundle"] == BUNDLE and got["digest"] == DIGEST
    assert isinstance(got["policy"], cs.SignerPolicy)


def test_a_registry_that_cannot_be_reached_says_so_and_is_asked_again(monkeypatch):
    def down(_req):
        raise httpx.ConnectError("no route to host")

    res = cs.check(APP, _client(down))
    assert res["state"] == "unreachable" and res["signed"] is None and "no route to host" in res["reason"]
    assert cs._CACHE == {}


def test_a_transparency_log_that_cannot_be_reached_says_so(monkeypatch):
    reg = Registry(sig_layers=[SIG_LAYER])
    real = reg.__call__

    def handler(request):
        if request.url.path.startswith("/api/v1/log/entries"):
            raise httpx.ConnectError("rekor down")
        return real(request)

    res = cs.check(APP, _client(handler))
    assert res["state"] == "unreachable" and "transparency log" in res["reason"]


def test_a_tag_without_a_digest_is_looked_up_first(monkeypatch):
    monkeypatch.setattr(cs, "_resolve_digest", lambda app: "")
    tagged = {**APP, "image": "ghcr.io/maker/app:1"}
    assert cs.check(tagged)["state"] == "unreachable"
    monkeypatch.setattr(cs, "_resolve_digest", lambda app: DIGEST)
    assert cs.check(tagged, _client(Registry()))["digest"] == DIGEST


def test_a_curated_app_is_checked_at_the_digest_this_version_pins(monkeypatch):
    monkeypatch.setattr("backend.services.image_ref.pinned", lambda image: f"{image}@{OTHER}")
    assert cs.digest_of({"image": "ghcr.io/maker/app:1", "source_id": "builtin"}) == OTHER
    assert cs.digest_of({"image": "ghcr.io/maker/app:1", "source_id": "src"}) == ""
    assert cs.digest_of({"image": "x@sha256:short", "source_id": "src"}) == ""


def test_the_signed_payload_must_name_this_digest_before_any_crypto():
    with pytest.raises(image_signature.SignatureError, match="different image"):
        cs.verify_legacy({"payload": PAYLOAD, "signature": "", "certificate": ""}, OTHER, None, {}, None)


def test_a_docker_hub_image_asks_docker_hubs_registry():
    reg = cs.Registry(_client(lambda r: httpx.Response(404)), "docker.io", "library/x")
    assert reg.base == "https://registry-1.docker.io"
    with pytest.raises(cs.Unreachable):
        reg._token('Basic realm="x"')
    with pytest.raises(cs.Unreachable):
        reg._token('Bearer realm="http://plain/token"')
    with pytest.raises(ValueError):
        reg.blob("sha256:" + "0" * 64, size=cs._MAX_BLOB + 1)


def _cert(uri: str, issuer: str, v2: bool = True):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "sigstore")])
    oid = x509.ObjectIdentifier("1.3.6.1.4.1.57264.1.8" if v2 else "1.3.6.1.4.1.57264.1.1")
    raw = issuer.encode()
    value = bytes([0x0C, len(raw)]) + raw if v2 else raw  # v2: a DER UTF8String; v1: the bytes
    now = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)
    return (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(minutes=10))
        .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(uri)]), critical=False)
        .add_extension(x509.UnrecognizedExtension(oid, value), critical=False)
        .sign(key, hashes.SHA256())
    )


def test_the_signer_policy_wants_the_issuer_and_an_identity_matching_the_whole_pattern():
    from sigstore.errors import VerificationError

    policy = cs.SignerPolicy(IDENTITY, ISSUER)
    good = "https://github.com/maker/app/.github/workflows/release.yml@refs/tags/v1.2.3"
    policy.verify(_cert(good, ISSUER))
    policy.verify(_cert(good, ISSUER, v2=False))  # a certificate from before the v2 field
    with pytest.raises(VerificationError, match="not by this app's maker"):
        policy.verify(_cert("https://github.com/maker/app/.github/workflows/release.yml@refs/heads/main", ISSUER))
    with pytest.raises(VerificationError):
        policy.verify(_cert(good, "https://accounts.example.com"))


def test_the_route_checks_one_catalog_app(client, auth_headers, monkeypatch):
    from backend.services import app_catalog

    monkeypatch.setattr(app_catalog, "get_catalog_app", lambda app_id: APP if app_id == "app" else None)
    monkeypatch.setattr(cs, "check", lambda app, client=None: {"state": "verified", "signed": True, "app": app["id"]})
    r = client.post("/api/docker/catalog/app/signature", headers=auth_headers)
    assert r.status_code == 200 and r.json() == {"state": "verified", "signed": True, "app": "app"}
    assert client.post("/api/docker/catalog/nope/signature", headers=auth_headers).status_code == 404


def test_the_curated_signers_are_well_formed():
    from backend.services.catalog_templates import CURATED_APP_CATALOG

    signed = {a["id"]: a for a in CURATED_APP_CATALOG if a.get("signer")}
    assert set(signed) == {"homeassistant", "seerr"}
    for app in signed.values():
        assert cs.signer_of(app) is not None, app["id"]
    ha = cs.signer_of(signed["homeassistant"]) or {}
    import re

    rx = re.compile(ha["identity"])
    assert rx.fullmatch("https://github.com/home-assistant/core/.github/workflows/builder.yml@refs/tags/2026.12.0")
    assert not rx.fullmatch("https://github.com/home-assistant/core/.github/workflows/builder.yml@refs/heads/dev")


def test_a_cosign_signature_becomes_a_sigstore_bundle_with_its_log_entry(monkeypatch):
    from cryptography.hazmat.primitives.serialization import Encoding
    from sigstore import models

    good = "https://github.com/maker/app/.github/workflows/release.yml@refs/tags/v1.2.3"
    pem = _cert(good, ISSUER).public_bytes(Encoding.PEM).decode()
    made = {}
    monkeypatch.setattr(models.TransparencyLogEntry, "_from_v1_response", classmethod(lambda cls, d: ("ENTRY", d)))
    monkeypatch.setattr(
        models.Bundle, "from_parts", classmethod(lambda cls, cert, sig, entry: made.update(sig=sig, entry=entry) or "B")
    )

    class Verifier:
        def verify_artifact(self, payload, bundle, policy):
            made.update(payload=payload, bundle=bundle, policy=policy)

    sig = {"payload": PAYLOAD, "signature": base64.b64encode(b"sig").decode(), "certificate": pem}
    policy = cs.SignerPolicy(IDENTITY, ISSUER)
    assert cs.verify_legacy(sig, DIGEST, policy, {"u": {}}, Verifier()) == good
    assert made == {"sig": b"sig", "entry": ("ENTRY", {"u": {}}), "payload": PAYLOAD, "bundle": "B", "policy": policy}


BIG = "sha256:" + "f0" * 32  # an attestation layer over the part cap: never downloaded


class AttestedRegistry(Registry):
    """A digest with two referrers: a provenance attestation too large to read, and the real bundle."""

    def __init__(self, with_bundle=True, broken=False):
        super().__init__()
        self.with_bundle, self.broken = with_bundle, broken

    def __call__(self, request):
        path = request.url.path
        if request.headers.get("Authorization") == "Bearer t0k":
            if path == f"/v2/maker/app/referrers/{DIGEST}":
                refs = [
                    {"artifactType": "application/vnd.dev.sigstore.bundle.v0.3+json", "digest": "sha256:" + "dd" * 32}
                ]
                if self.with_bundle:
                    refs.append(
                        {
                            "artifactType": "application/vnd.dev.sigstore.bundle.v0.3+json",
                            "digest": "sha256:" + "ee" * 32,
                        }
                    )
                self.asked.append(path)
                return httpx.Response(200, json={"manifests": refs})
            if path == "/v2/maker/app/manifests/sha256:" + "dd" * 32:
                self.asked.append(path)
                layer = {
                    "mediaType": "application/vnd.dev.sigstore.bundle.v0.3+json",
                    "digest": BIG,
                    "size": cs._MAX_BLOB + 1,
                }
                if self.broken:
                    layer = {**layer, "digest": BUNDLE_DIGEST, "size": 9}
                return httpx.Response(200, json={"subject": {"digest": DIGEST}, "layers": [layer]})
            if path == f"/v2/maker/app/blobs/{BIG}":
                pytest.fail("a part over the cap is never downloaded")
            if self.broken and path == f"/v2/maker/app/blobs/{BUNDLE_DIGEST}":
                self.asked.append(path)
                return httpx.Response(200, content=b"not what the digest names")
        return super().__call__(request)


def test_a_part_too_large_to_read_is_skipped_and_the_real_bundle_still_verifies(monkeypatch):
    monkeypatch.setattr(
        image_signature, "verify_bundle", lambda bundle, digest, verifier=None, policy=None, **_kw: "signer@v3"
    )
    res = cs.check(APP, _client(AttestedRegistry()))
    assert (res["state"], res["signed"], res["identity"]) == ("verified", True, "signer@v3")


def test_parts_that_cannot_be_read_are_unreadable_never_a_mismatch_and_not_kept(monkeypatch):
    res = cs.check(APP, _client(AttestedRegistry(with_bundle=False)))
    assert (res["state"], res["signed"], res["digest"]) == ("unreadable", None, DIGEST)
    assert "too large" in res["reason"]
    assert cs._CACHE == {}  # asked again next time
    assert catalog_trust.trust_of(APP)["signature"] is None
    broken = cs.check(APP, _client(AttestedRegistry(with_bundle=False, broken=True)))
    assert broken["state"] == "unreadable" and "corrupted" in broken["reason"]


def test_a_cosign_payload_that_cannot_be_read_is_skipped(monkeypatch):
    big = {**SIG_LAYER, "digest": BIG, "size": cs._MAX_BLOB + 1}
    res = cs.check(APP, _client(Registry(sig_layers=[big])))
    assert res["state"] == "unreadable" and res["signed"] is None


def test_a_broken_registry_answer_is_unreadable_not_a_mismatch(monkeypatch):
    def handler(request):
        if request.url.path == f"/v2/maker/app/referrers/{DIGEST}":
            return httpx.Response(200, content=b"{not json")
        return Registry()(request)

    res = cs.check(APP, _client(handler))
    assert res["state"] == "unreadable" and res["signed"] is None
