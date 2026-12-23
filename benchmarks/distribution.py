"""Measure what describing the distribution of values adds to an export.

    python benchmarks/distribution.py 1000 10000 100000

Each table has one kind of column, eight times. Time is the best of three exports to CSV,
memory the peak of one more, slower run. The error is the largest distance between an
estimated percentile and the real one, in percentage points of the rows.
"""

from __future__ import annotations

import bisect
import json
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

from schemaviz import SchemaViz

COLUMNS = 8
KINDS = {
    "whole numbers": ("integer NOT NULL", {"generator": "integer", "min": 1, "max": 10**9}),
    "decimals": ("numeric(10,2) NOT NULL", {"generator": "money", "min": 1, "max": 50_000}),
    "few categories": ("text NOT NULL", {"generator": "choice", "values": list("abcde")}),
    "many texts": ("text NOT NULL", {"generator": "token", "length": 24}),
    "90% NULL": ("integer", {"generator": "integer", "null_probability": 0.9}),
    "timestamps": ("timestamp NOT NULL", {"generator": "timestamp"}),
    "arrays": ("text[] NOT NULL", {"generator": "array", "items": "word"}),
    "intervals": ("interval NOT NULL", {"generator": "duration", "min": 1, "max": "9 days"}),
}


def measure(viz: SchemaViz) -> list[tuple[float, float, int]]:
    def run(distribution: bool) -> int:
        with tempfile.TemporaryDirectory() as folder:
            viz.generate(folder, format="csv", distribution=distribution)
            data = json.loads((Path(folder) / "manifest.json").read_text(encoding="utf-8"))
            return len(json.dumps(data.get("distribution", "")))

    seconds: dict[bool, list[float]] = {False: [], True: []}
    for _ in range(3):  # in turns, so that a slow moment of the computer meets both
        for on, found in seconds.items():
            start = time.perf_counter()
            run(on)
            found.append(time.perf_counter() - start)
    result = []
    for on, found in seconds.items():
        tracemalloc.start()
        size = run(on)
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        result.append((min(found), peak / 1e6, size))
    return result


def error(viz: SchemaViz) -> str:
    found = viz.distribution().tables["t"].columns["c0"]
    if not found.percentiles:
        return "no percentiles"
    if "percentiles" not in found.estimated:
        return "exact"
    values = sorted(r["c0"] for r in viz.generate().to_dict()["t"] if r["c0"] is not None)
    worst = max(
        abs(100 * bisect.bisect_right(values, value) / len(values) - percent)
        for percent, value in found.percentiles.items()
    )
    return f"{worst:.1f}"


def main() -> None:
    sizes = [int(a) for a in sys.argv[1:]] or [1000, 10_000]
    print("| Columns | Rows | Export | With distribution | Memory | With | In manifest | Error |")
    print("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for kind, (type_, rule) in KINDS.items():
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "schema.sql"
            columns = ", ".join(f"c{i} {type_}" for i in range(COLUMNS))
            script.write_text(f"CREATE TABLE t ({columns});", encoding="utf-8")
            for size in sizes:
                rules = {f"c{i}": rule for i in range(COLUMNS)}
                config = {"tables": {"t": {"count": size, "columns": rules}}}
                with SchemaViz.from_file(script, config, dialect="postgresql") as viz:
                    before, after = measure(viz)
                    shown = error(viz)
                print(
                    f"| {kind} | {size:,} | {before[0]:.2f} s | {after[0]:.2f} s "
                    f"({after[0] / before[0] - 1:+.0%}) | {before[1]:.0f} MB | {after[1]:.0f} MB "
                    f"| {after[2] / 1000:.0f} KB | {shown} |",
                    flush=True,
                )


if __name__ == "__main__":
    main()
