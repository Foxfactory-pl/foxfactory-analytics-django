"""Building and checking events against the server's rules (POST /api/v1/events)."""

from __future__ import annotations

import datetime as dt
import decimal
import enum
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from django.utils import timezone

from .exceptions import InvalidEvent

NAME_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,100}$")
CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
IDEMPOTENCY_RE = re.compile(r"^[\x21-\x7e]{1,100}$")
MAX_PROPS = 30
MAX_PROP_KEY = 100
MAX_STRING = 500
MAX_VISITOR = 200
MAX_PATH = 500
MAX_PAST = dt.timedelta(days=7)
MAX_FUTURE = dt.timedelta(minutes=5)


@dataclass
class Event:
    """One event as it will be sent. ``to_dict()`` is the JSON body of one event."""

    name: str
    props: dict[str, str | int | float | bool] = field(default_factory=dict)
    visitor_id: str | None = None
    path: str | None = None
    occurred_at: dt.datetime = field(default_factory=timezone.now)
    idempotency_key: str = field(default_factory=lambda: uuid.uuid4().hex)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "occurred_at": _iso(self.occurred_at),
            "idempotency_key": self.idempotency_key,
        }
        if self.props:
            data["props"] = self.props
        if self.visitor_id:
            data["visitor_id"] = self.visitor_id
        if self.path:
            data["path"] = self.path
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Event:
        """The inverse of ``to_dict()`` (used by the Celery task)."""
        return cls(
            name=data["name"],
            props=data.get("props") or {},
            visitor_id=data.get("visitor_id"),
            path=data.get("path"),
            occurred_at=dt.datetime.fromisoformat(data["occurred_at"].replace("Z", "+00:00")),
            idempotency_key=data["idempotency_key"],
        )


def default_visitor_id(user: Any, request: Any = None) -> str | None:
    """``"user:<pk>"`` for an authenticated user, None otherwise."""
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    pk = getattr(user, "pk", None)
    return None if pk is None else f"user:{pk}"


def _iso(value: dt.datetime) -> str:
    value = value.astimezone(dt.timezone.utc)
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def coerce_value(value: Any) -> str | int | float | bool | None:
    """A prop value the server accepts: str, int, float or bool. Common Python types are
    converted (Decimal -> float, datetime/date -> ISO, UUID/Enum -> value). None means
    "leave the prop out". Raises TypeError for anything else (lists, dicts, objects)."""
    if value is None:
        return None
    if isinstance(value, enum.Enum):
        value = value.value
    if isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, dt.datetime):
        return _iso(value) if value.tzinfo else value.isoformat()
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    raise TypeError(type(value).__name__)


def build_event(
    name: str,
    props: dict[str, Any] | None = None,
    *,
    visitor_id: str | int | None = None,
    path: str | None = None,
    occurred_at: dt.datetime | None = None,
    idempotency_key: str | None = None,
) -> Event:
    """Checks and normalises an event; raises InvalidEvent with every problem found."""
    errors: dict[str, str] = {}

    if not isinstance(name, str) or not name:
        errors["name"] = "required" if not name else "invalid"
    elif len(name) > 100:
        errors["name"] = "too_long"
    elif not NAME_RE.match(name):
        errors["name"] = "invalid"

    clean: dict[str, str | int | float | bool] = {}
    if props:
        if not isinstance(props, dict):
            errors["props"] = "invalid"
        else:
            for key, raw in props.items():
                key = str(key)
                if not key or len(key) > MAX_PROP_KEY or CONTROL_RE.search(key):
                    errors[f"props.{key}"] = "invalid"
                    continue
                try:
                    value = coerce_value(raw)
                except TypeError:
                    errors[f"props.{key}"] = "invalid"
                    continue
                if value is None:
                    continue
                if isinstance(value, float) and value != value:  # NaN is not JSON
                    errors[f"props.{key}"] = "invalid"
                    continue
                if isinstance(value, str) and len(value) > MAX_STRING:
                    errors[f"props.{key}"] = "too_long"
                    continue
                clean[key] = value
            if len(clean) > MAX_PROPS:
                errors["props"] = "too_long"

    if visitor_id is not None and not isinstance(visitor_id, bool):
        visitor_id = str(visitor_id) if isinstance(visitor_id, int) else visitor_id
        if not isinstance(visitor_id, str):
            errors["visitor_id"] = "invalid"
        elif len(visitor_id) > MAX_VISITOR:
            errors["visitor_id"] = "too_long"
    elif isinstance(visitor_id, bool):
        errors["visitor_id"] = "invalid"
    visitor_id = visitor_id or None

    if path:
        if not isinstance(path, str) or not path.startswith("/") or CONTROL_RE.search(path):
            errors["path"] = "invalid"
        elif len(path) > MAX_PATH:
            errors["path"] = "too_long"
    path = path or None

    now = timezone.now()
    if occurred_at is None:
        occurred_at = now
    elif not isinstance(occurred_at, dt.datetime):
        errors["occurred_at"] = "invalid"
    else:
        if timezone.is_naive(occurred_at):
            occurred_at = timezone.make_aware(occurred_at)
        if not (now - MAX_PAST <= occurred_at <= now + MAX_FUTURE):
            errors["occurred_at"] = "out_of_range"

    if idempotency_key is None:
        idempotency_key = uuid.uuid4().hex
    elif not isinstance(idempotency_key, str) or not idempotency_key:
        errors["idempotency_key"] = "invalid"
    elif len(idempotency_key) > 100:
        errors["idempotency_key"] = "too_long"
    elif not IDEMPOTENCY_RE.match(idempotency_key):
        errors["idempotency_key"] = "invalid"

    if errors:
        raise InvalidEvent(errors)
    return Event(
        name=name,
        props=clean,
        visitor_id=visitor_id,  # type: ignore[arg-type]
        path=path,
        occurred_at=occurred_at,  # type: ignore[arg-type]
        idempotency_key=idempotency_key,  # type: ignore[arg-type]
    )
