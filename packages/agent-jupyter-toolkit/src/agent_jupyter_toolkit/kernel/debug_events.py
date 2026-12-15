"""Bounded delivery of asynchronous Debug Adapter Protocol events."""

from __future__ import annotations

import json
from collections import deque


class DebugEvents:
    """Retain recent debug_event content without blocking IOPub or control replies."""

    def __init__(self) -> None:
        self._pending: deque[tuple[dict, int]] = deque()
        self._bytes = 0
        self._dropped = 0

    def record(self, event: dict) -> None:
        limit = 1024 * 1024
        size = len(json.dumps(event, ensure_ascii=True))
        if size > limit:
            self._dropped += 1
            return
        while len(self._pending) >= 64 or self._bytes + size > limit:
            self._bytes -= self._pending.popleft()[1]
            self._dropped += 1
        self._pending.append((event, size))
        self._bytes += size

    def drain(self) -> dict:
        events = [event for event, _ in self._pending]
        dropped = self._dropped
        self._pending.clear()
        self._bytes = self._dropped = 0
        return {"events": events, "dropped": dropped}
