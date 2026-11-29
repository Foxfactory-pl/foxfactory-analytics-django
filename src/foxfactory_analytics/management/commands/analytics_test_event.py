"""manage.py analytics_test_event: sends one event right away and reports what the server said.
Use it to check the API key and connectivity from a deployed server."""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from foxfactory_analytics.client import Client
from foxfactory_analytics.conf import get_config
from foxfactory_analytics.events import build_event
from foxfactory_analytics.exceptions import AnalyticsError


class Command(BaseCommand):
    help = "Send a test event to Foxfactory Analytics synchronously and print the result."

    def add_arguments(self, parser):
        parser.add_argument("--name", default="test_event", help="Event name (default test_event).")
        parser.add_argument("--props", default='{"test": true}', help="Props as a JSON object.")
        parser.add_argument("--visitor-id", default=None)

    def handle(self, *args, name, props, visitor_id, **options):
        config = get_config()
        if not config.api_key:
            raise CommandError("FOXFACTORY_ANALYTICS['API_KEY'] is not set.")
        try:
            props_dict = json.loads(props)
        except ValueError as err:
            raise CommandError(f"--props is not JSON: {err}") from None
        try:
            event = build_event(name, props_dict, visitor_id=visitor_id)
            result = Client(config).send([event], raise_errors=True)
        except AnalyticsError as err:
            raise CommandError(f"Failed: {err}") from None
        if not config.enabled:
            self.stderr.write("Note: ENABLED is False, so track() does not send in this project.")
        self.stdout.write(
            self.style.SUCCESS(
                f"Sent {name!r} to {config.events_url}: accepted={result.accepted}"
                f" duplicates={result.duplicates}"
            )
        )
