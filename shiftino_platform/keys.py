from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any


_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_DATE = re.compile(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})(.*)$")


def _jalali_to_gregorian(year: int, month: int, day: int) -> tuple[int, int, int]:
    year += 1595
    days = -355668 + 365 * year + (year // 33) * 8 + ((year % 33) + 3) // 4 + day
    days += (month - 1) * 31 if month < 7 else (month - 1) * 30 + 6
    gyear = 400 * (days // 146097)
    days %= 146097
    if days > 36524:
        gyear += 100 * ((days - 1) // 36524)
        days = (days - 1) % 36524
        if days >= 365:
            days += 1
    gyear += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        gyear += (days - 1) // 365
        days = (days - 1) % 365
    day_of_year = days + 1
    leap = gyear % 4 == 0 and (gyear % 100 != 0 or gyear % 400 == 0)
    month_lengths = [31, 29 if leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    for gmonth, length in enumerate(month_lengths, 1):
        if day_of_year <= length:
            return gyear, gmonth, day_of_year
        day_of_year -= length
    return gyear, 12, 31


def _normalize_date_prefix(text: str) -> str:
    match = _DATE.match(text.replace("/", "-"))
    if not match:
        return text
    year, month, day = (int(part) for part in match.groups()[:3])
    if 1300 <= year <= 1499:
        year, month, day = _jalali_to_gregorian(year, month, day)
    if not 1 <= month <= 12 or not 1 <= day <= 31:
        return text
    return f"{year:04d}-{month:02d}-{day:02d}{match.group(4)}"


def normalize_key_value(value: Any) -> str:
    """Return the stable text representation used by all shift joins."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value)).translate(_DIGITS)
    text = text.replace("ي", "ی").replace("ك", "ک").replace("ۀ", "ه")
    text = re.sub(r"\s+", " ", text.strip().casefold())
    return _normalize_date_prefix(text)


def whole_toman_digits(value: object) -> str:
    amount = normalize_key_value(value).replace("٬", ",")
    if re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+", amount):
        return amount.replace(",", "")
    return ""


def mobile_for_sms(value: str | None) -> str | None:
    mobile = re.sub(r"[\s()-]", "", (value or "").translate(_DIGITS))
    if mobile.startswith(("+98", "0098")):
        mobile = "0" + mobile.partition("98")[2]
    elif re.fullmatch(r"9[0-9]{9}", mobile):
        mobile = "0" + mobile
    return mobile if re.fullmatch(r"09[0-9]{9}", mobile) else None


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
