"""
Kiboto - Interactive Docker Container Terminal Service
Provides multiplexed bidirectional PTY streaming over WebSockets via Docker Engine socket.
Supports ANSI terminal I/O, live character input, interactive allowlisted shells,
optional container user selection, and dynamic terminal resize events.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from backend.config import docker_sock, logger
from backend.ignored_errors import ignored

ALLOWED_CONTAINER_SHELLS: tuple[str, ...] = ("/bin/sh", "/bin/bash", "/bin/ash", "/bin/zsh")
_CONTAINER_USER_RE = re.compile(r"\A(?=.{1,64}\Z)[a-zA-Z0-9_.][a-zA-Z0-9_.-]*(?::[a-zA-Z0-9_.][a-zA-Z0-9_.-]*)?\Z")


def validate_container_shell(shell: str | None) -> str:
    """Validates container shell against the fixed allowlist; empty defaults to /bin/sh."""
    if shell is None or shell == "":
        return "/bin/sh"
    raw = str(shell)
    if raw not in ALLOWED_CONTAINER_SHELLS:
        raise ValueError("Unsupported container shell")
    return raw


def validate_container_user(user: str | None) -> str:
    """Validates an optional Docker exec User value (empty or safe user/uid[:gid])."""
    if user is None or user == "":
        return ""
    raw = str(user)
    if not _CONTAINER_USER_RE.fullmatch(raw):
        raise ValueError("Invalid container user")
    return raw


async def _docker_create_exec(container_id: str, shell: str = "/bin/sh", user: str = "") -> str | None:
    """Creates an interactive exec instance in the target container."""
    safe_shell = validate_container_shell(shell)
    safe_user = validate_container_user(user)
    try:
        reader, writer = await asyncio.open_unix_connection(docker_sock())
        payload: dict[str, Any] = {
            "AttachStdin": True,
            "AttachStdout": True,
            "AttachStderr": True,
            "Tty": True,
            "Cmd": [safe_shell],
        }
        if safe_user:
            payload["User"] = safe_user
        body = json.dumps(payload).encode("utf-8")

        req = (
            f"POST /containers/{container_id}/exec HTTP/1.1\r\n"
            f"Host: docker\r\n"
            f"Content-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\n\r\n"
        ).encode() + body

        writer.write(req)
        await writer.drain()

        resp = await reader.read(4096)
        writer.close()
        await writer.wait_closed()

        resp_text = resp.decode("utf-8", errors="replace")
        if "\r\n\r\n" in resp_text:
            _, bdy = resp_text.split("\r\n\r\n", 1)
            parsed = json.loads(bdy)
            return parsed.get("Id")
    except Exception as e:
        logger.warning(f"[DockerTerminal] Failed to create exec instance for {container_id}: {e}")
    return None


async def _docker_resize_exec(exec_id: str, cols: int, rows: int) -> None:
    """Resizes the active exec PTY window."""
    try:
        reader, writer = await asyncio.open_unix_connection(docker_sock())
        req = (f"POST /exec/{exec_id}/resize?h={rows}&w={cols} HTTP/1.1\r\nHost: docker\r\n\r\n").encode()
        writer.write(req)
        await writer.drain()
        await reader.read(1024)
        writer.close()
        await writer.wait_closed()
    except Exception as e:
        logger.debug(f"[DockerTerminal] Failed to resize exec {exec_id}: {e}")


async def stream_container_terminal(
    ws: WebSocket,
    container_id: str,
    shell: str = "/bin/sh",
    user: str = "",
) -> None:
    """
    Bridges an active WebSocket connection to an interactive PTY session inside
    the target Docker container via /var/run/docker.sock.
    """
    safe_shell = validate_container_shell(shell)
    safe_user = validate_container_user(user)

    if not os.path.exists(docker_sock()):
        await ws.send_text("\r\n\x1b[31m[Error] Docker socket (/var/run/docker.sock) not accessible.\x1b[0m\r\n")
        await ws.close(code=1011, reason="Docker socket unavailable")
        return

    # 1. Create Exec Instance
    exec_id = await _docker_create_exec(container_id, safe_shell, user=safe_user)
    if not exec_id and safe_shell != "/bin/sh":
        # Fallback to /bin/sh if the requested shell was not found
        exec_id = await _docker_create_exec(container_id, "/bin/sh", user=safe_user)

    if not exec_id:
        await ws.send_text(
            f"\r\n\x1b[31m[Error] Unable to initialize interactive shell in container {container_id}.\x1b[0m\r\n"
        )
        await ws.close(code=1011, reason="Exec creation failed")
        return

    # 2. Connect and Hijack via HTTP Upgrade
    try:
        reader, writer = await asyncio.open_unix_connection(docker_sock())
        start_body = json.dumps({"Detach": False, "Tty": True}).encode("utf-8")
        start_req = (
            f"POST /exec/{exec_id}/start HTTP/1.1\r\n"
            f"Host: docker\r\n"
            f"Content-Type: application/json\r\n"
            f"Connection: Upgrade\r\n"
            f"Upgrade: tcp\r\n"
            f"Content-Length: {len(start_body)}\r\n\r\n"
        ).encode() + start_body

        writer.write(start_req)
        await writer.drain()

        # Read past HTTP 101 UPGRADED header
        header_buf = b""
        while b"\r\n\r\n" not in header_buf:
            chunk = await reader.read(1024)
            if not chunk:
                break
            header_buf += chunk

        if b"\r\n\r\n" in header_buf:
            leftover = header_buf.split(b"\r\n\r\n", 1)[1]
            if leftover:
                await ws.send_bytes(leftover)
        else:
            await ws.send_text("\r\n\x1b[31m[Error] Docker upgrade protocol failed.\x1b[0m\r\n")
            writer.close()
            await ws.close(code=1011, reason="Upgrade failed")
            return

    except Exception as e:
        logger.error(f"[DockerTerminal] Error hijacking docker exec stream: {e}")
        await ws.close(code=1011, reason=f"Stream error: {e}")
        return

    # 3. Bidirectional Async Forwarding Loops
    async def forward_docker_to_ws():
        try:
            while True:
                data = await reader.read(4096)
                if not data:
                    break
                # Raw bytes: per-chunk decoding garbles multi-byte UTF-8 split across
                # reads; xterm.js in the browser decodes the stream as a whole.
                await ws.send_bytes(data)
        except (asyncio.CancelledError, Exception):
            ignored("backend.services.docker_terminal.stream_container_terminal.forward_docker_to_ws")

    async def forward_ws_to_docker():
        try:
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break

                if "text" in msg and msg["text"]:
                    raw_text = msg["text"]
                    # Check for JSON control frames (e.g. resize or structured input)
                    if raw_text.startswith("{") and raw_text.endswith("}"):
                        try:
                            parsed = json.loads(raw_text)
                            if parsed.get("type") == "resize":
                                cols = int(parsed.get("cols", 80))
                                rows = int(parsed.get("rows", 24))
                                asyncio.create_task(_docker_resize_exec(exec_id, cols, rows))
                                continue
                            elif parsed.get("type") == "input" and "data" in parsed:
                                writer.write(parsed["data"].encode("utf-8"))
                                await writer.drain()
                                continue
                        except Exception:
                            ignored("backend.services.docker_terminal.stream_container_terminal.forward_ws_to_docker")

                    # Regular raw text / keystroke input
                    writer.write(raw_text.encode("utf-8"))
                    await writer.drain()

                elif "bytes" in msg and msg["bytes"]:
                    writer.write(msg["bytes"])
                    await writer.drain()

        except WebSocketDisconnect:
            return
        except (asyncio.CancelledError, Exception):
            ignored("backend.services.docker_terminal.stream_container_terminal.forward_ws_to_docker")

    t_docker = asyncio.create_task(forward_docker_to_ws())
    t_ws = asyncio.create_task(forward_ws_to_docker())

    try:
        done, pending = await asyncio.wait([t_docker, t_ws], return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            ignored("backend.services.docker_terminal.stream_container_terminal")


# A shell kept running after its tab closes (term_sessions.DockerHolder) holds the exec stream itself, longer than one
# WebSocket: the same exec, opened the same way, handed over as (reader, writer, exec id, bytes already read).
async def open_exec_stream(
    container_id: str, shell: str = "/bin/sh", user: str = ""
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter, str, bytes] | None:
    """An interactive shell's exec in the app, started and attached; None when it could not be (no Docker socket, no
    such app, no such shell even as /bin/sh, the upgrade refused)."""
    safe_shell = validate_container_shell(shell)
    safe_user = validate_container_user(user)
    if not await asyncio.to_thread(os.path.exists, docker_sock()):
        return None
    exec_id = await _docker_create_exec(container_id, safe_shell, user=safe_user)
    if not exec_id and safe_shell != "/bin/sh":
        exec_id = await _docker_create_exec(container_id, "/bin/sh", user=safe_user)
    if not exec_id:
        return None
    try:
        reader, writer = await asyncio.open_unix_connection(docker_sock())
    except OSError:
        return None
    start_body = json.dumps({"Detach": False, "Tty": True}).encode("utf-8")
    writer.write(
        (
            f"POST /exec/{exec_id}/start HTTP/1.1\r\nHost: docker\r\nContent-Type: application/json\r\n"
            f"Connection: Upgrade\r\nUpgrade: tcp\r\nContent-Length: {len(start_body)}\r\n\r\n"
        ).encode()
        + start_body
    )
    head = b""
    try:
        await writer.drain()
        while b"\r\n\r\n" not in head and len(head) < 65536:
            chunk = await reader.read(1024)
            if not chunk:
                break
            head += chunk
    except OSError:
        head = b""
    if b"\r\n\r\n" not in head:
        writer.close()
        return None
    return reader, writer, str(exec_id), head.split(b"\r\n\r\n", 1)[1]


async def resize_exec(exec_id: str, cols: int, rows: int) -> None:
    """Resizes a kept shell's exec terminal (as a live one's)."""
    await _docker_resize_exec(exec_id, cols, rows)


def exec_pid(exec_id: str) -> int:
    """The process number of an exec's shell as the machine sees it (0 when unknown): whether it runs a program."""
    from backend import docker_client

    try:
        status, info = docker_client.request("GET", f"/exec/{exec_id}/json", timeout=4.0)
    except docker_client.DockerUnavailable:
        return 0
    pid = info.get("Pid") if status == 200 and isinstance(info, dict) else 0
    return pid if isinstance(pid, int) and pid > 0 else 0
