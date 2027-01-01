from __future__ import annotations

import asyncio

from mcsr_analytics.session import SessionTracker


def test_session_tracker_disabled_returns_auto_exit_false() -> None:
    async def _run() -> list[str]:
        tracker = SessionTracker(enabled=False)
        chunks: list[str] = []
        async for chunk in tracker.stream_events("c1"):
            chunks.append(chunk)
        return chunks

    chunks = asyncio.run(_run())
    assert chunks == ['data: {"autoExit":false}\n\n']


def test_session_tracker_fires_callback_after_last_tab_closes() -> None:
    async def _run() -> bool:
        fired = False

        def on_closed() -> None:
            nonlocal fired
            fired = True

        tracker = SessionTracker(
            enabled=True,
            exit_grace_sec=0.05,
            ping_interval_sec=0.2,
            stale_timeout_sec=1.0,
            on_all_closed=on_closed,
        )
        tracker.start()
        try:
            gen = tracker.stream_events("tab-1")
            first = await gen.__anext__()
            assert '"autoExit": true' in first
            assert tracker.active_count == 1

            tracker.record_pong("tab-1")
            tracker.record_close("tab-1")
            assert tracker.active_count == 0

            # Closing generator should finish cleanly
            remaining = [chunk async for chunk in gen]
            assert remaining == []

            await asyncio.sleep(0.1)
            return fired
        finally:
            await tracker.stop(notify_shutdown=False)

    assert asyncio.run(_run()) is True


def test_session_tracker_reload_cancels_shutdown() -> None:
    async def _run() -> bool:
        fired = False

        def on_closed() -> None:
            nonlocal fired
            fired = True

        tracker = SessionTracker(
            enabled=True,
            exit_grace_sec=0.12,
            ping_interval_sec=0.5,
            stale_timeout_sec=2.0,
            on_all_closed=on_closed,
        )
        tracker.start()
        try:
            gen1 = tracker.stream_events("tab-1")
            await gen1.__anext__()
            tracker.record_close("tab-1")
            _ = [chunk async for chunk in gen1]

            # Reconnect before grace period elapses (simulates F5 reload)
            await asyncio.sleep(0.03)
            gen2 = tracker.stream_events("tab-2")
            await gen2.__anext__()

            await asyncio.sleep(0.15)
            still_alive = not fired

            tracker.close_all(notify_shutdown=True)
            rest = [chunk async for chunk in gen2]
            assert any("event: shutdown" in c for c in rest)
            return still_alive
        finally:
            await tracker.stop(notify_shutdown=False)

    assert asyncio.run(_run()) is True
