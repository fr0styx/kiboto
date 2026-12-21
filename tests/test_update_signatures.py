"""In-app updates install only images signed by this project's CI."""

import base64
import hashlib
import json
import os

import httpx
import pytest

from backend import legacy_names
from backend.services import image_signature as sig

pytestmark = pytest.mark.real_signatures

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "sigstore", "ci-bundle-d80d74eb.json")
DIGEST = "sha256:d80d74eb26ec2afb153a73cf649fb3a29408db6b6dd183b0e8782558468619dc"
OTHER = "sha256:" + "0" * 64


def _bundle() -> bytes:
    with open(FIXTURE, "rb") as f:
        return f.read()


@pytest.fixture(scope="module")
def verifier(tmp_path_factory):
    """sigstore's own trust root, read from a cache folder of this test module's own: test workers that
    share the home cache read it while another was writing it (an empty file, seen on CI)."""
    from sigstore.verify import Verifier

    home = tmp_path_factory.mktemp("sigstore")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("XDG_CACHE_HOME", str(home / "cache"))
        mp.setenv("XDG_DATA_HOME", str(home / "data"))
        return Verifier.production(offline=True)  # the trust root shipped with sigstore; no network


def test_a_real_ci_signature_verifies(verifier):
    identity = sig.verify_bundle(_bundle(), DIGEST, verifier)
    # a real bundle CI made before the repository was renamed: it names the old identity
    assert identity == f"https://github.com/{legacy_names.OLD_GITHUB_REPO}/.github/workflows/ci.yml@refs/heads/main"


def test_the_signature_must_name_this_digest(verifier):
    with pytest.raises(sig.SignatureError, match="different image"):
        sig.verify_bundle(_bundle(), OTHER, verifier)


def test_a_changed_statement_fails(verifier):
    bundle = json.loads(_bundle())
    env = bundle["dsseEnvelope"]
    statement = json.loads(base64.b64decode(env["payload"]))
    statement["subject"][0]["digest"]["sha256"] = OTHER.split(":")[1]
    env["payload"] = base64.b64encode(json.dumps(statement).encode()).decode()
    with pytest.raises(Exception):  # noqa: B017 - sigstore raises its own VerificationError
        sig.verify_bundle(json.dumps(bundle).encode(), OTHER, verifier)


@pytest.mark.parametrize(
    "uri, ok",
    [
        ("https://github.com/fr0styx/kiboto/.github/workflows/ci.yml@refs/heads/main", True),
        ("https://github.com/fr0styx/kiboto/.github/workflows/ci.yml@refs/tags/v1.9.4", True),
        ("https://github.com/fr0styx/kiboto/.github/workflows/ci.yml@refs/heads/feature", False),
        ("https://github.com/fr0styx/kiboto/.github/workflows/promote.yml@refs/heads/main", False),
        ("https://github.com/someone/kiboto/.github/workflows/ci.yml@refs/heads/main", False),
        ("https://github.com/fr0styx/kiboto/.github/workflows/ci.yml@refs/heads/main/x", False),
    ],
)
def test_only_this_projects_ci_on_main_or_a_version_tag(uri, ok):
    assert bool(sig.IDENTITY_RE.match(uri)) is ok


