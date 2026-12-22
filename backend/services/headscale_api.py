"""Talking to Kiboto's own Headscale server on this machine (its design, sections 1 and 6.1).

Kiboto never creates an API key: there is no key to leak, and Headscale's admin API is not reached
over the network at all. It is reached only from this machine:
- 0.29 (what ships now): `headscale <command> -o json`, run inside the server's own container, which
  speaks to the server over its unix socket (gRPC on 0.29);
- 0.30 (when it is final): Headscale's own API, /api/headscale/v0, which 0.30 serves on the same unix
  socket to the local command line without a key. The socket sits in a folder only the server and
  Kiboto may open (0770).

Both answer in the same shapes here (`users`, `nodes`, `create_key`...), so the rest of Kiboto does
not care which one runs. Every value sent is checked first (no value may start with "-", which the
command line would read as an option). Auth keys come back to the caller only: never logged, never
in an error."""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Callable, Iterable
from typing import Any

CONTAINER = "kiboto-headscale"
_ID = re.compile(r"^[0-9]{1,19}$")
_USER = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")
_TAG = re.compile(r"^tag:[a-z0-9][a-z0-9-]{0,62}$")
_AUTH_ID = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
_POLICY = re.compile(r"^/etc/headscale/[a-z0-9._-]{1,64}\.hujson$")
MAX_ROUTES = 32  # a home has a few networks; more is not something Kiboto asked for
MAX_KEY_MINUTES = 24 * 60

Run = Callable[[list[str]], tuple[int, str]]
Call = Callable[[str, str, Any], tuple[int, Any]]


class HeadscaleApiError(RuntimeError):
    """The server did not do what was asked, in words the page can show."""


def _need(rx: re.Pattern[str], value: Any, what: str) -> str:
    text = str(value if value is not None else "")
    if not rx.fullmatch(text):
        raise ValueError(f"Not a valid {what}.")
    return text


def _display(name: str) -> str:
    text = " ".join(str(name or "").split())[:64]
    if text.startswith("-") or any(ord(c) < 32 for c in text):
        raise ValueError("Not a valid display name.")
    return text


def _ts(value: Any) -> float:
    """A time as Headscale sends it ({"seconds": n} on 0.29, RFC 3339 on 0.30) as seconds; 0 when unset."""
    if isinstance(value, dict):
        try:
            return float(value.get("seconds") or 0)
        except (TypeError, ValueError):
            return 0.0
    if isinstance(value, str) and value:
        try:
            t = dt.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return 0.0
        return t if t > 0 else 0.0
    return 0.0


def user(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(raw.get("id") or ""),
        "name": str(raw.get("name") or ""),
        "display_name": str(raw.get("display_name") or raw.get("displayName") or ""),
    }


def node(raw: dict[str, Any]) -> dict[str, Any]:
    """One device. 0.29 calls the hostname `name` and the chosen name `given_name`; 0.30 says
    `hostname` and `name` (its changelog: "name of a node changes meaning")."""
    v030 = "hostname" in raw or "ipAddresses" in raw or "lastSeen" in raw
    found = raw.get("owner")
    owner: dict[str, Any] = found if isinstance(found, dict) else {}
    u = raw.get("user")
    u = u if isinstance(u, dict) else owner.get("user")
    u = u if isinstance(u, dict) else {}
    tags = raw.get("tags") or owner.get("tags") or raw.get("forced_tags") or raw.get("valid_tags") or []
    return {
        "id": str(raw.get("id") or ""),
        "name": str((raw.get("name") if v030 else raw.get("given_name")) or raw.get("name") or ""),
        "hostname": str((raw.get("hostname") if v030 else raw.get("name")) or ""),
        "user": str(u.get("name") or ""),
        "user_id": str(u.get("id") or ""),
        "tags": [str(t) for t in tags if isinstance(t, str)],
        "ips": [str(a) for a in (raw.get("ip_addresses") or raw.get("ipAddresses") or []) if isinstance(a, str)],
        "online": bool(raw.get("online")),
        "last_seen": _ts(raw.get("last_seen") or raw.get("lastSeen")),
        "expiry": max(_ts(raw.get("expiry")), 0.0),  # when its sign-in ends; 0: never
        # the routes it offers (0.29 snake_case, 0.30 camelCase) and those the server let it serve (H6)
        "announced": _prefixes(raw.get("available_routes") or raw.get("availableRoutes")),
        "approved": _prefixes(raw.get("approved_routes") or raw.get("approvedRoutes")),
    }


