"""Browser tab session tracker for --exit-on-close auto-shutdown."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass


@dataclass
class _SessionEntry:
    client_id: str
    queue: asyncio.Queue[str | None]
    last_seen: float


class SessionTracker:
    """Tracks active browser tabs via SSE + ping/pong + close beacons."""

    def __init__(
        self,
        *,
        enabled: bool,
        exit_grace_sec: float = 2.5,
        ping_interval_sec: float = 2.0,
        stale_timeout_sec: float = 8.0,
        on_all_closed: Callable[[], None] | None = None,
    ) -> None:
        self.enabled = enabled
        self.exit_grace_sec = exit_grace_sec
        self.ping_interval_sec = ping_interval_sec
        self.stale_timeout_sec = stale_timeout_sec
        self._on_all_closed = on_all_closed

        self._sessions: dict[str, _SessionEntry] = {}
        self._has_connected = False
        self._is_closing = False
        self._shutdown_handle: asyncio.TimerHandle | None = None
        self._sweep_task: asyncio.Task[None] | None = None
        self._last_sweep = time.monotonic()

    @property
    def active_count(self) -> int:
        return len(self._sessions)

    def start(self) -> None:
        if not self.enabled or self._sweep_task is not None:
            return
        self._last_sweep = time.monotonic()
        self._sweep_task = asyncio.create_task(self._sweep_loop())

    async def stop(self, *, notify_shutdown: bool = True) -> None:
        self.close_all(notify_shutdown=notify_shutdown)
        if self._sweep_task is not None:
            self._sweep_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._sweep_task
            self._sweep_task = None

    def _clear_shutdown_timer(self) -> None:
        if self._shutdown_handle is not None:
            self._shutdown_handle.cancel()
            self._shutdown_handle = None

    def _schedule_shutdown_if_idle(self) -> None:
        if (
            not self.enabled
            or self._is_closing
            or not self._has_connected
            or len(self._sessions) > 0
        ):
            return
        self._clear_shutdown_timer()
        loop = asyncio.get_running_loop()

        def _fire() -> None:
            self._shutdown_handle = None
            if not self._is_closing and len(self._sessions) == 0:
                self._is_closing = True
                if self._on_all_closed is not None:
                    self._on_all_closed()

        self._shutdown_handle = loop.call_later(self.exit_grace_sec, _fire)

    def _remove_session(
        self,
        client_id: str,
        *,
        expected_entry: _SessionEntry | None = None,
        end_stream: bool = False,
    ) -> None:
        existing = self._sessions.get(client_id)
        if existing is None:
            return
        if expected_entry is not None and existing is not expected_entry:
            return
        del self._sessions[client_id]
        if end_stream:
            with contextlib.suppress(asyncio.QueueFull):
                existing.queue.put_nowait(None)
        self._schedule_shutdown_if_idle()

    async def _sweep_loop(self) -> None:
        while not self._is_closing:
            await asyncio.sleep(self.ping_interval_sec)
            now = time.monotonic()
            gap = now - self._last_sweep
            self._last_sweep = now

            # Guard against OS sleep / hibernation waking timers up late
            sleep_gap_threshold = max(self.ping_interval_sec * 3.0, 5.0)
            if gap > sleep_gap_threshold:
                for entry in self._sessions.values():
                    entry.last_seen = now
                continue

            for entry in list(self._sessions.values()):
                if now - entry.last_seen > self.stale_timeout_sec:
                    self._remove_session(
                        entry.client_id,
                        expected_entry=entry,
                        end_stream=True,
                    )
                    continue
                payload = json.dumps({"clientId": entry.client_id})
                with contextlib.suppress(asyncio.QueueFull):
                    entry.queue.put_nowait(f"event: ping\ndata: {payload}\n\n")

    def record_pong(self, client_id: str) -> None:
        entry = self._sessions.get(client_id)
        if entry is not None:
            entry.last_seen = time.monotonic()

    def record_close(self, client_id: str) -> None:
        self._remove_session(client_id, end_stream=True)

    def close_all(self, *, notify_shutdown: bool = False) -> None:
        self._is_closing = True
        self._clear_shutdown_timer()
        for entry in list(self._sessions.values()):
            if notify_shutdown:
                with contextlib.suppress(asyncio.QueueFull):
                    entry.queue.put_nowait("event: shutdown\ndata: {}\n\n")
            with contextlib.suppress(asyncio.QueueFull):
                entry.queue.put_nowait(None)
        self._sessions.clear()

    async def stream_events(self, client_id: str | None) -> AsyncIterator[str]:
        if not self.enabled:
            yield 'data: {"autoExit":false}\n\n'
            return

        if self._is_closing:
            yield "event: shutdown\ndata: {}\n\n"
            return

        cid = (client_id or "").strip()[:128] or str(uuid.uuid4())
        prev = self._sessions.pop(cid, None)
        if prev is not None:
            with contextlib.suppress(asyncio.QueueFull):
                prev.queue.put_nowait(None)

        entry = _SessionEntry(
            client_id=cid,
            queue=asyncio.Queue(maxsize=32),
            last_seen=time.monotonic(),
        )
        self._sessions[cid] = entry
        self._has_connected = True
        self._clear_shutdown_timer()

        try:
            init_payload = json.dumps({"autoExit": True, "clientId": cid})
            yield f"data: {init_payload}\n\n"
            while True:
                msg = await entry.queue.get()
                if msg is None:
                    break
                yield msg
        finally:
            self._remove_session(cid, expected_entry=entry, end_stream=False)
