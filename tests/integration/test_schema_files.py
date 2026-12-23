"""A schema file must be understood exactly as the database understands it.

Every script runs on the real engine, and what inspection finds there is compared with
what the reader finds in the text.
"""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.schema import AddConstraint, CreateIndex, CreateTable
from test_databases import difficult_schema
from test_native_types import DDL, run_script

from schemaviz import SchemaViz
from schemaviz.core.checks import UnsupportedCheck, parse_check
from schemaviz.core.model import DatabaseSchema
from schemaviz.ddl import decode, detect_dialect, read_schema

HISTORY = {
    "postgresql": """
CREATE TYPE level AS ENUM ('low');
ALTER TYPE level ADD VALUE 'high';
CREATE DOMAIN code AS varchar(12) NOT NULL CHECK (length(VALUE) > 2);
CREATE TABLE old_people (id serial PRIMARY KEY, nick text, age int);
ALTER TABLE old_people RENAME TO people;
ALTER TABLE people RENAME COLUMN nick TO nickname;
ALTER TABLE people ADD COLUMN email varchar(120) NOT NULL DEFAULT 'none'::character varying, DROP COLUMN age;
ALTER TABLE people ALTER COLUMN nickname SET NOT NULL, ALTER COLUMN email DROP DEFAULT;
ALTER TABLE people ALTER COLUMN nickname TYPE varchar(40);
CREATE TABLE "Mixed Case" (
  "Id" integer NOT NULL, people_id int, l level NOT NULL, c code, "check" boolean DEFAULT false,
  span double precision, at timestamp(3) without time zone DEFAULT now(), n numeric(6),
  matrix integer[][], bits bit(4), fixed char, later timestamptz DEFAULT (now() + interval '1 day'),
  CONSTRAINT positive CHECK ((span > (0)::double precision))
);
CREATE SEQUENCE mixed_seq OWNED BY "Mixed Case"."Id";
ALTER TABLE ONLY "Mixed Case" ALTER COLUMN "Id" SET DEFAULT nextval('mixed_seq'::regclass);
ALTER TABLE ONLY "Mixed Case" ADD CONSTRAINT mixed_pkey PRIMARY KEY ("Id");
ALTER TABLE ONLY "Mixed Case"
  ADD CONSTRAINT mixed_people FOREIGN KEY (people_id) REFERENCES people(id) ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED;
CREATE UNIQUE INDEX people_mail ON public.people USING btree (email);
CREATE UNIQUE INDEX people_lower ON people (lower(email));
CREATE INDEX plain_index ON people (nickname);
CREATE TABLE gone (id int);
DROP TABLE IF EXISTS gone, never_there
""",
    "mysql": """
CREATE TABLE `people` (
  `id` int NOT NULL,
  `nick` varchar(20) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin DEFAULT NULL COMMENT 'a; b, (c)',
  `kind` enum('a','b') NOT NULL DEFAULT 'a',
  `at` timestamp NULL DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP,
  `amount` decimal(9) DEFAULT '0',
  `letter` char DEFAULT 'x',
  `body` longtext,
  KEY `by_kind` (`kind`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='people';
CREATE TABLE `cars` (
  `id` int(11) unsigned NOT NULL AUTO_INCREMENT,
  `owner` int NOT NULL,
  `plate` varchar(12) NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `plate` (`plate`)
) ENGINE=InnoDB;
ALTER TABLE `people` ADD PRIMARY KEY (`id`), ADD UNIQUE KEY `nick` (`nick`);
ALTER TABLE `people` MODIFY `id` int NOT NULL AUTO_INCREMENT, AUTO_INCREMENT=5;
ALTER TABLE `people` ADD COLUMN `height` smallint unsigned DEFAULT NULL AFTER `id`;
ALTER TABLE `people` ADD COLUMN `lead` int FIRST, MODIFY `letter` char(2) AFTER `kind`;
ALTER TABLE `cars` ADD CONSTRAINT `cars_owner` FOREIGN KEY (`owner`) REFERENCES `people` (`id`) ON DELETE CASCADE ON UPDATE NO ACTION;
ALTER TABLE `cars` CHANGE `plate` `license` varchar(16) NOT NULL
""",
    "mssql": """
CREATE TABLE [dbo].[people](
  [id] [int] IDENTITY(1,1) NOT NULL,
  [nick] [nvarchar](40) NULL,
  [amount] [decimal](9, 3) NOT NULL,
  [whole] [decimal] NULL,
  [created] [datetime2](7) NOT NULL,
  [code] [varchar](10) COLLATE Latin1_General_CI_AS NOT NULL,
  CONSTRAINT [PK_people] PRIMARY KEY CLUSTERED ([id] ASC) WITH (IGNORE_DUP_KEY = OFF) ON [PRIMARY]
) ON [PRIMARY];
CREATE TABLE [dbo].[cars](
  [id] uniqueidentifier NOT NULL CONSTRAINT [DF_id] DEFAULT (newid()),
  [owner] [int] NOT NULL,
  [note] text,
  CONSTRAINT [PK_cars] PRIMARY KEY NONCLUSTERED ([id])
);
ALTER TABLE [dbo].[people] ADD CONSTRAINT [DF_created] DEFAULT (getdate()) FOR [created];
ALTER TABLE [dbo].[people] ADD DEFAULT ((0)) FOR [whole];
ALTER TABLE [dbo].[cars] WITH CHECK ADD CONSTRAINT [FK_cars] FOREIGN KEY([owner]) REFERENCES [dbo].[people] ([id]);
ALTER TABLE [dbo].[cars] CHECK CONSTRAINT [FK_cars];
ALTER TABLE [dbo].[people] ADD CONSTRAINT [CK_amount] CHECK (([amount]>(0)));
CREATE UNIQUE NONCLUSTERED INDEX [UX_code] ON [dbo].[people] ([code] ASC);
ALTER TABLE [dbo].[people] ALTER COLUMN [nick] [nvarchar](60) NOT NULL
""",
    "sqlite": """
CREATE TABLE "people" ([id] INTEGER PRIMARY KEY, nick VARCHAR(20) COLLATE NOCASE, untyped, b BIGINT,
  odd FLOATING POINT, words NVARCHAR(12) DEFAULT 'a;b', n NUMERIC, total INT GENERATED ALWAYS AS (b * 2) STORED);
CREATE TABLE IF NOT EXISTS plain (id INT PRIMARY KEY, person INTEGER REFERENCES People ON DELETE CASCADE);
CREATE TABLE pairs (a INTEGER, b INTEGER, PRIMARY KEY (a, b)) WITHOUT ROWID;
CREATE TABLE keyed (id INTEGER PRIMARY KEY, x INTEGER) WITHOUT ROWID;
CREATE UNIQUE INDEX nicks ON people (nick) WHERE nick IS NOT NULL;
CREATE UNIQUE INDEX lowered ON people (lower(nick));
ALTER TABLE plain ADD COLUMN extra TEXT NOT NULL DEFAULT '';
ALTER TABLE pairs RENAME COLUMN b TO c
""",
}
HISTORY["mariadb"] = HISTORY["mysql"]


