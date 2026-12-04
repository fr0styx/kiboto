"""An app's Compose file from a Git repository, without a git program (ADR 0011).

Read with dulwich, a Git client written in Python (Apache-2.0 or GPL-2.0-or-later; hash-locked in
requirements.lock). Kiboto never runs anything from a repository:

- the copy is bare (no working tree): no hooks, no filters, no LFS, no submodules are followed;
- only regular files are read, straight from the commit's tree; a link or a submodule where a file
  is asked for is refused, and names are single path parts (no "..", no ".git");
- the copy is depth 1 and at most MAX_REPO_BYTES; it is made in Kiboto's data folder and removed
  once the files are read.

Addresses are https (http only for an address on the home network, after a person's yes). A
private address (a Gitea on the NAS) needs that yes; loopback, link-local and cloud metadata
addresses are refused. Credentials are a read-only token, given to dulwich as the password; they
never go into the address. SSH addresses are refused: the image has no ssh program.
"""

from __future__ import annotations

import importlib
import importlib.util
import io
import ipaddress
import os
import shutil
import socket
import stat
import tempfile
from typing import Any
from urllib.parse import urlsplit

from backend.config import logger
from backend.errors import SaidError

MAX_REPO_BYTES = 50 * 1024 * 1024
MAX_FILE_BYTES = 1024 * 1024
MAX_ALSO_BYTES = 5 * 1024 * 1024
MAX_ALSO_FILES = 200
MAX_ALSO = 10
COMPOSE_ENDINGS = (".yml", ".yaml")


class PrivateAddress(SaidError):
    """The repository is on the home network; a person confirms that once."""


def available() -> bool:
    """Whether dulwich is in this build."""
    return importlib.util.find_spec("dulwich") is not None


def _dulwich(name: str) -> Any:
    if not available():
        raise SaidError("Git support is not in this build of Kiboto.", "git_not_here")
    return importlib.import_module(name)


_FAILURE_KINDS = (
    ("dulwich.errors", ("GitProtocolError", "NotGitRepository", "ObjectFormatException", "ChecksumMismatch")),
    ("dulwich.client", ("HTTPUnauthorized", "HTTPProxyUnauthorized")),  # gitleaks:allow (exception class names)
    ("urllib3.exceptions", ("HTTPError",)),
)


def _failures() -> tuple[type[BaseException], ...]:
    """What dulwich raises when a server is not there, refuses the token or answers nonsense: its
    own kinds, urllib3's and the plain ones (a branch it does not have is a KeyError)."""
    kinds: list[type[BaseException]] = [OSError, ValueError, LookupError]
    for module, names in _FAILURE_KINDS:
        try:
            found = importlib.import_module(module)
        except ImportError:
            continue
        kinds += [k for k in (getattr(found, n, None) for n in names) if isinstance(k, type)]
    return tuple(kinds)


# ---------------------------------------------------------------- addresses and paths


def _ips(host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    try:
        return [ipaddress.ip_address(host)]
    except ValueError:
        logger.debug("[Git apps] %s is a name, not an address", host)
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, OSError):
        return []
    out = []
    for info in infos:
        try:
            out.append(ipaddress.ip_address(str(info[4][0]).split("%")[0]))
        except ValueError:
            continue
    return out


def check_url(url: str, private_ok: bool) -> str:
    """The address as it is kept; SaidError when it cannot be used, PrivateAddress when it is on
    the home network and nobody said yes yet."""
    from backend.services.ssrf_guard import is_loopback_or_metadata

    text = (url or "").strip()
    if text.startswith(("git@", "ssh://")):
        raise SaidError("SSH addresses are not supported; use the https address with a read-only token.", "git_no_ssh")
    parts = urlsplit(text)
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise SaidError("Use the repository's https address.", "git_url_https")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise SaidError("Leave names, tokens and ? out of the address; put a token in its own field.", "git_url_plain")
    ips = _ips(parts.hostname)
    if not ips:
        raise SaidError(f"{parts.hostname} could not be found.", "git_url_unknown", host=parts.hostname)
    if any(is_loopback_or_metadata(ip) for ip in ips):
        raise SaidError("That address points at this machine itself and cannot be used.", "git_url_refused")
    private = any(ip.is_private for ip in ips)
    if parts.scheme == "http" and not private:
        raise SaidError("Use the repository's https address.", "git_url_https")
    if private and not private_ok:
        raise PrivateAddress(
            f"{parts.hostname} is on your home network. Confirm that Kiboto may read from it.",
            "git_url_private",
            host=parts.hostname,
        )
    return text


