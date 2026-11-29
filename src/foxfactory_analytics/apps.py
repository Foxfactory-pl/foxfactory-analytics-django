from django.apps import AppConfig


class FoxfactoryAnalyticsConfig(AppConfig):
    name = "foxfactory_analytics"
    label = "foxfactory_analytics"
    verbose_name = "Foxfactory Analytics"

    def ready(self) -> None:
        from . import checks  # noqa: F401 - registers the system checks