def _registry(bundle: bytes, *, referrers_api=False, corrupt=False, subject=DIGEST, extra=None):
    blob_digest = "sha256:" + hashlib.sha256(bundle).hexdigest()
    ref = {
        "mediaType": "application/vnd.oci.image.manifest.v1+json",
        "digest": "sha256:" + "a" * 64,
        # what cosign writes into GHCR's fallback index (the bundle type is only in the manifest)
        "artifactType": "application/vnd.oci.empty.v1+json",
    }
    others = extra or []
    manifest = {
        "artifactType": "application/vnd.dev.sigstore.bundle.v0.3+json",
        "layers": [
            {"mediaType": "application/vnd.dev.sigstore.bundle.v0.3+json", "digest": blob_digest, "size": len(bundle)}
        ],
        "subject": {"digest": subject},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/token":
            return httpx.Response(200, json={"token": "t"})
        if "/referrers/" in path:
            return httpx.Response(200, json={"manifests": others + [ref]}) if referrers_api else httpx.Response(404)
        if path.endswith("/manifests/" + DIGEST.replace(":", "-")):
            return httpx.Response(200, json={"manifests": others + [ref]})
        if path.endswith("/manifests/" + ref["digest"]):
            return httpx.Response(200, json=manifest)
        if path.endswith("/blobs/" + blob_digest):
            return httpx.Response(200, content=bundle + (b" " if corrupt else b""))
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("referrers_api", [False, True])
def test_bundles_are_found_through_either_referrers_lookup(referrers_api):
    assert sig.fetch_bundles(DIGEST, _registry(_bundle(), referrers_api=referrers_api)) == [_bundle()]


def test_other_referrers_such_as_sboms_are_skipped():
    sbom = {
        "mediaType": "application/vnd.oci.image.manifest.v1+json",
        "digest": "sha256:" + "b" * 64,
        "artifactType": "application/spdx+json",
    }
    assert sig.fetch_bundles(DIGEST, _registry(_bundle(), extra=[sbom])) == [_bundle()]


@pytest.mark.real_network
def test_live_registry_signature():
    """Against GHCR: a published build verifies (skipped without network)."""
    try:
        httpx.get("https://ghcr.io/token", timeout=5)
    except httpx.HTTPError:
        pytest.skip("no network")
    result = sig.verify_image(DIGEST)
    if result.reason.startswith(("could not download", "could not load")):
        pytest.skip(result.reason)  # the registry or Sigstore is unreachable; not this code
    assert result.ok, result.reason


def test_a_corrupted_download_is_rejected():
    with pytest.raises(sig.SignatureError, match="corrupted"):
        sig.fetch_bundles(DIGEST, _registry(_bundle(), corrupt=True))


def test_a_signature_for_another_image_is_ignored():
    assert sig.fetch_bundles(DIGEST, _registry(_bundle(), subject=OTHER)) == []


def test_verify_image_end_to_end(monkeypatch, verifier):
    monkeypatch.setattr(sig, "fetch_bundles", lambda d: [_bundle()])
    monkeypatch.setattr(sig, "_verifier", lambda: verifier)
    assert sig.verify_image(DIGEST).ok
    bad = sig.verify_image(OTHER)
    assert not bad.ok and "different image" in bad.reason
    monkeypatch.setattr(sig, "fetch_bundles", lambda d: [])
    assert sig.verify_image(DIGEST).reason == "the image has no signature"
    assert sig.verify_image("latest").reason == "no image digest to check"


@pytest.fixture
def update_env(client, auth_headers, monkeypatch):
    from backend.api import system

    async def _digest(tag, image_repo=None, **_kw):  # the real signature (A11-QA-6)
        return DIGEST

    monkeypatch.setattr(system, "_registry_digest", _digest)
    monkeypatch.setattr("backend.services.container_mutator.pull_container_image", lambda *a, **k: None)
    monkeypatch.setattr(system, "_local_repo_digests", lambda ref: [DIGEST])
    monkeypatch.setattr(system, "docker_sock", lambda: "/nonexistent.sock")
    return client, auth_headers


@pytest.mark.parametrize(
    "mode, ok, status",
    [("enforce", True, 200), ("enforce", False, 502), ("warn", False, 200), ("off", False, 200)],
)
def test_update_endpoint_follows_the_signature_mode(update_env, monkeypatch, mode, ok, status):
    from backend import config

    client, headers = update_env
    calls = []

    def fake_verify(digest, tags_only=False):
        calls.append(digest)
        assert tags_only is False  # a container: main builds count
        return sig.SignatureResult(ok, "fine" if ok else "the image has no signature", "id" if ok else "")

    monkeypatch.setattr(config, "UPDATE_SIGNATURES", mode)
    monkeypatch.setattr(sig, "verify_image", fake_verify)
    r = client.post("/api/system/updates/apply", json={"channel": "stable"}, headers=headers)
    assert r.status_code == status, r.text
    assert calls == ([] if mode == "off" else [DIGEST])
    if status == 502:
        assert "signature" in r.json()["detail"]
    else:
        assert r.json()["signature"]["checked"] is (mode != "off")


def test_a_pulled_image_other_than_the_one_served_is_refused(update_env, monkeypatch):
    """A11-QA-6: the digest the registry serves is the one checked; a pull that brought another
    image (the tag moved) is refused before any signature is checked."""
    from backend import config
    from backend.api import system

    client, headers = update_env
    asked = []
    monkeypatch.setattr(system, "_local_repo_digests", lambda ref: [OTHER])
    monkeypatch.setattr(config, "UPDATE_SIGNATURES", "enforce")
    monkeypatch.setattr(
        sig, "verify_image", lambda d, tags_only=False: asked.append(d) or sig.SignatureResult(True, "ok")
    )
    r = client.post("/api/system/updates/apply", json={"channel": "stable"}, headers=headers)
    assert r.status_code == 409 and "changed while it was downloading" in r.json()["detail"]
    assert asked == []


def test_only_the_cosign_signature_statement_counts(verifier, monkeypatch):
    """SEC-37: a signed SBOM or scan about the same image is not a signature of it."""
    real = verifier.verify_dsse

    def other_predicate(bundle, policy):
        payload_type, payload = real(bundle, policy)
        statement = json.loads(payload)
        statement["predicateType"] = "https://spdx.dev/Document"
        return payload_type, json.dumps(statement).encode()

    monkeypatch.setattr(verifier, "verify_dsse", other_predicate)
    with pytest.raises(sig.SignatureError, match="unexpected signed statement"):
        sig.verify_bundle(_bundle(), DIGEST, verifier)


def test_a_machine_kiboto_runs_takes_only_a_release(verifier):
    """A push to main alone must not be able to sign what such a machine installs: the bundle above
    was made for main, so it passes for a container and is refused when only releases count."""
    assert sig.verify_bundle(_bundle(), DIGEST, verifier, tags_only=False)
    with pytest.raises(Exception, match="not for a release"):
        sig.verify_bundle(_bundle(), DIGEST, verifier, tags_only=True)


def test_who_takes_only_releases(monkeypatch):
    from backend import config, runtime

    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(config, "ACCEPT_MAIN_BUILDS", False)
    assert sig.releases_only() is True
    monkeypatch.setattr(config, "ACCEPT_MAIN_BUILDS", True)
    assert sig.releases_only() is False  # a test machine
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    monkeypatch.setattr(config, "ACCEPT_MAIN_BUILDS", False)
    assert sig.releases_only() is False  # a container follows its channel, main builds included


def test_the_command_line_asks_for_a_release_when_told(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(sig, "verify_image", lambda d, t=False: seen.append((d, t)) or sig.SignatureResult(False, "no"))
    assert sig.main(["x", "--tags-only", DIGEST]) == 1 and seen[-1] == (DIGEST, True)
    assert sig.main(["x", DIGEST]) == 1 and seen[-1] == (DIGEST, False)
    assert sig.main(["x"]) == 2


def test_a_machine_that_takes_only_releases_says_why_it_refused_a_main_build(update_env, monkeypatch):
    from backend import config

    client, headers = update_env
    monkeypatch.setattr(config, "UPDATE_SIGNATURES", "enforce")
    monkeypatch.setattr(sig, "releases_only", lambda: True)
    reason = (
        "the signature did not verify: signed for the main branch, not for a release: this machine takes only releases"
    )

    def fake_verify(digest, tags_only=False):
        assert tags_only is True
        return sig.SignatureResult(False, reason)

    monkeypatch.setattr(sig, "verify_image", fake_verify)
    r = client.post(
        "/api/system/updates/apply", headers=headers, json={"target_image": "ghcr.io/fr0styx/kiboto@sha256:" + "b" * 64}
    )
    assert r.status_code == 502 and "only released versions" in r.text and "Try again" not in r.text
