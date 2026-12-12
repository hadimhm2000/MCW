"""Typed settings helper."""

import pytest

from core.config import SettingError, get_setting, reset_setting, set_setting
from core.models import ActivityEvent, Setting
from core.settings_registry import DEFINITIONS

pytestmark = pytest.mark.django_db


def test_defaults_without_rows():
    assert get_setting("invite.ttl_hours") == 24
    assert get_setting("sms.login_mode") == "all"


def test_set_validates_and_audits(make_person):
    admin = make_person()
    set_setting("login.max_failed", "7", actor=admin)
    assert get_setting("login.max_failed") == 7
    event = ActivityEvent.objects.get(action="setting.changed")
    assert event.before == {"value": 5} and event.after == {"value": 7}
    with pytest.raises(SettingError):
        set_setting("login.max_failed", 1, actor=admin)  # below the minimum
    with pytest.raises(SettingError):
        set_setting("sms.login_mode", "sometimes", actor=admin)
    with pytest.raises(SettingError):
        set_setting("no.such.key", 1, actor=admin)


def test_reset_to_default(make_person):
    admin = make_person()
    set_setting("invite.ttl_hours", 12, actor=admin)
    reset_setting("invite.ttl_hours", actor=admin)
    assert get_setting("invite.ttl_hours") == 24
    assert not Setting.objects.filter(key="invite.ttl_hours").exists()
    assert ActivityEvent.objects.filter(action="setting.reset").count() == 1


def test_every_default_is_valid():
    from core.config import validate

    for definition in DEFINITIONS:
        assert validate(definition, definition.default) == definition.default
