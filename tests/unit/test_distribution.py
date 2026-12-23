"""The statistics themselves. How they are shown is tested in test_distribution_interfaces.py."""

from __future__ import annotations

import json
import math
import random
import statistics
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from itertools import pairwise

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from schemaviz.core.distribution import (
    MAX_BUCKETS,
    MAX_DISTINCT,
    SAMPLE,
    Collector,
    ColumnDistribution,
)
from schemaviz.core.engine import Batch
from schemaviz.core.model import Column, DatabaseSchema, Kind, Table, UniqueKey


def describe(
    column: Column, values: list, *, batch: int = 1000, top: int = 10, unique=False
) -> ColumnDistribution:
    keys = (UniqueKey((column.name,)),) if unique else ()
    schema = DatabaseSchema("postgresql", {"t": Table("t", (column,), unique_keys=keys)})
    collector = Collector(schema, ["t"], top=top)
    for start in range(0, len(values), batch):
        collector.consume(Batch("t", [{column.name: v} for v in values[start : start + batch]]))
    found = collector.finish().tables["t"]
    assert found.rows == len(values)
    return found.columns[column.name]


INT = Column("x", Kind.INTEGER)
FLOAT = Column("x", Kind.FLOAT)
MONEY = Column("x", Kind.DECIMAL, precision=10, scale=2)
TEXT = Column("x", Kind.STRING)
WHEN = Column("x", Kind.DATETIME)
SPAN = Column("x", Kind.INTERVAL)
LIST = Column("x", Kind.ARRAY, item=Column("", Kind.STRING))


def assert_histogram_covers(found: ColumnDistribution, values: list) -> None:
    buckets = found.histogram
    assert 1 <= len(buckets) <= MAX_BUCKETS
    assert sum(b.count for b in buckets) == found.present
    assert all(a.high == b.low for a, b in pairwise(buckets))
    assert buckets[0].low <= min(values)
    assert max(values) < buckets[-1].high
    for bucket in buckets:
        assert bucket.count == sum(bucket.low <= v < bucket.high for v in values)


# -- numbers ---------------------------------------------------------------------


@settings(max_examples=150, deadline=None)
@given(st.lists(st.integers(-(10**12), 10**12), min_size=1, max_size=200), st.integers(1, 50))
def test_integers_agree_with_the_standard_library(values, batch) -> None:
    found = describe(INT, values, batch=batch)
    assert (found.minimum, found.maximum) == (min(values), max(values))
    assert found.mean == pytest.approx(statistics.fmean(values), rel=1e-9, abs=1e-6)
    assert found.deviation == pytest.approx(statistics.pstdev(values), rel=1e-6, abs=1e-3)
    assert found.median == statistics.median(values)
    assert found.distinct == len(set(values))
    assert found.estimated == ()
    ordered = sorted(values)
    for percent, value in found.percentiles.items():
        assert value == ordered[math.ceil(len(values) * percent / 100) - 1]
    assert_histogram_covers(found, values)


@settings(max_examples=100, deadline=None)
@given(st.lists(st.decimals(-99999, 99999, places=2), min_size=1, max_size=100))
def test_decimals_are_exact(values) -> None:
    found = describe(MONEY, values)
    assert found.median == statistics.median(values)
    assert found.mean == pytest.approx(float(statistics.mean(values)), rel=1e-9, abs=1e-6)
    assert found.deviation == pytest.approx(float(statistics.pstdev(values)), rel=1e-6, abs=1e-4)
    assert_histogram_covers(found, values)


@settings(max_examples=100, deadline=None)
@given(
    st.lists(st.floats(-1e9, 1e9, allow_subnormal=False), min_size=1, max_size=100),
    st.randoms(use_true_random=False),
)
def test_floats_do_not_depend_on_order_or_batches(values, rng) -> None:
    found = describe(FLOAT, values)
    shuffled = rng.sample(values, len(values))
    assert describe(FLOAT, shuffled, batch=7) == found
    assert found.mean == pytest.approx(statistics.fmean(values), rel=1e-9, abs=1e-6)


