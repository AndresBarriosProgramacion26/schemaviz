"""How the values of each generated column are distributed.

One pass over the batches feeds a :class:`Collector`. Its result, a :class:`Distribution`, is
the only source for the command line, the interface and the manifest; none of them
calculates anything itself.

Counts, extremes, mean and standard deviation are always exact. Medians, percentiles,
histograms and frequencies are exact while a column has at most ``MAX_DISTINCT`` different
values. Beyond that they come from a sample, and ``estimated`` names them.
"""

from __future__ import annotations

import math
import random
from bisect import bisect_left
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, localcontext
from fractions import Fraction
from itertools import accumulate, pairwise
from typing import Any

from .checks import duration
from .engine import Batch
from .model import Column, DatabaseSchema, Kind, Table

#: Version of the structure that ``Distribution.as_dict`` returns.
VERSION = 1
#: Different values that are counted one by one before a column switches to its sample.
MAX_DISTINCT = 5000
#: The sample holds between half of this number and this number of values.
SAMPLE = 8192
MAX_BUCKETS = 12
DEFAULT_TOP = 10
MAX_TOP = 100
#: Longer text is cut in the result, so that a report never holds large content.
MAX_TEXT = 80
PERCENTILES = (5, 25, 75, 95)
#: A value has to make up this share of a sample to be listed as frequent.
_FREQUENT = Fraction(1, 100)

NUMERIC = {Kind.INTEGER, Kind.DECIMAL, Kind.FLOAT}
TEMPORAL = {Kind.DATE, Kind.TIME, Kind.DATETIME}
CATEGORICAL = {Kind.STRING, Kind.ENUM, Kind.BOOLEAN, Kind.UUID}

_SECOND = 1_000_000  # moments and durations are whole microseconds
_DAY = 86_400 * _SECOND
_EPOCH = datetime(1970, 1, 1)


def group_of(kind: Kind) -> str:
    if kind in NUMERIC:
        return "numeric"
    if kind in TEMPORAL:
        return "temporal"
    if kind in CATEGORICAL:
        return "categorical"
    return {Kind.INTERVAL: "interval", Kind.ARRAY: "array"}.get(kind, "other")


# -- result --------------------------------------------------------------------


@dataclass(frozen=True)
class Bucket:
    """Values from ``low`` up to, but not including, ``high``."""

    low: Any
    high: Any
    count: int


@dataclass(frozen=True)
class ColumnDistribution:
    """The distribution of one column. A statistic that does not apply is None or empty."""

    name: str
    kind: Kind
    observations: int
    nulls: int
    #: Infinity, "not a number", and values of another type. No other statistic uses them.
    invalid: int = 0
    #: Empty text, or arrays without elements. None where "empty" has no meaning.
    empty: int | None = None
    #: None when there are more than MAX_DISTINCT; ``distinct_above`` then says so.
    distinct: int | None = None
    distinct_above: int | None = None
    minimum: Any = None
    maximum: Any = None
    mean: Any = None
    deviation: Any = None
    median: Any = None
    percentiles: dict[int, Any] = field(default_factory=dict)
    histogram: tuple[Bucket, ...] = ()
    #: The most frequent values, and how many values are not listed.
    frequencies: tuple[tuple[Any, int], ...] = ()
    other: int = 0
    #: Arrays only: their lengths and their elements, described like columns.
    lengths: ColumnDistribution | None = None
    elements: ColumnDistribution | None = None
    #: Names of the statistics that were estimated from a sample.
    estimated: tuple[str, ...] = ()

    @property
    def group(self) -> str:
        return group_of(self.kind)

    @property
    def present(self) -> int:
        """Values that are neither NULL nor invalid."""
        return self.observations - self.nulls - self.invalid

    def as_dict(self) -> dict[str, Any]:
        """Plain data with the same fields for every column of a group."""
        result: dict[str, Any] = {
            "type": self.kind.value,
            "group": self.group,
            "observations": self.observations,
            "nulls": self.nulls,
        }
        if self.group == "other":
            return result
        if self.group != "array":
            result["invalid"] = self.invalid
        if self.empty is not None:
            result["empty"] = self.empty
        if self.group == "array":
            result["lengths"] = self.lengths.as_dict() if self.lengths else None
            result["elements"] = self.elements.as_dict() if self.elements else None
            return result
        result["distinct"] = self.distinct
        if self.distinct_above is not None:
            result["distinct_above"] = self.distinct_above
        if self.group == "categorical":
            result["frequencies"] = [
                {"value": plain(value), "count": count} for value, count in self.frequencies
            ]
            result["other"] = self.other
        else:
            result.update(min=plain(self.minimum), max=plain(self.maximum))
            if self.group != "temporal":
                result.update(mean=plain(self.mean), deviation=plain(self.deviation))
            result["median"] = plain(self.median)
            result["percentiles"] = {f"p{p}": plain(v) for p, v in self.percentiles.items()}
            result["histogram"] = [
                {"from": plain(b.low), "to": plain(b.high), "count": b.count}
                for b in self.histogram
            ]
        result["estimated"] = list(self.estimated)
        return result


