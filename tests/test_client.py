import pytest

from foxfactory_analytics import APIError
from foxfactory_analytics.client import Client
from foxfactory_analytics.conf import get_config
from foxfactory_analytics.events import build_event


def make_client():
    return Client(get_config(), sleep=lambda s: None)


def test_single_event_body_and_headers(analytics, server):
    result = make_client().send([build_event("signup", {"plan": "pro"})])
    assert result.accepted == 1
    req = server.requests[0]
    assert req["path"] == "/api/v1/events"
    assert req["headers"]["Authorization"] == "Bearer fa_sk_test"
    assert req["headers"]["User-Agent"].startswith("foxfactory-analytics-django/")
    assert req["body"]["name"] == "signup"  # one event: not wrapped in {"events": [...]}


def test_batches_split_by_batch_size(analytics, server):
    analytics(BATCH_SIZE=2)
    result = make_client().send([build_event(f"e{i}") for i in range(5)])
    assert result.accepted == 5
    assert [len(r["body"].get("events", [r["body"]])) for r in server.requests] == [2, 2, 1]


def test_retries_5xx_then_succeeds(analytics, server):
    server.reply(503)
    server.reply(500)
    result = make_client().send([build_event("e")])
    assert result.accepted == 1
    assert len(server.requests) == 3
    # The same idempotency key every time, so the server counts it once.
    assert len({r["body"]["idempotency_key"] for r in server.requests}) == 1


def test_rate_limit_honours_retry_after(analytics, server):
    slept = []
    server.reply(429, {"error": {"code": "rate_limited", "retry_after": 7}}, {"Retry-After": "7"})
    client = Client(get_config(), sleep=slept.append)
    assert client.send([build_event("e")]).accepted == 1
    assert slept == [7.0]


def test_gives_up_after_max_retries(analytics, server):
    for _ in range(3):
        server.reply(503)
    result = make_client().send([build_event("e")])
    assert result.failed == 1 and result.accepted == 0
    assert len(server.requests) == 3  # first try + MAX_RETRIES=2


def test_401_is_not_retried_and_can_raise(analytics, server):
    server.reply(401, {"error": {"code": "api_key.invalid", "message": "Invalid API key."}})
    with pytest.raises(APIError) as info:
        make_client().send([build_event("e")], raise_errors=True)
    assert info.value.code == "api_key.invalid"
    assert len(server.requests) == 1


def test_422_resends_the_valid_events(analytics, server):
    server.reply(
        422,
        {
            "error": {
                "code": "validation_failed",
                "fields": {"events.1.occurred_at": "out_of_range"},
            }
        },
    )
    events = [build_event("a"), build_event("b"), build_event("c")]
    result = make_client().send(events)
    assert result.accepted == 2 and result.failed == 1
    assert [e["name"] for e in server.requests[1]["body"]["events"]] == ["a", "c"]


def test_413_splits_the_batch(analytics, server):
    server.reply(413, {"error": {"code": "payload_too_large"}})
    result = make_client().send([build_event(f"e{i}") for i in range(4)])
    assert result.accepted == 4
    assert len(server.requests) == 3


def test_network_error_is_retried_then_dropped(analytics, settings):
    analytics(API_URL="http://127.0.0.1:9", TIMEOUT=0.5)  # nothing listens on port 9
    result = make_client().send([build_event("e")])
    assert result.failed == 1
