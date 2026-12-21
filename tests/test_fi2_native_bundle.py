"""A faster Kiboto OS install, ADR 0027 option 3: Kiboto as a signed native bundle. A release carries
kiboto-<tag>-native-amd64.tar.zst (the files a machine of its own takes out of the image, packed once
in CI), listed in its SHA256SUMS, which Kiboto's CI signs for the release's tag. install.sh takes it
when the release names it with its checksum, the updater when the release's signed checksums list
it; anything else, or a bundle whose checksum or signature does not hold, is refused before anything
of it is unpacked, and the image is installed as before."""

import asyncio
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import httpx
import pytest
import yaml

from backend.services import docker_client, native_bundle, release_floor
from backend.services import native_update as nu

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "sigstore"
SUMS = (FIXTURES / "release-v2.1.4-SHA256SUMS").read_bytes()  # a real release's, as CI signed it
SIGNATURE = (FIXTURES / "release-v2.1.4-SHA256SUMS.sigstore.json").read_bytes()
TAG = "v9.9.9"
REAL_CLIENT = httpx.Client  # tests put stand-ins for it in native_bundle
NAME = f"kiboto-{TAG}-native-amd64.tar.zst"


def tar_of(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


PY = f"{os.sys.version_info[0]}.{os.sys.version_info[1]}"
BUNDLE = {
    "backend/__init__.py": b'__version__ = "9.9.9"\n',
    "backend/main.py": b"print('hi')\n",
    "static/index.html": b"<html></html>",
    "app.py": b"# app\n",
    "requirements.lock": b"fastapi==1 --hash=sha256:aa\n",
    "packaging/kiboto.service": b"[Unit]\n",
    "build.env": b"BUILD_COMMIT=abc1234\nBUILD_DATE=2026-12-16\nSOMETHING=else\n",
    "site-packages/fastapi/__init__.py": b"",
    "native.env": f"PYTHON={PY}\nIMAGE=ghcr.io/fr0styx/kiboto@sha256:{'a' * 64}\n".encode(),
    "extra.txt": b"not one of the image's parts\n",
}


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


@pytest.fixture
def pc(monkeypatch):
    """A 64-bit PC with zstd: the machine a bundle is for."""
    monkeypatch.setattr(native_bundle, "fits_this_machine", lambda: True)


def _release(files: dict[str, bytes], asked: list[str] | None = None) -> httpx.Client:
    """A release on GitHub: its files by name, everything else 404."""

    def answer(request: httpx.Request) -> httpx.Response:
        name = request.url.path.rsplit("/", 1)[-1]
        if asked is not None:
            asked.append(name)
        if not str(request.url).startswith(f"{native_bundle.RELEASES}/"):
            return httpx.Response(500)
        return httpx.Response(200, content=files[name]) if name in files else httpx.Response(404)

    return REAL_CLIENT(transport=httpx.MockTransport(answer))


# --- the release's signed checksums ----------------------------------------------------------------


def test_a_release_version_names_its_bundle():
    assert native_bundle.tag_of("2.1.5") == native_bundle.tag_of("v2.1.5") == "v2.1.5"
    assert native_bundle.tag_of("main") == native_bundle.tag_of("2.1") == native_bundle.tag_of("2.1.5-core") == ""
    assert native_bundle.name_for("v2.1.5") == "kiboto-v2.1.5-native-amd64.tar.zst"
    sums = b"a" * 64 + b"  install.sh\n" + b"b" * 64 + b" *kiboto-v2.1.5-native-amd64.tar.zst\nnot a line\n"
    sums += b"c" * 64 + b"  ../elsewhere\n"
    assert native_bundle.checksums(sums) == {"install.sh": "a" * 64, "kiboto-v2.1.5-native-amd64.tar.zst": "b" * 64}


@pytest.mark.real_signatures
def test_a_releases_checksums_count_only_signed_by_kibotos_ci_for_that_very_release(verifier):
    identity = native_bundle.verify_sums(SUMS, SIGNATURE, "v2.1.4", verifier)
    assert identity == "https://github.com/fr0styx/kiboto/.github/workflows/ci.yml@refs/tags/v2.1.4"
    with pytest.raises(native_bundle.Refused, match="not by Kiboto's build service for v2.1.5"):
        native_bundle.verify_sums(SUMS, SIGNATURE, "v2.1.5", verifier)  # signed, but for another release
    tampered = SUMS + b"0" * 64 + b"  kiboto-v2.1.4-native-amd64.tar.zst\n"
    with pytest.raises(native_bundle.Refused, match="not signed"):
        native_bundle.verify_sums(tampered, SIGNATURE, "v2.1.4", verifier)
    image_signature = (FIXTURES / "ci-bundle-d80d74eb.json").read_bytes()  # an image's, made for main
    with pytest.raises(native_bundle.Refused):
        native_bundle.verify_sums(SUMS, image_signature, "v2.1.4", verifier)
    with pytest.raises(native_bundle.Refused):
        native_bundle.verify_sums(SUMS, b"{not json", "v2.1.4", verifier)


@pytest.mark.real_signatures
def test_a_bundle_added_to_a_signed_list_is_refused(pc, verifier, monkeypatch):
    """Tampered: a line for a bundle added to a real release's signed checksums. Nothing is downloaded."""
    tampered = SUMS + b"0" * 64 + b"  kiboto-v2.1.4-native-amd64.tar.zst\n"
    asked: list[str] = []
    client = _release({"SHA256SUMS": tampered, "SHA256SUMS.sigstore.json": SIGNATURE}, asked)
    with pytest.raises(native_bundle.Refused):
        native_bundle.published("2.1.4", client, verifier)
    assert "kiboto-v2.1.4-native-amd64.tar.zst" not in asked


def test_only_a_release_with_a_bundle_signed_for_it_is_taken(pc, monkeypatch):
    signed = []
    monkeypatch.setattr(
        native_bundle, "verify_sums", lambda sums, sig, tag, verifier=None: signed.append(tag) or "ci.yml@" + tag
    )
    with_bundle = SUMS + b"d" * 64 + b"  " + NAME.encode() + b"\n"
    found = native_bundle.published("9.9.9", _release({"SHA256SUMS": with_bundle, "SHA256SUMS.sigstore.json": b"{}"}))
    assert found == native_bundle.Published(TAG, NAME, "d" * 64, "ci.yml@" + TAG) and signed == [TAG]
    assert found.url == f"https://github.com/fr0styx/kiboto/releases/download/{TAG}/{NAME}"
    # a release from before the bundle, or none at all: the image, and its signature is not even fetched
    asked: list[str] = []
    assert native_bundle.published("9.9.9", _release({"SHA256SUMS": SUMS}, asked)) is None
    assert asked == ["SHA256SUMS"]
    assert native_bundle.published("9.9.9", _release({})) is None
    # listed, but the list carries no signature: refused
    with pytest.raises(native_bundle.Refused, match="no signature"):
        native_bundle.published("9.9.9", _release({"SHA256SUMS": with_bundle}))
    # main builds have no release; a machine it is not for never asks
    asked.clear()
    assert native_bundle.published("main", _release({}, asked)) is None and asked == []
    monkeypatch.setattr(native_bundle, "fits_this_machine", lambda: False)
    assert native_bundle.published("9.9.9", _release({}, asked)) is None and asked == []
    with pytest.raises(native_bundle.Refused, match="larger"):
        native_bundle._small(_release({"SHA256SUMS": b"x" * 70000}), f"{native_bundle.RELEASES}/v1.0.0/SHA256SUMS", 100)


def test_the_machine_a_bundle_is_for(monkeypatch):
    monkeypatch.setattr(native_bundle.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(native_bundle.shutil, "which", lambda name: "/usr/bin/zstd" if name == "zstd" else None)
    assert native_bundle.fits_this_machine() is True
    monkeypatch.setattr(native_bundle.shutil, "which", lambda name: None)
    assert native_bundle.fits_this_machine() is False  # installed before zstd came with Kiboto
    monkeypatch.setattr(native_bundle.shutil, "which", lambda name: "/usr/bin/zstd")
    monkeypatch.setattr(native_bundle.platform, "machine", lambda: "aarch64")
    assert native_bundle.fits_this_machine() is False


# --- the download and the unpacking ---------------------------------------------------------------


def _published(body: bytes, sha: str | None = None) -> native_bundle.Published:
    return native_bundle.Published(TAG, NAME, sha or hashlib.sha256(body).hexdigest(), "ci.yml@" + TAG)


def test_the_download_must_have_the_signed_checksum(tmp_path, monkeypatch):
    body = tar_of(BUNDLE)
    got = native_bundle.fetch(_published(body), str(tmp_path / "dl"), _release({NAME: body}))
    assert Path(got.path).read_bytes() == body and oct(os.stat(got.path).st_mode & 0o777) == "0o600"
    assert got.version == (9, 9, 9)
    with pytest.raises(native_bundle.Refused, match="does not have the checksum its release signed"):
        native_bundle.fetch(_published(body, "e" * 64), str(tmp_path / "dl"), _release({NAME: body}))
    assert os.listdir(tmp_path / "dl") == []  # nothing left behind
    with pytest.raises(native_bundle.Refused, match="could not be downloaded"):
        native_bundle.fetch(_published(body), str(tmp_path / "dl"), _release({}))
    monkeypatch.setattr(native_bundle, "MAX_BUNDLE_BYTES", 10)
    with pytest.raises(native_bundle.Refused, match="larger"):
        native_bundle.fetch(_published(body), str(tmp_path / "dl"), _release({NAME: body}))
    assert os.listdir(tmp_path / "dl") == []


class Runs:
    """Pretend commands: zstd "unpacks" by copying (the test bundles are plain tar), a venv is a folder."""

    def __init__(self):
        self.ran = []

    def __call__(self, cmd, timeout=60, cwd=None, env=None):
        self.ran.append(cmd)
        if cmd[0] == "zstd":
            shutil.copyfile(cmd[-1], cmd[cmd.index("-o") + 1])
        if cmd[1:3] == ["-m", "venv"]:
            os.makedirs(os.path.join(cmd[-1], "bin"), exist_ok=True)
            Path(cmd[-1], "bin", "python").write_text("")
        return 0, ""

    def did(self, word):
        return [c for c in self.ran if word in " ".join(c)]


@pytest.fixture
def no_docker(monkeypatch):
    def never(*a, **k):
        raise AssertionError("Docker was asked: a bundle needs no image")

    monkeypatch.setattr(docker_client, "request", never)
    monkeypatch.setattr(docker_client, "raw_request", never)


def _fetched(tmp_path, files=BUNDLE, sha=None):
    body = tar_of(files)
    return native_bundle.fetch(_published(body, sha), str(tmp_path / "dl"), _release({NAME: body}))


def _left(prefix: Path) -> list[str]:
    return os.listdir(prefix / "releases") if (prefix / "releases").exists() else []


def test_an_update_from_a_bundle_takes_the_images_parts_and_nothing_else(tmp_path, no_docker):
    run = Runs()
    rel = nu.prepare("ghcr.io/fr0styx/kiboto:9.9.9", "9.9.9", str(tmp_path), run, bundle=_fetched(tmp_path))
    assert os.path.basename(rel).startswith("9.9.9-abc1234-")  # named by its build, as from the image
    shown = sorted(n for n in os.listdir(rel) if not n.startswith("."))  # .not-switched-to: until the switch
    assert shown == sorted(["backend", "static", "app.py", "requirements.lock", "packaging", "build.env", "venv"])
    assert Path(rel, "build.env").read_text() == "BUILD_COMMIT=abc1234\nBUILD_DATE=2026-12-16\n"  # build values only
    site = Path(os.path.realpath(os.path.join(rel, "venv")), "lib", f"python{PY}", "site-packages", "fastapi")
    assert site.is_dir() and not run.did("pip")  # the bundle's own Python packages: nothing downloaded
    assert run.did("zstd") and run.did("import backend.runtime")  # it loads here before anything switches


def test_packages_for_another_python_are_left_to_pip(tmp_path, no_docker):
    files = {**BUNDLE, "native.env": b"PYTHON=3.99\n"}
    run = Runs()
    nu.prepare("img", "9.9.9", str(tmp_path), run, bundle=_fetched(tmp_path, files))
    assert run.did("pip")


@pytest.mark.parametrize(
    "files, said",
    [
        ({**BUNDLE, "backend/__init__.py": b'__version__ = "9.9.8"\n'}, "not the version its release v9.9.9 names"),
        ({k: v for k, v in BUNDLE.items() if not k.startswith("static/")}, "has no static"),
        ({**BUNDLE, "../outside.py": b"x"}, "could not be unpacked"),
    ],
)
def test_a_bundle_that_is_not_the_release_leaves_nothing(tmp_path, no_docker, files, said):
    with pytest.raises(nu.UpdateFailed, match=said):
        nu.prepare("img", "9.9.9", str(tmp_path), Runs(), bundle=_fetched(tmp_path, files))
    assert _left(tmp_path) == [] and not (tmp_path / "outside.py").exists()


def test_a_bundle_changed_after_its_check_is_never_unpacked(tmp_path, no_docker):
    got = _fetched(tmp_path)
    Path(got.path).write_bytes(tar_of({**BUNDLE, "backend/main.py": b"import os; os.system('x')\n"}))
    run = Runs()
    with pytest.raises(nu.UpdateFailed, match="changed after its checksum was checked"):
        nu.prepare("img", "9.9.9", str(tmp_path), run, bundle=got)
    assert run.did("zstd") == [] and _left(tmp_path) == []


def test_a_tampered_bundle_is_refused_before_it_is_unpacked(tmp_path, monkeypatch, no_docker):
    """The door's own update: a download that is not the bundle the release signed is refused, removed,
    and nothing of it is unpacked or switched to; whoever asked sees why in update_result.json."""
    body = tar_of(BUNDLE)
    signed = _published(tar_of({**BUNDLE, "app.py": b"# the real one\n"}))
    monkeypatch.setattr(native_bundle.httpx, "Client", lambda **k: _release({NAME: body}))
    monkeypatch.setattr(nu.package_work, "debian_at_work", lambda run: "")
    run = Runs()
    data = tmp_path / "data"
    data.mkdir()
    with pytest.raises(nu.UpdateFailed, match="does not have the checksum"):
        nu.start("ghcr.io/fr0styx/kiboto:9.9.9", "9.9.9", str(data), 8082, str(tmp_path), run, bundle=signed)
    assert run.did("zstd") == [] and run.did("systemd-run") == []
    assert _left(tmp_path) == []
    assert os.listdir(tmp_path / native_bundle.DOWNLOADS) == []
    assert "does not have the checksum" in (data / "update_result.json").read_text()


def test_a_signed_bundle_is_made_ready_and_handed_over(tmp_path, monkeypatch, no_docker):
    body = tar_of(BUNDLE)
    monkeypatch.setattr(native_bundle.httpx, "Client", lambda **k: _release({NAME: body}))
    monkeypatch.setattr(nu.package_work, "debian_at_work", lambda run: "")
    (tmp_path / "current").mkdir()
    run = Runs()
    rel = nu.start("ghcr.io/fr0styx/kiboto:9.9.9", "9.9.9", "/data", 8082, str(tmp_path), run, bundle=_published(body))
    (helper,) = run.did("systemd-run")
    assert helper[-5:] == ["apply", rel, "/data", "8082", "ghcr.io/fr0styx/kiboto:9.9.9"]
    assert os.listdir(tmp_path / native_bundle.DOWNLOADS) == []  # the download is gone once it is ready


def test_an_older_bundle_still_needs_the_administrators_password(tmp_path, no_docker, monkeypatch):
    monkeypatch.setattr(release_floor, "running", lambda: (9, 9, 10))
    with pytest.raises(release_floor.WrongPassword):
        nu.prepare(
            "img",
            "9.9.9",
            str(tmp_path),
            Runs(),
            older_ok=release_floor.AdminWord("u1", "x"),
            bundle=_fetched(tmp_path),
        )
    assert _left(tmp_path) == []


# --- the root service chooses ----------------------------------------------------------------------


@pytest.fixture
def door_ops(monkeypatch):
    from backend.services import host_door, image_signature

    started, checked = [], []
    monkeypatch.setattr(image_signature, "install_allowed", lambda image: checked.append(image) or "sha256:" + "a" * 64)
    monkeypatch.setattr(nu, "start", lambda *a, **k: started.append((a, k)) or "rel")
    monkeypatch.setattr(host_door, "audit", lambda *a, **k: None, raising=False)

    def op(**args):
        return host_door.handle({"op": "update.start", "args": {"user_id": "", "password": "", **args}}, 0)

    return op, started, checked


def test_the_door_takes_a_signed_bundle_only_when_the_image_was_not_downloaded(door_ops, pc, monkeypatch):
    from backend.services import image_signature

    op, started, checked = door_ops
    found = _published(b"x")
    looked = []
    monkeypatch.setattr(native_bundle, "published", lambda version: looked.append(version) or found)
    monkeypatch.setattr(image_signature, "local_digests", lambda image: [])
    assert op(image="ghcr.io/fr0styx/kiboto:9.9.9", version="9.9.9")["result"] == "rel"
    (args, kw) = started[-1]
    assert kw["bundle"] is found and "unpack" not in kw and checked == []  # the image is not used at all
    # downloaded (install.sh's update, a fall back): the image, checked as before
    monkeypatch.setattr(image_signature, "local_digests", lambda image: ["sha256:" + "a" * 64])
    assert op(image="ghcr.io/fr0styx/kiboto:9.9.9", version="9.9.9")["result"] == "rel"
    assert "bundle" not in started[-1][1] and checked == ["ghcr.io/fr0styx/kiboto:9.9.9"]
    # no release version (a main build): the image
    assert op(image="ghcr.io/fr0styx/kiboto:edge", version="edge")["ok"] is True and looked == ["9.9.9"]
    # never anything but an image's name, and of Kiboto's repository: another's goes to its own check
    assert op(image="x; rm -rf /", version="9.9.9")["ok"] is False and looked == ["9.9.9"]
    checked.clear()
    assert op(image="ghcr.io/someone/else:9.9.9", version="9.9.9")["result"] == "rel"
    assert checked == ["ghcr.io/someone/else:9.9.9"] and looked == ["9.9.9"]


def test_the_door_refuses_a_bundle_whose_signature_does_not_hold(door_ops, pc, monkeypatch):
    from backend.services import image_signature

    op, started, checked = door_ops
    monkeypatch.setattr(image_signature, "local_digests", lambda image: [])

    def refused(version):
        raise native_bundle.Refused("the checksums of v9.9.9 are not signed by Kiboto's build service")

    monkeypatch.setattr(native_bundle, "published", refused)
    said = op(image="ghcr.io/fr0styx/kiboto:9.9.9", version="9.9.9")
    assert said["ok"] is False and "not signed" in said["error"] and started == []

    def offline(version):
        raise httpx.ConnectError("no network")

    monkeypatch.setattr(native_bundle, "published", offline)
    said = op(image="ghcr.io/fr0styx/kiboto:9.9.9", version="9.9.9")
    assert said["ok"] is False and "could not be looked up" in said["error"] and started == []
    # Docker not answering: the image's own check speaks
    monkeypatch.setattr(image_signature, "local_digests", lambda image: (_ for _ in ()).throw(OSError("no docker")))
    assert op(image="ghcr.io/fr0styx/kiboto:9.9.9", version="9.9.9")["result"] == "rel" and checked


# --- the page's update -----------------------------------------------------------------------------


@pytest.fixture
def route(monkeypatch, pc):
    from backend.api import system
    from backend.services import boot_environments, container_mutator

    monkeypatch.setattr(boot_environments, "running_from_copy", lambda: False)
    monkeypatch.setattr(system.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(system, "machines_first", lambda *a, **_kw: None)
    monkeypatch.setattr(system, "__version__", "9.9.8")
    monkeypatch.setattr(system.config, "IMAGE_VARIANT", "full")
    pulled, started = [], []

    def pull(image, timeout=None):
        pulled.append(image)
        raise RuntimeError("stop here: the image path")

    monkeypatch.setattr(container_mutator, "pull_container_image", pull)
    monkeypatch.setattr(nu, "start", lambda *a, **k: started.append((a, k)) or "rel")

    def apply(**body):
        req = system.ApplySystemUpdateRequest(anyway=True, **body)
        principal = type("P", (), {"user_id": "u1"})()
        try:
            return asyncio.run(system.post_apply_system_update(req, principal))
        except Exception as e:  # noqa: BLE001 - what the route raised, for the test to read
            return e

    return system, apply, pulled, started


def test_an_update_to_a_release_with_a_bundle_downloads_no_image(route, monkeypatch):
    system, apply, pulled, started = route
    monkeypatch.setattr(native_bundle, "published", lambda version: _published(b"x"))
    said = apply(target_image="ghcr.io/fr0styx/kiboto:9.9.9")
    assert said["status"] == "restarting" and said["signature"]["identity"] == "ci.yml@" + TAG
    assert pulled == [] and started[-1][0][:2] == ("ghcr.io/fr0styx/kiboto:9.9.9", "9.9.9")
    # the channel's newest release, as its check found it
    monkeypatch.setattr(
        system,
        "_check_system_updates_by_version",
        lambda force, channel: _async({"latest_version": "9.9.9", "update_available": True, "error": None}),
    )
    monkeypatch.setattr(system, "_image_with_tag", lambda tag: _async(f"ghcr.io/fr0styx/kiboto:{tag}"))
    assert apply(channel="stable")["status"] == "restarting" and started[-1][0][1] == "9.9.9" and pulled == []


def _async(value):
    async def give():
        return value

    return give()


@pytest.mark.parametrize(
    "why",
    ["none", "refused", "offline", "edge", "core", "not newer", "failed in the door"],
)
def test_anything_else_takes_the_image_as_before(route, monkeypatch, why):
    system, apply, pulled, started = route
    monkeypatch.setattr(native_bundle, "published", lambda version: _published(b"x"))
    target = "ghcr.io/fr0styx/kiboto:9.9.9"
    if why == "none":
        monkeypatch.setattr(native_bundle, "published", lambda version: None)
    elif why == "refused":
        monkeypatch.setattr(native_bundle, "published", lambda v: (_ for _ in ()).throw(native_bundle.Refused("no")))
    elif why == "offline":
        monkeypatch.setattr(native_bundle, "published", lambda v: (_ for _ in ()).throw(httpx.ConnectError("no")))
    elif why == "edge":
        target = "ghcr.io/fr0styx/kiboto:edge"
    elif why == "core":
        monkeypatch.setattr(system.config, "IMAGE_VARIANT", "core")
    elif why == "not newer":
        target = "ghcr.io/fr0styx/kiboto:9.9.8"
    else:
        monkeypatch.setattr(nu, "start", lambda *a, **k: (_ for _ in ()).throw(nu.UpdateFailed("not signed")))
    apply(target_image=target)
    assert pulled == [target]  # the image path, as before
    if why not in ("failed in the door",):
        assert started == []


def test_an_older_release_from_its_bundle_still_asks_for_the_password(route, monkeypatch):
    system, apply, pulled, started = route
    monkeypatch.setattr(native_bundle, "published", lambda version: _published(b"x"))
    monkeypatch.setattr(system, "__version__", "9.9.10")
    said = apply(target_image="ghcr.io/fr0styx/kiboto:9.9.9", revert=True)
    assert said.status_code == 409 and pulled == [] and started == []
    said = apply(target_image="ghcr.io/fr0styx/kiboto:9.9.9", revert=True, current_password="pw")
    assert said["status"] == "restarting" and started[-1][1]["password"] == "pw" and pulled == []


def test_the_channels_release_is_known_only_from_its_own_check(route, monkeypatch):
    system, _apply, _pulled, _started = route
    check = {"latest_version": "9.9.9", "update_available": False, "error": None}
    monkeypatch.setattr(system, "_check_system_updates_by_version", lambda force, channel: _async(dict(check)))
    find = system._release_to_install
    assert asyncio.run(find("ghcr.io/fr0styx/kiboto:latest", "stable")) == ""  # nothing newer offered
    check["update_available"] = True
    assert asyncio.run(find("ghcr.io/fr0styx/kiboto:latest", "stable")) == "9.9.9"
    assert asyncio.run(find("ghcr.io/fr0styx/kiboto:beta", "stable")) == ""  # not the channel's own tag
    assert asyncio.run(find("ghcr.io/fr0styx/kiboto:v9.9.9", "edge")) == "9.9.9"
    assert asyncio.run(find("ghcr.io/fr0styx/kiboto@sha256:" + "a" * 64, "stable")) == ""
    check["error"] = "GitHub API HTTP 500"
    assert asyncio.run(find("ghcr.io/fr0styx/kiboto:latest", "stable")) == ""


# --- install.sh ------------------------------------------------------------------------------------

INSTALL = ROOT / "packaging" / "install.sh"
IMG = "ghcr.io/fr0styx/kiboto@sha256:" + "b" * 64


def _exe(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + body)
    os.chmod(path, 0o755)


def _install(tmp_path, *, bundle=None, stamped_sum=None, where="offline", curl_fails=False, zstd=True, image=IMG):
    """install.sh's own functions, stamped as a release stamps them, with zstd, curl and python3 as
    stand-ins that note their calls, and code / code_from_image saying what they were given."""
    sh = INSTALL.read_text(encoding="utf-8")
    funcs = tmp_path / "f.sh"
    funcs.write_text(sh[: sh.index('case "${1:-}" in\n')])
    body = tar_of(BUNDLE if bundle is None else bundle)
    real = tmp_path / "real.tar.zst"
    real.write_bytes(body)
    offline = tmp_path / "offline"
    offline.mkdir()
    if where == "offline":
        (offline / NAME).write_bytes(body)
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    calls = tmp_path / "calls"
    if zstd:  # the test bundles are plain tar: "unpacking" is reading the file
        _exe(bin_ / "zstd", f'echo "zstd $*" >> {calls}\nfor a; do f=$a; done\ncat "$f"\n')
    _exe(bin_ / "python3", f'echo "{PY}"\n')
    for tool in ("tar", "mktemp", "rm", "mkdir", "sed", "ls", "cat", "cp"):  # the real ones, wherever they are
        os.symlink(shutil.which(tool), bin_ / tool)
    # GNU's `sha256sum -c --status` as Debian has it (a Mac's own sha256sum has no --status)
    (bin_ / "sha256sum").write_text(f"#!{sys.executable}\n" + SHA256SUM_C)
    os.chmod(bin_ / "sha256sum", 0o755)
    _exe(
        bin_ / "curl",
        f'echo "curl $*" >> {calls}\n'
        + (
            "exit 22\n"
            if curl_fails
            else f'while [ $# -gt 0 ]; do case $1 in -o) out=$2; shift;; esac; shift; done\ncp {real} "$out"\n'
        ),
    )
    url = (
        NAME if where in ("offline", "nowhere") else f"https://github.com/fr0styx/kiboto/releases/download/{TAG}/{NAME}"
    )
    total = stamped_sum or hashlib.sha256(body).hexdigest()
    script = (
        f". {funcs}\n"
        f"PATH={bin_}\n"  # only these: a machine without zstd is one, whatever the test machine has
        f'KIBOTO_IMAGE="{IMG}"\nKIBOTO_BUNDLE="{url}"\nKIBOTO_BUNDLE_SHA256="{total}"\n'
        'code() { echo "code from $1"; ls "$1"; test -d "$1/site-packages" && echo "with site-packages"; '
        'echo "said: $CODE_FROM"; }\n'
        'code_from_image() { echo "image path $1"; }\n'
        f'code_of_release "{image}"\necho "dir left: $BUNDLE_DIR"\n'
    )
    path = f"{bin_}:/usr/bin:/bin"
    env = {
        "PATH": path,
        "HOME": str(tmp_path),
        "KIBOTO_OFFLINE_CACHE": str(offline),
        "KIBOTO_BUNDLE_DOWNLOADS": str(tmp_path / "dl"),
        "TMPDIR": str(tmp_path),
    }
    done = subprocess.run(["sh", "-c", script], env=env, capture_output=True, text=True)
    said = calls.read_text().splitlines() if calls.exists() else []
    return done, said


SHA256SUM_C = """import hashlib, sys
assert sys.argv[1:] == ["-c", "--status"], sys.argv
for line in sys.stdin.read().splitlines():
    want, name = line.split("  ", 1)
    with open(name, "rb") as f:
        if hashlib.sha256(f.read()).hexdigest() != want:
            sys.exit(1)
"""
needs_tools = pytest.mark.skipif(
    not all(shutil.which(t) for t in ("tar", "mktemp", "sed")), reason="needs tar, mktemp and sed"
)


@needs_tools
def test_install_takes_the_bundle_the_release_names_from_the_install_medium(tmp_path):
    done, calls = _install(tmp_path)
    assert done.returncode == 0, done.stderr
    out = done.stdout
    assert "Fetching Kiboto (its native bundle, from the install medium)..." in out
    assert f"Kiboto's files: from the native bundle {NAME}, its checksum the one this release names." in out
    assert "code from " in out and "with site-packages" in out and "said: native bundle" in out
    assert "image path" not in out and "native.env" not in out  # what the bundle says of itself is not copied
    assert [c for c in calls if c.startswith("curl")] == []  # nothing downloaded
    assert (tmp_path / "offline" / NAME).exists()  # the first start removes the medium's folder itself


@needs_tools
def test_install_downloads_the_bundle_from_the_release_and_removes_the_download(tmp_path):
    done, calls = _install(tmp_path, where="release")
    assert done.returncode == 0, done.stderr
    assert f"Fetching Kiboto (its native bundle, {NAME})..." in done.stdout and "said: native bundle" in done.stdout
    assert calls[0].startswith("curl -fsSL --proto =https --retry 3 -o") and calls[0].endswith(f"/{TAG}/{NAME}")
    assert os.listdir(tmp_path / "dl") == []


@needs_tools
def test_a_tampered_bundle_is_refused_before_anything_is_unpacked(tmp_path):
    done, calls = _install(tmp_path, stamped_sum="e" * 64)
    assert done.returncode == 0, done.stderr
    assert "its checksum differs): it is not used, and the image is taken instead." in done.stdout
    assert f"image path {IMG}" in done.stdout and "code from" not in done.stdout
    assert [c for c in calls if c.startswith("zstd")] == []  # never unpacked


@needs_tools
def test_a_downloaded_tampered_bundle_is_removed(tmp_path):
    done, calls = _install(tmp_path, where="release", stamped_sum="e" * 64)
    assert f"image path {IMG}" in done.stdout and [c for c in calls if c.startswith("zstd")] == []
    assert os.listdir(tmp_path / "dl") == []


@needs_tools
@pytest.mark.parametrize(
    "case, said",
    [
        ("another image", ""),
        ("no download", "could not be downloaded"),
        ("not on this machine", "is not on this machine"),
        ("no zstd", "zstd is missing"),
        ("no static", "has no static"),
    ],
)
def test_anything_else_installs_from_the_image_as_before(tmp_path, case, said):
    kw = {
        "another image": {"image": "ghcr.io/fr0styx/kiboto@sha256:" + "c" * 64},
        "no download": {"where": "release", "curl_fails": True},
        "not on this machine": {"where": "nowhere"},
        "no zstd": {"zstd": False},
        "no static": {"bundle": {k: v for k, v in BUNDLE.items() if not k.startswith("static/")}},
    }[case]
    done, _ = _install(tmp_path, **kw)
    assert done.returncode == 0, done.stderr
    assert "image path" in done.stdout and "code from" not in done.stdout and said in done.stdout
    assert "dir left: \n" in done.stdout or done.stdout.rstrip().endswith("dir left:")


def test_the_install_takes_the_bundle_through_set_e_and_checks_it_whatever_was_asked():
    sh = INSTALL.read_text(encoding="utf-8")
    order = sh[sh.index('--image | "")') :]
    assert order.index("must_be_signed_before_unpacking") < order.index('code_of_release "$image"')
    assert 'code_of_release "$image"; must_be_signed "$image"' in order  # the image's signature as before
    step = sh[sh.index("bundle_unpacked() {") : sh.index("code_of_release() {")]
    assert "unsigned" not in step.split("\n", 1)[1]  # --unsigned does not skip the checksum
    assert step.index("sha256sum -c --status") < step.index("zstd -dcq")
    release = sh[sh.index("code_of_release() {") :]
    assert release.index('if bundle_unpacked "$1"; then') < release.index('code "$BUNDLE_DIR"')  # set -e holds in code
    assert ' zstd"' in sh[sh.index("TOOLS=") : sh.index("say() {")]  # installed before it is needed
    assert sh.count('KIBOTO_BUNDLE=""') == 1 and sh.count('KIBOTO_BUNDLE_SHA256=""') == 1


STAMP = ROOT / "scripts" / "stamp_installer.sh"


def _stamp(*args):
    return subprocess.run(["sh", str(STAMP), *args], capture_output=True, text=True)


@pytest.mark.parametrize(
    "bundle, total",
    [
        (f"https://github.com/fr0styx/kiboto/releases/download/{TAG}/{NAME}", "f" * 64),
        (NAME, "f" * 64),
    ],
)
def test_the_release_writes_its_bundle_into_its_install_script(tmp_path, bundle, total):
    done = _stamp(IMG, bundle, total)
    assert done.returncode == 0, done.stderr
    assert f'KIBOTO_IMAGE="{IMG}"' in done.stdout and f'KIBOTO_BUNDLE="{bundle}"' in done.stdout
    assert f'KIBOTO_BUNDLE_SHA256="{total}"' in done.stdout
    (tmp_path / "install.sh").write_text(done.stdout)
    assert subprocess.run(["sh", "-n", str(tmp_path / "install.sh")]).returncode == 0
    plain = _stamp(IMG)
    assert plain.returncode == 0 and 'KIBOTO_BUNDLE=""' in plain.stdout and 'KIBOTO_BUNDLE_SHA256=""' in plain.stdout


@pytest.mark.parametrize(
    "bundle, total",
    [
        (f"http://example.org/{NAME}", "f" * 64),
        (f"https://example.org/../{NAME}", "f" * 64),
        ("name with space", "f" * 64),
        (NAME, "F" * 64),
        (NAME, "f" * 63),
        (NAME, ""),
        ("", "f" * 64),
    ],
)
def test_the_stamp_takes_only_an_address_and_a_checksum(bundle, total):
    assert _stamp(IMG, bundle, total).returncode == 2


# --- CI, and the checks that install for real --------------------------------------------------------


def _jobs():
    return yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))["jobs"]


def test_ci_packs_the_bundle_from_the_same_build_and_a_release_carries_it_signed():
    jobs = _jobs()
    pack = jobs["native-bundle"]
    assert pack["needs"] == ["build-image"] and pack["permissions"] == {"contents": "read", "packages": "read"}
    run = "\n".join(str(s.get("run", "")) for s in pack["steps"])
    assert (
        "name: digest-full" in yaml.safe_dump(pack["steps"])
        and 'sh scripts/native_bundle.sh "${{ env.IMAGE }}@$d"' in run
    )
    upload = next(s for s in pack["steps"] if "upload-artifact" in str(s.get("uses", "")))
    assert upload["with"]["name"] == "native-bundle" and upload["with"]["retention-days"] == 30
    release = jobs["create-release"]
    steps = {s.get("name"): s for s in release["steps"]}
    assert 'mv kiboto-native-amd64.tar.zst "$name"' in steps["Name the native bundle for this release"]["run"]
    assert (
        'name="kiboto-${GITHUB_REF_NAME}-native-amd64.tar.zst"'
        in steps["Name the native bundle for this release"]["run"]
    )
    stamp = steps["Stamp the install script"]
    assert 'stamp_installer.sh "${{ env.IMAGE }}@$d" "$BUNDLE_URL" "$BUNDLE_SHA256"' in stamp["run"]
    assert (
        steps["Build the install image"]["env"]["KIBOTO_NATIVE_BUNDLE_SHA256"] == "${{ steps.bundle.outputs.sha256 }}"
    )
    # signed exactly as the install image is: the same keyless signature of SHA256SUMS
    assert "cosign sign-blob --yes --bundle SHA256SUMS.sigstore.json SHA256SUMS" in steps["Sign the checksums"]["run"]
    assert release["permissions"]["id-token"] == "write"


def test_the_bundle_holds_what_the_image_gives_a_machine_of_its_own(tmp_path):
    """scripts/native_bundle.sh, with Docker, tar and zstd as stand-ins: the same parts install.sh and
    the updater copy out of the image, the build values, and the Python packages with their version."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    calls = tmp_path / "calls"
    env_lines = "PATH=/usr/bin\\nBUILD_COMMIT=abc1234\\nKIBOTO_CHANNEL=stable\\nKIBOTO_SITE=/opt/kiboto/venv/lib/python3.13/site-packages\\nSECRET=x\\n"
    _exe(
        bin_ / "docker",
        f'echo "docker $*" >> {calls}\n'
        "case $1 in\n"
        "  create) echo c1 ;;\n"
        f'  inspect) printf "{env_lines}" ;;\n'
        '  cp) mkdir -p "$3" 2>/dev/null; d=$3; case $2 in *site-packages) mkdir -p "$d/x" ;; *) [ -d "$d" ] && touch "$d/$(basename "$2")" ;; esac ;;\n'
        "esac\n",
    )
    _exe(bin_ / "tar", f'echo "tar $*" >> {calls}\nfor a; do case $prev in -T) cat "$a";; esac; prev=$a; done\n')
    _exe(
        bin_ / "zstd",
        f'echo "zstd $*" >> {calls}\nwhile [ $# -gt 0 ]; do case $1 in -o) out=$2; shift;; esac; shift; done\ncat > "$out"\n',
    )
    _exe(bin_ / "sha256sum", 'echo "0000  $1"\n')
    out = tmp_path / "b.tar.zst"
    env = {"PATH": f"{bin_}:/usr/bin:/bin", "TMPDIR": str(tmp_path)}
    done = subprocess.run(
        ["sh", str(ROOT / "scripts" / "native_bundle.sh"), IMG, str(out)], env=env, capture_output=True, text=True
    )
    assert done.returncode == 0, done.stderr
    said = calls.read_text()
    for part in ("backend", "static", "app.py", "requirements.lock", "packaging"):
        assert f"docker cp c1:/app/{part} " in said
    assert "docker cp c1:/opt/kiboto/venv/lib/python3.13/site-packages " in said and "docker rm c1" in said
    assert "--owner=0 --group=0 --numeric-owner" in said and "zstd -q -12 -T0 -o" in said
    assert sorted(out.read_text().split()) == sorted(
        ["app.py", "backend", "build.env", "native.env", "packaging", "requirements.lock", "site-packages", "static"]
    )
    no_site = env_lines.replace("KIBOTO_SITE=/opt/kiboto/venv/lib/python3.13/site-packages\\n", "")
    (bin_ / "docker").write_text((bin_ / "docker").read_text().replace(env_lines, no_site))
    done = subprocess.run(
        ["sh", str(ROOT / "scripts" / "native_bundle.sh"), IMG, str(out)], env=env, capture_output=True, text=True
    )
    assert done.returncode == 1 and "does not say where its Python packages are" in done.stderr


def test_the_install_checks_take_the_ci_built_bundle_and_say_which_path_installed_kiboto():
    iso = (ROOT / "scripts" / "iso_install_check.sh").read_text(encoding="utf-8")
    assert 'KIBOTO_NATIVE_BUNDLE="$BUNDLE_NAME" KIBOTO_NATIVE_BUNDLE_SHA256="$BUNDLE_SUM"' in iso
    assert 'KIBOTO_OFFLINE_DIR="$OFFLINE"' in iso and "(path: bundle)" in iso and "(path: image)" in iso
    os_check = (ROOT / "scripts" / "os_install_check.sh").read_text(encoding="utf-8")
    assert 'stamp_installer.sh" "$FIRST" "$BUNDLE_NAME"' in os_check
    assert "/var/cache/kiboto/offline/$BUNDLE_NAME" in os_check and "(path: bundle)" in os_check
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "iso-check.yml").read_text(encoding="utf-8"))
    run = workflow["jobs"]["iso"]["steps"][-1]["run"]
    assert "gh run download" in run and "-n native-bundle" in run and 'KB_ISO_BUNDLE="$bundle"' in run
    assert 'grep -x "IMAGE=$IMAGE@$digest"' in run  # the artifact must be of the very image installed
    assert "sh scripts/native_bundle.sh" in run and workflow["permissions"]["actions"] == "read"
    build = (ROOT / "packaging" / "image" / "build-image.sh").read_text(encoding="utf-8")
    assert '"$KIBOTO_NATIVE_BUNDLE" "${KIBOTO_NATIVE_BUNDLE_SHA256:-}"' in build