@dataclass(frozen=True)
class TableDistribution:
    name: str
    rows: int
    columns: dict[str, ColumnDistribution]
    #: Columns that the database fills, so there is nothing to describe.
    omitted: tuple[str, ...] = ()


@dataclass(frozen=True)
class Distribution:
    tables: dict[str, TableDistribution]
    top: int = DEFAULT_TOP

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": VERSION,
            "top": self.top,
            "tables": {
                table.name: {
                    "rows": table.rows,
                    "columns": {n: c.as_dict() for n, c in table.columns.items()},
                    "omitted": list(table.omitted),
                }
                for table in self.tables.values()
            },
        }


def plain(value: Any) -> Any:
    """Decimals stay exact as text, like in the exported data; text is cut when it is long."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, timedelta):
        return duration(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    text = format(value, "f") if isinstance(value, Decimal) else str(value)
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 1] + "…"


# -- numbers behind the values ---------------------------------------------------


def _to_number(value: Any, kind: Kind) -> int | Fraction:
    """An exact number that orders like the value. Moments count microseconds."""
    if kind is Kind.INTERVAL:
        return value  # type: ignore[no-any-return]  # collected as microseconds already
    if kind is Kind.DATETIME:
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return (value - _EPOCH) // timedelta(microseconds=1)  # type: ignore[no-any-return]
    if kind is Kind.DATE:
        return (value - _EPOCH.date()).days * _DAY  # type: ignore[no-any-return]
    if kind is Kind.TIME:
        seconds = value.hour * 3600 + value.minute * 60 + value.second
        return seconds * _SECOND + value.microsecond  # type: ignore[no-any-return]
    return Fraction(value)


def _from_number(number: int | Fraction, column: Column, *, aware: bool = False) -> Any:
    """Back to a value of the column. Fractions of a microsecond or day are dropped."""
    kind = column.kind
    if kind is Kind.INTERVAL:
        return timedelta(microseconds=math.floor(number))
    if kind is Kind.DATETIME:
        moment = _EPOCH + timedelta(microseconds=math.floor(number))
        return moment.replace(tzinfo=timezone.utc) if aware else moment
    if kind is Kind.DATE:
        return _EPOCH.date() + timedelta(days=math.floor(number / _DAY))
    if kind is Kind.TIME:
        if number >= _DAY:  # the end of the last bucket
            return "24:00:00"
        return (_EPOCH + timedelta(microseconds=math.floor(number))).time()
    exact = Fraction(number)
    if kind is Kind.INTEGER and exact.denominator == 1:
        return int(exact)
    if kind is Kind.DECIMAL:
        with localcontext() as context:
            context.prec = 60
            quotient = Decimal(exact.numerator) / Decimal(exact.denominator)
        if column.scale is None:
            return quotient.normalize()
        rounded = quotient.quantize(Decimal(1).scaleb(-column.scale))
        return rounded if rounded == quotient else quotient
    return float(exact)


def _rounded(number: Fraction) -> float:
    """Ten significant digits, the same on every platform."""
    with localcontext() as context:
        context.prec = 10
        return float(Decimal(number.numerator) / Decimal(number.denominator))


def _root(square: Fraction) -> Fraction:
    with localcontext() as context:
        context.prec = 40
        return Fraction((Decimal(square.numerator) / Decimal(square.denominator)).sqrt())


def _round_steps() -> Iterator[Fraction]:
    """Widths that people like to read: 1, 2, 5, 10, 20, 50, ... from very small to huge."""
    for exponent in range(-30, 40):
        for digit in (1, 2, 5):
            yield digit * Fraction(10) ** exponent


_TIME_STEPS = [
    Fraction(s * _SECOND)
    for s in (1, 5, 15, 30, 60, 300, 900, 1800, 3600, 7200, 10_800, 21_600, 43_200)
]
_DAY_STEPS = [Fraction(d * _DAY) for d in (1, 2, 7, 14, 30, 60, 90, 180, 365)]


def _edges(low: int | Fraction, high: int | Fraction, column: Column) -> list[int | Fraction]:
    """Round borders around low and high, with at most MAX_BUCKETS buckets between them."""
    if column.kind in {Kind.DATE, Kind.DATETIME}:
        return _calendar_edges(low, high, column.kind)
    steps: Iterable[Fraction]
    if column.kind is Kind.TIME:
        steps = _TIME_STEPS
    elif column.kind is Kind.INTERVAL:
        years = (365 * _DAY * step for step in _round_steps() if step > 1)
        steps = (*_TIME_STEPS, *_DAY_STEPS, *years)
    else:
        smallest = Fraction(0)
        if column.kind is Kind.INTEGER or low == high:
            smallest = Fraction(1)
        if column.kind is Kind.DECIMAL and column.scale is not None:
            smallest = Fraction(10) ** -column.scale
        steps = (s for s in _round_steps() if s >= smallest)
    for step in steps:
        first, last = math.floor(low / step), math.floor(high / step)
        if last - first < MAX_BUCKETS:
            return [n * step for n in range(first, last + 2)]
    return [low, high + 1]  # pragma: no cover - the steps cover every number


def _calendar_edges(low: int | Fraction, high: int | Fraction, kind: Kind) -> list[int | Fraction]:
    """Hours, days or weeks for short ranges; months, quarters and years follow the calendar."""
    fixed = [Fraction(7 * _DAY), Fraction(_DAY)]
    if kind is Kind.DATETIME:
        fixed += reversed(_TIME_STEPS)
    for step in reversed(fixed):
        # Weeks start on a Monday, and 1970-01-05 was one.
        shift = 4 * _DAY if step == 7 * _DAY else 0
        first, last = math.floor((low - shift) / step), math.floor((high - shift) / step)
        if last - first < MAX_BUCKETS:
            return [n * step + shift for n in range(first, last + 2)]

    def month_of(number: int | Fraction) -> int:
        moment = _EPOCH + timedelta(microseconds=math.floor(number))
        return moment.year * 12 + moment.month - 1

    first_month, last_month = month_of(low), month_of(high)
    months = next(
        m
        for m in (1, 3, 12, 24, 60, 120, 240, 600, 1200, 12_000)
        if last_month // m - first_month // m < MAX_BUCKETS
    )
    result: list[int | Fraction] = []
    for n in range(first_month // months, last_month // months + 2):
        year, month = divmod(n * months, 12)
        if year > 9999:  # beyond the calendar of Python
            result.append(int(high) + 1)
            break
        result.append(_to_number(datetime(max(year, 1), month + 1, 1), Kind.DATETIME))
    return result


# -- collecting ------------------------------------------------------------------


class _Sample:
    """An even, repeatable sample of a stream of unknown length.

    The stream is divided into blocks of equal size, and one random position of each block is
    kept. When the sample is full, neighboring blocks are merged and one of their two values
    stays. Only whole random numbers are used, so every platform keeps the same values, and
    the size of the batches has no influence.
    """

    def __init__(self) -> None:
        self.items: list[Any] = []
        self.size = 1
        self.seen = 0
        self._random = random.Random(20_240_101)
        self._next = 0

    def add(self, values: Sequence[Any]) -> None:
        start, end = self.seen, self.seen + len(values)
        if self.size == 1:  # keep everything, up to the first merge
            free = SAMPLE - len(self.items)
            self.items.extend(values[:free])
            self._next = start + min(free, len(values))
            if len(values) >= free:
                self._merge()
        while self._next < end:
            self.items.append(values[self._next - start])
            block = self._next // self.size + 1
            self._next = block * self.size + self._random.randrange(self.size)
            if len(self.items) == SAMPLE:
                self._merge(block)
        self.seen = end

    def _merge(self, block: int = SAMPLE) -> None:
        pairs = zip(self.items[::2], self.items[1::2], strict=True)
        self.items = [pair[self._random.getrandbits(1)] for pair in pairs]
        self.size *= 2
        self._next = (block // 2) * self.size + self._random.randrange(self.size)


class _Exact:
    """A sum of floating point numbers without rounding errors, whatever their order."""

    def __init__(self) -> None:
        self.parts: list[float] = []

    def add(self, values: list[float]) -> None:
        pending, self.parts = self.parts + values, []
        while total := math.fsum([*pending, *(-p for p in self.parts)]):
            if not math.isfinite(total):
                raise OverflowError
            self.parts.append(total)

    @property
    def total(self) -> Fraction:
        return sum(map(Fraction, self.parts), Fraction(0))


class _ColumnCollector:
    """What is remembered about one column while its rows pass by."""

    def __init__(self, column: Column, *, unique: bool = False) -> None:
        self.column = column
        self.kind = column.kind
        self.group = group_of(column.kind)
        self.unique = unique
        self.observations = self.nulls = self.invalid = self.empty = 0
        self.minimum: Any = None
        self.maximum: Any = None
        self.values: Counter[Any] | None = Counter()
        self.sample = _Sample()
        self.sums: tuple[Any, Any] = (0, 0)
        self.floats = (_Exact(), _Exact()) if self.kind is Kind.FLOAT else None
        self.aware = False
        self.lengths: _ColumnCollector | None = None
        self.elements: _ColumnCollector | None = None
        if self.group == "array":
            self.lengths = _ColumnCollector(Column("length", Kind.INTEGER))
            if column.item is not None:
                self.elements = _ColumnCollector(column.item)

    def add(self, values: list[Any]) -> None:
        self.observations += len(values)
        present: list[Any] = [v for v in values if v is not None]
        self.nulls += len(values) - len(present)
        if not present or self.group == "other":
            return
        if self.group == "array":
            self._add_arrays(present)
            return
        if self.kind in {Kind.FLOAT, Kind.DECIMAL, Kind.TIME}:
            usable: list[Any]
            if self.kind is Kind.TIME:
                usable = [v for v in present if isinstance(v, time)]
            elif self.kind is Kind.DECIMAL:
                usable = [v for v in present if v.is_finite()]
            else:
                usable = [v for v in present if math.isfinite(v)]
            self.invalid += len(present) - len(usable)
            present = usable
            if not present:
                return
        if self.kind is Kind.INTERVAL:  # whole microseconds are faster to count and to add
            present = [(v.days * 86_400 + v.seconds) * _SECOND + v.microseconds for v in present]
        if self.group == "categorical":
            if self.kind is Kind.STRING:
                self.empty += sum(v == "" for v in present)
        else:
            low, high = min(present), max(present)
            self.minimum = low if self.minimum is None else min(self.minimum, low)
            self.maximum = high if self.maximum is None else max(self.maximum, high)
            self._add_sums(present)
        self.sample.add(present)
        if self.values is not None:
            self.values.update(present)
            if len(self.values) > MAX_DISTINCT:
                self.values = None

    def _add_sums(self, present: list[Any]) -> None:
        if self.floats:
            try:
                self.floats[0].add(present)
                self.floats[1].add([v * v for v in present])
            except (OverflowError, ValueError):  # the squares do not fit into a float
                self.floats = None
        elif self.kind is Kind.DECIMAL:
            with localcontext() as context:
                context.prec = 200  # enough for sums without rounding
                self.sums = (
                    sum(present, self.sums[0]),
                    sum((v * v for v in present), self.sums[1]),
                )
        elif self.kind in {Kind.INTEGER, Kind.INTERVAL}:
            self.sums = (self.sums[0] + sum(present), self.sums[1] + sum(v * v for v in present))
        elif self.kind is Kind.DATETIME and present[0].tzinfo is not None:
            self.aware = True

    def _add_arrays(self, present: list[Any]) -> None:
        lengths = [len(v) for v in present]
        self.empty += lengths.count(0)
        if self.lengths:
            self.lengths.add(lengths)
        if self.elements:
            self.elements.add([item for v in present for item in v])

    # -- the result ----------------------------------------------------------
    def finish(self, top: int, name: str | None = None) -> ColumnDistribution:
        facts: dict[str, Any] = {
            "name": self.column.name if name is None else name,
            "kind": self.kind,
            "observations": self.observations,
            "nulls": self.nulls,
        }
        if self.group == "other":
            return ColumnDistribution(**facts)
        if self.group == "array":
            return ColumnDistribution(
                **facts,
                empty=self.empty,
                lengths=self.lengths.finish(top) if self.lengths else None,
                elements=self.elements.finish(top, "element") if self.elements else None,
            )
        facts["invalid"] = self.invalid
        if self.kind is Kind.STRING:
            facts["empty"] = self.empty
        count = self.observations - self.nulls - self.invalid
        exact = self.values is not None
        if self.values is not None:
            facts["distinct"] = len(self.values)
        elif self.unique:  # a unique key covers this column, so no value repeats
            facts["distinct"] = count
        else:
            facts["distinct_above"] = MAX_DISTINCT
        tally = self.values if self.values is not None else Counter(self.sample.items)
        if self.group == "categorical":
            facts.update(self._frequencies(tally, count, top, exact=exact))
        elif count:
            facts.update(self._shape(tally, count, exact=exact))
        return ColumnDistribution(**facts)

    def _frequencies(
        self, tally: Counter[Any], count: int, top: int, *, exact: bool
    ) -> dict[str, Any]:
        found = sorted(tally.items(), key=lambda item: (-item[1], str(item[0])))
        if exact:
            if len(found) > top:  # a list of values that occur once says nothing
                found = [item for item in found if item[1] > 1]
            chosen = found[:top]
        elif self.unique:
            chosen = []
        else:
            size = len(self.sample.items)
            chosen = [
                (value, n * count // size) for value, n in found[:top] if n >= size * _FREQUENT
            ]
        return {
            "frequencies": tuple(chosen),
            "other": count - sum(n for _, n in chosen),
            "estimated": () if exact or self.unique else ("frequencies", "other"),
        }

    def _shape(self, tally: Counter[Any], count: int, *, exact: bool) -> dict[str, Any]:
        # Values are sorted and searched as they are. Turning each one into an exact number
        # would take longer than everything else, so only a few are converted.
        ordered = sorted(tally)
        passed = list(accumulate(tally[value] for value in ordered))
        size = passed[-1]

        def number(value: Any) -> int | Fraction:
            return _to_number(value, self.kind)

        def back(exact_number: int | Fraction) -> Any:
            return _from_number(exact_number, self.column, aware=self.aware)

        def ranked(rank: int) -> int | Fraction:
            """The value with this rank, counted from 1."""
            return number(ordered[bisect_left(passed, rank)])

        middle = Fraction(ranked((size + 1) // 2) + ranked(size // 2 + 1)) / 2
        edges = _edges(number(self.minimum), number(self.maximum), self.column)
        below = [bisect_left(ordered, edge, key=number) for edge in edges]
        totals = [passed[i - 1] if i else 0 for i in below]
        counts = [b - a for a, b in pairwise(totals)]
        if not exact:
            counts = _scaled(counts, count)
        result: dict[str, Any] = {
            "minimum": back(self.minimum) if self.kind is Kind.INTERVAL else self.minimum,
            "maximum": back(self.maximum) if self.kind is Kind.INTERVAL else self.maximum,
            "median": back(middle),
            "percentiles": {p: back(ranked(-(-size * p // 100))) for p in PERCENTILES},
            "histogram": tuple(
                Bucket(back(a), back(b), n)
                for a, b, n in zip(edges[:-1], edges[1:], counts, strict=True)
            ),
            "estimated": () if exact else ("median", "percentiles", "histogram"),
        }
        if self.group in {"numeric", "interval"} and (self.floats or self.kind is not Kind.FLOAT):
            if self.floats:
                total, squares = self.floats[0].total, self.floats[1].total
            else:
                total, squares = Fraction(self.sums[0]), Fraction(self.sums[1])
            mean = total / count
            spread = _root(max(Fraction(0), squares / count - mean * mean))
            duration_ = self.kind is Kind.INTERVAL
            result["mean"] = back(mean) if duration_ else _rounded(mean)
            result["deviation"] = back(spread) if duration_ else _rounded(spread)
        return result


def _scaled(counts: list[int], total: int) -> list[int]:
    """Counts of a sample as counts of everything, with a sum that is exactly right."""
    size = sum(counts)
    result = [n * total // size for n in counts]
    rest = sorted(range(len(counts)), key=lambda i: (-(counts[i] * total % size), i))
    for i in rest[: total - sum(result)]:
        result[i] += 1
    return result


class Collector:
    """Feed it every batch of a dataset, then ask for the :class:`Distribution`.

    Tables arrive one after the other, so only the columns of the current table are held.
    """

    def __init__(
        self, schema: DatabaseSchema, tables: Iterable[str], *, top: int = DEFAULT_TOP
    ) -> None:
        if not 1 <= top <= MAX_TOP:
            raise ValueError(f"the number of frequent values must be between 1 and {MAX_TOP}")
        self.schema = schema
        self.top = top
        self._done: dict[str, TableDistribution | None] = dict.fromkeys(tables)
        self._table: Table | None = None
        self._rows = 0
        self._columns: dict[str, _ColumnCollector] = {}

    def consume(self, batch: Batch) -> None:
        if not batch.rows:
            return
        if self._table is None or self._table.name != batch.table:
            self._close()
            self._table = self.schema.tables[batch.table]
            single = {k.columns[0] for k in self._table.all_unique_keys if len(k.columns) == 1}
            self._columns = {
                name: _ColumnCollector(self._table.column(name), unique=name in single)
                for name in batch.rows[0]
            }
        self._rows += len(batch.rows)
        for name, collector in self._columns.items():
            collector.add([row[name] for row in batch.rows])

    def _close(self) -> None:
        if self._table is not None:
            self._done[self._table.name] = TableDistribution(
                self._table.name,
                self._rows,
                {name: c.finish(self.top) for name, c in self._columns.items()},
                tuple(c.name for c in self._table.columns if c.name not in self._columns),
            )
        self._table, self._rows, self._columns = None, 0, {}

    def finish(self) -> Distribution:
        self._close()
        return Distribution(
            {name: found or TableDistribution(name, 0, {}) for name, found in self._done.items()},
            self.top,
        )


__all__ = [
    "Bucket",
    "Collector",
    "ColumnDistribution",
    "Distribution",
    "TableDistribution",
    "plain",
]