def clean_path(path: str, what: str = "file") -> str:
    """A path inside the repository: parts separated by /, none empty, '.', '..' or '.git'."""
    raw = (path or "").strip().replace("\\", "/")
    while raw.startswith("./"):
        raw = raw[2:]
    raw = raw.rstrip("/") if what == "folder" else raw
    parts = raw.split("/")
    if not raw or len(raw) > 255 or "\x00" in raw or raw.startswith("/"):
        raise SaidError(f"'{path}' is not a path in the repository.", "git_path_bad", path=path)
    if any(p in ("", ".", "..", ".git") for p in parts):
        raise SaidError(f"'{path}' is not a path in the repository.", "git_path_bad", path=path)
    return raw


def compose_path(path: str) -> str:
    raw = clean_path(path)
    if not raw.lower().endswith(COMPOSE_ENDINGS):
        raise SaidError("The Compose file ends in .yml or .yaml.", "git_path_compose")
    return raw


# ---------------------------------------------------------------- talking to the server


def _auth(auth: dict[str, str] | None) -> dict[str, str]:
    if not auth or not auth.get("token"):
        return {}
    return {"username": auth.get("username") or "git", "password": auth["token"]}


def _refs(result: Any) -> dict[bytes, bytes]:
    refs = getattr(result, "refs", result)  # newer dulwich answers with an object, older with a dict
    return dict(refs or {})


def remote_ref(url: str, ref: str, auth: dict[str, str] | None) -> str:
    """The id the server names for the branch or tag right now (a light look: nothing is
    downloaded but the list of names). '' when the server has no such branch or tag."""
    porcelain = _dulwich("dulwich.porcelain")
    try:
        refs = _refs(porcelain.ls_remote(url, **_auth(auth)))
    except _failures() as e:
        raise SaidError(f"The repository could not be read: {e}", "git_no_answer", error=f"{e}") from e
    if not ref:
        return (refs.get(b"HEAD") or b"").decode()
    name = ref.encode()
    for key in (b"refs/heads/" + name, b"refs/tags/" + name + b"^{}", b"refs/tags/" + name):
        if key in refs:
            return refs[key].decode()
    return ""


