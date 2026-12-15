"""Server-sent events: progress pushed to the page instead of polled.

Publishers run in any thread (the core thread, the dialogue finder); each subscriber is an
asyncio queue on the server's event loop, fed with ``call_soon_threadsafe``.
"""
from __future__ import annotations

import asyncio
import json
from threading import Lock

_CLOSED = object()


class EventBus:
    def __init__(self):
        self._subscribers: dict[asyncio.Queue, asyncio.AbstractEventLoop] = {}
        self._lock = Lock()
        self._closed = False

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=512)
        with self._lock:
            if self._closed:
                queue.put_nowait(_CLOSED)
            else:
                self._subscribers[queue] = asyncio.get_running_loop()
        return queue

    def unsubscribe(self, queue: asyncio.Queue):
        with self._lock:
            self._subscribers.pop(queue, None)

    def publish(self, kind: str, data: dict | None = None):
        event = {"type": kind, "data": data or {}}
        with self._lock:
            targets = list(self._subscribers.items())
        for queue, loop in targets:
            try:
                loop.call_soon_threadsafe(_offer, queue, event)
            except RuntimeError:          # the loop has stopped
                self.unsubscribe(queue)

    def close(self):
        with self._lock:
            self._closed = True
            targets = list(self._subscribers.items())
            self._subscribers.clear()
        for queue, loop in targets:
            try:
                loop.call_soon_threadsafe(_offer, queue, _CLOSED)
            except RuntimeError:
                pass

    async def stream(self, queue: asyncio.Queue, is_disconnected, heartbeat: float = 15.0):
        """The text/event-stream body for one subscriber."""
        try:
            yield "retry: 1500\n\n"
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), heartbeat)
                except asyncio.TimeoutError:
                    if await is_disconnected():
                        break
                    yield ": ping\n\n"
                    continue
                if event is _CLOSED:
                    break
                payload = json.dumps(event["data"], ensure_ascii=False, separators=(",", ":"))
                yield f"event: {event['type']}\ndata: {payload}\n\n"
        finally:
            self.unsubscribe(queue)


def _offer(queue: asyncio.Queue, event):
    if queue.full():
        try:
            queue.get_nowait()           # a stalled tab drops its oldest event, never the newest
        except asyncio.QueueEmpty:
            pass
    queue.put_nowait(event)
