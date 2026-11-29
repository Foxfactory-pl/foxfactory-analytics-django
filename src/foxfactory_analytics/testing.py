"""Test helpers: record events instead of sending them.

    from foxfactory_analytics.testing import capture

    def test_signup(client):
        with capture() as events:
            client.post("/signup/", {...})
        assert events.names == ["signup"]
        assert events[0].props == {"plan": "pro"}

Inside ``capture()`` events are always validated strictly (InvalidEvent is raised), are
recorded even when analytics is disabled, and ignore ON_COMMIT (so they also show up in
TestCase, whose transaction never commits).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from . import tracking
from .events import Event


class CapturedEvents(list):
    """A list of Event with a few shortcuts."""

    @property
    def names(self) -> list[str]:
        return [e.name for e in self]

    def named(self, name: str) -> list[Event]:
        return [e for e in self if e.name == name]


@contextmanager
def capture() -> Iterator[CapturedEvents]:
    events = CapturedEvents()
    tracking._recorders.append(events)
    try:
        yield events
    finally:
        tracking._recorders.remove(events)