def _prefixes(found: Any) -> list[str]:
    return sorted({str(r) for r in found if isinstance(r, str)}) if isinstance(found, list) else []


def routes(prefixes: Iterable[str]) -> list[str]:
    """Network prefixes in the form Headscale keeps them (192.0.2.0/24, ::/0); ValueError for anything
    else, so nothing that looks like an option reaches the command line."""
    import ipaddress

    out = []
    for p in prefixes:
        text = str(p or "").strip()
        try:
            net = ipaddress.ip_network(text, strict=True)
        except ValueError:
            raise ValueError("Not a valid network.") from None
        out.append(str(net))
    if len(out) > MAX_ROUTES:
        raise ValueError("Too many networks.")
    return sorted(set(out))


def _items(doc: Any, key: str) -> list[dict[str, Any]]:
    rows = doc.get(key) if isinstance(doc, dict) else doc
    return [r for r in rows or [] if isinstance(r, dict)] if isinstance(rows, list) else []


def _key(doc: Any) -> dict[str, Any]:
    if not isinstance(doc, dict):
        raise HeadscaleApiError("Headscale made no key.")
    doc = doc.get("authKey") if isinstance(doc.get("authKey"), dict) else doc
    secret = str(doc.get("key") or "")
    if not secret:
        raise HeadscaleApiError("Headscale made no key.")
    return {"id": str(doc.get("id") or ""), "key": secret, "expires": _ts(doc.get("expiration") or doc.get("expiry"))}


def _tags(tags: Iterable[str]) -> list[str]:
    return [_need(_TAG, t, "tag") for t in tags]


def _minutes(minutes: int) -> int:
    if not isinstance(minutes, int) or not 1 <= minutes <= MAX_KEY_MINUTES:
        raise ValueError("A key lasts between 1 minute and a day.")
    return minutes


def _exec(argv: list[str]) -> tuple[int, str]:
    from backend.docker_client import execute_in_container

    res = execute_in_container(CONTAINER, argv)
    if not res.get("success"):
        return 1, "The remote access server is not running."
    return int(res.get("exit_code") or 0), str(res.get("output") or "")


def _first_json(out: str) -> Any:
    """The JSON in the command's output (a warning line may come before it)."""
    starts = [i for i in (out.find("{"), out.find("[")) if i >= 0]
    if not starts:
        raise ValueError("no JSON")
    return json.loads(out[min(starts) :])


