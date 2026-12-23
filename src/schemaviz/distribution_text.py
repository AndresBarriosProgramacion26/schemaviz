"""The distribution of values as text in a terminal. It only shows, and calculates no statistics."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from rich.console import Console, Group
from rich.markup import escape
from rich.table import Table as RichTable

from .core.distribution import Bucket, ColumnDistribution, Distribution, TableDistribution, plain

_BAR = 30
_SHOWN = 3
#: Below this share, even the most frequent value says little in one line.
_NOTABLE = 0.05


def safe(text: str) -> str:
    """Text without control characters, which could change the colors or the screen."""
    visible = "".join(c if c.isprintable() else f"\\x{ord(c):02x}" for c in text)
    return escape(visible)


def show(value: Any) -> str:
    if value is None:
        return "NULL"
    if value == "":
        return "(empty)"
    if isinstance(value, timedelta):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{value:,.10g}"
    return safe(str(plain(value)))


def brief(value: Any) -> str:
    """For the overview: moments without seconds and time zone."""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M") if value.year >= 1000 else show(value)
    return show(value)


def rounded(value: Any) -> str:
    """Means and deviations, with as many digits as people need. The data has all of them."""
    if isinstance(value, float):
        return f"{value:,.2f}" if abs(value) >= 1 else f"{value:.4g}"
    return show(value)


def share(count: int, total: int) -> str:
    """A percentage that never turns something into 0% or almost everything into 100%."""
    if not total:
        return ""
    if 0 < count * 200 < total:
        return "<1%"
    if 0 < (total - count) * 200 < total:
        return ">99%"
    return f"{count / total:.0%}"


def _different(column: ColumnDistribution) -> str:
    if column.distinct is not None:
        return f"{column.distinct:,}"
    return f"over {column.distinct_above:,}" if column.distinct_above is not None else ""


def summary(column: ColumnDistribution) -> str:
    """One line about the values of a column."""
    if column.group == "other":
        return "[dim]no statistics for this type[/dim]"
    if not column.present:
        return "[dim]no values[/dim]"
    if column.group == "array":
        lengths, elements = column.lengths, column.elements
        text = ""
        if lengths:
            low, high = lengths.minimum, lengths.maximum
            text = f"{low} element(s)" if low == high else f"{low} to {high} elements"
        inside = summary(elements) if elements and elements.group != "other" else ""
        return f"{text}: {inside}" if inside else text
    about = "about " if column.estimated else ""
    if column.group == "categorical":
        if not column.frequencies:
            return "all different" if column.distinct == column.present else "none is frequent"
        most = column.frequencies[0][1]
        if most < column.present * _NOTABLE:
            return f"no value above {about}{share(most, column.present)}"
        first = column.frequencies[:_SHOWN]
        parts = [f"{show(value)} {about}{share(n, column.present)}" for value, n in first]
        rest = column.present - sum(n for _, n in first)
        return ", ".join(parts) + (f", others {about}{share(rest, column.present)}" if rest else "")
    low, high, median = brief(column.minimum), brief(column.maximum), brief(column.median)
    return f"{low} to {high}, median {about}{median}"


def overview(table: TableDistribution) -> RichTable:
    grid = RichTable(
        "Column", "Type", "NULL", "Different", "Values",
        title=f"{safe(table.name)}, {table.rows:,} rows", title_justify="left",
    )  # fmt: skip
    for name, column in table.columns.items():
        grid.add_row(
            safe(name),
            column.kind.value,
            share(column.nulls, column.observations),
            _different(column),
            summary(column),
        )
    return grid


def _label(bucket: Bucket) -> str:
    if isinstance(bucket.low, int) and bucket.high == bucket.low + 1:
        return show(bucket.low)
    return f"{show(bucket.low)} – {show(bucket.high)}"


def _bars(items: list[tuple[str, int]], other: int, total: int) -> RichTable:
    grid = RichTable.grid(padding=(0, 2))
    grid.add_column(justify="right")
    grid.add_column(no_wrap=True)
    grid.add_column(justify="right")
    grid.add_column(justify="right")
    longest = max(count for _, count in items)
    for label, count in items:
        length = max(1, round(count / longest * _BAR)) if count else 0
        grid.add_row(label, f"[green]{'█' * length}[/green]", f"{count:,}", share(count, total))
    if other:  # no bar, because it is not one value
        grid.add_row("[dim]all others[/dim]", "", f"{other:,}", share(other, total))
    return grid


def details(title: str, column: ColumnDistribution) -> Group:
    """Every statistic of one column, with a bar for each bucket or frequent value."""
    parts: list[Any] = [f"[bold]{title}[/bold] ({column.kind.value})"]
    facts = [("Observations", f"{column.observations:,}"), ("NULL", f"{column.nulls:,}")]
    if column.invalid:
        facts.append(("Invalid", f"{column.invalid:,}"))
    if column.empty is not None:
        facts.append(("Empty", f"{column.empty:,}"))
    if _different(column):
        facts.append(("Different", _different(column)))
    for label, value, name in (
        ("Smallest", column.minimum, ""),
        ("Largest", column.maximum, ""),
        ("Mean", column.mean, ""),
        ("Deviation", column.deviation, ""),
        ("Median", column.median, "median"),
        *((f"{p}% are at most", v, "percentiles") for p, v in column.percentiles.items()),
    ):
        if value is not None:
            mark = "about " if name in column.estimated else ""
            text = rounded(value) if label in {"Mean", "Deviation"} else show(value)
            facts.append((label, f"{mark}{text}"))
    grid = RichTable.grid(padding=(0, 2))
    for label, text in facts:
        grid.add_row(f"[dim]{label}[/dim]", text)
    parts.append(grid)

    bars = [(_label(b), b.count) for b in column.histogram]
    bars += [(show(value), count) for value, count in column.frequencies]
    if column.group == "other" or not column.present:
        parts.append(summary(column))
    elif bars:
        parts.append(_bars(bars, column.other, column.present))
    if {"histogram", "frequencies"} & set(column.estimated):
        parts.append("[dim]Counts are estimated from an even sample.[/dim]")
    parts.append("")
    if column.lengths:
        parts.append(details(f"{title}, number of elements", column.lengths))
    if column.elements:
        parts.append(details(f"{title}, elements", column.elements))
    return Group(*parts)


def print_overview(out: Console, distribution: Distribution) -> None:
    left = []
    for table in distribution.tables.values():
        if not table.columns:
            out.print(f"{safe(table.name)}: no rows")
            continue
        out.print(overview(table))
        left += [f"{table.name}.{name}" for name in table.omitted]
    if left:
        shown = ", ".join(left[:8]) + (f" and {len(left) - 8} more" if len(left) > 8 else "")
        out.print(f"[dim]Filled by the database, so not shown: {safe(shown)}[/dim]")
