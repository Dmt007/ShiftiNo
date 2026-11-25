from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any


_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def normalize_key_value(value: Any) -> str:
    """Return the stable text representation used by all shift joins."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value)).translate(_DIGITS)
    text = text.replace("ي", "ی").replace("ك", "ک").replace("ۀ", "ه")
    text = re.sub(r"\s+", " ", text.strip().casefold())
    return text


def shift_key(title: Any, start: Any, end: Any, address: Any, task: Any) -> str:
    """Build the canonical join key requested by the reporting layer."""
    parts = [normalize_key_value(value) for value in (title, start, end, address, task)]
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()
    return f"shift:{digest}"


def shift_core_key(title: Any, start: Any, end: Any, task: Any) -> str:
    """Build the fallback key for payloads that do not expose the address."""
    parts = [normalize_key_value(value) for value in (title, start, end, task)]
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()
    return f"shift-core:{digest}"
