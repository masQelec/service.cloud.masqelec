"""One bounded retry schedule for legacy storage preparation."""
from dataclasses import dataclass
import math
import random
import socket
import threading
import time


@dataclass(frozen=True)
class Result:
    code: str
    retry_after: float = 0


def link_available():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("1.1.1.1", 53))
            return sock.getsockname()[0] != "0.0.0.0"
    except OSError:
        return False


class Retry:
    def __init__(self, clock=time.monotonic, jitter=random.uniform):
        self.clock = clock
        self.jitter = jitter
        self._lock = threading.Lock()
        self.pending = True
        self.next_attempt = 0
        self.retry_after = 0
        self.failures = 0
        self.link = None
        self.last = "UNKNOWN"

    def restore(self, record, *, same_boot, age):
        sample = record.get("value")
        if not isinstance(sample, dict):
            return
        saved = record.get("mono")
        if type(saved) not in (int, float) or not 0 <= saved < math.inf:
            return
        now = self.clock()
        for attr in ("retry_after", "next_attempt"):
            value = sample.get(attr)
            if type(value) not in (int, float) or not 0 <= value < math.inf:
                continue
            if same_boot and saved <= now:
                setattr(self, attr, value)
            elif attr == "retry_after":
                setattr(self, attr, now + max(0, value - saved - (age or 0)))
        failures = sample.get("failures")
        if type(failures) is int and 0 <= failures <= 6:
            self.failures = failures
        if same_boot and type(sample.get("link")) is bool:
            self.link = sample["link"]

    def snapshot(self):
        return {key: getattr(self, key) for key in
                ("pending", "retry_after", "next_attempt", "failures", "link", "last")}

    def require_recovery(self):
        with self._lock:
            self.pending = True

    def tick(self, link, attempt, *, checkpoint=lambda sample: None):
        if not self._lock.acquire(blocking=False):
            return "IN_PROGRESS"
        try:
            if not self.pending:
                return "ALREADY_EXECUTED"
            now = self.clock()
            recovered = self.link is False and link
            self.link = link
            if not link:
                self.last = "NO_ROUTE"
                checkpoint(self.snapshot())
                return self.last
            if now < self.retry_after or (now < self.next_attempt and not recovered):
                checkpoint(self.snapshot())
                return "WAIT_RETRY"
            result = attempt()
            self.last = result.code
            if result.code in ("COMPLETE", "EXTERNAL_ACTIVE", "PRESERVED_LIVE"):
                self.pending = False
                self.retry_after = self.next_attempt = self.failures = 0
                checkpoint(self.snapshot())
                return result.code
            delay = min(300, 10 * 2 ** min(5, self.failures))
            self.failures = min(6, self.failures + 1)
            now = self.clock()
            self.retry_after = now + max(0, result.retry_after)
            self.next_attempt = now + min(300, delay * self.jitter(0.9, 1.1))
            checkpoint(self.snapshot())
            return result.code
        finally:
            self._lock.release()
