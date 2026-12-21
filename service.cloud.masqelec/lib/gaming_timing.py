"""Bounded internal IPC timing; records names and durations, never arguments."""
from contextlib import contextmanager
import threading
import time

_scope = threading.local()


@contextmanager
def using(callback):
    old = getattr(_scope, "callback", None)
    _scope.callback = callback
    try:
        yield
    finally:
        _scope.callback = old


@contextmanager
def stage(name):
    callback = getattr(_scope, "callback", None)
    if callback is None:
        yield
        return
    start = time.monotonic_ns()
    try:
        yield
    finally:
        callback(name, time.monotonic_ns() - start)
