from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

from packet_tracer_mcp.tools.push_config import (
    PUSH_BUSY_MESSAGE,
    pt_push_startup_config,
)
from packet_tracer_mcp.ui.service import UIService


def test_cross_thread_push_lock_returns_busy():
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    app = SimpleNamespace(queue=object(), connection=object())
    ready = threading.Event()
    release = threading.Event()

    async def hold_lock():
        app.push_lock = asyncio.Lock()
        await app.push_lock.acquire()
        ready.set()
        while not release.is_set():
            await asyncio.sleep(0.01)
        app.push_lock.release()

    hold_future = asyncio.run_coroutine_threadsafe(hold_lock(), loop)
    assert ready.wait(3)
    ctx = SimpleNamespace(
        request_context=SimpleNamespace(lifespan_context=app)
    )

    async def call_tool():
        return await pt_push_startup_config(device="R1", dry_run=False, ctx=ctx)

    try:
        result = asyncio.run_coroutine_threadsafe(call_tool(), loop).result(timeout=5)
        assert result.startswith(PUSH_BUSY_MESSAGE)
        service = UIService(app)
        assert service.is_busy() is True
    finally:
        release.set()
        hold_future.result(timeout=5)
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=3)
        loop.close()
