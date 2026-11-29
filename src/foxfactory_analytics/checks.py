"""System checks (``manage.py check``) for the FOXFACTORY_ANALYTICS setting."""

from __future__ import annotations

import importlib.util

from django.core.checks import Error, Warning, register

from .conf import DEFAULTS, SETTINGS_NAME, TRANSPORTS, raw_settings


@register()
def check_settings(app_configs=None, **kwargs):
    from django.conf import settings

    messages = []
    user = getattr(settings, SETTINGS_NAME, None)
    if user is not None and not isinstance(user, dict):
        return [Error(f"{SETTINGS_NAME} must be a dict.", id="foxfactory_analytics.E001")]
    unknown = sorted(set(user or {}) - set(DEFAULTS))
    if unknown:
        messages.append(
            Warning(
                f"{SETTINGS_NAME} has unknown keys: {', '.join(unknown)}.",
                hint=f"Known keys: {', '.join(sorted(DEFAULTS))}.",
                id="foxfactory_analytics.W001",
            )
        )
    s = raw_settings()
    key = s["API_KEY"]
    if s["ENABLED"] is True and not key:
        messages.append(
            Error(
                f"{SETTINGS_NAME}['ENABLED'] is True but API_KEY is not set.",
                hint="Create a key in the analytics dashboard: App -> Integrations -> API keys.",
                id="foxfactory_analytics.E002",
            )
        )
    if key and not str(key).startswith("fa_sk_"):
        messages.append(
            Warning(
                f"{SETTINGS_NAME}['API_KEY'] does not look like a server key (fa_sk_...).",
                id="foxfactory_analytics.W002",
            )
        )
    if s["TRANSPORT"] not in TRANSPORTS:
        messages.append(
            Error(
                f"{SETTINGS_NAME}['TRANSPORT'] must be one of {', '.join(TRANSPORTS)}.",
                id="foxfactory_analytics.E003",
            )
        )
    elif s["TRANSPORT"] == "celery" and importlib.util.find_spec("celery") is None:
        messages.append(
            Error(
                f"{SETTINGS_NAME}['TRANSPORT'] is 'celery' but Celery is not installed.",
                hint="Install foxfactory-analytics-django[celery] or pick another transport.",
                id="foxfactory_analytics.E004",
            )
        )
    visitor = s["VISITOR_ID"]
    if isinstance(visitor, str):
        from django.utils.module_loading import import_string

        try:
            import_string(visitor)
        except ImportError as err:
            messages.append(
                Error(
                    f"{SETTINGS_NAME}['VISITOR_ID'] cannot be imported: {err}",
                    id="foxfactory_analytics.E005",
                )
            )
    if not 1 <= int(s["BATCH_SIZE"]) <= 100:
        messages.append(
            Warning(
                f"{SETTINGS_NAME}['BATCH_SIZE'] is clamped to 1..100 (the server's limit).",
                id="foxfactory_analytics.W003",
            )
        )
    return messages
