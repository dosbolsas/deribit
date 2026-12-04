"""Bound concurrent MCP operations and cooperatively budget their upstream work."""
from contextvars import ContextVar
from contextlib import contextmanager
import threading
import time
import httpx

# One process-wide limit, not a per-IP queue. Nginx still handles public rate limits.
SLOTS = threading.BoundedSemaphore(2)
DEADLINE = ContextVar('deribit_request_deadline', default=None)
DEFAULT_SECONDS = 45.0


def remaining():
    deadline = DEADLINE.get()
    if deadline is None:
        return None
    left = deadline - time.monotonic()
    if left <= 0:
        raise RuntimeError('Request work budget exhausted; retry with fewer instruments/scenarios.')
    return left


def bounded(seconds):
    left = remaining()
    return seconds if left is None else min(seconds, left)


@contextmanager
def lock_slot(lock):
    if not lock.acquire(timeout=bounded(10.0)):
        raise RuntimeError('Upstream request lock busy; retry later.')
    try:
        remaining()
        yield
    finally:
        lock.release()


def paced_sleep(seconds):
    if seconds > bounded(seconds):
        raise RuntimeError('Request work budget exhausted before next upstream call.')
    time.sleep(seconds)
    remaining()


def timeout(seconds, connect=5.0):
    # HTTPX timeouts are per network phase, not a hard wall-clock deadline.
    cap = bounded(seconds)
    return httpx.Timeout(cap, connect=min(connect, cap))


def run(fn, *args, **kwargs):
    if DEADLINE.get() is not None:
        remaining()
        return fn(*args, **kwargs)
    if not SLOTS.acquire(blocking=False):
        raise RuntimeError('Server busy (two active requests); retry later.')
    token = DEADLINE.set(time.monotonic() + DEFAULT_SECONDS)
    try:
        result = fn(*args, **kwargs)
        remaining()
        return result
    finally:
        DEADLINE.reset(token)
        SLOTS.release()
