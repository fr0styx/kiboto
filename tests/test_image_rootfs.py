"""The commit's amd64 image fetched without Docker (scripts/image_rootfs.py) for the graphics-chip
check: the commit's tag, the amd64 manifest whose revision label is that commit, and layers unpacked
safely (only what the check needs, whiteouts applied, nothing written outside or through a link, no
setuid, absolute links kept inside, each layer checked against its digest)."""

import hashlib
import importlib.util
import io
import json
import os
import stat
import tarfile
import urllib.error

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("image_rootfs", os.path.join(ROOT, "scripts", "image_rootfs.py"))
img = importlib.util.module_from_spec(spec)
spec.loader.exec_module(img)

COMMIT = "8622c7071aa0bd5e2f1e3c6a1e5b0a4c9d7e6f10"
LIB = "usr/lib/x86_64-linux-gnu/"


def layer(*members) -> bytes:
    """A gzip tar of (name, kind, data-or-target, mode) members."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, kind, data, mode in members:
            info = tarfile.TarInfo(name)
            info.mode = mode
            if kind == "dir":
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            elif kind in ("sym", "hard"):
                info.type = tarfile.SYMTYPE if kind == "sym" else tarfile.LNKTYPE
                info.linkname = data
                tar.addfile(info)
            else:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def f(name, data=b"x", mode=0o644):
    return (name, "file", data, mode)


def test_the_tag_is_the_commits_short_sha():
    assert img.tag_for(COMMIT) == "sha-8622c70"
    with pytest.raises(img.ImageError):
        img.tag_for("main")


def test_only_what_the_check_needs_is_unpacked_and_whiteouts_apply(tmp_path):
    root = str(tmp_path)
    blob = layer(
        (".", "dir", None, 0o755),  # the image's root folder, as the first entry of a base layer
        f(LIB + "libva.so.2"),
        f(LIB + "old.so"),
        f(LIB + "dri/old_drv_video.so"),
        f("usr/bin/python3.13", b"py", 0o4755),
        f("usr/bin/bash"),
        f("app/backend/main.py"),
        f("usr/share/doc/a"),
        f("opt/kiboto/venv/lib/python3.13/site-packages/av/__init__.py"),
        f("opt/kiboto/venv/lib/python3.13/site-packages/playwright/driver/node"),
    )
    assert img.unpack(io.BytesIO(blob), root) == "sha256:" + hashlib.sha256(blob).hexdigest()
    img.unpack(
        io.BytesIO(layer(f(LIB + ".wh.old.so"), f(LIB + "dri/.wh..wh..opq"), f(LIB + "dri/iHD_drv_video.so"))), root
    )
    have = sorted(os.path.relpath(os.path.join(d, n), root) for d, _, ns in os.walk(root) for n in ns)
    assert have == [
        "opt/kiboto/venv/lib/python3.13/site-packages/av/__init__.py",
        "usr/bin/python3.13",
        LIB + "dri/iHD_drv_video.so",
        LIB + "libva.so.2",
    ]
    mode = os.stat(tmp_path / "usr/bin/python3.13").st_mode
    assert mode & stat.S_IXUSR and not mode & stat.S_ISUID


def test_links_stay_inside_and_nothing_is_written_through_one(tmp_path):
    root = str(tmp_path / "root")
    os.makedirs(root)
    outside = tmp_path / "outside"
    outside.mkdir()
    img.unpack(
        io.BytesIO(
            layer(
                (LIB + "ld.so", "sym", "/" + LIB + "ld-linux-x86-64.so.2", 0o777),
                f(LIB + "ld-linux-x86-64.so.2", b"loader", 0o755),
                (LIB + "libz.so.1", "hard", LIB + "ld-linux-x86-64.so.2", 0o755),
                (LIB + "escape", "sym", "../../../../outside", 0o777),
            )
        ),
        root,
    )
    assert os.readlink(os.path.join(root, LIB, "ld.so")) == "ld-linux-x86-64.so.2"
    with open(os.path.join(root, LIB, "libz.so.1"), "rb") as linked:
        assert linked.read() == b"loader"
    with pytest.raises(img.ImageError):
        img.unpack(io.BytesIO(layer(f(LIB + "escape/planted"))), root)
    assert list(outside.iterdir()) == []
    with pytest.raises(img.ImageError):
        img.unpack(io.BytesIO(layer(f("usr/lib/../../../etc/passwd"))), root)


@pytest.fixture()
def registry(monkeypatch):
    """A registry with this commit's image: an index, the amd64 manifest, its config and one layer."""
    blob = layer(f(LIB + "libva.so.2", b"va"))
    config = json.dumps({"config": {"Labels": {"org.opencontainers.image.revision": COMMIT}}}).encode()
    cfg_digest = "sha256:" + hashlib.sha256(config).hexdigest()
    man = json.dumps(
        {
            "mediaType": img.MANIFEST_TYPES[0],
            "config": {"digest": cfg_digest},
            "layers": [
                {
                    "mediaType": "application/vnd.oci.image.layer.v1.tar+gzip",
                    "digest": "sha256:" + hashlib.sha256(blob).hexdigest(),
                }
            ],
        }
    ).encode()
    man_digest = "sha256:" + hashlib.sha256(man).hexdigest()
    index = {
        "mediaType": img.INDEX_TYPES[0],
        "manifests": [
            {"digest": "sha256:arm", "platform": {"os": "linux", "architecture": "arm64"}},
            {"digest": man_digest, "platform": {"os": "linux", "architecture": "amd64"}},
        ],
    }
    state = {"blobs": {f"manifests/{man_digest}": man, f"blobs/{cfg_digest}": config}, "asked": []}
    state["blobs"]["manifests/sha-8622c70"] = json.dumps(index).encode()
    state["blobs"][f"blobs/{json.loads(man)['layers'][0]['digest']}"] = blob

    def get(path, token, accept=()):
        state["asked"].append(path)
        if path not in state["blobs"]:
            raise urllib.error.HTTPError(path, 404, "not found", {}, None)
        return io.BytesIO(state["blobs"][path])

    monkeypatch.setattr(img, "_get", get)
    monkeypatch.setattr(img, "token", lambda: "anonymous")
    state["man"], state["config"], state["cfg_digest"] = man_digest, config, cfg_digest
    return state


