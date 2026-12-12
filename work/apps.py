"""App configuration for the work app."""

from django.apps import AppConfig


class WorkConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "work"
    verbose_name = "Requests and tasks"

    def ready(self) -> None:
        from identity.invites import register_on_use
        from identity.models import InvitePurpose
        from work.colleagues import from_invite

        register_on_use(InvitePurpose.ADD_COLLEAGUE, from_invite)

        from work import collab

        register_on_use(InvitePurpose.JOIN_COLLAB, collab.from_invite)

        from work.offline_handlers import register_all

        register_all()