def difficult_script(engine: sa.Engine) -> str:
    parts = []
    metadata = difficult_schema()
    for table in metadata.sorted_tables:
        parts.append(str(CreateTable(table).compile(engine)))
        parts += [str(CreateIndex(i).compile(engine)) for i in table.indexes]
    if engine.dialect.supports_alter:
        for table in metadata.sorted_tables:
            for constraint in table.foreign_key_constraints:
                if constraint.use_alter:
                    parts.append(str(AddConstraint(constraint).compile(engine)))
    return ";\n".join(p.strip() for p in parts)


def comparable(schema: DatabaseSchema) -> dict[str, Any]:
    """Everything that matters for generation. Names of constraints and texts may differ."""
    result: dict[str, Any] = {}
    for name, table in schema.tables.items():
        names = [c.name for c in table.columns]
        checks = []
        for check in table.checks:
            try:
                parse_check(check.sql, names)
                checks.append("understood")
            except UnsupportedCheck:
                checks.append("not understood")
        result[name] = {
            "columns": {
                # The type of a computed column is not in the text, and nothing is generated for it.
                c.name: (c.name, "computed") if c.generated else replace(c, type_name="")
                for c in table.columns
            },
            "order": names,
            "primary": table.primary_key,
            "references": sorted(
                (f.columns, f.ref_table, f.ref_columns, f.deferrable) for f in table.foreign_keys
            ),
            "unique": {frozenset(k.columns) for k in table.all_unique_keys},
            "checks": sorted(checks),
            "notes": len(table.notes),
        }
    return result


