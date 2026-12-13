"""Password rules and hashing (argon2). Passwords are never logged or stored in clear text.

The model and field names still say "pin" (the first version used a numeric PIN); a password may
now hold English letters, digits and symbols. Old numeric PINs keep working at login.
"""

from __future__ import annotations

import string
from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()  # argon2id with library defaults

MAX_LEN = 64
_DIGITS_FA = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_SYMBOLS = set(string.punctuation)
_SEQUENCES = ("0123456789", "abcdefghijklmnopqrstuvwxyz", "qwertyuiop", "asdfghjkl", "zxcvbnm")
_COMMON = {"password", "passw0rd", "p@ssw0rd", "qwerty123", "admin123", "iloveyou", "12345678a"}


class PinError(ValueError):
    """The password does not follow the rules. The message is safe to show (Persian)."""


@dataclass(frozen=True)
class Strength:
    level: str  # "weak" | "medium" | "strong"
    score: int  # 0..4
    missing: tuple[str, ...]  # Persian hints for what would make it stronger


def min_length() -> int:
    from core.config import get_int

    return get_int("account.password_min_length")


def normalize_pin(pin: str) -> str:
    return pin.strip().translate(_DIGITS_FA)


def _classes(pw: str) -> dict[str, bool]:
    return {
        "lower": any(c in string.ascii_lowercase for c in pw),
        "upper": any(c in string.ascii_uppercase for c in pw),
        "digit": any(c.isdigit() for c in pw),
        "symbol": any(c in _SYMBOLS for c in pw),
    }


def _too_simple(pw: str) -> bool:
    low = pw.lower()
    if len(set(low)) <= 2 or low in _COMMON:
        return True
    return any(low in seq or low in seq[::-1] for seq in _SEQUENCES)


def strength(pw: str, *, minimum: int | None = None) -> Strength:
    """Score a password the same way static/js/kh-password.js does (keep the two in step)."""
    pw = normalize_pin(pw)
    minimum = min_length() if minimum is None else minimum
    kinds = _classes(pw)
    missing: list[str] = []
    if len(pw) < minimum:
        missing.append(f"دست‌کم {minimum} نویسه")
    if not (kinds["lower"] or kinds["upper"]):
        missing.append("حرف انگلیسی")
    if not kinds["digit"]:
        missing.append("عدد")
    if not kinds["symbol"]:
        missing.append("نماد مثل ! یا @")
    if not (kinds["lower"] and kinds["upper"]):
        missing.append("حرف بزرگ و کوچک")
    if len(pw) < minimum or _too_simple(pw):
        return Strength("weak", 0 if not pw else 1, tuple(missing))
    variety = sum(1 for v in kinds.values() if v)
    score = min(4, variety + (1 if len(pw) >= minimum + 4 else 0))
    if variety < 2:
        return Strength("weak", 1, tuple(missing))
    return Strength("strong" if score >= 4 else "medium", score, tuple(missing))


def validate_pin(pin: str) -> None:
    """Rules for a NEW password: long enough, not trivial, at least two kinds of characters."""
    pw = normalize_pin(pin)
    if any(c.isspace() for c in pw) or not pw.isascii():
        raise PinError("رمز عبور فقط حروف انگلیسی، عدد و نماد می‌پذیرد؛ فاصله و حروف فارسی نه.")
    if len(pw) > MAX_LEN:
        raise PinError(f"رمز عبور حداکثر {MAX_LEN} نویسه است.")
    result = strength(pw)
    if result.level == "weak":
        raise PinError(
            f"رمز عبور ضعیف است: دست‌کم {min_length()} نویسه و ترکیبی از حرف انگلیسی، عدد یا نماد انتخاب کنید."
        )


def hash_pin(pin: str) -> str:
    """Hash without the policy check (fixtures, old data). Use hash_new_pin for user input."""
    return _hasher.hash(normalize_pin(pin))


def hash_new_pin(pin: str) -> str:
    validate_pin(pin)
    return hash_pin(pin)


def verify_pin(pin_hash: str, pin: str) -> bool:
    try:
        return _hasher.verify(pin_hash, normalize_pin(pin))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def dummy_verify(pin: str) -> None:
    """Spend the same time as a real check when the code does not exist (no user enumeration)."""
    verify_pin(_DUMMY_HASH, pin)


_DUMMY_HASH = _hasher.hash("00000000-not-a-real-pin")
