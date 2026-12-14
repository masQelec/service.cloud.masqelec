"""One bounded retry schedule for legacy storage preparation."""
from dataclasses import dataclass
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

    def tick(self, link, attempt):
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
                return self.last
            if now < self.retry_after or (now < self.next_attempt and not recovered):
                return "WAIT_RETRY"
            result = attempt()
            self.last = result.code
            if result.code in ("COMPLETE", "EXTERNAL_ACTIVE", "PRESERVED_LIVE"):
                self.pending = False
                return result.code
            delay = min(300, 10 * 2 ** min(5, self.failures))
            self.failures += 1
            now = self.clock()
            self.retry_after = now + max(0, result.retry_after)
            self.next_attempt = now + min(300, delay * self.jitter(0.9, 1.1))
            return result.code
        finally:
            self._lock.release()
