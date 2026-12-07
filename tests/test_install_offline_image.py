"""An offline install (the image from the install medium's cache) unpacks only the version named by
its digest: `docker load` keeps no digest, so the cache's manifest (and index) must hash to it and
name the config that was loaded. The cache's unsigned apt source is used for the install only."""

import hashlib
import json
import os
import subprocess
from pathlib import Path

INSTALL = Path(__file__).resolve().parents[1] / "packaging" / "install.sh"
TEXT = INSTALL.read_text(encoding="utf-8")
CONFIG = "sha256:" + "c" * 64


def _fn(name: str) -> str:
    start = TEXT.index(name + "() {")
    return TEXT[start : TEXT.index("\n}\n", start) + 3]


def _digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _matches(cache: Path, image: str, loaded_id: str = CONFIG, loaded_ref: str = "kiboto:loaded") -> bool:
    script = (
        f"OFFLINE_CACHE={cache}\n"
        f'docker() {{ echo "{loaded_id}"; }}\n'
        "dpkg() { echo amd64; }\n" + _fn("offline_image_is") + f'\noffline_image_is "{image}" "{loaded_ref}"\n'
    )
    return subprocess.run(["sh", "-c", script], capture_output=True, text=True, env=dict(os.environ)).returncode == 0


def _manifest(cache: Path, config: str = CONFIG) -> bytes:
    data = json.dumps({"schemaVersion": 2, "config": {"digest": config}}).encode()
    (cache / "kiboto-image.manifest.json").write_bytes(data)
    return data


def test_the_loaded_image_must_be_the_one_named(tmp_path):
    man = _manifest(tmp_path)
    image = "ghcr.io/fr0styx/kiboto@" + _digest(man)
    assert _matches(tmp_path, image)
    assert not _matches(tmp_path, image, loaded_id="sha256:" + "d" * 64)  # another image in the tarball
    assert not _matches(tmp_path, "ghcr.io/fr0styx/kiboto@sha256:" + "e" * 64)  # another version named
    assert not _matches(tmp_path, image, loaded_ref="")


def test_a_multi_arch_digest_goes_through_the_index_for_this_processor(tmp_path):
    man = _manifest(tmp_path)
    index = json.dumps(
        {"manifests": [{"digest": _digest(man), "platform": {"architecture": "amd64", "os": "linux"}}]}
    ).encode()
    (tmp_path / "kiboto-image.index.json").write_bytes(index)
    assert _matches(tmp_path, "ghcr.io/fr0styx/kiboto@" + _digest(index))
    other = json.dumps({"manifests": [{"digest": _digest(man), "platform": {"architecture": "arm64"}}]}).encode()
    (tmp_path / "kiboto-image.index.json").write_bytes(other)
    assert not _matches(tmp_path, "ghcr.io/fr0styx/kiboto@" + _digest(other))


def test_without_a_manifest_nothing_from_the_cache_is_unpacked(tmp_path):
    assert not _matches(tmp_path, "ghcr.io/fr0styx/kiboto@sha256:" + "a" * 64)
    body = _fn("code_from_image")
    assert "offline_image_is" in body and "die" in body.split("offline_image_is", 1)[1].split("\n", 2)[1]


def test_the_unsigned_offline_apt_source_does_not_stay():
    body = _fn("packages")
    assert "trusted=yes" in body
    assert "trap at_exit EXIT" in body  # also when it stops
    assert body.rstrip().endswith('rm -f "$OFFLINE_APT_LIST"\n    OFFLINE_APT_LIST=""\n  fi\n}'.rstrip())


def test_the_offline_apt_source_goes_however_the_install_ends(tmp_path):
    listed = tmp_path / "kiboto-offline.list"
    listed.write_text("deb [trusted=yes] file:///x ./\n")
    script = (
        _fn("release_debian_jobs")
        + _fn("at_exit")
        + f'JOBS_SINCE=""\nOFFLINE_APT_LIST={listed}\ntrap at_exit EXIT\nexit 3\n'
    )
    done = subprocess.run(["sh", "-c", script], capture_output=True, text=True, env=dict(os.environ))
    assert done.returncode == 3 and not listed.exists()
