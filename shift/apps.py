"""App configuration for the shift app."""

from django.apps import AppConfig


class ShiftConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "shift"
    verbose_name = "Shift handover"
