"""A thread-safe fan-out of events to every connected browser (Server-Sent Events)."""

import asyncio
import threading
import time
from collections import deque
from typing import Any

Event = dict[str, Any]
LAB_HISTORY = 3000


class EventBus:
    """Publishes from any thread; each subscriber is an asyncio queue on the server loop."""

    def __init__(self) -> None:
        """Create an empty bus; call bind() once the event loop runs."""
        self.lab_history: deque[Event] = deque(maxlen=LAB_HISTORY)
        self._subscribers: set[asyncio.Queue[Event]] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._seq = 0
        self._lock = threading.Lock()

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        """Attach the server's event loop."""
        self._loop = loop

    def publish(self, event: Event) -> None:
        """Number, timestamp and broadcast an event; lab events are also kept for late joiners."""
        with self._lock:
            self._seq += 1
            event["_id"] = self._seq
        event.setdefault("ts", time.time())
        if event.get("source") == "lab":
            self.lab_history.append(event)
        loop = self._loop
        if loop is None:
            return
        for q in list(self._subscribers):
            loop.call_soon_threadsafe(q.put_nowait, event)

    def subscribe(self) -> asyncio.Queue[Event]:
        """Return a new queue that receives every following event."""
        q: asyncio.Queue[Event] = asyncio.Queue()
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[Event]) -> None:
        """Stop sending events to a queue."""
        self._subscribers.discard(q)
