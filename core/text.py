"""Persian-aware text normalization for search (section 4.3)."""

import re
import unicodedata

_CHAR_MAP = str.maketrans(
    {
        "ي": "ی",  # Arabic yeh -> Persian yeh
        "ى": "ی",  # alef maksura
        "ك": "ک",  # Arabic kaf -> Persian kaf
        "ة": "ه",
        "ۀ": "ه",
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ٱ": "ا",
        "ؤ": "و",
        "‌": " ",  # zero-width non-joiner (half-space)
        "‍": "",
        "‎": "",
        "‏": "",
        "ـ": "",  # tatweel
        **{chr(0x06F0 + i): str(i) for i in range(10)},  # Persian digits
        **{chr(0x0660 + i): str(i) for i in range(10)},  # Arabic-Indic digits
    }
)
_SPACES = re.compile(r"\s+")


def normalize_fa(text: str) -> str:
    """Normalize Persian/Arabic variants so that search matches regardless of spelling.

    - ی/ي and ک/ك are unified, hamza/madda forms of alef are unified;
    - diacritics (harakat, tashdid, ...) are removed;
    - half-space and spaces are unified, digits become ASCII, case is folded.
    """
    if not text:
        return ""
    text = text.translate(_CHAR_MAP)
    decomposed = unicodedata.normalize("NFD", text)
    text = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    text = unicodedata.normalize("NFC", text)
    return _SPACES.sub(" ", text).strip().casefold()


def search_key(text: str) -> str:
    """Like normalize_fa, but also drops spaces so that 'می شود' == 'می‌شود' == 'میشود'."""
    return normalize_fa(text).replace(" ", "")
