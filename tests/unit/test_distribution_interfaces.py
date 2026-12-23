"""Python, the command line, the manifest and the interface show the same distribution."""

from __future__ import annotations

import csv
import io
import json
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

from schemaviz import SchemaViz
from schemaviz.cli import app
from schemaviz.core.distribution import ColumnDistribution
from schemaviz.core.model import Kind
from schemaviz.distribution_text import details, safe, share, summary
from schemaviz.errors import ConfigError
from schemaviz.gui.service import Service
from schemaviz.gui.store import Store

SHOP = Path(__file__).parents[2] / "examples" / "shop.sql"
SCRIPT = """
CREATE TABLE posts (
  id serial PRIMARY KEY,
  status varchar(10) NOT NULL CHECK (status IN ('draft', 'live', 'old')),
  rating integer,
  price numeric(8,2) NOT NULL,
  tags text[],
  took interval NOT NULL,
  created_at timestamptz NOT NULL,
  picture bytea,
  extra text DEFAULT 'none'
);
"""


@pytest.fixture
def script(tmp_path):
    path = tmp_path / "schema.sql"
    path.write_text(SCRIPT, encoding="utf-8")
    return path


def invoke(*args: str):
    result = CliRunner().invoke(app, list(args))
    if result.exception and not isinstance(result.exception, SystemExit):
        raise result.exception
    return result