def _tree_size(folder: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(folder):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                continue
    return total


def _clone(url: str, ref: str, auth: dict[str, str] | None, into: str) -> None:
    """A bare copy of the branch or tag `ref` (the remote's HEAD when empty), one commit deep.

    The copy is made empty first and given a name of its own, then fetched into: dulwich signs each
    ref change with a name, and a container started as a bare numeric user (no passwd entry) has none,
    so its own clone would fail there."""
    porcelain = _dulwich("dulwich.porcelain")
    repo_mod = _dulwich("dulwich.repo")
    os.makedirs(into, exist_ok=True)
    repo = repo_mod.Repo.init_bare(into)
    try:
        cfg = repo.get_config()
        cfg.set((b"user",), b"name", b"Kiboto")
        cfg.set((b"user",), b"email", b"kiboto@localhost")
        cfg.write_to_path()
        got = porcelain.fetch(repo, url, depth=1, outstream=io.StringIO(), errstream=io.BytesIO(), **_auth(auth)).refs
        want = [f"refs/heads/{ref}".encode(), f"refs/tags/{ref}".encode()] if ref else [b"HEAD"]
        sha = next((got[name] for name in want if got.get(name)), None)
        if sha is None:
            raise KeyError(f"{ref or 'HEAD'} is not in the repository")
        repo.refs[b"HEAD"] = sha
    except _failures() as e:
        raise SaidError(f"The repository could not be read: {e}", "git_no_answer", error=f"{e}") from e
    finally:
        repo.close()
    if _tree_size(into) > MAX_REPO_BYTES:
        raise SaidError("The repository is larger than 50 MB; Kiboto reads smaller ones.", "git_too_big")


# ---------------------------------------------------------------- reading the commit


def _commit_of(repo: Any) -> Any:
    obj = repo[repo.head()]
    while getattr(obj, "type_name", b"") == b"tag":  # a tag points at the commit
        obj = repo[obj.object[1]]
    return obj


def _entry(repo: Any, tree_id: bytes, parts: list[str]) -> tuple[int, bytes]:
    mode, sha = stat.S_IFDIR, tree_id
    for part in parts:
        if not stat.S_ISDIR(mode):
            raise KeyError(part)
        mode, sha = repo[sha][part.encode()]
    return mode, sha


def _blob(repo: Any, tree_id: bytes, path: str, limit: int) -> bytes:
    try:
        mode, sha = _entry(repo, tree_id, path.split("/"))
    except KeyError:
        raise SaidError(f"{path} is not in the repository.", "git_path_missing", path=path) from None
    if not stat.S_ISREG(mode):
        raise SaidError(f"{path} is not a plain file (a link or a folder).", "git_path_not_file", path=path)
    data = repo[sha].data
    if len(data) > limit:
        raise SaidError(f"{path} is too large.", "git_file_too_big", path=path)
    return data


def _folder(repo: Any, tree_id: bytes, path: str, out: dict[str, bytes]) -> None:
    """Every plain file below a folder of the repository, by its path; links and submodules are
    left out, sizes and counts are capped."""
    try:
        mode, sha = _entry(repo, tree_id, path.split("/"))
    except KeyError:
        raise SaidError(f"{path} is not in the repository.", "git_path_missing", path=path) from None
    if stat.S_ISREG(mode):
        out[path] = _blob(repo, tree_id, path, MAX_FILE_BYTES)
        return
    if not stat.S_ISDIR(mode):
        return
    for item in repo[sha].items():
        name = item.path.decode("utf-8", "replace")
        if name in (".", "..", ".git") or "/" in name:
            continue
        child = f"{path}/{name}"
        if stat.S_ISDIR(item.mode):
            _folder(repo, tree_id, child, out)
        elif stat.S_ISREG(item.mode):
            out[child] = repo[item.sha].data
        if len(out) > MAX_ALSO_FILES or sum(len(v) for v in out.values()) > MAX_ALSO_BYTES:
            raise SaidError("The extra files are more than 200 files or 5 MB.", "git_also_too_big")


def _beside(path: str, rel: str) -> str:
    folder = path.rsplit("/", 1)[0] if "/" in path else ""
    return f"{folder}/{rel}" if folder else rel


def read(repo_dir: str, path: str, also: list[str]) -> dict[str, Any]:
    """The commit and files of a bare copy: {commit, message, when, compose, also, env_example}.
    `also` paths are next to the Compose file and come back by that relative path."""
    repo_mod = _dulwich("dulwich.repo")
    repo = repo_mod.Repo(repo_dir)
    try:
        commit = _commit_of(repo)
        tree = commit.tree
        compose = _blob(repo, tree, path, MAX_FILE_BYTES).decode("utf-8", "replace")
        extra: dict[str, bytes] = {}
        for rel in also:
            got: dict[str, bytes] = {}
            _folder(repo, tree, _beside(path, rel), got)
            prefix = _beside(path, "")
            extra.update({k[len(prefix) :]: v for k, v in got.items()})
        try:
            example = _blob(repo, tree, _beside(path, ".env.example"), 64 * 1024).decode("utf-8", "replace")
        except SaidError:
            example = None
        message = commit.message.decode("utf-8", "replace").strip()
        return {
            "commit": commit.id.decode(),
            "message": message.splitlines()[0][:200] if message else "",
            "when": int(getattr(commit, "commit_time", 0) or 0),
            "compose": compose,
            "also": extra,
            "env_example": example,
        }
    finally:
        repo.close()


def fetch(url: str, ref: str, auth: dict[str, str] | None, path: str, also: list[str], work: str) -> dict[str, Any]:
    """Reads the branch or tag's newest commit into a fresh bare copy under `work`, takes the
    files and removes the copy."""
    os.makedirs(work, mode=0o700, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="clone-", dir=work)
    try:
        _clone(url, ref, auth, os.path.join(tmp, "repo"))
        return read(os.path.join(tmp, "repo"), path, also)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
