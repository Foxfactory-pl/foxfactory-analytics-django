"""Settings: the ``FOXFACTORY_ANALYTICS`` dict in your Django settings, read on every use
(so ``override_settings`` in tests just works)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from django.conf import settings
from django.utils.module_loading import import_string

SETTINGS_NAME = "FOXFACTORY_ANALYTICS"
TRANSPORTS = ("thread", "celery", "sync")

DEFAULTS: dict[str, Any] = {
    # The app's server API key from the dashboard (App -> Integrations -> API keys).
    "API_KEY": None,
    "API_URL": "https://analytics.foxfactory.pl",
    # None: on when API_KEY is set. False turns sending off (track() is then a no-op).
    "ENABLED": None,
    # "thread" (background batching thread), "celery" (a Celery task per event) or "sync".
    "TRANSPORT": "thread",
    # Send events only after the surrounding transaction commits (dropped on rollback).
    "ON_COMMIT": True,
    # Seconds per HTTP request, and attempts after the first one on errors/429s.
    "TIMEOUT": 5.0,
    "MAX_RETRIES": 3,
    # Thread transport: events per request (server max 100), seconds to wait for more
    # events before sending, in-memory queue size, seconds to flush at process exit.
    "BATCH_SIZE": 100,
    "FLUSH_INTERVAL": 1.0,
    "MAX_QUEUE_SIZE": 10_000,
    "SHUTDOWN_TIMEOUT": 5.0,
    # Celery transport: queue name (None: Celery's default).
    "CELERY_QUEUE": None,
    # Callable (or dotted path) ``fn(user, request) -> str | None`` for visitor_id.
    "VISITOR_ID": "foxfactory_analytics.events.default_visitor_id",
    # Send request.path as the event's path when a request is passed.
    "INCLUDE_PATH": True,
    # Props merged into every event (event props win).
    "DEFAULT_PROPS": {},
    # Raise InvalidEvent from track() instead of logging and dropping the event.
    # None: follows settings.DEBUG.
    "STRICT": None,
}


@dataclass(frozen=True)
class Config:
    api_key: str | None
    api_url: str
    enabled: bool
    transport: str
    on_commit: bool
    timeout: float
    max_retries: int
    batch_size: int
    flush_interval: float
    max_queue_size: int
    shutdown_timeout: float
    celery_queue: str | None
    visitor_id: Callable[..., Any] | None
    include_path: bool
    default_props: dict[str, Any] = field(default_factory=dict)
    strict: bool = False

    @property
    def events_url(self) -> str:
        return self.api_url.rstrip("/") + "/api/v1/events"


def raw_settings() -> dict[str, Any]:
    """Defaults overlaid with the user's dict (unknown keys are reported by the system check)."""
    user = getattr(settings, SETTINGS_NAME, None) or {}
    return {**DEFAULTS, **user}


def _callable(value: Any) -> Callable[..., Any] | None:
    if value is None or callable(value):
        return value
    return import_string(value)


def get_config() -> Config:
    s = raw_settings()
    enabled = s["ENABLED"]
    if enabled is None:
        enabled = bool(s["API_KEY"])
    strict = s["STRICT"]
    if strict is None:
        strict = bool(getattr(settings, "DEBUG", False))
    return Config(
        api_key=s["API_KEY"],
        api_url=s["API_URL"],
        enabled=bool(enabled),
        transport=s["TRANSPORT"],
        on_commit=bool(s["ON_COMMIT"]),
        timeout=float(s["TIMEOUT"]),
        max_retries=int(s["MAX_RETRIES"]),
        batch_size=max(1, min(100, int(s["BATCH_SIZE"]))),
        flush_interval=float(s["FLUSH_INTERVAL"]),
        max_queue_size=int(s["MAX_QUEUE_SIZE"]),
        shutdown_timeout=float(s["SHUTDOWN_TIMEOUT"]),
        celery_queue=s["CELERY_QUEUE"],
        visitor_id=_callable(s["VISITOR_ID"]),
        include_path=bool(s["INCLUDE_PATH"]),
        default_props=dict(s["DEFAULT_PROPS"] or {}),
        strict=bool(strict),
    )
