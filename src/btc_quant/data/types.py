"""Canonical time and frequency utilities for market data.

All timestamps handled by the data layer are timezone-aware UTC datetimes.
Naive datetimes are rejected so that local time can never silently leak into
the research data.
"""

from __future__ import annotations

import calendar
from datetime import UTC, datetime, timedelta

# Binance USDⓈ-M futures Kline intervals (the canonical frequency vocabulary).
FREQUENCIES: tuple[str, ...] = (
    "1m",
    "3m",
    "5m",
    "15m",
    "30m",
    "1h",
    "2h",
    "4h",
    "6h",
    "8h",
    "12h",
    "1d",
    "3d",
    "1w",
    "1M",
)

_FREQUENCY_SECONDS: dict[str, int] = {
    "1m": 60,
    "3m": 3 * 60,
    "5m": 5 * 60,
    "15m": 15 * 60,
    "30m": 30 * 60,
    "1h": 60 * 60,
    "2h": 2 * 60 * 60,
    "4h": 4 * 60 * 60,
    "6h": 6 * 60 * 60,
    "8h": 8 * 60 * 60,
    "12h": 12 * 60 * 60,
    "1d": 24 * 60 * 60,
    "3d": 3 * 24 * 60 * 60,
    "1w": 7 * 24 * 60 * 60,
}

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class InvalidTimeError(ValueError):
    """Raised when a timestamp is missing a timezone or is malformed."""


def is_valid_frequency(frequency: str) -> bool:
    return frequency in FREQUENCIES


def validate_frequency(frequency: str) -> str:
    if frequency not in FREQUENCIES:
        valid = ", ".join(FREQUENCIES)
        raise ValueError(f"unsupported interval {frequency!r}; expected one of: {valid}")
    return frequency


def ensure_utc(value: datetime) -> datetime:
    """Return an aware UTC datetime, rejecting naive input."""
    if not isinstance(value, datetime):
        raise InvalidTimeError(f"expected a datetime, got {type(value).__name__}")
    if value.tzinfo is None or value.utcoffset() is None:
        raise InvalidTimeError(
            "datetime must be timezone-aware (UTC); naive datetimes are rejected "
            "to avoid mixing local time with UTC"
        )
    return value.astimezone(UTC)


def parse_utc(value: str) -> datetime:
    """Parse an ISO-8601 timestamp that carries an explicit offset or ``Z``."""
    if not isinstance(value, str) or not value.strip():
        raise InvalidTimeError("timestamp must be a non-empty ISO-8601 string")
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise InvalidTimeError(f"invalid ISO-8601 timestamp: {value!r}") from exc
    return ensure_utc(parsed)


def format_utc(value: datetime) -> str:
    """Format a UTC datetime with a trailing ``Z``."""
    return ensure_utc(value).isoformat().replace("+00:00", "Z")


def now_utc() -> datetime:
    return datetime.now(UTC)


def utc_to_ms(value: datetime) -> int:
    """Convert an aware datetime to epoch milliseconds without float rounding."""
    delta = ensure_utc(value) - EPOCH
    milliseconds = delta.days * 86_400_000 + delta.seconds * 1_000 + delta.microseconds // 1_000
    return int(milliseconds)


def ms_to_utc(value: int | float) -> datetime:
    """Convert epoch milliseconds to an aware UTC datetime."""
    return EPOCH + timedelta(milliseconds=int(value))


def step_datetime(value: datetime, frequency: str) -> datetime:
    """Return the next timestamp in the grid for ``frequency``.

    Every frequency except ``1M`` is a fixed duration. ``1M`` advances by a
    calendar month so that monthly bars do not drift.
    """
    validate_frequency(frequency)
    current = ensure_utc(value)
    if frequency == "1M":
        month = current.month % 12 + 1
        year = current.year + current.month // 12
        last_day = calendar.monthrange(year, month)[1]
        return current.replace(year=year, month=month, day=min(current.day, last_day))
    return current + timedelta(seconds=_FREQUENCY_SECONDS[frequency])


def step_ms(value: datetime, frequency: str) -> int:
    """Millisecond distance to the next grid point (month-aware for ``1M``)."""
    return utc_to_ms(step_datetime(value, frequency)) - utc_to_ms(value)


def frequency_seconds(frequency: str) -> int:
    validate_frequency(frequency)
    if frequency == "1M":
        raise ValueError("1M is a calendar interval and has no fixed number of seconds")
    return _FREQUENCY_SECONDS[frequency]


def frequency_delta(frequency: str) -> timedelta:
    return timedelta(seconds=frequency_seconds(frequency))
