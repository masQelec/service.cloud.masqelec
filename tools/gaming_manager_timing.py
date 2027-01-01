"""Small monotonic stage timings, safe for persistent worker logs."""
from contextlib import contextmanager
from time import monotonic

@contextmanager
def phase(name):
    start=monotonic()
    try:
        yield
    finally:
        print(f"TIMING phase={name} seconds={monotonic()-start:.3f}",flush=True)
