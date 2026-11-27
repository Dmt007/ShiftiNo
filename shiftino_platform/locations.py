from __future__ import annotations

from .keys import normalize_key_value


def known_location(value: object) -> tuple[str, str] | None:
    """Return the display name and code for a recognized site."""
    text = normalize_key_value(value).replace("\u200c", "")
    if text in {"z", "zarand"} or "زرند" in text:
        return "Zarand", "Z"
    if (
        text in {"m", "mehrabad"}
        or "مهراباد" in text.replace("آ", "ا").replace(" ", "")
        or "شهید محسن نجفی" in text
    ):
        return "Mehrabad", "M"
    return None


def report_location(name: str | None, code: str | None) -> str:
    site = known_location(name) or known_location(code)
    return site[0] if site else name or code or "—"