def test_a_small_example_by_hand() -> None:
    found = describe(INT, [1, 2, 2, 3, None, 12])
    assert (found.observations, found.nulls, found.present) == (6, 1, 5)
    assert (found.mean, found.median, found.distinct) == (4, 2, 4)
    assert found.deviation == pytest.approx(math.sqrt(16.4))
    assert found.percentiles == {5: 1, 25: 2, 75: 3, 95: 12}
    assert [(b.low, b.high, b.count) for b in found.histogram if b.count] == [
        (1, 2, 1), (2, 3, 2), (3, 4, 1), (12, 13, 1),
    ]  # fmt: skip


def test_values_on_a_border_belong_to_the_bucket_above() -> None:
    found = describe(INT, [0, 10, 20, 100])
    assert [(b.low, b.count) for b in found.histogram if b.count] == [
        (0, 1), (10, 1), (20, 1), (100, 1),
    ]  # fmt: skip


@pytest.mark.parametrize("value", [0, 7, -3])
def test_one_value_makes_one_bucket(value) -> None:
    found = describe(INT, [value] * 5)
    assert [(b.low, b.high, b.count) for b in found.histogram] == [(value, value + 1, 5)]
    assert (found.deviation, found.median) == (0, value)
    assert len(describe(FLOAT, [value + 0.25]).histogram) == 1
    assert describe(MONEY, [Decimal("9.99")]).histogram[0].high == Decimal("10.00")


def test_infinity_and_nan_are_counted_apart() -> None:
    found = describe(FLOAT, [1.0, math.nan, math.inf, None, 3.0])
    assert (found.nulls, found.invalid, found.present, found.mean) == (1, 2, 2, 2)
    assert describe(FLOAT, [math.nan]).as_dict()["mean"] is None
    huge = describe(FLOAT, [1e300, 2e300])
    assert (huge.maximum, huge.mean) == (2e300, None), "too large to be summed"


# -- missing values ----------------------------------------------------------------


@pytest.mark.parametrize(
    "column", [INT, FLOAT, MONEY, TEXT, WHEN, SPAN, LIST, Column("x", Kind.JSON)]
)
@pytest.mark.parametrize("values", [[], [None, None]])
def test_columns_without_values(column, values) -> None:
    schema = DatabaseSchema("postgresql", {"t": Table("t", (column,))})
    collector = Collector(schema, ["t"])
    collector.consume(Batch("t", [{"x": v} for v in values]))
    result = collector.finish()
    json.dumps(result.as_dict(), allow_nan=False)
    if values:
        found = result.tables["t"].columns["x"]
        assert (found.observations, found.nulls, found.present) == (2, 2, 0)
        assert (found.minimum, found.histogram, found.frequencies) == (None, (), ())
    else:
        assert (result.tables["t"].rows, result.tables["t"].columns) == (0, {})


def test_null_and_empty_are_different_things() -> None:
    found = describe(TEXT, ["", None, "a", ""])
    assert (found.nulls, found.empty, found.distinct) == (1, 2, 2)
    assert found.frequencies == (("", 2), ("a", 1))
    lists = describe(LIST, [[], None, ["a"], [None, "b"]])
    assert (lists.nulls, lists.empty) == (1, 1)
    assert lists.elements is not None
    assert (lists.elements.observations, lists.elements.nulls) == (3, 1)


# -- categories --------------------------------------------------------------------


def test_the_most_frequent_values_and_the_rest() -> None:
    values = ["a"] * 5 + ["c"] * 3 + ["b"] * 3 + ["d"] * 2 + ["e"]
    found = describe(TEXT, values, top=3)
    assert found.frequencies == (("a", 5), ("b", 3), ("c", 3)), "ties are in order of the value"
    assert (found.other, found.distinct) == (3, 5)


def test_values_that_occur_once_are_not_listed() -> None:
    found = describe(TEXT, [f"name {i}" for i in range(50)])
    assert (found.frequencies, found.other, found.distinct) == ((), 50, 50)


