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

The address is checked when it is given and before each look (check_url), and again on every
connection dulwich makes (`_pool`): the address a connection really reached must pass the same
rule, so a name that answers differently later cannot send a fetch to this machine or a cloud's
metadata service. Redirects are not followed (a 30x is an error, never a new address). Git's own
settings files and proxy variables are not read.
"""

from __future__ import annotations

import importlib
import importlib.util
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


class TooBig(SaidError):
    """The server sent more than MAX_REPO_BYTES; stopped as the bytes arrived."""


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


def address_allowed(ip_text: str, private_ok: bool) -> bool:
    """Whether a connection may stay on this address: never loopback, link-local or metadata;
    a private one only after the person's yes."""
    from backend.services.ssrf_guard import is_loopback_or_metadata

    try:
        ip = ipaddress.ip_address(str(ip_text or "").split("%")[0])
    except ValueError:
        return False
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return not is_loopback_or_metadata(ip) and (private_ok or not ip.is_private)


def _checked(base: Any, private_ok: bool) -> Any:
    """An urllib3 connection class that refuses an address the rule does not allow, once the
    connection is made (after the name was looked up for it)."""
    from urllib3.exceptions import NewConnectionError

    class Checked(base):  # type: ignore[misc,valid-type]
        def _new_conn(self) -> socket.socket:
            sock = super()._new_conn()
            try:
                peer = str(sock.getpeername()[0])
            except OSError:
                peer = ""
            if not address_allowed(peer, private_ok):
                sock.close()
                raise NewConnectionError(
                    self, f"{self.host} answered from {peer or 'nowhere'}, which Kiboto does not read from"
                )
            return sock

    return Checked


def _pool(private_ok: bool) -> Any:
    """The urllib3 pool manager dulwich talks through: each connection checked (_checked), no
    redirect followed, and the bytes it reads stopped at MAX_REPO_BYTES as they arrive."""
    import urllib3
    from urllib3.connection import HTTPConnection, HTTPSConnection
    from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

    class Plain(HTTPConnectionPool):
        ConnectionCls = _checked(HTTPConnection, private_ok)

    class Secure(HTTPSConnectionPool):
        ConnectionCls = _checked(HTTPSConnection, private_ok)

    class NoRedirects(urllib3.PoolManager):
        got = 0  # bytes read through this manager (one per fetch): stopped at MAX_REPO_BYTES as they arrive

        def urlopen(self, method: str, url: str, redirect: bool = True, **kw: Any) -> Any:
            resp = super().urlopen(method, url, redirect=False, **kw)
            resp.read = self._counted(resp.read)
            return resp

        def _counted(self, read: Any) -> Any:
            def read_some(*args: Any, **kwargs: Any) -> Any:
                data = read(*args, **kwargs)
                self.got += len(data or b"")
                if self.got > MAX_REPO_BYTES:
                    raise TooBig("The repository is larger than 50 MB; Kiboto reads smaller ones.", "git_too_big")
                return data

            return read_some

    manager = NoRedirects(headers={"User-agent": "git/dulwich (Kiboto)"}, cert_reqs="CERT_REQUIRED")
    manager.pool_classes_by_scheme = {"http": Plain, "https": Secure}
    return manager


def _client(url: str, auth: dict[str, str] | None, private_ok: bool) -> tuple[Any, str]:
    """dulwich's client for the address (no git settings file read) and the path on the server."""
    client_mod = _dulwich("dulwich.client")
    return client_mod.get_transport_and_path(url, pool_manager=_pool(private_ok), **_auth(auth))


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


def remote_ref(url: str, ref: str, auth: dict[str, str] | None, private_ok: bool = False) -> str:
    """The id the server names for the branch or tag right now (a light look: nothing is
    downloaded but the list of names). '' when the server has no such branch or tag."""
    client, path = _client(url, auth, private_ok)
    try:
        refs = _refs(client.get_refs(path.encode() if isinstance(path, str) else path))
    except SaidError:  # said already (TooBig): a SaidError is a ValueError, kept as it is
        raise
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


def _clone(url: str, ref: str, auth: dict[str, str] | None, into: str, private_ok: bool = False) -> None:
    """A bare copy of the branch or tag `ref` (the remote's HEAD when empty), one commit deep.

    The copy is made empty first and given a name of its own, then fetched into: dulwich signs each
    ref change with a name, and a container started as a bare numeric user (no passwd entry) has none,
    so its own clone would fail there."""
    repo_mod = _dulwich("dulwich.repo")
    client, path = _client(url, auth, private_ok)
    os.makedirs(into, exist_ok=True)
    repo = repo_mod.Repo.init_bare(into)
    try:
        cfg = repo.get_config()
        cfg.set((b"user",), b"name", b"Kiboto")
        cfg.set((b"user",), b"email", b"kiboto@localhost")
        cfg.write_to_path()
        got = _refs(client.fetch(path.encode() if isinstance(path, str) else path, repo, depth=1))
        want = [f"refs/heads/{ref}".encode(), f"refs/tags/{ref}".encode()] if ref else [b"HEAD"]
        sha = next((got[name] for name in want if got.get(name)), None)
        if sha is None:
            raise KeyError(f"{ref or 'HEAD'} is not in the repository")
        repo.refs[b"HEAD"] = sha
    except SaidError:  # said already (TooBig)
        raise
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


def fetch(
    url: str,
    ref: str,
    auth: dict[str, str] | None,
    path: str,
    also: list[str],
    work: str,
    private_ok: bool = False,
) -> dict[str, Any]:
    """Reads the branch or tag's newest commit into a fresh bare copy under `work`, takes the
    files and removes the copy."""
    os.makedirs(work, mode=0o700, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="clone-", dir=work)
    try:
        _clone(url, ref, auth, os.path.join(tmp, "repo"), private_ok)
        return read(os.path.join(tmp, "repo"), path, also)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
