"""Bounded ephemeral server-sent-event buffers for AI progress and answer deltas.

SSE is a one-way HTTP event stream. Buffers are transport snapshots, never the
source of truth: SQLite owns job outcomes. Disconnecting a subscriber does not
cancel admitted work; reconnection may require retrieving the final receipt.
"""

import json
import threading
from collections import deque

from ai_center.models.schemas import ServiceError


class Streams:
    """Keep bounded per-request frames in one API process without blocking workers."""

    def __init__(self, max_jobs=64, max_frames=128):
        """Set memory bounds; max_jobs/max_frames are positive server limits.

        Creates no thread or IO. Older job buffers can be evicted; durable receipts
        remain available. The application must run one API process with this backend.
        """
        self.jobs = {}
        self.lock = threading.RLock()
        self.max_jobs, self.max_frames = max_jobs, max_frames
        self.subscribers = {}

    def publish(self, request_pk, event, data):
        """Append a JSON-serializable frame capped at 32 KB and return its sequence.

        request_pk is internal; event/data are server-selected safe public content.
        Old frames are evicted. No disk IO or subscriber wait runs in the worker.
        """
        encoded = json.dumps(data, ensure_ascii=False)
        if len(encoded.encode()) > 32768:
            raise ServiceError(503, "stream_frame_limit")
        with self.lock:
            if request_pk not in self.jobs:
                if len(self.jobs) >= self.max_jobs:
                    old = next(iter(self.jobs))
                    self.jobs.pop(old)
                self.jobs[request_pk] = [0, deque(maxlen=self.max_frames)]
            state = self.jobs[request_pk]
            state[0] += 1
            state[1].append((state[0], event, encoded))
            return state[0]

    def frames(self, request_pk, after):
        """Copy available frames after a cursor; missing history is not replayed.

        Returns sequence/event/encoded-data tuples. Receipts are the authoritative
        recovery mechanism after eviction/restart; this method performs no model IO.
        """
        with self.lock:
            return [v for v in self.jobs.get(request_pk, [0, []])[1] if v[0] > after]

    def subscribe(self, request_pk):
        """Reserve at most eight subscriber slots per request or reject with 429."""
        with self.lock:
            count = self.subscribers.get(request_pk, 0)
            if count >= 8:
                raise ServiceError(429, "stream_subscriber_limit")
            self.subscribers[request_pk] = count + 1

    def unsubscribe(self, request_pk):
        """Release a subscriber slot after disconnect/finalization; no job is cancelled."""
        with self.lock:
            count = self.subscribers.get(request_pk, 1) - 1
            if count:
                self.subscribers[request_pk] = count
            else:
                self.subscribers.pop(request_pk, None)
