import json
import threading
from collections import deque

from ceca_center.models.schemas import ServiceError


class Streams:
    def __init__(self, max_jobs=64, max_frames=128):
        self.jobs = {}
        self.lock = threading.RLock()
        self.max_jobs, self.max_frames = max_jobs, max_frames
        self.subscribers = {}

    def publish(self, request_pk, event, data):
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
        with self.lock:
            return [v for v in self.jobs.get(request_pk, [0, []])[1] if v[0] > after]

    def subscribe(self, request_pk):
        with self.lock:
            count = self.subscribers.get(request_pk, 0)
            if count >= 8:
                raise ServiceError(429, "stream_subscriber_limit")
            self.subscribers[request_pk] = count + 1

    def unsubscribe(self, request_pk):
        with self.lock:
            count = self.subscribers.get(request_pk, 1) - 1
            if count:
                self.subscribers[request_pk] = count
            else:
                self.subscribers.pop(request_pk, None)
