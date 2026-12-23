"""The files of the amd64 Kiboto image built for one commit, fetched without Docker.

The hardware runner has no Docker socket (docs/HARDWARE_RUNNER.md), so the graphics-chip check
(scripts/hardware_chip_check.py) reads the image straight from the registry: the anonymous pull
token, the image by its commit's tag (sha-<7 characters>, as CI publishes it), the amd64 manifest,
its config (whose revision label must be that commit) and its layers, each checked against its
digest. Only what running the image's Python with its FFmpeg and PyAV needs is unpacked (KEEP);
whiteouts are applied layer by layer, nothing is written outside the folder, no link is followed
while writing and no file keeps a setuid bit. An absolute link points inside the folder.

    fetch(commit, folder) -> the unpacked image's folder, or None when no image has that tag

Standard library only: it runs on the runner's own Python.
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import shutil
import stat
import tarfile
import urllib.error
import urllib.parse
import urllib.request

REGISTRY = "ghcr.io"
REPO = "fr0styx/kiboto"
INDEX_TYPES = (
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
)
MANIFEST_TYPES = (
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
)
# what the image's Python, FFmpeg, PyAV and the VA-API driver need (Debian keeps /lib in /usr/lib)
KEEP = ("usr/lib/", "usr/bin/python3", "opt/kiboto/venv/lib/")
SKIP = ("opt/kiboto/venv/lib/python3.13/site-packages/playwright/", "usr/lib/jvm/")
DONE = ".complete"


class ImageError(Exception):
    """The registry answered with something that is not this commit's image."""


def tag_for(commit: str) -> str:
    """CI's tag for a commit's image (docker/metadata-action type=sha,format=short)."""
    if len(commit) < 7 or any(c not in "0123456789abcdef" for c in commit.lower()):
        raise ImageError("not a commit id")
    return "sha-" + commit.lower()[:7]


def kept(name: str) -> bool:
    return name.startswith(KEEP) and not name.startswith(SKIP)


