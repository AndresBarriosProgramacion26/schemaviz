from __future__ import annotations

import csv
import json
from datetime import timedelta

import pytest

from schemaviz import SchemaViz
from schemaviz.core.checks import parse_interval
from schemaviz.core.model import Kind
from schemaviz.ddl import read_schema
from schemaviz.errors import ConfigError
from schemaviz.export import array_text, duration

SCRIPT = """
CREATE TABLE posts (
  id serial PRIMARY KEY,
  tags text[] NOT NULL,
  scores integer[] NOT NULL,
  reviewers uuid[] NOT NULL,
  level varchar(4)[] NOT NULL,
  reading_time interval NOT NULL CHECK (reading_time > interval '0' AND reading_time < '01:00:00'),
  half_life interval year to month,
  notes text[] DEFAULT '{}'
);
"""


@pytest.fixture
def script(tmp_path):
    path = tmp_path / "schema.sql"
    path.write_text(SCRIPT, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        (90, 90),
        ("1.5 hours", 5400),
        ("1 day 02:30:15", 95415),
        ("2 weeks, 1 day", 1296000),
        ("00:00:00", 0),
        ("5", 5),
        ("100:00", 360000),
        ("PT1H30M", 5400),
        ("P1DT2S", 86402),
    ],
)
def test_durations_are_read(text, seconds) -> None:
    assert parse_interval(text) == timedelta(seconds=seconds)
    assert parse_interval(duration(timedelta(seconds=seconds))) == timedelta(seconds=seconds)


@pytest.mark.parametrize("text", ["", "soon", "1 month", "2 years", "1 day ago", "-1 hour"])
def test_unclear_durations_are_refused(text) -> None:
    with pytest.raises(ValueError, match=r"duration|length"):
        parse_interval(text)


def test_array_text_escapes_everything_special() -> None:
    assert array_text(["a", 'b"c', "d\\e", None, "NULL", True]) == (
        '{"a","b\\"c","d\\\\e",NULL,"NULL","True"}'
    )
    assert array_text([]) == "{}"


def test_rows_follow_the_types_and_checks(script) -> None:
    config = {"generation": {"default_count": 200, "seed": 3}}
    with SchemaViz.from_file(script, config, dialect="postgresql") as viz:
        assert viz.schema.table("posts").column("half_life").kind is Kind.UNKNOWN
        assert not viz.plan().errors
        rows = viz.generate().to_dict()["posts"]
    assert "notes" not in rows[0], "a default stays the business of the database"
    for row in rows:
        assert timedelta(0) < row["reading_time"] < timedelta(hours=1)
        for name in ("tags", "scores", "reviewers", "level"):
            assert 1 <= len(row[name]) <= 3
            assert len(set(row[name])) == len(row[name])
        assert all(len(code) <= 4 for code in row["level"])
    assert len({r["reviewers"][0] for r in rows}) == 200
    assert all(" " not in tag for r in rows for tag in r["tags"])


def test_files_hold_lists_and_durations(script, tmp_path) -> None:
    with SchemaViz.from_file(script, dialect="postgresql") as viz:
        viz.generate(tmp_path / "json", format="json")
        viz.generate(tmp_path / "csv", format="csv")
    first = json.loads((tmp_path / "json" / "posts.json").read_text(encoding="utf-8"))[0]
    assert isinstance(first["scores"][0], int)
    assert first["reading_time"].startswith("PT")
    with (tmp_path / "csv" / "posts.csv").open(encoding="utf-8", newline="") as handle:
        row = next(csv.DictReader(handle))
    assert row["scores"].startswith("{")


@pytest.mark.parametrize(
    ("rule", "message"),
    [
        ({"generator": "array", "items": 5}, "generator name"),
        ({"generator": "array", "min_items": 4}, "min_items"),
        ({"generator": "array", "items": "nothing"}, "Unknown generator"),
        (
            {"generator": "array", "items": {"generator": "integer", "low": 1}},
            "does not accept low",
        ),
    ],
)
def test_mistakes_in_rules_are_explained(script, rule, message) -> None:
    config = {"tables": {"posts": {"columns": {"scores": rule}}}}
    with (
        SchemaViz.from_file(script, config, dialect="postgresql") as viz,
        pytest.raises(ConfigError, match=message),
    ):
        viz.plan()


def test_an_array_rule_needs_an_array(script) -> None:
    config = {"tables": {"posts": {"columns": {"reading_time": {"generator": "array"}}}}}
    with (
        SchemaViz.from_file(script, config, dialect="postgresql") as viz,
        pytest.raises(ConfigError, match="not an array"),
    ):
        viz.plan()


def test_arrays_in_unique_keys_are_reported(tmp_path) -> None:
    path = tmp_path / "u.sql"
    path.write_text(
        "CREATE TABLE t (id serial, a int[] UNIQUE, b int[] NOT NULL UNIQUE)", encoding="utf-8"
    )
    with SchemaViz.from_file(path) as viz:
        found = {(i.severity, i.column) for i in viz.plan().issues}
    assert {("warning", "a"), ("error", "b")} <= found


@pytest.mark.parametrize(
    ("type_", "item"),
    [("integer[]", Kind.INTEGER), ("integer[3][3]", Kind.INTEGER), ("integer ARRAY[4]", Kind.INTEGER),
     ("numeric(8, 2)[]", Kind.DECIMAL), ("timestamp with time zone[]", Kind.DATETIME)],
)  # fmt: skip
def test_ways_to_write_an_array(type_, item) -> None:
    column = read_schema(f"CREATE TABLE t (a {type_} NOT NULL)", "postgresql").table("t").columns[0]
    assert (column.kind, column.item.kind, column.nullable) == (Kind.ARRAY, item, False)
