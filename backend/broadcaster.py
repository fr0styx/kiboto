import asyncio
import contextlib
import logging
import threading
from typing import Any

from backend.fast_json import dumps as fast_dumps
from backend.ignored_errors import ignored

logger = logging.getLogger("Kiboto")


class StatsBroadcaster:
    """
    Asynchronous thread-safe telemetry broadcaster for SSE clients.
    Takes snapshots from the synchronous background stats collector thread
    and pushes them to all connected async client queues without blocking.
    Supports protocol-versioned delta channels (v1 legacy, v2 nested deltas)
    and drops stale frames for slow clients using bounded queues.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._subscribers: set[asyncio.Queue] = set()
        self._sub_versions: dict[asyncio.Queue, int] = {}
        self._latest_payload: str | None = None
        self._latest_full_data: dict[str, Any] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def get_subscriber_count(self, version: int | None = None) -> int:
        with self._lock:
            if version is None:
                return len(self._subscribers)
            return sum(1 for q in self._subscribers if self._sub_versions.get(q, 1) == version)

    def has_subscribers(self, version: int | None = None) -> bool:
        with self._lock:
            if version is None:
                return bool(self._subscribers)
            return any(self._sub_versions.get(q, 1) == version for q in self._subscribers)

    def update_snapshot(self, full_data: dict[str, Any]) -> None:
        """Update the latest full snapshot without delivering an SSE frame."""
        self._latest_full_data = full_data

    async def subscribe(self, initial_data: dict[str, Any] | None = None, version: int = 1) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=10)
        ver = 2 if version >= 2 else 1

        # Immediately send complete snapshot to newly connected client before registering
        full_data = initial_data or self._latest_full_data
        if full_data is not None:
            payload = f"data: {fast_dumps(full_data)}\n\n"
            await q.put(payload)
        elif self._latest_payload is not None:
            await q.put(self._latest_payload)

        with self._lock:
            self._subscribers.add(q)
            self._sub_versions[q] = ver
        return q

    def shutdown(self) -> None:
        """Signal all active subscriber queues to cleanly exit."""
        with self._lock:
            subscribers = tuple(self._subscribers)
            self._subscribers.clear()
            self._sub_versions.clear()
        for q in subscribers:
            try:
                if q.full():
                    with contextlib.suppress(asyncio.QueueEmpty):
                        q.get_nowait()
                q.put_nowait(None)
            except Exception:
                ignored("backend.services.broadcaster.StatsBroadcaster.shutdown")

    async def unsubscribe(self, q: asyncio.Queue) -> None:
        with self._lock:
            self._subscribers.discard(q)
            self._sub_versions.pop(q, None)

    def _snapshot_payload(self) -> str | None:
        if self._latest_full_data is None:
            return None
        try:
            return f"data: {fast_dumps(self._latest_full_data)}\n\n"
        except (TypeError, ValueError):
            return None

    def _deliver(self, payload: str, version: int | None = None) -> None:
        if version in (None, 1) or self._latest_payload is None:
            self._latest_payload = payload
        snapshot: str | None = None
        dead_queues = []
        with self._lock:
            subscribers = tuple((q, self._sub_versions.get(q, 1)) for q in self._subscribers)
        for q, sub_ver in subscribers:
            if version is not None and sub_ver != version:
                continue
            try:
                if q.full():
                    # Live messages are deltas, so a client that fell behind must not
                    # just lose one: clear its backlog and resync it with a full snapshot.
                    while not q.empty():
                        try:
                            q.get_nowait()
                        except asyncio.QueueEmpty:
                            break
                    if snapshot is None:
                        snapshot = self._snapshot_payload() or payload
                    q.put_nowait(snapshot)
                else:
                    q.put_nowait(payload)
            except Exception as e:
                logger.debug(f"[BROADCASTER] Failed delivering to subscriber: {e}")
                dead_queues.append(q)

        if dead_queues:
            with self._lock:
                for q in dead_queues:
                    self._subscribers.discard(q)
                    self._sub_versions.pop(q, None)

    def _dispatch(self, data: dict[str, Any], version: int | None = None) -> None:
        if not data:
            return
        try:
            payload = f"data: {fast_dumps(data)}\n\n"
        except (TypeError, ValueError) as e:
            logger.warning(f"[BROADCASTER] Serialization error: {e}")
            return

        if self._loop and self._loop.is_running():
            with contextlib.suppress(RuntimeError):
                self._loop.call_soon_threadsafe(self._deliver, payload, version)
        elif version in (None, 1) or self._latest_payload is None:
            # Fallback if running synchronously or loop not yet set
            self._latest_payload = payload

    def broadcast(self, data: dict[str, Any], full_data: dict[str, Any] | None = None) -> None:
        """Broadcast data to all connected clients. Thread-safe."""
        if full_data is not None:
            self._latest_full_data = full_data
        elif self._latest_full_data is None:
            self._latest_full_data = data

        if not data:
            return
        if not self.has_subscribers() and self._loop and self._loop.is_running():
            # Nobody listening: the next subscriber gets a fresh snapshot of _latest_full_data,
            # so serialising this delta would be wasted work every two seconds (PERF-6)
            return
        self._dispatch(data, version=None)

    def broadcast_versioned(
        self,
        *,
        v1_data: dict[str, Any] | None = None,
        v2_data: dict[str, Any] | None = None,
        full_data: dict[str, Any] | None = None,
    ) -> None:
        """Broadcast version-specific deltas to v1 and v2 subscribers. Thread-safe."""
        if full_data is not None:
            self._latest_full_data = full_data

        if not self.has_subscribers() and self._loop and self._loop.is_running():
            return
        if v1_data and self.has_subscribers(1):
            self._dispatch(v1_data, version=1)
        if v2_data and self.has_subscribers(2):
            self._dispatch(v2_data, version=2)

    def broadcast_event(self, event_key: str, payload_data: dict[str, Any]) -> None:
        """Deliver a one-shot event frame to all connected SSE subscribers without overwriting snapshots."""
        if not event_key or not isinstance(payload_data, dict):
            return
        if not self.has_subscribers() and self._loop and self._loop.is_running():
            return
        try:
            frame = f"data: {fast_dumps({event_key: payload_data})}\n\n"
        except (TypeError, ValueError) as e:
            logger.warning("[BROADCASTER] Event serialization error: %s", e)
            return
        if self._loop and self._loop.is_running():
            with contextlib.suppress(RuntimeError):
                self._loop.call_soon_threadsafe(self._deliver_event, frame)

    def _deliver_event(self, payload: str) -> None:
        snapshot: str | None = None
        dead_queues = []
        with self._lock:
            subscribers = tuple(self._subscribers)
        for q in subscribers:
            try:
                if q.full():
                    while not q.empty():
                        try:
                            q.get_nowait()
                        except asyncio.QueueEmpty:
                            break
                    if snapshot is None:
                        snapshot = self._snapshot_payload()
                    if snapshot:
                        q.put_nowait(snapshot)
                q.put_nowait(payload)
            except (RuntimeError, asyncio.QueueFull) as e:
                logger.debug("[BROADCASTER] Failed delivering event to subscriber: %s", e)
                dead_queues.append(q)
        if dead_queues:
            with self._lock:
                for q in dead_queues:
                    self._subscribers.discard(q)
                    self._sub_versions.pop(q, None)


# Global singleton broadcaster
broadcaster = StatsBroadcaster()
