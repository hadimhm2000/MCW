"""Messenger tables (docs/phase3/data_model_messenger.md, section 7).

Spaces hold channels; conversations are direct (two people) or small groups. A message belongs to
exactly one channel or one conversation. Edits and deletes keep the previous text in
`message_versions` (the trace the map asks for); nothing is hard-deleted.
"""

from __future__ import annotations

from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.utils import timezone

from core.models import SoftDeleteModel, TimeStampedModel


class Space(SoftDeleteModel):
    owner = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=120)
    unit = models.ForeignKey("org.Unit", null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "spaces"
        indexes = [models.Index(fields=["owner"]), models.Index(fields=["unit"])]

    def __str__(self) -> str:
        return self.name


class ChannelKind(models.TextChoices):
    TEXT = "text", "متنی"
    ANNOUNCE_ONLY = "announce_only", "فقط اعلان"
    COLLAB = "collab", "کار مشترک"
    PUBLIC = "public", "عمومی"


class Channel(TimeStampedModel):
    space = models.ForeignKey(Space, null=True, blank=True, on_delete=models.PROTECT, related_name="channels")
    name = models.CharField(max_length=120)
    description = models.CharField(max_length=300, blank=True)
    kind = models.CharField(max_length=16, choices=ChannelKind.choices, default=ChannelKind.TEXT)
    owner = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    archived_at = models.DateTimeField(null=True, blank=True)
    # Transparent supervisor (map 9.1): the owner's direct upstream reads the channel. Refreshed from the
    # org tree by chat.services.refresh_observer (on use and hourly); a post covers holders and delegates.
    observer_position = models.ForeignKey(
        "org.Position", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    observer_person = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        db_table = "channels"
        indexes = [models.Index(fields=["space"]), models.Index(fields=["owner"])]

    def __str__(self) -> str:
        return self.name


class MemberRole(models.TextChoices):
    OWNER = "owner", "مالک"
    ADMIN = "admin", "مدیر کانال"
    MEMBER = "member", "عضو"
    READ_ONLY = "read_only", "فقط‌خواننده"


class ChannelMember(TimeStampedModel):
    channel = models.ForeignKey(Channel, on_delete=models.PROTECT, related_name="memberships")
    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    role = models.CharField(max_length=10, choices=MemberRole.choices, default=MemberRole.MEMBER)
    muted_until = models.DateTimeField(null=True, blank=True)
    last_read_message_id = models.BigIntegerField(null=True, blank=True)
    left_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "channel_members"
        constraints = [models.UniqueConstraint(fields=["channel", "person"], name="channel_members_uniq")]
        indexes = [models.Index(fields=["person"])]


class ConversationKind(models.TextChoices):
    DM = "dm", "مستقیم"
    GROUP = "group", "گروه کوچک"


class Conversation(TimeStampedModel):
    kind = models.CharField(max_length=8, choices=ConversationKind.choices)
    title = models.CharField(max_length=120, blank=True)
    created_by = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    # For a DM: "<small id>:<big id>", so the same pair always reuses one conversation.
    dm_key = models.CharField(max_length=40, null=True, blank=True, unique=True)

    class Meta:
        db_table = "conversations"


class ConversationMember(TimeStampedModel):
    conversation = models.ForeignKey(Conversation, on_delete=models.PROTECT, related_name="memberships")
    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    muted_until = models.DateTimeField(null=True, blank=True)
    last_read_message_id = models.BigIntegerField(null=True, blank=True)
    left_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "conversation_members"
        constraints = [
            models.UniqueConstraint(fields=["conversation", "person"], name="conversation_members_uniq")
        ]
        indexes = [models.Index(fields=["person"])]


class MessageKind(models.TextChoices):
    TEXT = "text", "متن"
    VOICE = "voice", "ویس"
    VIDEO = "video", "ویدیو"
    IMAGE = "image", "عکس"
    FILE = "file", "فایل"
    SYSTEM = "system", "سیستمی"


class Message(models.Model):
    id = models.BigAutoField(primary_key=True)
    channel = models.ForeignKey(Channel, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    conversation = models.ForeignKey(
        Conversation, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    sender = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    body = models.TextField(blank=True)
    search_text = models.TextField(blank=True)  # normalize_fa(body), for Persian-aware search
    kind = models.CharField(max_length=8, choices=MessageKind.choices, default=MessageKind.TEXT)
    urgent = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)
    edited_at = models.DateTimeField(null=True, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    client_uuid = models.UUIDField(unique=True)

    class Meta:
        db_table = "messages"
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(channel__isnull=False, conversation__isnull=True)
                    | models.Q(channel__isnull=True, conversation__isnull=False)
                ),
                name="messages_one_room",
            )
        ]
        indexes = [
            models.Index(fields=["channel", "id"]),
            models.Index(fields=["conversation", "id"]),
            models.Index(fields=["parent"]),
            models.Index(fields=["sender"]),
        ]

    @property
    def room(self) -> str:
        return f"c{self.channel_id}" if self.channel_id else f"v{self.conversation_id}"


class MessageVersion(models.Model):
    """The previous text of an edited or deleted message (append-only)."""

    message = models.ForeignKey(Message, on_delete=models.PROTECT, related_name="versions")
    body = models.TextField(blank=True)
    reason = models.CharField(max_length=8)  # edit / delete
    by = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "message_versions"
        indexes = [models.Index(fields=["message"])]


class MessageFile(models.Model):
    message = models.ForeignKey(Message, on_delete=models.PROTECT, related_name="files")
    file = models.ForeignKey(
        "core.StoredFile", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    duration_seconds = models.PositiveIntegerField(null=True, blank=True)
    expired_at = models.DateTimeField(null=True, blank=True)  # media removed by retention; text stays

    class Meta:
        db_table = "message_files"
        indexes = [models.Index(fields=["message"]), models.Index(fields=["file"])]


class MessageReaction(models.Model):
    message = models.ForeignKey(Message, on_delete=models.PROTECT, related_name="reactions")
    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    emoji = models.CharField(max_length=16)
    at = models.DateTimeField(default=timezone.now)
    removed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "message_reactions"
        constraints = [
            models.UniqueConstraint(fields=["message", "person", "emoji"], name="message_reactions_uniq")
        ]
        indexes = [models.Index(fields=["person"])]


class MessagePin(models.Model):
    message = models.OneToOneField(Message, on_delete=models.PROTECT, related_name="pin")
    pinned_by = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(default=timezone.now)
    unpinned_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "message_pins"
        indexes = [models.Index(fields=["pinned_by"])]


class Mention(models.Model):
    message = models.ForeignKey(Message, on_delete=models.PROTECT, related_name="mentions")
    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "mentions"
        constraints = [models.UniqueConstraint(fields=["message", "person"], name="mentions_uniq")]
        indexes = [models.Index(fields=["person"])]


class ChatPreference(TimeStampedModel):
    """«مزاحم نشوید» per person. Quiet outside shift comes from the notification settings."""

    person = models.OneToOneField("identity.Person", on_delete=models.PROTECT, related_name="+")
    dnd_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "chat_prefs"


class ChatUpload(TimeStampedModel):
    """A resumable upload (map 9.3: on a weak connection the file waits on the device and continues).
    The client sends chunks at `received`; the finished file becomes one message."""

    id = models.UUIDField(primary_key=True)  # = the message client_uuid
    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    room = models.CharField(max_length=24)
    kind = models.CharField(max_length=16)  # core FileKind: photo / video / voice / doc
    name = models.CharField(max_length=255, blank=True)
    size = models.PositiveBigIntegerField()
    received = models.PositiveBigIntegerField(default=0)
    caption = models.CharField(max_length=500, blank=True)
    message = models.ForeignKey(Message, null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "chat_uploads"
        indexes = [models.Index(fields=["person"])]


# --- public announcements (map 9.2) --------------------------------------------------------------


class AnnouncementLevel(models.TextChoices):
    NORMAL = "normal", "عادی"
    IMPORTANT = "important", "مهم"
    URGENT = "urgent", "فوری"


class Announcement(TimeStampedModel):
    author = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    title = models.CharField(max_length=200)
    body = models.TextField()
    level = models.CharField(
        max_length=10, choices=AnnouncementLevel.choices, default=AnnouncementLevel.NORMAL
    )
    requires_read_ack = models.BooleanField(default=False)
    # {"all": true} or {"units": [ids]}; unit_ids holds the chosen units AND their sub-units (for RLS)
    target = models.JSONField(default=dict)
    unit_ids = ArrayField(models.BigIntegerField(), default=list, blank=True)
    allow_comments = models.BooleanField(default=False)
    published_at = models.DateTimeField(default=timezone.now)
    withdrawn_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "announcements"
        indexes = [models.Index(fields=["author"]), models.Index(fields=["published_at"])]


class AnnouncementRead(models.Model):
    """One row per (announcement, person) once read or reminded; read_at null = not read yet."""

    announcement = models.ForeignKey(Announcement, on_delete=models.PROTECT, related_name="reads")
    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    read_at = models.DateTimeField(null=True, blank=True)
    reminders = models.PositiveSmallIntegerField(default=0)
    last_reminder_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "announcement_reads"
        constraints = [
            models.UniqueConstraint(fields=["announcement", "person"], name="announcement_reads_uniq")
        ]
        indexes = [models.Index(fields=["person"])]


class AnnouncementPoster(TimeStampedModel):
    """Extra posting permission (temporary or permanent), granted only by the CEO or the admin."""

    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    granted_by = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    from_at = models.DateTimeField(default=timezone.now)
    to_at = models.DateTimeField(null=True, blank=True)  # null = permanent
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(
        "identity.Person", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reason = models.CharField(max_length=300, blank=True)

    class Meta:
        db_table = "announcement_posters"
        indexes = [models.Index(fields=["person"]), models.Index(fields=["granted_by"])]


class AnnouncementComment(models.Model):
    """Only when the sender turned «اجازه نظر» on."""

    announcement = models.ForeignKey(Announcement, on_delete=models.PROTECT, related_name="comments")
    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    body = models.CharField(max_length=1000)
    created_at = models.DateTimeField(default=timezone.now)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "announcement_comments"
        indexes = [models.Index(fields=["announcement"]), models.Index(fields=["person"])]


class AnnouncementReaction(models.Model):
    announcement = models.ForeignKey(Announcement, on_delete=models.PROTECT, related_name="reactions")
    person = models.ForeignKey("identity.Person", on_delete=models.PROTECT, related_name="+")
    emoji = models.CharField(max_length=16)
    removed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "announcement_reactions"
        constraints = [
            models.UniqueConstraint(
                fields=["announcement", "person", "emoji"], name="announcement_reactions_uniq"
            )
        ]
