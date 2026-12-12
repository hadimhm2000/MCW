"""App configuration for the reports app."""

from django.apps import AppConfig


class ReportsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "reports"
    verbose_name = "Reports"

    def ready(self) -> None:
        from reports import catalog, kpis, timeline  # noqa: F401  (registers reports and timeline kinds)
