"""PIN rules and hashing (argon2). PINs are never logged or stored in clear text."""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()  # argon2id with library defaults

MIN_LEN, MAX_LEN = 4, 8


class PinError(ValueError):
    """The PIN does not follow the rules. The message is safe to show (Persian)."""


def validate_pin(pin: str) -> None:
    if not pin.isascii() or not pin.isdigit():
        pin = pin.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    if not pin.isdigit() or not (MIN_LEN <= len(pin) <= MAX_LEN):
        raise PinError(f"رمز (PIN) باید {MIN_LEN} تا {MAX_LEN} رقم باشد.")
    if len(set(pin)) == 1 or pin in "0123456789" or pin in "9876543210":
        raise PinError("رمز خیلی ساده است؛ عددهای تکراری یا پشت‌سرهم انتخاب نکنید.")


def normalize_pin(pin: str) -> str:
    return pin.strip().translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))


def hash_pin(pin: str) -> str:
    pin = normalize_pin(pin)
    validate_pin(pin)
    return _hasher.hash(pin)


def verify_pin(pin_hash: str, pin: str) -> bool:
    try:
        return _hasher.verify(pin_hash, normalize_pin(pin))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def dummy_verify(pin: str) -> None:
    """Spend the same time as a real check when the code does not exist (no user enumeration)."""
    verify_pin(_DUMMY_HASH, pin)


_DUMMY_HASH = _hasher.hash("00000000-not-a-real-pin")
