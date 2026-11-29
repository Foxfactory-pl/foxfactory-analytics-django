"""The Celery task of the ``celery`` transport. Imported only when that transport is used
(or by Celery's autodiscovery), so Celery is an optional dependency."""

from __future__ import annotations

from celery import shared_task

from .client import Client
from .events import Event


@shared_task(name="foxfactory_analytics.send_events", ignore_result=True)
def send_events(events: list[dict]) -> dict:
    result = Client().send([Event.from_dict(e) for e in events])
    return {"accepted": result.accepted, "duplicates": result.duplicates, "failed": result.failed}
