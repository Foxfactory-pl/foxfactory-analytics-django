"""The public API: track(), flush(), tracked()."""

from __future__ import annotations

import datetime as dt
import functools
import logging
from collections.abc import Callable
from typing import Any

from django.db import transaction

from .conf import get_config
from .events import Event, build_event
from .exceptions import InvalidEvent
from .transports import get_transport

logger = logging.getLogger("foxfactory_analytics")

# Set by foxfactory_analytics.testing.capture(): receives events instead of the transport.
_recorders: list[list[Event]] = []


def track(
    name: str,
    props: dict[str, Any] | None = None,
    *,
    request: Any = None,
    user: Any = None,
    visitor_id: str | int | None = None,
    path: str | None = None,
    occurred_at: dt.datetime | None = None,
    idempotency_key: str | None = None,
    on_commit: bool | None = None,
) -> Event | None:
    """Records a server-side event.

    - ``props``: flat dict of str/int/float/bool (Decimal, datetime, UUID, Enum are converted,
      None values are left out); at most 30 keys, strings up to 500 characters.
    - ``request`` / ``user``: who did it. ``visitor_id`` defaults to ``"user:<pk>"`` of
      ``user`` (or ``request.user``) when authenticated; see the ``VISITOR_ID`` setting.
      With ``request`` the event's ``path`` defaults to ``request.path``.
    - ``occurred_at``: defaults to now (at most 7 days back).
    - ``idempotency_key``: pass a stable one (``f"order-paid-{order.pk}"``) to make sure an
      event is counted once even if your code runs twice; a random one is used otherwise.
    - ``on_commit``: send after the current transaction commits (default: ``ON_COMMIT``).

    Returns the Event (or None when it was invalid and dropped). Never raises for delivery
    problems; raises InvalidEvent only when ``STRICT`` is on (default: ``settings.DEBUG``).
    """
    config = get_config()
    if user is None and request is not None:
        user = getattr(request, "user", None)
    if visitor_id is None and config.visitor_id is not None and (user or request) is not None:
        try:
            visitor_id = config.visitor_id(user, request)
        except Exception:  # noqa: BLE001
            logger.exception("Analytics: VISITOR_ID callable failed")
    if path is None and request is not None and config.include_path:
        path = getattr(request, "path", None) or None
        if path and len(path) > 500:
            path = path[:500]

    merged = {**config.default_props, **(props or {})}
    try:
        event = build_event(
            name,
            merged,
            visitor_id=visitor_id,
            path=path,
            occurred_at=occurred_at,
            idempotency_key=idempotency_key,
        )
    except InvalidEvent as err:
        if config.strict or _recorders:
            raise
        logger.error("Analytics: dropping event %r: %s", name, err.errors)
        return None

    if _recorders:
        for recorder in _recorders:
            recorder.append(event)
        return event
    if not config.enabled:
        logger.debug("Analytics disabled, not sending %r", name)
        return event

    send = functools.partial(_dispatch, event)
    if config.on_commit if on_commit is None else on_commit:
        try:
            transaction.on_commit(send)
            return event
        except Exception:  # noqa: BLE001 - no database configured: send right away
            pass
    send()
    return event


def _dispatch(event: Event) -> None:
    try:
        get_transport(get_config()).send(event)
    except Exception:  # noqa: BLE001
        logger.exception("Analytics: could not queue event %r", event.name)


def flush(timeout: float | None = 10.0) -> bool:
    """Waits until queued events are sent (thread transport). Call it at the end of scripts
    and management commands that must not lose events; True when the queue is empty."""
    config = get_config()
    if not config.enabled:
        return True
    return get_transport(config).flush(timeout)


def tracked(
    name: str,
    props: dict[str, Any] | Callable[..., dict[str, Any] | None] | None = None,
    *,
    only_success: bool = True,
) -> Callable:
    """View decorator: tracks ``name`` after the view returns.

    ``props`` is a dict or ``fn(request, response, *args, **kwargs) -> dict``. With
    ``only_success`` (default) responses with status >= 400 are not tracked. For class-based
    views use ``method_decorator(tracked("..."), name="post")``."""

    def decorator(view: Callable) -> Callable:
        @functools.wraps(view)
        def wrapper(request, *args, **kwargs):
            response = view(request, *args, **kwargs)
            status = getattr(response, "status_code", 200)
            if only_success and status >= 400:
                return response
            try:
                values = props(request, response, *args, **kwargs) if callable(props) else props
            except Exception:  # noqa: BLE001
                logger.exception("Analytics: props callable of %r failed", name)
                values = None
            track(name, values, request=request)
            return response

        return wrapper

    return decorator
