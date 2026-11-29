import datetime as dt
import decimal
import enum
import uuid

import pytest
from django.utils import timezone

from foxfactory_analytics import InvalidEvent
from foxfactory_analytics.events import Event, build_event, default_visitor_id


class Plan(enum.Enum):
    PRO = "pro"


def test_minimal_event_gets_time_and_idempotency_key():
    event = build_event("signup")
    data = event.to_dict()
    assert data["name"] == "signup"
    assert data["occurred_at"].endswith("Z")
    assert len(data["idempotency_key"]) == 32
    assert "props" not in data and "visitor_id" not in data and "path" not in data


def test_props_are_coerced():
    event = build_event(
        "order.paid",
        {
            "amount": decimal.Decimal("12.50"),
            "plan": Plan.PRO,
            "id": uuid.UUID(int=1),
            "day": dt.date(2026, 11, 1),
            "trial": False,
            "missing": None,
        },
    )
    assert event.props == {
        "amount": 12.5,
        "plan": "pro",
        "id": "00000000-0000-0000-0000-000000000001",
        "day": "2026-11-01",
        "trial": False,
    }


@pytest.mark.parametrize(
    "kwargs, field, code",
    [
        ({"name": ""}, "name", "required"),
        ({"name": "has space"}, "name", "invalid"),
        ({"name": "x" * 101}, "name", "too_long"),
        ({"props": {"tags": ["a"]}}, "props.tags", "invalid"),
        ({"props": {"s": "x" * 501}}, "props.s", "too_long"),
        ({"props": {f"k{i}": i for i in range(31)}}, "props", "too_long"),
        ({"visitor_id": "v" * 201}, "visitor_id", "too_long"),
        ({"path": "pricing"}, "path", "invalid"),
        ({"occurred_at": timezone.now() - dt.timedelta(days=8)}, "occurred_at", "out_of_range"),
        ({"idempotency_key": "has space"}, "idempotency_key", "invalid"),
    ],
)
def test_invalid(kwargs, field, code):
    kwargs.setdefault("name", "ok")
    with pytest.raises(InvalidEvent) as info:
        build_event(**kwargs)
    assert info.value.errors[field] == code


def test_all_errors_are_reported_at_once():
    with pytest.raises(InvalidEvent) as info:
        build_event("bad name", {"x": object()}, path="nope")
    assert set(info.value.errors) == {"name", "props.x", "path"}


def test_int_visitor_id_becomes_string():
    assert build_event("e", visitor_id=42).visitor_id == "42"


def test_round_trip_dict():
    event = build_event("e", {"a": 1}, visitor_id="u", path="/x", idempotency_key="k-1")
    again = Event.from_dict(event.to_dict())
    assert again.to_dict() == event.to_dict()


def test_default_visitor_id():
    class User:
        pk = 7
        is_authenticated = True

    class Anonymous:
        pk = None
        is_authenticated = False

    assert default_visitor_id(User()) == "user:7"
    assert default_visitor_id(Anonymous()) is None
    assert default_visitor_id(None) is None
