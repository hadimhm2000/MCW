"""Persian normalization."""

from hypothesis import given
from hypothesis import strategies as st

from core.text import normalize_fa, search_key


def test_variants_match():
    assert normalize_fa("مُحمّد") == normalize_fa("محمد")
    assert normalize_fa("علي") == normalize_fa("علی")
    assert normalize_fa("كاظم") == normalize_fa("کاظم")
    assert search_key("می‌شود") == search_key("می شود") == search_key("میشود")
    assert normalize_fa("۱۲۳") == "123"


@given(st.text())
def test_normalize_is_idempotent(text):
    once = normalize_fa(text)
    assert normalize_fa(once) == once