def test_the_commits_amd64_image_is_unpacked_once_and_kept(registry, tmp_path):
    (tmp_path / "older-image").mkdir()
    root = img.fetch(COMMIT, str(tmp_path))
    assert root == os.path.realpath(tmp_path / registry["man"].split(":")[1][:16])
    with open(os.path.join(root, LIB, "libva.so.2"), "rb") as va:
        assert va.read() == b"va"
    assert sorted(os.listdir(tmp_path)) == [os.path.basename(root)]  # the older image's folder went
    assert "blobs/sha256:arm" not in registry["asked"] and "manifests/sha256:arm" not in registry["asked"]
    registry["asked"].clear()
    assert img.fetch(COMMIT, str(tmp_path)) == root
    assert not any(p.startswith("blobs/") and p != f"blobs/{registry['cfg_digest']}" for p in registry["asked"])


def test_no_image_for_the_commit_is_none(registry, tmp_path):
    assert img.fetch("abcdef1234567", str(tmp_path)) is None


def test_an_image_of_another_commit_or_a_changed_layer_is_refused(registry, tmp_path):
    other = json.loads(registry["config"])
    other["config"]["Labels"]["org.opencontainers.image.revision"] = "0" * 40
    registry["blobs"][f"blobs/{registry['cfg_digest']}"] = json.dumps(other).encode()
    with pytest.raises(img.ImageError, match="digest"):  # the config no longer matches its digest
        img.fetch(COMMIT, str(tmp_path))
    registry["blobs"][f"blobs/{registry['cfg_digest']}"] = registry["config"]
    with pytest.raises(img.ImageError, match="revision"):
        img.fetch(COMMIT[:-1] + "1", str(tmp_path))
    man = json.loads(registry["blobs"][f"manifests/{registry['man']}"])
    registry["blobs"][f"blobs/{man['layers'][0]['digest']}"] = layer(f(LIB + "libva.so.2", b"evil"))
    with pytest.raises(img.ImageError, match="layer"):
        img.fetch(COMMIT, str(tmp_path))
    assert os.listdir(tmp_path) == []  # nothing half-unpacked is kept


def test_the_registry_token_does_not_follow_a_redirect_to_storage():
    import urllib.request

    handler = img._NoAuthAcrossHosts()
    req = urllib.request.Request("https://ghcr.io/v2/x/blobs/sha256:1", headers={"Authorization": "Bearer t"})
    moved = handler.redirect_request(req, None, 307, "moved", {}, "https://pkg-containers.example/blob?sig=1")
    assert moved is not None and not moved.has_header("Authorization")
    same = handler.redirect_request(req, None, 307, "moved", {}, "https://ghcr.io/v2/x/blobs/sha256:2")
    assert same is not None and same.has_header("Authorization")
