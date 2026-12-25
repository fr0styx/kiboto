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
import time
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from backend.config import docker_sock, logger
from backend.ignored_errors import ignored

ALLOWED_CONTAINER_SHELLS: tuple[str, ...] = ("auto", "/bin/sh", "/bin/bash", "/bin/ash", "/bin/zsh")
_AUTO_SHELL_CMD: list[str] = ["/bin/sh", "-c", "exec bash 2>/dev/null || exec ash 2>/dev/null || exec sh"]
_MISSING_SHELL_MARKERS: tuple[bytes, ...] = (
    b"no such file or directory",
    b"executable file not found",
    b"oci runtime exec failed",
    b"not found",
)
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
        cmd = _AUTO_SHELL_CMD if safe_shell == "auto" else [safe_shell]
        payload: dict[str, Any] = {
            "AttachStdin": True,
            "AttachStdout": True,
            "AttachStderr": True,
            "Tty": True,
            "Cmd": cmd,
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


def _looks_like_missing_shell(data: bytes) -> bool:
    low = data.lower()
    return any(marker in low for marker in _MISSING_SHELL_MARKERS)


async def _hijack_exec(
    exec_id: str, *, probe_missing: bool = False
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter, bytes] | None:
    """Connects to Docker socket and upgrades /exec/{exec_id}/start. Returns None on protocol error or missing shell."""
    try:
        reader, writer = await asyncio.open_unix_connection(docker_sock())
    except OSError:
        return None
    start_body = json.dumps({"Detach": False, "Tty": True}).encode("utf-8")
    start_req = (
        f"POST /exec/{exec_id}/start HTTP/1.1\r\n"
        f"Host: docker\r\n"
        f"Content-Type: application/json\r\n"
        f"Connection: Upgrade\r\n"
        f"Upgrade: tcp\r\n"
        f"Content-Length: {len(start_body)}\r\n\r\n"
    ).encode() + start_body
    head = b""
    try:
        writer.write(start_req)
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
    status_part, leftover = head.split(b"\r\n\r\n", 1)
    first_line = status_part.split(b"\r\n", 1)[0]
    if b" 101 " not in first_line and b" 200 " not in first_line:
        writer.close()
        return None
    if probe_missing:
        if leftover and _looks_like_missing_shell(leftover):
            writer.close()
            return None
        if not leftover:
            try:
                peek = await asyncio.wait_for(reader.read(1024), timeout=0.12)
            except TimeoutError:
                peek = b""
            except OSError:
                writer.close()
                return None
            if peek and _looks_like_missing_shell(peek):
                writer.close()
                return None
            leftover = peek
    return reader, writer, leftover


async def _open_with_fallback(
    container_id: str, safe_shell: str, safe_user: str
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter, str, bytes] | None:
    """Creates and hijacks an exec stream, falling back to /bin/sh on Alpine/minimal images when the shell is missing."""
    can_fallback = safe_shell != "/bin/sh"
    exec_id = await _docker_create_exec(container_id, safe_shell, user=safe_user)
    if exec_id:
        hijacked = await _hijack_exec(exec_id, probe_missing=can_fallback and safe_shell != "auto")
        if hijacked is not None:
            reader, writer, leftover = hijacked
            return reader, writer, str(exec_id), leftover
    if can_fallback:
        fb_id = await _docker_create_exec(container_id, "/bin/sh", user=safe_user)
        if fb_id:
            hijacked = await _hijack_exec(fb_id, probe_missing=False)
            if hijacked is not None:
                reader, writer, leftover = hijacked
                return reader, writer, str(fb_id), leftover
    return None


def _default_idle_timeout() -> int:
    from backend.services import host_terminal

    try:
        return int(host_terminal.load_settings().get("idle_timeout_seconds") or host_terminal.DEFAULT_IDLE_TIMEOUT)
    except (OSError, ValueError, TypeError):
        ignored("backend.services.docker_terminal._default_idle_timeout")
        return 900


_COALESCE_WINDOW_S = 0.006
_COALESCE_MAX_BYTES = 16 * 1024


async def stream_container_terminal(
    ws: WebSocket,
    container_id: str,
    shell: str = "/bin/sh",
    user: str = "",
    idle_timeout_seconds: int | None = None,
) -> None:
    """
    Bridges an active WebSocket connection to an interactive PTY session inside
    the target Docker container via /var/run/docker.sock.
    """
    safe_shell = validate_container_shell(shell)
    safe_user = validate_container_user(user)
    idle_s = (
        max(1, int(idle_timeout_seconds))
        if idle_timeout_seconds is not None
        else await asyncio.to_thread(_default_idle_timeout)
    )

    if not os.path.exists(docker_sock()):
        await ws.send_text("\r\n\x1b[31m[Error] Docker socket (/var/run/docker.sock) not accessible.\x1b[0m\r\n")
        await ws.close(code=1011, reason="Docker socket unavailable")
        return

    # 1 & 2. Create Exec Instance and Hijack via HTTP Upgrade (with /bin/sh fallback for Alpine/minimal containers)
    try:
        opened = await _open_with_fallback(container_id, safe_shell, safe_user)
    except Exception as e:
        logger.error(f"[DockerTerminal] Error hijacking docker exec stream: {e}")
        await ws.close(code=1011, reason=f"Stream error: {e}")
        return

    if opened is None:
        await ws.send_text(
            f"\r\n\x1b[31m[Error] Unable to initialize interactive shell in container {container_id}.\x1b[0m\r\n"
        )
        await ws.close(code=1011, reason="Exec creation failed")
        return

    reader, writer, exec_id, leftover = opened
    if leftover:
        await ws.send_bytes(leftover)

    # 3. Bidirectional Async Forwarding Loops
    async def forward_docker_to_ws():
        try:
            while True:
                data = await reader.read(4096)
                if not data:
                    break
                # Raw bytes: per-chunk decoding garbles multi-byte UTF-8 split across
                # reads; xterm.js in the browser decodes the stream as a whole.
                batch = bytearray(data)
                if len(batch) < _COALESCE_MAX_BYTES:
                    deadline = time.monotonic() + _COALESCE_WINDOW_S
                    while len(batch) < _COALESCE_MAX_BYTES:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        try:
                            more = await asyncio.wait_for(
                                reader.read(min(4096, _COALESCE_MAX_BYTES - len(batch))),
                                timeout=remaining,
                            )
                        except TimeoutError:
                            break
                        if not more:
                            await ws.send_bytes(bytes(batch))
                            return
                        batch.extend(more)
                await ws.send_bytes(bytes(batch))
        except (asyncio.CancelledError, Exception):
            ignored("backend.services.docker_terminal.stream_container_terminal.forward_docker_to_ws")

    async def forward_ws_to_docker():
        try:
            while True:
                try:
                    msg = await asyncio.wait_for(ws.receive(), timeout=idle_s)
                except TimeoutError:
                    mins = max(1, round(idle_s / 60))
                    await ws.send_text(f"\r\n\x1b[33m[Session closed after {mins}m of inactivity.]\x1b[0m\r\n")
                    await ws.close(code=4000, reason="Idle timeout")
                    return
                if msg.get("type") == "websocket.disconnect":
                    break

                if "text" in msg and msg["text"]:
                    raw_text = msg["text"]
                    # Check for JSON control frames (e.g. resize, focus, or structured input)
                    if raw_text.startswith("{") and raw_text.endswith("}"):
                        try:
                            parsed = json.loads(raw_text)
                            if parsed.get("type") == "resize":
                                cols = int(parsed.get("cols", 80))
                                rows = int(parsed.get("rows", 24))
                                asyncio.create_task(_docker_resize_exec(exec_id, cols, rows))
                                continue
                            elif parsed.get("type") == "focus":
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
    return await _open_with_fallback(container_id, safe_shell, safe_user)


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
