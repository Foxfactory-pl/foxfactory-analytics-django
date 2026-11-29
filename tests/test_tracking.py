import logging
import threading
from unittest import mock

import pytest
from django.contrib.auth.models import AnonymousUser, User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import transaction
from django.test import RequestFactory

import foxfactory_analytics as analytics_pkg
from foxfactory_analytics import InvalidEvent, flush, track
from foxfactory_analytics.testing import capture
from foxfactory_analytics.transports import ThreadTransport, get_transport


def test_disabled_without_api_key(settings, server):
    settings.FOXFACTORY_ANALYTICS = {"API_URL": server.url, "TRANSPORT": "sync"}
    assert track("signup") is not None
    assert server.requests == []


def test_sync_transport_sends_immediately(analytics, server):
    track("signup", {"plan": "pro"}, visitor_id="u1")
    assert server.events[0]["name"] == "signup"
    assert server.events[0]["visitor_id"] == "u1"


def test_request_gives_user_and_path(analytics, server):
    request = RequestFactory().get("/pricing/")
    request.user = mock.Mock(pk=5, is_authenticated=True)
    track("signup", request=request)
    assert server.events[0]["visitor_id"] == "user:5"
    assert server.events[0]["path"] == "/pricing/"


def test_anonymous_request_has_no_visitor(analytics, server):
    request = RequestFactory().get("/")
    request.user = AnonymousUser()
    track("view", request=request)
    assert "visitor_id" not in server.events[0]


def test_custom_visitor_id_and_default_props(analytics, server):
    analytics(
        VISITOR_ID=lambda user, request: f"acct:{user.pk * 10}",
        DEFAULT_PROPS={"env": "test", "plan": "free"},
        INCLUDE_PATH=False,
    )
    request = RequestFactory().get("/x/")
    request.user = mock.Mock(pk=3, is_authenticated=True)
    track("signup", {"plan": "pro"}, request=request)
    event = server.events[0]
    assert event["visitor_id"] == "acct:30"
    assert event["props"] == {"env": "test", "plan": "pro"}
    assert "path" not in event


def test_invalid_event_is_logged_and_dropped(analytics, server, caplog):
    with caplog.at_level(logging.ERROR, "foxfactory_analytics"):
        assert track("bad name") is None
    assert "dropping event" in caplog.text
    assert server.requests == []


def test_strict_raises(analytics):
    analytics(STRICT=True)
    with pytest.raises(InvalidEvent):
        track("bad name")


@pytest.mark.django_db(transaction=True)
def test_on_commit_waits_for_commit(analytics, server):
    with transaction.atomic():
        track("order.paid")
        assert server.requests == []
    assert server.events[0]["name"] == "order.paid"


@pytest.mark.django_db(transaction=True)
def test_rollback_drops_event(analytics, server):
    with pytest.raises(RuntimeError), transaction.atomic():
        track("order.paid")
        raise RuntimeError
    assert server.requests == []


@pytest.mark.django_db(transaction=True)
def test_on_commit_can_be_skipped(analytics, server):
    with transaction.atomic():
        track("attempt", on_commit=False)
        assert len(server.requests) == 1


def test_thread_transport_batches_and_flushes(analytics, server):
    analytics(TRANSPORT="thread", FLUSH_INTERVAL=5)
    for i in range(5):
        track(f"e{i}")
    assert flush(timeout=5) is True
    assert sorted(e["name"] for e in server.events) == [f"e{i}" for i in range(5)]
    assert len(server.requests) == 1  # one batch
    assert isinstance(get_transport(analytics_pkg.tracking.get_config()), ThreadTransport)


def test_thread_transport_from_many_threads(analytics, server):
    analytics(TRANSPORT="thread", FLUSH_INTERVAL=0.05, BATCH_SIZE=10)
    threads = [threading.Thread(target=lambda: [track("t") for _ in range(20)]) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert flush(timeout=10)
    assert len(server.events) == 100


def test_thread_transport_drops_when_queue_full(analytics, server, caplog):
    analytics(TRANSPORT="thread", MAX_QUEUE_SIZE=1)
    transport = get_transport(analytics_pkg.tracking.get_config())
    with mock.patch.object(transport, "_ensure_thread"), caplog.at_level(logging.WARNING):
        track("a")
        track("b")
    assert "queue full" in caplog.text


def test_celery_transport(analytics):
    analytics(TRANSPORT="celery", CELERY_QUEUE="analytics")
    fake_task = mock.Mock()
    tasks = mock.Mock(send_events=fake_task)
    with mock.patch.dict("sys.modules", {"foxfactory_analytics.tasks": tasks}):
        track("signup", {"plan": "pro"})
    kwargs = fake_task.apply_async.call_args.kwargs
    assert kwargs["args"][0][0]["name"] == "signup"
    assert kwargs["queue"] == "analytics"


def test_celery_task_sends_events(analytics, server):
    celery = pytest.importorskip("celery")
    app = celery.Celery("tests", set_as_current=True)
    app.conf.task_always_eager = True
    analytics(TRANSPORT="celery")
    from foxfactory_analytics.tasks import send_events

    send_events.app = app  # bind the shared task to this app
    track("signup", {"plan": "pro"}, visitor_id="u1")
    assert server.events[0]["name"] == "signup"
    assert server.events[0]["visitor_id"] == "u1"


def test_capture_records_even_when_disabled(settings):
    settings.FOXFACTORY_ANALYTICS = {}
    with capture() as events:
        track("signup", {"plan": "pro"})
        track("login")
    assert events.names == ["signup", "login"]
    assert events.named("signup")[0].props == {"plan": "pro"}
    with capture(), pytest.raises(InvalidEvent):
        track("bad name")


@pytest.mark.django_db
def test_capture_ignores_on_commit_in_testcase_transaction(settings):
    settings.FOXFACTORY_ANALYTICS = {"API_KEY": "fa_sk_x", "TRANSPORT": "sync"}
    with capture() as events:
        User.objects.create(username="u")
        track("signup")
    assert events.names == ["signup"]


def test_tracked_decorator(client):
    with capture() as events:
        client.get("/signup/?plan=pro")
        client.get("/signup/?status=400")
    assert events.names == ["signup"]
    assert events[0].props == {"plan": "pro"}
    assert events[0].path == "/signup/"


def test_test_event_command(analytics, server, capsys):
    call_command("analytics_test_event")
    assert server.events[0]["name"] == "test_event"
    assert server.events[0]["props"] == {"test": True}
    assert "accepted=1" in capsys.readouterr().out


def test_test_event_command_reports_bad_key(analytics, server):
    server.reply(401, {"error": {"code": "api_key.invalid", "message": "Invalid API key."}})
    with pytest.raises(CommandError, match="api_key.invalid"):
        call_command("analytics_test_event")


def test_system_checks(settings):
    from foxfactory_analytics.checks import check_settings

    settings.FOXFACTORY_ANALYTICS = {"ENABLED": True, "TRANSPORT": "carrier-pigeon", "TYPO": 1}
    ids = {m.id for m in check_settings()}
    assert {
        "foxfactory_analytics.W001",
        "foxfactory_analytics.E002",
        "foxfactory_analytics.E003",
    } <= ids
    settings.FOXFACTORY_ANALYTICS = {"API_KEY": "fa_sk_ok"}
    assert check_settings() == []
