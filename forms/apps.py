"""App configuration for the forms app."""

from django.apps import AppConfig


class FormsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "forms"
    verbose_name = "Forms and signatures"

    def ready(self) -> None:
        from forms.hooks import register

        register()
