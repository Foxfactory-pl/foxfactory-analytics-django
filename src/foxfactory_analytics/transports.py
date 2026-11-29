"""How events get from track() to the server: ``sync``, ``thread`` (default) or ``celery``."""

from __future__ import annotations

import atexit
import logging
import os
import queue
import threading
import time

from .client import Client, SendResult
from .conf import Config
from .events import Event

logger = logging.getLogger("foxfactory_analytics")


class Transport:
    name = "base"

    def __init__(self, config: Config):
        self.config = config

    def send(self, event: Event) -> None:
        raise NotImplementedError

    def flush(self, timeout: float | None = None) -> bool:
        """Blocks until queued events are sent (or timeout). True when nothing is left."""
        return True

    def shutdown(self, timeout: float | None = None) -> None:
        self.flush(timeout)


class SyncTransport(Transport):
    """Sends in the calling thread (adds the request's latency to yours)."""

    name = "sync"

    def send(self, event: Event) -> None:
        Client(self.config).send([event])


class CeleryTransport(Transport):
    """One Celery task per event; the worker does the HTTP call (and its retries)."""

    name = "celery"

    def send(self, event: Event) -> None:
        from .tasks import send_events

        options = {"queue": self.config.celery_queue} if self.config.celery_queue else {}
        send_events.apply_async(args=([event.to_dict()],), **options)


class ThreadTransport(Transport):
    """An in-memory queue drained by a daemon thread in batches of up to BATCH_SIZE.

    The thread starts on the first event and is restarted after a fork (gunicorn/uwsgi with
    preloading). At interpreter exit queued events get SHUTDOWN_TIMEOUT seconds to go out.
    When the queue is full new events are dropped (with a warning) rather than blocking."""

    name = "thread"

    def __init__(self, config: Config):
        super().__init__(config)
        self._lock = threading.Lock()
        self._queue: queue.Queue[Event] = queue.Queue(maxsize=config.max_queue_size)
        self._thread: threading.Thread | None = None
        self._pid = os.getpid()
        self._stopping = threading.Event()
        self._dropped_warned: float | None = None  # monotonic time of the last warning

    def send(self, event: Event) -> None:
        self._ensure_thread()
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            now = time.monotonic()
            if self._dropped_warned is None or now - self._dropped_warned > 60:
                self._dropped_warned = now
                logger.warning(
                    "Analytics: queue full (%d events), dropping events", self.config.max_queue_size
                )

    def _ensure_thread(self) -> None:
        if os.getpid() != self._pid:
            # Forked: the parent's thread does not exist here; start over with an empty queue
            # (the parent sends what it queued).
            self._pid = os.getpid()
            self._lock = threading.Lock()
            self._queue = queue.Queue(maxsize=self.config.max_queue_size)
            self._thread = None
            self._stopping = threading.Event()
        if self._thread is not None and self._thread.is_alive():
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stopping.clear()
            self._thread = threading.Thread(
                target=self._run, name="foxfactory-analytics", daemon=True
            )
            self._thread.start()

    def _run(self) -> None:
        client = Client(self.config)
        while True:
            batch = self._next_batch()
            if batch is None:
                return
            if not batch:
                continue
            try:
                client.send(batch)
            except Exception:  # noqa: BLE001 - never let the thread die
                logger.exception("Analytics: unexpected error sending %d events", len(batch))
            finally:
                for _ in batch:
                    self._queue.task_done()

    def _next_batch(self) -> list[Event] | None:
        try:
            first = self._queue.get(timeout=0.5)
        except queue.Empty:
            return None if self._stopping.is_set() else []
        batch = [first]
        deadline = time.monotonic() + self.config.flush_interval
        while len(batch) < self.config.batch_size:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or self._stopping.is_set():
                # When stopping, still take whatever is already queued (no waiting).
                try:
                    while len(batch) < self.config.batch_size:
                        batch.append(self._queue.get_nowait())
                except queue.Empty:
                    pass
                break
            try:
                batch.append(self._queue.get(timeout=remaining))
            except queue.Empty:
                break
        return batch

    def pending(self) -> int:
        """Events queued or being sent (task_done() is called after each send)."""
        return self._queue.unfinished_tasks

    def flush(self, timeout: float | None = None) -> bool:
        if os.getpid() != self._pid or self._thread is None:
            return self._queue.qsize() == 0
        deadline = None if timeout is None else time.monotonic() + timeout
        # Wake the batcher so it does not wait out FLUSH_INTERVAL.
        self._stopping.set()
        try:
            while self.pending():
                if not self._thread.is_alive():
                    self._ensure_thread()
                if deadline is not None and time.monotonic() >= deadline:
                    return False
                time.sleep(0.02)
            return True
        finally:
            self._stopping.clear()

    def shutdown(self, timeout: float | None = None) -> None:
        left = self.flush(self.config.shutdown_timeout if timeout is None else timeout)
        self._stopping.set()
        if not left:
            logger.warning("Analytics: %d events not sent at shutdown", self.pending())


TRANSPORT_CLASSES: dict[str, type[Transport]] = {
    "sync": SyncTransport,
    "thread": ThreadTransport,
    "celery": CeleryTransport,
}

_current: Transport | None = None
_current_lock = threading.Lock()


def get_transport(config: Config) -> Transport:
    """The process-wide transport, rebuilt when the settings change."""
    global _current
    current = _current
    if current is not None and current.config == config:
        return current
    with _current_lock:
        if _current is not None and _current.config == config:
            return _current
        old = _current
        try:
            cls = TRANSPORT_CLASSES[config.transport]
        except KeyError:
            raise ValueError(
                f"FOXFACTORY_ANALYTICS['TRANSPORT'] must be one of {sorted(TRANSPORT_CLASSES)},"
                f" not {config.transport!r}"
            ) from None
        _current = cls(config)
    if old is not None:
        old.shutdown(timeout=old.config.shutdown_timeout)
    return _current


def reset_transport() -> None:
    """Flushes and forgets the current transport (settings changed, tests)."""
    global _current
    with _current_lock:
        old, _current = _current, None
    if old is not None:
        old.shutdown()


def _at_exit() -> None:
    current = _current
    if current is not None:
        try:
            current.shutdown()
        except Exception:  # noqa: BLE001
            logger.exception("Analytics: error flushing at exit")


atexit.register(_at_exit)

__all__ = [
    "CeleryTransport",
    "SendResult",
    "SyncTransport",
    "ThreadTransport",
    "Transport",
    "get_transport",
    "reset_transport",
]