def test_every_interface_has_the_same_numbers(script, tmp_path) -> None:
    config = {"generation": {"default_count": 300, "seed": 0}}
    with SchemaViz.from_file(script, config) as viz:
        expected = viz.distribution().as_dict()
        assert viz.generate().distribution().as_dict() == expected
        report = viz.generate(tmp_path / "out", distribution=True)
    assert report.distribution is not None
    assert report.distribution.as_dict() == expected

    manifest = json.loads((tmp_path / "out" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["distribution"] == json.loads(json.dumps(expected))

    shown = invoke("distribution", "--schema-file", str(script), "--rows", "300", "--json")
    assert json.loads(shown.stdout) == manifest["distribution"]

    service = Service(Store(tmp_path / "home"))
    service.quick_connect({"text": str(script)})
    settings = {"generation": {"default_count": 300, "seed": 0}}
    assert service.distribution({"settings": settings}) == expected
    service.close()


def test_the_numbers_match_the_exported_file(script, tmp_path) -> None:
    config = {"generation": {"default_count": 500, "seed": 8}}
    with SchemaViz.from_file(script, config) as viz:
        report = viz.generate(tmp_path / "out", format="csv", distribution=True)
    assert report.distribution is not None
    columns = report.distribution.tables["posts"].columns
    with (tmp_path / "out" / "posts.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert dict(columns["status"].frequencies) == Counter(r["status"] for r in rows)
    assert columns["rating"].nulls == sum(r["rating"] == "" for r in rows)
    ratings = [int(r["rating"]) for r in rows if r["rating"]]
    assert columns["rating"].mean == pytest.approx(sum(ratings) / len(ratings))
    assert report.distribution.tables["posts"].omitted == ("extra",)


def test_nothing_changes_without_the_option(script, tmp_path) -> None:
    with SchemaViz.from_file(script) as viz:
        assert viz.generate(tmp_path / "plain").distribution is None
        viz.generate(tmp_path / "more", distribution=True)
    plain = json.loads((tmp_path / "plain" / "manifest.json").read_text(encoding="utf-8"))
    more = json.loads((tmp_path / "more" / "manifest.json").read_text(encoding="utf-8"))
    assert "distribution" not in plain
    assert more.pop("distribution")["version"] == 1
    assert plain == more, "existing keys of the manifest must stay as they are"


def test_a_live_database_is_never_described(shop) -> None:
    with SchemaViz(shop) as viz:
        viz.apply(confirm="dev.db")
        report = viz.verify()
    assert report.distribution is None
    assert "distribution" not in report.as_dict()


def test_batches_and_repeated_runs_give_the_same_manifest(script, tmp_path) -> None:
    texts = set()
    for i, size in enumerate((7, 1000, 1000)):
        config = {"generation": {"default_count": 700, "seed": 2, "batch_size": size}}
        with SchemaViz.from_file(script, config) as viz:
            viz.generate(tmp_path / str(i), distribution=True)
        data = json.loads((tmp_path / str(i) / "manifest.json").read_text(encoding="utf-8"))
        texts.add(json.dumps(data["distribution"]))
    assert len(texts) == 1


def test_tables_without_rows_and_existing_tables(shop) -> None:
    config = {
        "include": ["orders"],
        "tables": {"stores": {"use_existing": True}, "users": {"count": 5}, "orders": {"count": 0}},
    }
    with SchemaViz(shop, config) as viz:
        found = viz.distribution()
    assert "stores" not in found.tables
    assert found.tables["orders"].rows == 0
    assert found.tables["users"].rows == 5


# -- the terminal ------------------------------------------------------------------


def test_the_overview_and_the_details(script) -> None:
    args = ["distribution", "--schema-file", str(script), "--rows", "200"]
    overview = invoke(*args).output
    for text in ("posts, 200 rows", "no statistics", "median", "posts.extra"):
        assert text in overview
    single = invoke(*args, "--column", "posts.price").output
    assert "Deviation" in single
    assert "█" in single
    assert "rating" not in single
    assert "filled by the database" in invoke(*args, "--column", "posts.extra").output
    data = json.loads(invoke(*args, "--column", "posts.price", "--json").stdout)
    assert list(data["tables"]["posts"]["columns"]) == ["price"]


@pytest.mark.parametrize("name", ["price", "posts.nothing", "other.price"])
def test_an_unknown_column_is_an_error(script, name) -> None:
    with pytest.raises(ConfigError, match="not a column"):
        invoke("distribution", "--schema-file", str(script), "--column", name)


def test_the_length_of_the_list_can_be_chosen(script) -> None:
    args = ["distribution", "--schema-file", str(script), "--json", "--top", "2"]
    data = json.loads(invoke(*args).stdout)
    status = data["tables"]["posts"]["columns"]["status"]
    assert (data["top"], len(status["frequencies"])) == (2, 2)
    assert sum(f["count"] for f in status["frequencies"]) + status["other"] == 100
    with SchemaViz.from_file(script) as viz, pytest.raises(ConfigError, match="between 1 and 100"):
        viz.distribution(top=0)


def test_values_cannot_control_the_terminal() -> None:
    assert "\x1b" not in safe("\x1b[2J[bold]x")
    column = ColumnDistribution(
        "x", Kind.STRING, 4, 0, empty=0, distinct=1, frequencies=(("\x1b[31m[red]a\n\u202eb", 4),)
    )
    screen = io.StringIO()
    Console(file=screen, width=200).print(details(safe("t.[bold]x"), column), summary(column))
    text = screen.getvalue()
    assert "\x1b" not in text
    assert "\u202e" not in text
    assert "[red]a" in text
    assert "[bold]x" in text


@pytest.mark.parametrize(
    ("count", "total", "text"),
    [(0, 10, "0%"), (1, 1000, "<1%"), (999, 1000, ">99%"), (10, 10, "100%"), (1, 4, "25%")],
)
def test_shares_do_not_hide_anything(count, total, text) -> None:
    assert share(count, total) == text


def test_estimates_are_marked_in_the_terminal(script) -> None:
    args = ["distribution", "--schema-file", str(script), "--rows", "12000"]
    assert "median about" in invoke(*args).output
    text = invoke(*args, "--column", "posts.created_at").output
    assert "estimated from an even sample" in text
    assert "over 5,000" in text


def test_intervals_and_moments_are_readable() -> None:
    span = ColumnDistribution("x", Kind.INTERVAL, 1, 0, minimum=timedelta(hours=1), maximum=timedelta(days=2), median=timedelta(hours=1))  # fmt: skip
    assert summary(span) == "1:00:00 to 2 days, 0:00:00, median 1:00:00"
    moment = datetime(2024, 5, 6, 7, 8, 9)
    when = ColumnDistribution(
        "x", Kind.DATETIME, 1, 0, minimum=moment, maximum=moment, median=moment
    )
    assert summary(when).startswith("2024-05-06 07:08 to")