def test_long_text_is_cut_and_other_types_stay_out() -> None:
    data = describe(TEXT, ["x" * 5000] * 2).as_dict()
    assert len(data["frequencies"][0]["value"]) == 80
    binary = describe(Column("x", Kind.BINARY), [b"\x00" * 1000, None]).as_dict()
    assert binary == {"type": "binary", "group": "other", "observations": 2, "nulls": 1}


def test_booleans_keep_their_type() -> None:
    data = describe(Column("x", Kind.BOOLEAN), [True, False, True]).as_dict()
    assert data["frequencies"] == [{"value": True, "count": 2}, {"value": False, "count": 1}]


# -- time ------------------------------------------------------------------------


@settings(max_examples=100, deadline=None)
@given(
    st.lists(st.datetimes(datetime(1800, 1, 1), datetime(9999, 12, 31)), min_size=1, max_size=60)
)
def test_moments_fall_into_their_bucket(values) -> None:
    ordered = sorted(values)
    found = describe(WHEN, values)
    assert found.percentiles[25] == ordered[math.ceil(len(values) / 4) - 1]
    if ordered[-1].year < 9900:
        assert_histogram_covers(found, values)


def test_buckets_follow_the_calendar() -> None:
    days = [date(2024, 1, 15) + timedelta(days=i) for i in range(700)]
    found = describe(Column("x", Kind.DATE), days)
    assert [b.low for b in found.histogram[:3]] == [
        date(2024, 1, 1),
        date(2024, 4, 1),
        date(2024, 7, 1),
    ]
    weeks = describe(Column("x", Kind.DATE), days[:60]).histogram
    assert all(b.low.weekday() == 0 for b in weeks)
    hours = describe(WHEN, [datetime(2024, 1, 1, h) for h in range(9)]).histogram
    assert (hours[0].low, len(hours)) == (datetime(2024, 1, 1), 9)


def test_time_zones_are_kept_and_naive_stays_naive() -> None:
    aware = describe(
        WHEN, [datetime(2024, 3, 1, tzinfo=timezone.utc), datetime(2024, 3, 3, tzinfo=timezone.utc)]
    )
    assert aware.median == datetime(2024, 3, 2, tzinfo=timezone.utc)
    assert aware.histogram[0].low.tzinfo is timezone.utc
    assert describe(WHEN, [datetime(2024, 3, 1)]).median.tzinfo is None


def test_times_of_day_end_at_midnight() -> None:
    found = describe(Column("x", Kind.TIME), [time(0), time(23, 59, 59), time(12), 630])
    assert found.invalid == 1, "a number is not a time"
    assert (found.histogram[0].low, found.histogram[-1].high) == (time(0), "24:00:00")
    assert sum(b.count for b in found.histogram) == 3


@settings(max_examples=100, deadline=None)
@given(st.lists(st.timedeltas(timedelta(0), timedelta(days=4000)), min_size=1, max_size=60))
def test_durations_are_exact(values) -> None:
    found = describe(SPAN, values)
    assert (found.minimum, found.maximum) == (min(values), max(values))
    assert abs(found.mean - sum(values, timedelta(0)) / len(values)) <= timedelta(microseconds=1)
    assert_histogram_covers(found, values)


# -- arrays ----------------------------------------------------------------------


def test_arrays_have_lengths_and_elements() -> None:
    found = describe(LIST, [["a", "b"], [], ["a"], None, ["a", "c", "b"]])
    assert found.lengths is not None
    assert found.elements is not None
    assert (found.lengths.minimum, found.lengths.maximum, found.lengths.mean) == (0, 3, 1.5)
    assert [(b.low, b.count) for b in found.lengths.histogram] == [(0, 1), (1, 1), (2, 1), (3, 1)]
    assert found.elements.frequencies == (("a", 3), ("b", 2), ("c", 1))
    numbers = describe(Column("x", Kind.ARRAY, item=Column("", Kind.INTEGER)), [[1, 5], [9]])
    assert numbers.elements is not None
    assert numbers.elements.mean == 5


