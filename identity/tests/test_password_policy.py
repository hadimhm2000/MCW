"""Password rules: letters, digits and symbols are allowed; weak passwords are refused."""

from __future__ import annotations

import pytest

from identity.pins import PinError, hash_new_pin, hash_pin, strength, validate_pin, verify_pin

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("pw", ["Kargah#2026", "tile-Factory9", "A1b2C3d4!", "zz9Kq!mw"])
def test_mixed_passwords_are_accepted(pw: str) -> None:
    validate_pin(pw)
    assert verify_pin(hash_new_pin(pw), pw)


@pytest.mark.parametrize(
    "pw",
    ["2580", "12345678", "abcdefgh", "aaaaaaaa", "password", "Ab1!", "onlyletters", "پسورد۱۲۳۴abc"],
)
def test_weak_or_invalid_passwords_are_refused(pw: str) -> None:
    with pytest.raises(PinError):
        validate_pin(pw)


def test_strength_levels_match_the_meter() -> None:
    assert strength("", minimum=8).level == "weak"
    assert strength("zxcvbnm1", minimum=8).level == "medium"
    assert strength("Kargah#2026", minimum=8).level == "strong"
    assert "عدد" in strength("Kargahyar!", minimum=8).missing


def test_persian_digits_are_normalized() -> None:
    assert verify_pin(hash_pin("Ab#۱۲۳۴۵"), "Ab#12345")


def test_old_numeric_pins_still_verify() -> None:
    assert verify_pin(hash_pin("2580"), "2580")


def test_minimum_length_comes_from_settings() -> None:
    from core.config import set_setting

    set_setting("account.password_min_length", 12, actor=None)
    with pytest.raises(PinError):
        validate_pin("Kargah#2026")
    validate_pin("Kargah#2026xy")
