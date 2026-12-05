"""Kiboto's own tunnel between a browser and guacd for a machine's remote desktop (ADR 0017).

The browser never talks to guacd: Kiboto opens the connection, makes the RDP handshake with the
settings it chose (the guest's address, the account typed for this session, sound on or off, no
drive, no printer, no uploads), and then carries whole instructions both ways. What the browser
sends is read instruction by instruction and only input, screen size, clipboard and
acknowledgements go on (guac_protocol.FROM_BROWSER).

On the browser's side this is guacamole-common-js's WebSocketTunnel: the first message it gets is
the tunnel's id as an internal instruction, and its pings are answered here.

A session counts as open at guacd's first `sync` after it gave the screen its size (`size` for
layer 0: the RDP session is drawing) when no `error` came before it. guacd sends `cursor`, `mouse`
and a `sync` while the user joins, before the machine has answered, and an `error` after them when
it refuses the password. Only then does `on_open` run, so a guest password that the machine
refused is never kept.
"""

from __future__ import annotations

import asyncio
import codecs
from collections.abc import Awaitable, Callable
from typing import Any

from backend.config import logger
from backend.services.guac_protocol import (
    INTERNAL,
    ProtocolError,
    Splitter,
    encode,
    first,
    from_browser,
    parse,
    rdp_values,
)

HANDSHAKE_SECS = 15.0


class TunnelError(RuntimeError):
    """guacd didn't answer, or refused the connection."""


class GuacdText:
    """guacd's side of the connection as text: whole instructions one by one during the handshake,
    then everything else, decoded across reads (a character may be split between two)."""

    def __init__(self, reader: asyncio.StreamReader):
        self.reader = reader
        self.decoder = codecs.getincrementaldecoder("utf-8")()
        self.text = ""

    async def read(self, size: int = 65536) -> str:
        chunk = await self.reader.read(size)
        return self.decoder.decode(chunk) if chunk else ""

    async def instruction(self) -> list[str]:
        while True:
            one = first(self.text)
            if one is not None:
                self.text = self.text[one[1] :]
                return one[0]
            more = await self.read(8192)
            if not more:
                raise TunnelError("guacd closed the connection")
            self.text += more


async def handshake(
    guacd: GuacdText, writer: asyncio.StreamWriter, params: dict[str, str], screen: dict[str, Any]
) -> str:
    """Selects RDP, answers guacd's questions and returns the connection's id (what guacd sent
    after it stays in guacd.text, to be passed on)."""
    writer.write(encode("select", "rdp").encode())
    await writer.drain()
    args = await guacd.instruction()
    if not args or args[0] != "args":
        raise TunnelError(f"guacd answered {args[:1]} instead of its arguments")
    replies = [
        encode("size", screen.get("width", 1280), screen.get("height", 800), screen.get("dpi", 96)),
        encode("audio", *screen.get("audio", [])),
        encode("video"),
        encode("image", *screen.get("image", ["image/png", "image/jpeg", "image/webp"])),
    ]
    if screen.get("timezone"):
        replies.append(encode("timezone", screen["timezone"]))
    replies.append(encode("connect", *rdp_values(args[1:], params)))
    writer.write("".join(replies).encode())
    await writer.drain()
    ready = await guacd.instruction()
    if not ready or ready[0] != "ready" or len(ready) < 2:
        raise TunnelError(f"guacd did not connect: {ready[:3]}")
    return ready[1]


OnOpen = Callable[[], Awaitable[None]]


class OpenWatch:
    """Watches guacd's whole instructions until the session opened (a `sync` after `size` for
    layer 0) or failed (an `error` first); runs `on_open` once in the first case, never in the
    second."""

    def __init__(self, on_open: OnOpen | None):
        self.on_open = on_open
        self.decided = on_open is None
        self.sized = False

    async def see(self, whole: str) -> None:
        if self.decided:
            return
        for inst in parse(whole)[0]:
            if inst and inst[0] == "error":
                self.decided = True
                return
            if len(inst) > 1 and inst[0] == "size" and inst[1] == "0":
                self.sized = True
            if inst and inst[0] == "sync" and self.sized:
                self.decided = True
                if self.on_open is not None:
                    await self.on_open()
                return


async def _guacd_to_browser(
    guacd: GuacdText, send: Callable[[str], Awaitable[None]], on_open: OnOpen | None = None
) -> None:
    splitter = Splitter()
    watch = OpenWatch(on_open)
    text, guacd.text = guacd.text, ""
    while True:
        whole = splitter.feed(text)
        if whole:
            await send(whole)
            await watch.see(whole)
        text = await guacd.read()
        if not text and guacd.reader.at_eof():
            return


async def _browser_to_guacd(ws: Any, writer: asyncio.StreamWriter) -> None:
    while True:
        message = await ws.receive()
        if message.get("type") == "websocket.disconnect":
            return
        text = message.get("text") or (message.get("bytes") or b"").decode("utf-8", "replace")
        if not text:
            continue
        passed, internal = from_browser(text)
        for inst in internal:
            if len(inst) >= 2 and inst[1] == "ping":
                await ws.send_text(encode(*inst))  # guacamole-common-js measures the tunnel with these
        if passed:
            writer.write(passed.encode())
            await writer.drain()


async def run(
    ws: Any, address: tuple[str, int], params: dict[str, str], screen: dict[str, Any], on_open: OnOpen | None = None
) -> None:
    """Carries one remote desktop session; closes the WebSocket when either side ends. `on_open`
    runs once the session has opened (see OpenWatch)."""
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(*address), timeout=5.0)
    except (TimeoutError, OSError) as e:
        logger.warning("[Desktop] guacd at %s:%s did not answer: %s", address[0], address[1], e)
        await ws.close(code=1011, reason="The remote desktop service isn't running.")
        return
    try:
        guacd = GuacdText(reader)
        conn_id = await asyncio.wait_for(handshake(guacd, writer, params, screen), timeout=HANDSHAKE_SECS)
        await ws.send_text(encode(INTERNAL, conn_id))
        tasks = [
            asyncio.create_task(_guacd_to_browser(guacd, ws.send_text, on_open)),
            asyncio.create_task(_browser_to_guacd(ws, writer)),
        ]
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        for t in done:
            err = t.exception()
            if err is not None:
                raise err
    except (TunnelError, ProtocolError, TimeoutError, OSError) as e:
        logger.info("[Desktop] remote desktop session ended: %s", e)
        await _close(ws, 1011, "The remote desktop could not be opened.")
    finally:
        await _say_disconnect(writer)
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            logger.debug("[Desktop] guacd connection was already closed")
    await _close(ws, 1000, "")


async def _say_disconnect(writer: asyncio.StreamWriter) -> None:
    """Tells guacd the session is over (best effort): only closing the connection left its RDP
    session to the machine open for another 15 seconds after the tab was closed."""
    try:
        writer.write(encode("disconnect").encode())
        await asyncio.wait_for(writer.drain(), timeout=2.0)
    except (OSError, RuntimeError, TimeoutError):
        logger.debug("[Desktop] guacd was not told the session ended")


async def _close(ws: Any, code: int, reason: str) -> None:
    try:
        await ws.close(code=code, reason=reason)
    except (RuntimeError, OSError):
        logger.debug("[Desktop] the browser's side was already closed")
