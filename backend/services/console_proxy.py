"""
Kiboto VM Console Proxy Service
Provides multiplexed bidirectional streaming between WebSockets and QEMU VNC / serial sockets.
Supports RFB binary frames for graphical consoles and ANSI text for serial PTY consoles.
"""

import asyncio
import os
from collections.abc import Awaitable, Callable
from typing import Optional

from fastapi import WebSocket, WebSocketDisconnect

from backend.config import logger
from backend.ignored_errors import ignored


async def stream_socket_to_websocket(
    ws: WebSocket,
    host: str,
    port: int,
    timeout_sec: float = 3.0,
    path: str | None = None,
    client_filter: Callable[[bytes], bytes] | None = None,
    watch: Callable[[], Awaitable[bool]] | None = None,
):
    """
    Bridges a machine's RFB (VNC) screen to an active WebSocket connection: its unix socket at
    `path` (machines started since C3-1), else TCP host:port (a machine started before).
    Forwards binary frame buffers from QEMU to browser and user pointer/keyboard events back to QEMU.

    A shared screen (ADR 0016) passes what the browser sends through `client_filter` (it raises
    ValueError for what a shared screen does not carry: the connection closes), and `watch` is asked
    every second whether its link still holds: the screen closes the moment it doesn't.
    """
    reader, writer = None, None
    for attempt in range(8):
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_unix_connection(path) if path else asyncio.open_connection(host, port),
                timeout=timeout_sec,
            )
            break
        except (TimeoutError, OSError) as e:
            if attempt < 7:
                await asyncio.sleep(0.5)
            else:
                logger.warning(
                    "[ConsoleProxy] Failed connecting to VM VNC socket at %s:%s after 8 attempts - %s", host, port, e
                )
                try:
                    await ws.close(code=1011, reason=f"Cannot connect to VM display socket: {e}")
                except Exception:
                    ignored("backend.services.console_proxy.stream_socket_to_websocket")
                return

    if reader is None or writer is None:
        return

    async def forward_tcp_to_ws():
        try:
            while True:
                data = await reader.read(65536)
                if not data:
                    break
                await ws.send_bytes(data)
        except Exception:
            ignored("backend.services.console_proxy.stream_socket_to_websocket.forward_tcp_to_ws")

    async def forward_ws_to_tcp():
        try:
            while True:
                message = await ws.receive()
                if message.get("type") == "websocket.disconnect":
                    break
                data = message.get("bytes") or (message.get("text") or "").encode("utf-8")
                if data and client_filter is not None:
                    data = client_filter(data)
                if data:
                    writer.write(data)
                    await writer.drain()
        except WebSocketDisconnect:
            return
        except ValueError as e:  # the shared screen's filter refused a message
            logger.info("[ConsoleProxy] closed a shared screen: %s", e)
            await _close_quietly(ws, 1008, "Not allowed on a shared screen")
        except Exception:
            ignored("backend.services.console_proxy.stream_socket_to_websocket.forward_ws_to_tcp")

    async def watch_link():
        while True:
            if watch is None or not await watch():
                break
            await asyncio.sleep(1.0)
        await _close_quietly(ws, 1000, "Sharing ended")

    tasks = [asyncio.create_task(forward_tcp_to_ws()), asyncio.create_task(forward_ws_to_tcp())]
    if watch is not None:
        tasks.append(asyncio.create_task(watch_link()))
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            ignored("backend.services.console_proxy.stream_socket_to_websocket")


async def _close_quietly(ws: WebSocket, code: int, reason: str) -> None:
    try:
        await ws.close(code=code, reason=reason)
    except (RuntimeError, OSError):
        logger.debug("[ConsoleProxy] the screen's WebSocket was already closed")


async def stream_unix_socket_to_websocket(ws: WebSocket, socket_path: str, timeout_sec: float = 3.0):
    """
    Bridges a UNIX domain socket (QEMU guest serial PTY / chardev) to an active WebSocket connection.
    Transmits ANSI terminal I/O for interactive serial console access.
    """
    reader, writer = None, None
    for attempt in range(8):
        if not os.path.exists(socket_path):
            if attempt < 7:
                await asyncio.sleep(0.5)
                continue
            banner = (
                f"\r\n\x1b[33m[Kiboto Serial Console]\x1b[0m Waiting for serial socket at '{socket_path}'...\r\n"
                f"\x1b[90mEnsure VM is running and serial socket is initialized.\x1b[0m\r\n"
            )
            try:
                await ws.send_text(banner)
                await asyncio.sleep(0.5)
                await ws.close(code=1011, reason=f"Serial socket '{socket_path}' not available.")
            except Exception:
                ignored("backend.services.console_proxy.stream_unix_socket_to_websocket")
            return

        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_unix_connection(socket_path),
                timeout=timeout_sec,
            )
            break
        except (TimeoutError, OSError) as e:
            if attempt < 7:
                await asyncio.sleep(0.5)
            else:
                logger.warning(f"[ConsoleProxy] Failed opening UNIX socket {socket_path} after 8 attempts: {e}")
                try:
                    await ws.close(code=1011, reason=f"Cannot connect to serial socket: {e}")
                except Exception:
                    ignored("backend.services.console_proxy.stream_unix_socket_to_websocket")
                return

    if reader is None or writer is None:
        return

    async def forward_sock_to_ws():
        try:
            while True:
                data = await reader.read(4096)
                if not data:
                    break
                # Raw bytes: decoding each 4 KB chunk on its own garbles UTF-8
                # characters split across reads; the browser terminal decodes the stream.
                await ws.send_bytes(data)
        except Exception:
            ignored("backend.services.console_proxy.stream_unix_socket_to_websocket.forward_sock_to_ws")

    async def forward_ws_to_sock():
        try:
            while True:
                message = await ws.receive()
                if message.get("type") == "websocket.disconnect":
                    break
                if "text" in message and message["text"]:
                    data_str = message["text"].replace("\r\n", "\r").replace("\x08", "\x7f")
                    writer.write(data_str.encode("utf-8"))
                    await writer.drain()
                elif "bytes" in message and message["bytes"]:
                    data_bytes = message["bytes"].replace(b"\r\n", b"\r").replace(b"\x08", b"\x7f")
                    writer.write(data_bytes)
                    await writer.drain()
        except WebSocketDisconnect:
            return
        except Exception:
            ignored("backend.services.console_proxy.stream_unix_socket_to_websocket.forward_ws_to_sock")

    t1 = asyncio.create_task(forward_sock_to_ws())
    t2 = asyncio.create_task(forward_ws_to_sock())
    try:
        done, pending = await asyncio.wait([t1, t2], return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            ignored("backend.services.console_proxy.stream_unix_socket_to_websocket")
