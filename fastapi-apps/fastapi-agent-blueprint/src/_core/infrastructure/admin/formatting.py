"""How admin pages write values (#448). Display only: what is stored, returned by
the API, sorted on and filtered on stays the value itself.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

# AG Grid expression for a count, e.g. tokens. Declared per column, not guessed
# from the type, so that IDs and versions are never grouped.
COUNT_FORMATTER = "value == null ? '' : value.toLocaleString('en-US')"


def format_timestamp(value: datetime) -> str:
    """``YYYY-MM-DD HH:MM:SS`` in UTC. A value without a zone is taken as UTC."""
    if value.tzinfo is not None:
        value = value.astimezone(UTC)
    return value.strftime("%Y-%m-%d %H:%M:%S")


def format_amount(value: Decimal) -> str:
    """Every digit, without trailing zeros or exponent notation."""
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def format_value(value: object, *, count: bool = False) -> str:
    """One value as a detail page or a card shows it."""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, datetime):
        return format_timestamp(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format_amount(value)
    if count and isinstance(value, int):
        return f"{value:,}"
    return str(value)