class Exec029:
    """Headscale 0.29: its command line inside the container."""

    def __init__(self, run: Run | None = None):
        self.run = run or _exec

    def _json(self, *args: str, secret: bool = False) -> Any:
        code, out = self.run(["headscale", *args, "-o", "json"])
        if code != 0:
            # an error never holds a key; a refused command says why on its last line
            first = "" if secret else (out.strip().splitlines() or [""])[-1][:200]
            raise HeadscaleApiError(f"Headscale refused {args[0]} {args[1]}" + (f": {first}" if first else "."))
        try:
            return _first_json(out)
        except ValueError:
            raise HeadscaleApiError("Headscale's answer could not be read.") from None

    def ping(self) -> bool:
        try:
            self._json("users", "list")
        except HeadscaleApiError:
            return False
        return True

    def users(self) -> list[dict[str, Any]]:
        return [user(u) for u in _items(self._json("users", "list"), "users")]

    def create_user(self, name: str, display_name: str = "") -> dict[str, Any]:
        args = ["users", "create", _need(_USER, name, "user name")]
        shown = _display(display_name)
        if shown:
            args += ["--display-name", shown]
        doc = self._json(*args)
        return user(doc if isinstance(doc, dict) else {})

    def delete_user(self, user_id: str) -> None:
        """Removes a person's Headscale user (their devices first: Headscale keeps a user that has some)."""
        self._json("users", "destroy", "--identifier", _need(_ID, user_id, "user id"), "--force")

    def nodes(self) -> list[dict[str, Any]]:
        return [node(n) for n in _items(self._json("nodes", "list"), "nodes")]

    def create_key(self, user_id: str = "", tags: Iterable[str] = (), minutes: int = 15) -> dict[str, Any]:
        """A single-use, pre-approved key: for one person's device (user_id) or a tagged machine."""
        args = ["preauthkeys", "create", "--expiration", f"{_minutes(minutes)}m"]
        if user_id:
            args += ["--user", _need(_ID, user_id, "user id")]
        wanted = _tags(tags)
        if wanted:
            args += ["--tags", ",".join(wanted)]
        if not user_id and not wanted:
            raise ValueError("A key is for a person or for tags.")
        return _key(self._json(*args, secret=True))

    def expire_key(self, key_id: str) -> None:
        self._json("preauthkeys", "expire", "--id", _need(_ID, key_id, "key id"))

    def expire_node(self, node_id: str) -> None:
        self._json("nodes", "expire", "--identifier", _need(_ID, node_id, "device id"))

    def delete_node(self, node_id: str) -> None:
        self._json("nodes", "delete", "--identifier", _need(_ID, node_id, "device id"), "--force")

    def approve_routes(self, node_id: str, prefixes: Iterable[str]) -> None:
        """Exactly these routes may the device serve (an empty list takes every approval away)."""
        wanted = ",".join(routes(prefixes))
        self._json("nodes", "approve-routes", "--identifier", _need(_ID, node_id, "device id"), f"--routes={wanted}")

    def register(self, auth_id: str, user_name: str) -> dict[str, Any]:
        doc = self._json(
            "auth",
            "register",
            "--auth-id",
            _need(_AUTH_ID, auth_id, "sign-in code"),
            "--user",
            _need(_USER, user_name, "user name"),
        )
        return node(doc if isinstance(doc, dict) else {})

    def check_policy(self, path: str) -> str:
        """ "" when the policy file is good, else what Headscale said is wrong with it."""
        code, out = self.run(
            [
                "headscale",
                "policy",
                "check",
                "--bypass-grpc-and-access-database-directly",
                "-f",
                _need(_POLICY, path, "policy file"),
            ]
        )
        return "" if code == 0 else (out.strip()[-400:] or "The policy was refused.")


def _socket_call(socket_path: str) -> Call:
    def call(method: str, path: str, body: Any) -> tuple[int, Any]:
        from backend.docker_client import UnixHTTPConnection

        conn = UnixHTTPConnection(socket_path, timeout=10.0)
        try:
            data = json.dumps(body).encode() if body is not None else None
            conn.request(method, "/api/headscale/v0" + path, body=data, headers={"Content-Type": "application/json"})
            res = conn.getresponse()
            raw = res.read(4 << 20).decode("utf-8", "replace")
        except OSError:
            return 0, None
        finally:
            conn.close()
        try:
            return res.status, json.loads(raw) if raw.strip() else None
        except ValueError:
            return res.status, None

    return call


