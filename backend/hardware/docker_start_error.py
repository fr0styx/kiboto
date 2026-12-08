"""Why an app did not start, in words a person can act on (P1-2).

When Docker cannot start a container it keeps the reason in the container's State.Error and
answers the start request with the same message: "driver failed programming external connectivity
on endpoint web (…): Bind for 0.0.0.0:8080 failed: port is already allocated", or "invalid mount
config for type "bind": bind source path does not exist: /mnt/x". The details window said only
"Not started yet" or an exit code. This module reads the two causes a household meets most (a port
another app or program holds, a folder that is not there) out of that message; anything else is
kept as Docker wrote it, so the page can still show it.

Nothing here talks to Docker: the list of apps to find a port's holder in is handed over.
"""

from __future__ import annotations

import re
from typing import Any

MAX_TEXT = 300
_IP = r"(?P<ip>\[[0-9a-fA-F:.]*\]|[0-9.]*|[0-9a-fA-F:]*::[0-9a-fA-F:]*)"
# the shapes Docker words a taken port in, from Docker 20 to 28 and Docker Desktop
_PORT = (
    # another container holds it (Docker's own port allocator)
    re.compile(rf"Bind for {_IP}:(?P<port>\d{{1,5}}) failed: port is already allocated"),
    # a program of the machine holds it (docker-proxy could not listen)
    re.compile(rf"listen (?P<proto>tcp|udp)[46]? {_IP}:(?P<port>\d{{1,5}}): bind: address already in use"),
    # Docker 28: "failed to bind host port for 0.0.0.0:8080:172.18.0.2:80/tcp: address already in use"
    re.compile(
        rf"failed to bind host port (?:for )?{_IP}:(?P<port>\d{{1,5}}):\S*?/(?P<proto>tcp|udp|sctp): address already in use"
    ),
    # Docker Desktop: "Ports are not available: exposing port TCP 0.0.0.0:8080 -> 0.0.0.0:0: listen tcp …"
    re.compile(rf"Ports are not available: exposing port (?P<proto>TCP|UDP) {_IP}:(?P<port>\d{{1,5}})"),
)
_FOLDER = (
    re.compile(r"bind source path does not exist: (?P<path>/[^\s'\"]+)"),
    # a -v bind Docker tried to make and could not (a missing disk, a read-only parent)
    re.compile(r"error while creating mount source path '(?P<path>/[^']+)'"),
)


def _clean_path(path: str) -> str:
    return path.rstrip(".,;:)")


def explain(text: Any) -> dict[str, Any] | None:
    """{kind, text, ...} for Docker's start error, or None when there is none.

    kind "port_in_use" carries port and proto ("" when Docker did not say), "folder_missing" its
    path; "other" is any other message, kept for the page to show as Docker wrote it."""
    raw = str(text or "").strip()
    if not raw:
        return None
    shown = raw[:MAX_TEXT]
    for pattern in _PORT:
        m = pattern.search(raw)
        if m:
            port = int(m.group("port"))
            if 0 < port < 65536:
                proto = (m.groupdict().get("proto") or "").lower()
                return {"kind": "port_in_use", "port": port, "proto": proto, "holder": "", "text": shown}
    for pattern in _FOLDER:
        m = pattern.search(raw)
        if m:
            return {"kind": "folder_missing", "path": _clean_path(m.group("path")), "text": shown}
    return {"kind": "other", "text": shown}


def folder_missing(path: str) -> dict[str, Any]:
    """The why for a bind folder found missing before a start, worded as Docker words it."""
    return {"kind": "folder_missing", "path": path, "text": f"bind source path does not exist: {path}"[:MAX_TEXT]}


def _publishes(row: dict[str, Any], port: int, proto: str) -> bool:
    for p in row.get("ports") or []:
        if not isinstance(p, dict) or p.get("public_port") != port:
            continue
        if not proto or str(p.get("type") or "tcp").lower() == proto:
            return True
    return False


def holder_of(port: int, proto: str, rows: list[dict[str, Any]], own: tuple[str, ...] = ()) -> str:
    """The running app (its stack's name, else its own) that publishes `port`, or "" when none of
    Kiboto's apps does: then another program of the machine holds it."""
    mine = {k for k in own if k}
    for row in rows or []:
        if str(row.get("state") or "") != "running":
            continue
        if mine & {str(row.get("id") or ""), str(row.get("full_id") or ""), str(row.get("name") or "")}:
            continue
        if _publishes(row, port, proto):
            return str(row.get("stack") or row.get("name") or "")
    return ""


def with_holder(
    why: dict[str, Any] | None, rows: list[dict[str, Any]], own: tuple[str, ...] = ()
) -> dict[str, Any] | None:
    """`why` with the app that holds its port filled in (unchanged for any other kind)."""
    if not why or why.get("kind") != "port_in_use":
        return why
    return {**why, "holder": holder_of(int(why.get("port") or 0), str(why.get("proto") or ""), rows, own)}


def sentence(why: dict[str, Any] | None) -> str:
    """The English sentence for a start error ("" for a kind without one), for the error's detail;
    the page says it in the reader's language from the same fields."""
    if not why:
        return ""
    if why.get("kind") == "port_in_use":
        holder = str(why.get("holder") or "")
        if holder:
            return (
                f"Port {why.get('port')} is already used by {holder}. Change this app's port, or stop {holder} first."
            )
        return (
            f"Port {why.get('port')} is already used by another program on this machine. "
            "Change this app's port, or stop the program that uses it."
        )
    if why.get("kind") == "folder_missing":
        return f"The folder {why.get('path')} it uses is not there. Make the folder, or pick another one."
    return ""