# -- many values -----------------------------------------------------------------


def test_the_switch_to_a_sample_is_announced() -> None:
    at_limit = describe(INT, list(range(MAX_DISTINCT)))
    assert (at_limit.distinct, at_limit.estimated) == (MAX_DISTINCT, ())
    above = describe(INT, list(range(MAX_DISTINCT + 1)))
    assert (above.distinct, above.distinct_above) == (None, MAX_DISTINCT)
    assert above.estimated == ("median", "percentiles", "histogram")
    assert above.as_dict()["estimated"] == ["median", "percentiles", "histogram"]


@pytest.mark.parametrize("shape", ["uniform", "skewed", "sorted", "alternating"])
def test_estimates_are_close_and_the_rest_is_exact(shape) -> None:
    rng = random.Random(4)
    size = 120_000
    values = {
        "uniform": lambda: [rng.randrange(10**6) for _ in range(size)],
        "skewed": lambda: [int(10**6 * rng.random() ** 4) for _ in range(size)],
        "sorted": lambda: list(range(size)),
        # A period of a power of two would fool a sample that takes every n-th value.
        "alternating": lambda: [i % 16 * 10**5 + rng.randrange(10**4) for i in range(size)],
    }[shape]()
    found = describe(INT, values)
    assert (found.minimum, found.maximum) == (min(values), max(values))
    assert found.mean == pytest.approx(statistics.fmean(values), rel=1e-9)
    assert found.deviation == pytest.approx(statistics.pstdev(values), rel=1e-6)
    ordered = sorted(values)
    for percent, value in {50: found.median, **found.percentiles}.items():
        low = ordered[max(0, int(size * (percent - 2.5) / 100))]
        high = ordered[min(size - 1, int(size * (percent + 2.5) / 100))]
        assert low <= value <= high, percent
    assert sum(b.count for b in found.histogram) == size
    for bucket in found.histogram:
        actual = sum(bucket.low <= v < bucket.high for v in values)
        assert abs(bucket.count - actual) < size * 0.025


def test_frequent_values_among_many_are_found() -> None:
    rng = random.Random(1)
    values = [
        "often" if rng.random() < 0.3 else f"rare {rng.randrange(10**9)}" for _ in range(60_000)
    ]
    found = describe(TEXT, values)
    assert found.estimated == ("frequencies", "other")
    assert [v for v, _ in found.frequencies] == ["often"]
    assert abs(found.frequencies[0][1] - Counter(values)["often"]) < 60_000 * 0.02
    assert found.frequencies[0][1] + found.other == 60_000


def test_a_unique_column_has_an_exact_number_of_different_values() -> None:
    found = describe(TEXT, [f"u{i}" for i in range(20_000)], unique=True)
    assert (found.distinct, found.distinct_above, found.frequencies) == (20_000, None, ())
    assert found.estimated == ()


@pytest.mark.parametrize("batch", [1, 999, SAMPLE, SAMPLE + 1, 50_000])
def test_the_size_of_the_batches_has_no_influence(batch) -> None:
    rng = random.Random(9)
    values = [rng.randrange(10**9) if rng.random() > 0.1 else None for _ in range(40_000)]
    assert describe(INT, values, batch=batch) == describe(INT, values, batch=1000)


def test_the_result_has_a_bounded_size() -> None:
    rng = random.Random(2)
    column = Column("x", Kind.ARRAY, item=Column("", Kind.STRING))
    values = [[str(rng.randrange(40)) * 200 for _ in range(5)] for _ in range(20_000)]
    assert len(json.dumps(describe(column, values).as_dict())) < 6000


@pytest.mark.parametrize("top", [0, 101])
def test_the_number_of_listed_values_is_limited(top) -> None:
    with pytest.raises(ValueError, match="between 1 and 100"):
        Collector(DatabaseSchema("sqlite"), [], top=top)
