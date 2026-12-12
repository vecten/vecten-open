"""Which periods of a time-grained answer the answer does not cover whole."""

import datetime
from collections.abc import Mapping, Sequence
from typing import Literal

type Grain = Literal["day", "week", "month", "quarter", "year"]

FIXED_LENGTH: Mapping[str, datetime.timedelta] = {
    "day": datetime.timedelta(days=1),
    "week": datetime.timedelta(days=7),
}
MONTHS: Mapping[str, int] = {"month": 1, "quarter": 3, "year": 12}


def instant(text: str, label: str) -> datetime.datetime:
    """An ISO date or timestamp as an aware instant; one without an offset is read as UTC."""
    try:
        parsed = datetime.datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{label} {text!r} is not an ISO date or timestamp") from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=datetime.UTC)


def period_end(start: datetime.datetime, grain: Grain) -> datetime.datetime:
    if grain in FIXED_LENGTH:
        return start + FIXED_LENGTH[grain]
    months = start.year * 12 + start.month - 1 + MONTHS[grain]
    return start.replace(year=months // 12, month=months % 12 + 1)


def partial_periods(
    values: Sequence[str | None],
    grain: Grain,
    *,
    as_of: datetime.datetime,
    start: str | None = None,
    end: str | None = None,
) -> list[str]:
    """The period values whose period the answer does not cover whole, once each, in time
    order and as given: those ending after `as_of` or after `end` (exclusive), and those
    starting before `start`. A NULL value is not a period and is skipped."""
    if as_of.tzinfo is None:
        raise ValueError("as_of must carry a time zone")
    range_start = instant(start, "time.start") if start is not None else None
    range_end = instant(end, "time.end") if end is not None else None
    covered_until = as_of if range_end is None else min(as_of, range_end)
    partial: dict[str, datetime.datetime] = {}
    for value in values:
        if value is None or value in partial:
            continue
        period_start = instant(value, "period value")
        if period_end(period_start, grain) > covered_until or (
            range_start is not None and period_start < range_start
        ):
            partial[value] = period_start
    return sorted(partial, key=lambda value: partial[value])