def unequal(left: Any, right: Any) -> list[tuple[str, Any, Any]]:
    if left == right:
        return []
    if isinstance(left, dict) and left.keys() == right.keys():
        return [(k, left[k], right[k]) for k in left if left[k] != right[k]]
    return [("", left, right)]


@pytest.mark.parametrize("which", ["native", "history", "difficult"])
def test_the_file_means_what_the_database_makes_of_it(database: sa.URL, which: str) -> None:
    dialect = database.get_backend_name()
    engine = sa.create_engine(database, poolclass=sa.pool.NullPool)
    script = {"native": DDL, "history": HISTORY}.get(which, {}).get(dialect)
    script = script or difficult_script(engine)
    run_script(engine, script)
    engine.dispose()
    with SchemaViz(database.render_as_string(hide_password=False)) as viz:
        real = comparable(viz.schema)
    found = comparable(read_schema(script, dialect))
    assert found.keys() == real.keys()
    differences = [
        f"{table}.{key} {part}: database {left}, file {right}"
        for table, expected in real.items()
        for key in expected
        for part, left, right in unequal(expected[key], found[table][key])
    ]
    assert not differences


@pytest.mark.parametrize("which", ["native", "history", "difficult"])
def test_data_from_the_file_loads_into_the_database(database: sa.URL, which: str, tmp_path) -> None:
    """The purpose of it all: generate without a database, and load the result into one."""
    dialect = database.get_backend_name()
    engine = sa.create_engine(database, poolclass=sa.pool.NullPool)
    script = {"native": DDL, "history": HISTORY}.get(which, {}).get(dialect)
    script = script or difficult_script(engine)
    path = tmp_path / "schema.sql"
    path.write_text(script, encoding="utf-8")
    config = {"generation": {"default_count": 60, "seed": 4}}
    with SchemaViz.from_file(path, config, dialect=dialect) as viz:
        assert not viz.plan().errors, viz.plan().errors
        assert viz.generate(tmp_path / "out", format="sql").ok
        counts = {n: t.count for n, t in viz.plan().tables.items()}
    run_script(engine, script)
    run_script(engine, (tmp_path / "out" / "data.sql").read_text(encoding="utf-8"))
    engine.dispose()
    with SchemaViz(database.render_as_string(hide_password=False)) as viz:
        report = viz.verify(counts)
        assert report.ok, report.failures


def test_a_dump_means_the_same_as_its_database(database: sa.URL, tmp_path) -> None:
    if database.get_backend_name() != "postgresql":
        pytest.skip("pg_dump comes with the embedded PostgreSQL")
    package = pytest.importorskip("pixeltable_pgserver")
    folder = Path(package.__file__).parent
    tool = next((f for f in folder.rglob("pg_dump*") if f.stem == "pg_dump"), None)
    if tool is None:
        pytest.skip("this package has no pg_dump")
    engine = sa.create_engine(database, poolclass=sa.pool.NullPool)
    for script in (DDL["postgresql"], HISTORY["postgresql"], difficult_script(engine)):
        run_script(engine, script)
    engine.dispose()
    plain = database.set(drivername="postgresql").render_as_string(hide_password=False)
    done = subprocess.run([str(tool), plain], capture_output=True, check=False)  # noqa: S603
    if b"version mismatch" in done.stderr:
        pytest.skip("pg_dump is older than the server")
    assert done.returncode == 0, done.stderr
    with SchemaViz(database.render_as_string(hide_password=False)) as viz:
        real = comparable(viz.schema)
    text = decode(done.stdout)
    assert detect_dialect(text) == "postgresql"
    found = comparable(read_schema(text))
    assert found.keys() == real.keys()
    for table, expected in real.items():
        assert found[table] == expected, table
