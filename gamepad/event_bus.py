"""Lightweight bounded thread-safe EventBus shared by Input, Perception, Haptic, and HUD engines.

Key guarantees:
- Publishing never raises because of a failing subscriber (strict fault isolation).
- Per-topic latest snapshots and bounded history ring prevent unbounded memory growth.
- Zero external dependencies; O(subscribers) publish latency suitable for 120 Hz loops.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import threading
import time
from typing import Any, Callable


@dataclass(frozen=True)
class Event:
    topic: str
    payload: dict[str, Any]
    timestamp: float
    source: str = ""
    seq: int = 0


Subscriber = Callable[[Event], None]


class EventBus:
    """Thread-safe pub/sub bus with fault isolation and bounded history."""

    def __init__(self, *, history_size: int = 128) -> None:
        self._lock = threading.RLock()
        self._subscribers: dict[str, list[Subscriber]] = {}
        self._wildcard: list[Subscriber] = []
        self._latest: dict[str, Event] = {}
        self._history: deque[Event] = deque(maxlen=max(16, int(history_size)))
        self._errors: deque[dict[str, Any]] = deque(maxlen=32)
        self._seq = 0
        self._published_count = 0
        self._error_count = 0

    def subscribe(self, topic: str, callback: Subscriber) -> Callable[[], None]:
        """Subscribe to a specific topic or '*' for all events. Returns an unsubscribe callable."""
        with self._lock:
            if topic == "*":
                if callback not in self._wildcard:
                    self._wildcard.append(callback)
            else:
                bucket = self._subscribers.setdefault(topic, [])
                if callback not in bucket:
                    bucket.append(callback)

        def _unsubscribe() -> None:
            self.unsubscribe(topic, callback)

        return _unsubscribe

    def unsubscribe(self, topic: str, callback: Subscriber) -> None:
        with self._lock:
            if topic == "*":
                if callback in self._wildcard:
                    self._wildcard.remove(callback)
            else:
                bucket = self._subscribers.get(topic)
                if bucket and callback in bucket:
                    bucket.remove(callback)

    def publish(self, topic: str, payload: dict[str, Any], *, source: str = "") -> Event:
        """Publish an event without letting any subscriber exception propagate."""
        with self._lock:
            self._seq += 1
            self._published_count += 1
            event = Event(
                topic=topic,
                payload=dict(payload) if isinstance(payload, dict) else {"value": payload},
                timestamp=time.time(),
                source=source,
                seq=self._seq,
            )
            self._latest[topic] = event
            self._history.append(event)
            targets = list(self._subscribers.get(topic, ())) + list(self._wildcard)

        for callback in targets:
            try:
                callback(event)
            except Exception as exc:  # noqa: BLE001 - mandatory engine fault isolation
                with self._lock:
                    self._error_count += 1
                    self._errors.append(
                        {
                            "time": time.time(),
                            "topic": topic,
                            "source": source,
                            "error": f"{type(exc).__name__}: {exc}",
                        }
                    )
        return event

    def latest(self, topic: str) -> Event | None:
        with self._lock:
            return self._latest.get(topic)

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._history)[-max(1, int(limit)) :]
        return [
            {
                "seq": e.seq,
                "topic": e.topic,
                "source": e.source,
                "timestamp": e.timestamp,
                "payload": e.payload,
            }
            for e in items
        ]

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "published": self._published_count,
                "errors": self._error_count,
                "recent_errors": list(self._errors)[-8:],
                "topics": sorted(self._latest.keys()),
            }
