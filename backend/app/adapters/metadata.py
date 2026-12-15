import math
import re


# Player tags are untrusted metadata. Never pass stream URLs through the API,
# even when an upstream source copies one into a title or artist field.
_SENSITIVE_TAG = re.compile(
    r"(?:\b(?:[a-z][a-z0-9+.-]*://|www\.)|[?&](?:p|t|u|s|token|key|password|api_key)=)",
    re.IGNORECASE,
)


def safe_tag(value: object) -> str | None:
    if not isinstance(value, str) or _SENSITIVE_TAG.search(value):
        return None
    return " ".join(value.split())[:512] or None


def finite_number(value: object) -> float | None:
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def nonnegative_int(value: object) -> int | None:
    number = finite_number(value)
    return int(number) if number is not None and 0 <= number <= 2**53 - 1 else None


def volume_percent(value: object) -> int | None:
    level = finite_number(value)
    return int(level) if level is not None and 0 <= level <= 100 and level.is_integer() else None
