"""App configuration for the letters app."""

from django.apps import AppConfig


class LettersConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "letters"
    verbose_name = "Letters"

    def ready(self) -> None:
        from letters.hooks import register

        register()
