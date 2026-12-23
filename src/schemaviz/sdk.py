"""The Python API. The command line is a thin layer over this class."""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterable, Iterator, Mapping
from functools import cached_property
from pathlib import Path
from types import TracebackType
from typing import Any, overload

from .adapters import Adapter, SchemaFileAdapter, Target, open_adapter
from .apply import ApplyResult, apply_plan
from .config import Config, load_config, parse_config, resolve_url
from .core.distribution import DEFAULT_TOP, MAX_TOP, Collector, Distribution
from .core.engine import Batch, Engine, Row
from .core.generators import Registry
from .core.generators import registry as default_registry
from .core.model import DatabaseSchema
from .core.planner import Plan, build_plan
from .core.validate import DatasetValidator, Report
from .dataset import Dataset
from .errors import ConfigError, GenerationError
from .export import Exporter
from .safety import Assessment, assess, require_confirmation, require_writable
from .verify import verify_database

Progress = Callable[[str, int], None]


class SchemaViz:
    """Understands one database and generates data for it.

    >>> with SchemaViz.from_env("DATABASE_URL") as viz:  # doctest: +SKIP
    ...     dataset = viz.generate(tables={"users": 100, "orders": 500}, seed=12345)
    ...     dataset.export("json", "./fixtures")
    """

    def __init__(
        self,
        url: str | None = None,
        config: Config | Mapping[str, Any] | str | Path | None = None,
        *,
        schema: str | None = None,
        registry: Registry | None = None,
        schema_file: str | Path | None = None,
        dialect: str | None = None,
    ) -> None:
        if schema_file is not None and url is not None:
            raise ConfigError("Pass a URL or a schema file, not both.")
        if dialect is not None and schema_file is None:
            raise ConfigError("'dialect' describes a schema file. A URL names its own.")
        if isinstance(config, Config):
            self.config = config
        elif isinstance(config, (str, Path)):
            self.config = load_config(Path(config))
        else:
            self.config = parse_config(dict(config) if config is not None else None)
        self.registry = registry or default_registry
        database = self.config.database
        chosen = schema or database.schema_name
        if schema_file is None and url is None and database.file:
            schema_file, dialect = database.file, database.dialect
        self.adapter: Adapter = (
            SchemaFileAdapter(Path(schema_file), dialect, chosen)
            if schema_file is not None
            else open_adapter(resolve_url(self.config, url=url), chosen)
        )
        self._plan: Plan | None = None

    @classmethod
    def from_env(
        cls,
        variable: str = "DATABASE_URL",
        config: Config | Mapping[str, Any] | str | Path | None = None,
        *,
        schema: str | None = None,
        registry: Registry | None = None,
    ) -> SchemaViz:
        """Connect with the URL in an environment variable."""
        return cls(
            resolve_url(Config(), url_env=variable), config, schema=schema, registry=registry
        )

    @classmethod
    def from_file(
        cls,
        path: str | Path,
        config: Config | Mapping[str, Any] | str | Path | None = None,
        *,
        dialect: str | None = None,
        schema: str | None = None,
        registry: Registry | None = None,
    ) -> SchemaViz:
        """Read the tables from a script with CREATE TABLE statements, without a database.

        ``dialect`` is needed when the text does not show which database it is for.
        """
        return cls(
            None, config, schema=schema, registry=registry, schema_file=path, dialect=dialect
        )

    def with_options(
        self,
        *,
        tables: Mapping[str, int] | Iterable[str] | None = None,
        seed: int | None = None,
        locale: str | None = None,
    ) -> SchemaViz:
        """A variant with other options that shares this connection.

        ``tables`` selects tables, with row counts when it is a mapping. Tables that they
        require are added.
        """
        data = self.config.model_dump(by_alias=True)
        if tables is not None:
            data["include"] = list(tables)
            if isinstance(tables, Mapping):
                for name, count in tables.items():
                    data["tables"].setdefault(name, {})["count"] = count
        for key, value in (("seed", seed), ("locale", locale)):
            if value is not None:
                data["generation"][key] = value
        _ = self.schema  # inspect once, for all variants
        variant = copy.copy(self)
        variant.config = parse_config(data, source="options")
        variant._plan = None
        return variant

    # -- lifecycle -----------------------------------------------------------
    def close(self) -> None:
        self.adapter.close()

    def __enter__(self) -> SchemaViz:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        value: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self.close()

    # -- reading -------------------------------------------------------------
    @property
    def target(self) -> Target:
        return self.adapter.target

    @cached_property
    def schema(self) -> DatabaseSchema:
        """Schema metadata. No rows are read."""
        return self.adapter.inspect()

    def inspect(self) -> DatabaseSchema:
        """Read the schema again and return it. No rows are read."""
        self.__dict__.pop("schema", None)
        self._plan = None
        return self.schema

    def plan(self) -> Plan:
        if self._plan is None:
            self._plan = build_plan(self.schema, self.config, self.registry)
        return self._plan

    def _existing(self) -> dict[str, list[Row]]:
        """Key values of tables that the user marked with ``use_existing``."""
        plan = self.plan()
        result = {}
        for name, item in plan.tables.items():
            if not item.use_existing:
                continue
            columns: dict[str, None] = {}
            for other in plan.tables.values():
                copied = [
                    str(c.params["column"])
                    for c in other.columns.values()
                    if c.generator == "from_parent" and "column" in c.params
                ]
                for fk in other.foreign_keys:
                    if fk.ref_table == name:
                        columns.update(dict.fromkeys(fk.ref_columns))
                        columns.update(dict.fromkeys(c for c in copied if item.table.has_column(c)))
            if columns:
                result[name] = self.adapter.read_keys(item.table, list(columns))
        return result

    def batches(self) -> Iterator[Batch]:
        """Generated rows, parents first. Nothing is written anywhere."""
        yield from Engine(self.plan(), existing=self._existing()).batches()

    def preview(self, rows: int = 5) -> dict[str, list[Row]]:
        """The first rows of each table, exactly as ``generate`` would produce them."""
        result: dict[str, list[Row]] = {
            n: [] for n in self.plan().order if not self.plan().tables[n].use_existing
        }
        for batch in self.batches():
            missing = rows - len(result[batch.table])
            if missing > 0:
                result[batch.table].extend(batch.rows[:missing])
        return result

    def _collector(self, top: int) -> Collector:
        if not 1 <= top <= MAX_TOP:
            raise ConfigError(f"The number of frequent values must be between 1 and {MAX_TOP}.")
        tables = [n for n, t in self.plan().tables.items() if not t.use_existing]
        return Collector(self.schema, tables, top=top)

    def distribution(
        self, *, top: int = DEFAULT_TOP, progress: Progress | None = None
    ) -> Distribution:
        """How the values of each column are distributed. Generates all rows, writes none.

        ``top`` limits how many frequent values are listed for one column.
        """
        collector = self._collector(top)
        for batch in self.batches():
            collector.consume(batch)
            if progress:
                progress(batch.table, len(batch.rows))
        return collector.finish()

    # -- writing files -------------------------------------------------------
    @overload
    def generate(
        self,
        out: None = None,
        *,
        tables: Mapping[str, int] | Iterable[str] | None = None,
        seed: int | None = None,
        locale: str | None = None,
    ) -> Dataset: ...

    @overload
    def generate(
        self,
        out: str | Path,
        *,
        format: str = "json",
        overwrite: bool = False,
        progress: Progress | None = None,
        distribution: bool = False,
        tables: Mapping[str, int] | Iterable[str] | None = None,
        seed: int | None = None,
        locale: str | None = None,
    ) -> Report: ...

    def generate(
        self,
        out: str | Path | None = None,
        *,
        format: str = "json",
        overwrite: bool = False,
        progress: Progress | None = None,
        distribution: bool = False,
        tables: Mapping[str, int] | Iterable[str] | None = None,
        seed: int | None = None,
        locale: str | None = None,
    ) -> Dataset | Report:
        """Describe a dataset, or write it right away when ``out`` is given.

        The database is not changed. ``distribution`` adds how the values of each column are
        distributed to the report and to the manifest.
        """
        variant = self
        if tables is not None or seed is not None or locale is not None:
            variant = self.with_options(tables=tables, seed=seed, locale=locale)
        if out is None:
            variant.plan().raise_for_errors()
            return Dataset(variant)
        return variant._write(
            out,
            format=format,
            overwrite=overwrite,
            progress=progress,
            distribution=distribution,
        )

    def _write(
        self,
        out: str | Path,
        *,
        format: str,
        overwrite: bool,
        progress: Progress | None,
        distribution: bool = False,
    ) -> Report:
        plan = self.plan()
        plan.raise_for_errors()
        existing = self._existing()
        counts = {n: t.count for n, t in plan.tables.items() if not t.use_existing}
        validator = DatasetValidator(self.schema, counts, existing)
        collector = self._collector(DEFAULT_TOP) if distribution else None
        with Exporter(Path(out), plan, format, overwrite=overwrite) as exporter:
            for batch in Engine(plan, existing=existing).batches():
                validator.consume(batch)
                exporter.write(batch)
                if collector:
                    collector.consume(batch)
                if progress:
                    progress(batch.table, len(batch.rows))
            report = validator.finish()
            if not report.ok:
                worst = report.failures[0]
                raise GenerationError(
                    f"The dataset failed validation and was discarded: {worst.table}, {worst.rule} "
                    f"({worst.violations} violations, for example {worst.example}).",
                    suggestion="A custom rule may break a constraint. If not, please report a bug.",
                )
            if collector:
                report.distribution = collector.finish()
            exporter.finish(report)
        return report

    # -- writing to the database ---------------------------------------------
    def assess(self) -> Assessment:
        return assess(self.target, allowed_hosts=self.config.safety.allowed_hosts)

    def check_writable(self, confirm: str | None) -> None:
        """Raise unless the target may be written to and was named correctly."""
        self.adapter.require_connection()
        require_writable(self.assess(), self.target)
        require_confirmation(self.target, confirm)

    def apply(self, *, confirm: str | None, progress: Progress | None = None) -> ApplyResult:
        """Insert the dataset in one transaction.

        ``confirm`` must be the name of the target database. Production targets are
        always refused.
        """
        self.check_writable(confirm)
        plan = self.plan()
        plan.raise_for_errors()
        offsets = {
            (name, c.column.name): self.adapter.highest_key(item.table, c.column.name)
            for name, item in plan.tables.items()
            for c in item.columns.values()
            if c.generator == "sequence" and c.source == "type"
        }
        engine = Engine(plan, existing=self._existing(), offsets=offsets)
        return apply_plan(self.adapter, plan, engine, progress)

    def verify(self, expected: Mapping[str, int] | None = None) -> Report:
        """Check every constraint in the database with read-only queries."""
        self.adapter.require_connection()
        return verify_database(self.adapter, self.schema, expected=expected)