class Socket030:
    """Headscale 0.30: /api/headscale/v0 on its unix socket (shapes from its changelog; checked against
    the real 0.30 when Kiboto moves to it)."""

    def __init__(self, socket_path: str, call: Call | None = None):
        self.call = call or _socket_call(socket_path)

    def _do(self, method: str, path: str, body: Any = None, ok: tuple[int, ...] = (200,), secret: bool = False) -> Any:
        status, doc = self.call(method, path, body)
        if status not in ok:
            detail = "" if secret or not isinstance(doc, dict) else str(doc.get("detail") or "")[:200]
            if not status:
                raise HeadscaleApiError("The remote access server is not running.")
            raise HeadscaleApiError(
                f"Headscale refused {method} {path.split('?')[0]}" + (f": {detail}" if detail else ".")
            )
        return doc

    def _paged(self, path: str, key: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        token = ""
        for _ in range(100):  # at most 100 pages
            sep = "&" if "?" in path else "?"
            doc = self._do("GET", path + (f"{sep}pageToken={token}" if token else ""))
            out += _items(doc, key)
            token = str((doc or {}).get("nextPageToken") or "") if isinstance(doc, dict) else ""
            if not re.fullmatch(r"[A-Za-z0-9_=-]{1,256}", token):
                break
        return out

    def ping(self) -> bool:
        try:
            self._do("GET", "/health")
        except HeadscaleApiError:
            return False
        return True

    def users(self) -> list[dict[str, Any]]:
        return [user(u) for u in self._paged("/users", "users")]

    def create_user(self, name: str, display_name: str = "") -> dict[str, Any]:
        body: dict[str, Any] = {"name": _need(_USER, name, "user name")}
        shown = _display(display_name)
        if shown:
            body["displayName"] = shown
        doc = self._do("POST", "/users", body, ok=(201,))
        return user(doc.get("user", doc) if isinstance(doc, dict) else {})

    def delete_user(self, user_id: str) -> None:
        self._do("DELETE", f"/users/{_need(_ID, user_id, 'user id')}", ok=(200, 204))

    def nodes(self) -> list[dict[str, Any]]:
        return [node(n) for n in self._paged("/nodes", "nodes")]

    def create_key(self, user_id: str = "", tags: Iterable[str] = (), minutes: int = 15) -> dict[str, Any]:
        until = dt.datetime.now(dt.UTC) + dt.timedelta(minutes=_minutes(minutes))
        body: dict[str, Any] = {"reusable": False, "ephemeral": False, "expiry": until.strftime("%Y-%m-%dT%H:%M:%SZ")}
        if user_id:
            body["userId"] = _need(_ID, user_id, "user id")
        wanted = _tags(tags)
        if wanted:
            body["tags"] = wanted
        if not user_id and not wanted:
            raise ValueError("A key is for a person or for tags.")
        return _key(self._do("POST", "/auth-keys", body, ok=(201,), secret=True))

    def expire_key(self, key_id: str) -> None:
        self._do("DELETE", f"/auth-keys/{_need(_ID, key_id, 'key id')}", ok=(200, 204))

    def expire_node(self, node_id: str) -> None:
        self._do("POST", f"/nodes/{_need(_ID, node_id, 'device id')}/expire", ok=(200, 204))

    def delete_node(self, node_id: str) -> None:
        self._do("DELETE", f"/nodes/{_need(_ID, node_id, 'device id')}", ok=(200, 204))

    def approve_routes(self, node_id: str, prefixes: Iterable[str]) -> None:
        body = {"routes": routes(prefixes)}
        self._do("POST", f"/nodes/{_need(_ID, node_id, 'device id')}/approve_routes", body, ok=(200, 204))

    def register(self, auth_id: str, user_id: str) -> dict[str, Any]:
        doc = self._do(
            "POST",
            f"/auth-requests/{_need(_AUTH_ID, auth_id, 'sign-in code')}/register",
            {"userId": _need(_ID, user_id, "user id")},
            ok=(201,),
        )
        return node(doc.get("node", doc) if isinstance(doc, dict) else {})


def adapter(minor: str, socket_path: str = "") -> Exec029 | Socket030:
    """The way to the server for this Headscale version."""
    if minor == "0.29":
        return Exec029()
    if minor == "0.30":
        return Socket030(socket_path)
    raise ValueError(f"Kiboto has no adapter for Headscale {minor}.")
