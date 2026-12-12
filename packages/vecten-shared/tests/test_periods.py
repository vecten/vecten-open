"""Which periods of a time-grained answer the answer does not cover whole."""

import datetime

import pytest

from vecten_shared.osi.periods import partial_periods

AS_OF = datetime.datetime(2026, 12, 12, 9, 30, tzinfo=datetime.UTC)


def test_the_running_month_is_partial_and_past_months_are_not():
    values = ["2026-10-01T00:00:00", "2026-11-01T00:00:00", "2026-12-01T00:00:00"]
    assert partial_periods(values, "month", as_of=AS_OF) == ["2026-12-01T00:00:00"]


def test_a_period_ending_exactly_at_the_as_of_instant_is_whole():
    as_of = datetime.datetime(2026, 12, 1, tzinfo=datetime.UTC)
    assert partial_periods(["2026-11-01"], "month", as_of=as_of) == []


def test_values_are_listed_once_in_time_order_exactly_as_given():
    values = ["2026-12-13", None, "2026-12-11", "2026-12-12", "2026-12-13"]
    assert partial_periods(values, "day", as_of=AS_OF) == ["2026-12-12", "2026-12-13"]


@pytest.mark.parametrize(
    ("grain", "value", "partial"),
    [
        ("day", "2026-12-11", False),
        ("day", "2026-12-12", True),
        ("week", "2026-12-07", True),
        ("week", "2026-11-30", False),
        ("quarter", "2026-10-01", True),
        ("quarter", "2026-07-01", False),
        ("year", "2026-01-01", True),
        ("year", "2025-01-01", False),
    ],
)
def test_each_grain_ends_one_period_later(grain, value, partial):
    assert partial_periods([value], grain, as_of=AS_OF) == ([value] if partial else [])


def test_a_range_cutting_a_period_makes_it_partial_at_either_end():
    values = ["2025-01-01", "2025-02-01", "2025-03-01"]
    assert partial_periods(values, "month", as_of=AS_OF, start="2025-01-15") == ["2025-01-01"]
    assert partial_periods(values, "month", as_of=AS_OF, end="2025-03-20") == ["2025-03-01"]
    assert partial_periods(values, "month", as_of=AS_OF, start="2025-01-01", end="2025-04-01") == []


def test_offsets_are_compared_exactly_and_zoneless_values_read_as_utc():
    as_of = datetime.datetime(2026, 12, 31, 23, 30, tzinfo=datetime.UTC)
    # Midnight in Warsaw is 23:00 UTC the day before, so this day ended before the as-of.
    assert partial_periods(["2026-12-31T00:00:00+01:00"], "day", as_of=as_of) == []
    assert partial_periods(["2026-12-31T00:00:00"], "day", as_of=as_of) == ["2026-12-31T00:00:00"]


def test_a_value_that_is_not_an_iso_instant_fails_loudly():
    with pytest.raises(ValueError, match="December"):
        partial_periods(["December"], "month", as_of=AS_OF)


def test_a_zoneless_as_of_is_refused():
    with pytest.raises(ValueError, match="as_of"):
        partial_periods(["2026-12-01"], "month", as_of=datetime.datetime(2026, 12, 12))