class _NoAuthAcrossHosts(urllib.request.HTTPRedirectHandler):
    """Blobs redirect to a storage host: the registry's token is not sent there."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).netloc != urllib.parse.urlsplit(req.full_url).netloc:
            new.remove_header("Authorization")
        return new


_opener = urllib.request.build_opener(_NoAuthAcrossHosts)


def _get(path: str, token: str, accept: tuple[str, ...] = ()):
    headers = {"Authorization": f"Bearer {token}"}
    if accept:
        headers["Accept"] = ", ".join(accept)
    return _opener.open(urllib.request.Request(f"https://{REGISTRY}/v2/{REPO}/{path}", headers=headers), timeout=60)


def _json(path: str, token: str, accept: tuple[str, ...] = (), digest: str = "") -> dict:
    with _get(path, token, accept) as r:
        raw = r.read()
    if digest and "sha256:" + hashlib.sha256(raw).hexdigest() != digest:
        raise ImageError("a manifest does not match its digest")
    return json.loads(raw)


def token() -> str:
    q = urllib.parse.urlencode({"service": REGISTRY, "scope": f"repository:{REPO}:pull"})
    with _opener.open(f"https://{REGISTRY}/token?{q}", timeout=60) as r:
        return json.load(r)["token"]


def manifest(commit: str, tok: str) -> dict | None:
    """The amd64 manifest of the commit's image (with its digest under "_digest"), None when the
    image was not published (yet): CI tags a commit only once its checks passed."""
    try:
        top = _json(f"manifests/{tag_for(commit)}", tok, INDEX_TYPES + MANIFEST_TYPES)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    digest = ""
    if top.get("mediaType") in INDEX_TYPES or "manifests" in top:
        found = [
            m["digest"]
            for m in top.get("manifests", [])
            if m.get("platform", {}).get("os") == "linux" and m.get("platform", {}).get("architecture") == "amd64"
        ]
        if not found:
            raise ImageError("the image has no amd64 build")
        digest = found[0]
        top = _json(f"manifests/{digest}", tok, MANIFEST_TYPES, digest)
    config = _json(f"blobs/{top['config']['digest']}", tok, digest=top["config"]["digest"])
    labels = (config.get("config") or {}).get("Labels") or {}
    if labels.get("org.opencontainers.image.revision") != commit:
        raise ImageError("the image's revision label is not this commit")
    top["_digest"] = digest or top["config"]["digest"]
    return top


class _Hashing:
    """A blob read as it arrives, its sha256 kept."""

    def __init__(self, raw):
        self.raw, self.sha = raw, hashlib.sha256()

    def read(self, n: int = -1) -> bytes:
        data = self.raw.read(n)
        self.sha.update(data)
        return data

    def drain(self) -> str:
        while self.read(1 << 20):
            pass
        return "sha256:" + self.sha.hexdigest()


def _inside(root: str, path: str) -> bool:
    real = os.path.realpath(path)
    return real == root or real.startswith(root + os.sep)


def _clear(path: str) -> None:
    if os.path.islink(path) or os.path.isfile(path):
        os.unlink(path)
    elif os.path.isdir(path):
        shutil.rmtree(path)


def _whiteout(root: str, name: str) -> None:
    parent, base = posixpath.split(name)
    where = os.path.join(root, parent)
    if not _inside(root, where) or not os.path.isdir(where) or os.path.islink(where):
        return
    if base == ".wh..wh..opq":  # the folder is replaced: what lower layers put there goes
        for entry in os.listdir(where):
            _clear(os.path.join(where, entry))
    else:
        _clear(os.path.join(where, base[len(".wh.") :]))


def _member(root: str, tar: tarfile.TarFile, m: tarfile.TarInfo) -> None:
    name = posixpath.normpath(m.name.lstrip("/"))
    if name == ".":  # the image's own root folder
        return
    if name.startswith("../") or name == "..":
        raise ImageError("a layer names a path outside the image")
    if posixpath.basename(name).startswith(".wh."):
        if kept(name):
            _whiteout(root, name)
        return
    if not kept(name + ("/" if m.isdir() else "")):
        return
    dest = os.path.join(root, name)
    parent = os.path.dirname(dest)
    if not _inside(root, parent):  # checked before any folder is made: links already there resolved
        raise ImageError("a layer writes through a link")
    os.makedirs(parent, exist_ok=True)
    if m.isdir():
        if os.path.islink(dest) or (os.path.exists(dest) and not os.path.isdir(dest)):
            _clear(dest)
        os.makedirs(dest, exist_ok=True)
        os.chmod(dest, (m.mode & 0o755) | 0o700)
        return
    if os.path.lexists(dest):
        _clear(dest)
    if m.issym():
        target = m.linkname
        if target.startswith("/"):  # inside the image, not on the runner
            target = os.path.relpath(os.path.join(root, target.lstrip("/")), parent)
        os.symlink(target, dest)
    elif m.islnk():
        src = os.path.join(root, posixpath.normpath(m.linkname.lstrip("/")))
        if _inside(root, src) and os.path.isfile(src) and not os.path.islink(src):
            os.link(src, dest)
    elif m.isfile():
        f = tar.extractfile(m)
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "wb") as out:
            if f is not None:
                shutil.copyfileobj(f, out, 1 << 20)
        os.chmod(dest, (m.mode & 0o755) | stat.S_IRUSR | stat.S_IWUSR)


def unpack(layer, root: str) -> str:
    """One gzip layer (a file-like object) applied to root; returns its sha256 digest."""
    src = _Hashing(layer)
    with tarfile.open(fileobj=src, mode="r|gz") as tar:  # type: ignore[call-overload]
        for m in tar:
            _member(root, tar, m)
    return src.drain()


def fetch(commit: str, folder: str) -> str | None:
    """The commit's amd64 image unpacked under folder/<digest>, kept for the next run on the same
    image (other images' folders are removed first); None when no image has the commit's tag."""
    tok = token()
    man = manifest(commit, tok)
    if man is None:
        return None
    root = os.path.realpath(os.path.join(folder, man["_digest"].split(":")[-1][:16]))
    os.makedirs(folder, exist_ok=True)
    for old in os.listdir(folder):
        if os.path.join(os.path.realpath(folder), old) != root:
            _clear(os.path.join(folder, old))
    if os.path.exists(os.path.join(root, DONE)):
        return root
    _clear(root)
    os.makedirs(root)
    for layer in man["layers"]:
        if not layer.get("mediaType", "").endswith(("tar+gzip", "tar.gzip")):
            raise ImageError("a layer is not a gzip tar")
        with _get(f"blobs/{layer['digest']}", tok) as r:
            if unpack(r, root) != layer["digest"]:
                _clear(root)
                raise ImageError("a layer does not match its digest")
    with open(os.path.join(root, DONE), "w", encoding="utf-8") as f:
        f.write(man["_digest"] + "\n")
    return root
