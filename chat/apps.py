"""App configuration for the chat app."""

from django.apps import AppConfig


class ChatConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "chat"
    verbose_name = "Messenger"

    def ready(self) -> None:
        from chat.hooks import register_all

        register_all()
