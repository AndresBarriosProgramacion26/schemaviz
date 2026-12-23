"""Reading schema files. The comparison with real databases is in tests/integration."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from typer.testing import CliRunner

from schemaviz import SchemaViz
from schemaviz.cli import app
from schemaviz.core.model import Kind
from schemaviz.ddl import DIALECTS, decode, detect_dialect, read_schema
from schemaviz.errors import ConfigError

SHOP = Path(__file__).parents[2] / "examples" / "shop.sql"

MYSQLDUMP = r"""
-- MySQL dump 10.13  Distrib 8.4.0, for Linux (x86_64)
/*!40101 SET @OLD_CHARACTER_SET_CLIENT=@@CHARACTER_SET_CLIENT */;
DROP TABLE IF EXISTS `users`;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `users` (
  `id` int NOT NULL AUTO_INCREMENT,
  `name` varchar(50) DEFAULT NULL COMMENT 'it''s; a \' name, (really)',
  `score` int /*!80023 INVISIBLE */ DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `name` (`name`(10)),
  CONSTRAINT `score_ok` CHECK ((`score` > 0)) /*!80016 NOT ENFORCED */
) ENGINE=InnoDB AUTO_INCREMENT=3 DEFAULT CHARSET=utf8mb4;
INSERT INTO `users` VALUES (1,'CREATE TABLE fake (id int);',1),(2,'back\\',2);
DELIMITER ;;
/*!50003 CREATE*/ /*!50017 DEFINER=`root`@`%`*/ /*!50003 TRIGGER `t` BEFORE INSERT ON `users` FOR EACH ROW BEGIN
  CREATE TEMPORARY TABLE inner_one (id int);
  SET NEW.score = 1;
END */;;
DELIMITER ;
CREATE TABLE `after` (`id` int NOT NULL, `at` timestamp NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP);
"""

SSMS = """
USE [Shop]
GO
SET ANSI_NULLS ON
GO
CREATE PROCEDURE dbo.Fill AS BEGIN CREATE TABLE not_a_table (id int); SELECT 1; END
GO
CREATE TABLE [dbo].[Order Lines](
\t[Id] [int] IDENTITY(1,1) NOT NULL,
\t[Text] [nvarchar](max) NULL,
\t[Total]  AS ([Id]*(2)) PERSISTED,
 CONSTRAINT [PK] PRIMARY KEY CLUSTERED \n(
\t[Id] ASC
)WITH (PAD_INDEX = OFF, STATISTICS_NORECOMPUTE = OFF) ON [PRIMARY]
) ON [PRIMARY] TEXTIMAGE_ON [PRIMARY]
GO
CREATE TRIGGER [dbo].[tr] ON [dbo].[Order Lines] AFTER INSERT AS SELECT 1
GO
"""


def test_a_mysql_dump() -> None:
    found = read_schema(MYSQLDUMP)
    assert found.dialect == "mysql"
    assert set(found.tables) == {"users", "after"}
    users = found.table("users")
    assert [c.name for c in users.columns] == ["id", "name", "score"]
    assert users.column("id").auto
    assert [k.columns for k in users.unique_keys] == [("name",)]
    assert users.checks == (), "a constraint that is not enforced must not limit the data"
    assert any("1 trigger" in note for note in users.notes)
    assert found.table("after").column("at").nullable


def test_a_script_from_sql_server_management_studio() -> None:
    found = read_schema(decode(SSMS.replace("\n", "\r\n").encode("utf-16")))
    assert (found.dialect, found.name, list(found.tables)) == ("mssql", "dbo", ["Order Lines"])
    table = found.table("Order Lines")
    assert table.primary_key == ("Id",)
    assert table.column("Id").auto
    assert table.column("Text").length is None
    assert table.column("Total").generated
    assert any("1 trigger" in note for note in table.notes)


def test_postgres_functions_and_copied_rows_are_not_code() -> None:
    script = """
CREATE FUNCTION f() RETURNS trigger AS $body$ BEGIN CREATE TABLE inner_one (id int); END; $body$ LANGUAGE plpgsql;
CREATE TABLE public.t (id bigserial PRIMARY KEY, note text DEFAULT E'it\\'s; fine', tags text[] DEFAULT '{}'::text[]);
COPY public.t (id, note) FROM stdin;
1\tCREATE TABLE fake (id int); it's
\\.
\\restrict abc
CREATE TRIGGER t1 BEFORE UPDATE ON public.t FOR EACH ROW EXECUTE FUNCTION f();
ALTER TABLE public.t OWNER TO somebody;
ALTER TABLE public.t ENABLE ROW LEVEL SECURITY;
"""
    found = read_schema(script)
    assert (found.dialect, found.name, list(found.tables)) == ("postgresql", "public", ["t"])
    table = found.table("t")
    assert table.column("id").auto
    assert table.column("tags").kind is Kind.UNKNOWN
    assert {c.name for c in table.columns if c.has_default} == {"note", "tags"}
    assert len(table.notes) == 2


def test_a_trigger_in_sqlite_ends_at_its_own_end() -> None:
    found = read_schema(
        """CREATE TABLE a (id INTEGER PRIMARY KEY AUTOINCREMENT);
        CREATE TRIGGER t AFTER INSERT ON a BEGIN
          UPDATE a SET id = CASE WHEN id > 1 THEN 1 ELSE 2 END; DELETE FROM a;
        END;
        CREATE TABLE b (id INTEGER PRIMARY KEY);"""
    )
    assert list(found.tables) == ["a", "b"]
    assert len(found.table("a").notes) == 1


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        ("CREATE TABLE t (id serial)", "postgresql"),
        ("CREATE TABLE t (id int AUTO_INCREMENT)", "mysql"),
        ("-- MariaDB dump\nCREATE TABLE t (id int) ENGINE=InnoDB", "mariadb"),
        ("CREATE TABLE t (id uniqueidentifier)", "mssql"),
        ("CREATE TABLE t (id INTEGER PRIMARY KEY AUTOINCREMENT)", "sqlite"),
        ("CREATE TABLE t (id int, note text DEFAULT 'serial')", None),
        ("-- serial\nCREATE TABLE t (id int)", None),
        ("CREATE TABLE t (id serial, x int AUTO_INCREMENT)", None),
    ],
)
def test_the_dialect_is_never_guessed(script: str, expected: str | None) -> None:
    assert detect_dialect(script) == expected
    if expected is None:
        with pytest.raises(ConfigError, match="not clear") as error:
            read_schema(script)
        assert "--dialect" in str(error.value.suggestion)


@pytest.mark.parametrize(
    ("script", "message"),
    [
        ("CREATE TABLE t (\n id int,\n PRIMARY KEY (nope))", "nope"),
        ("SELECT 1;\n\nCREATE TABLE t (id int, FOREIGN KEY (id))", "Line 3"),
        ("CREATE TABLE t (id int); CREATE TABLE T (id int)", "created twice"),
        ("CREATE TABLE a (id int) INHERITS (b)", "inherits"),
        ("CREATE TABLE t (id int", "not closed"),
        ("CREATE TABLE x.a (id int); CREATE TABLE y.b (id int)", "several schemas: x, y"),
    ],
)
def test_problems_are_reported(script: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        read_schema(script, "postgresql")


def test_what_is_left_out_is_mentioned() -> None:
    found = read_schema(
        """CREATE TABLE a (id int PRIMARY KEY, b_id int REFERENCES elsewhere (id));
        CREATE TABLE copy (LIKE a); CREATE TABLE part PARTITION OF a FOR VALUES IN (1);
        CREATE TABLE audit.log (id int); CREATE TEMP TABLE t (id int);""",
        "postgresql",
    )
    assert list(found.tables) == ["a"]
    assert "the file does not define that table" in found.table("a").notes[0]
    text = " ".join(found.notes)
    assert "copy was left out" in text
    assert "part is a partition" in text
    assert "1 table(s) in other schemas" in text
    assert list(read_schema("CREATE TABLE audit.log (id int)", "postgresql", "audit").tables) == [
        "log"
    ]


def test_keywords_can_be_column_names() -> None:
    found = read_schema(
        """CREATE TABLE t (id int, key text, type text, date date, "check" int, value int,
        comment text NOT NULL, index int, "order" int, status text, period int)""",
        "postgresql",
    )
    assert len(found.table("t").columns) == 11
    assert not found.table("t").column("comment").nullable


@settings(max_examples=300, deadline=None)
@given(
    st.lists(
        st.sampled_from(
            [
                "CREATE",
                "TABLE",
                "ALTER",
                "ADD",
                "DROP",
                "COLUMN",
                "CONSTRAINT",
                "PRIMARY",
                "KEY",
                "UNIQUE",
                "INDEX",
                "ON",
                "CHECK",
                "DEFAULT",
                "REFERENCES",
                "GENERATED",
                "ALWAYS",
                "AS",
                "IDENTITY",
                "TYPE",
                "ENUM",
                "DOMAIN",
                "TRIGGER",
                "RENAME",
                "TO",
                "MODIFY",
                "CHANGE",
                "int",
                "varchar",
                "a",
                "b",
                "t",
                "(",
                ")",
                ",",
                ";",
                ".",
                "'",
                '"',
                "`",
                "[",
                "]",
                "::",
                "1",
                "'x'",
                "$$",
                "/*",
                "*/",
                "--",
                "\n",
                "NOT",
                "NULL",
                "SET",
            ]
        ),
        max_size=40,
    ).map(" ".join),
    st.sampled_from(DIALECTS),
)
def test_any_text_gives_a_schema_or_a_clear_error(text: str, dialect: str) -> None:
    for script in (
        text,
        f"CREATE TABLE t ({text})",
        f"CREATE TABLE t (a int); ALTER TABLE t {text}",
    ):
        try:
            read_schema(script, dialect)
        except ConfigError:
            continue


def test_the_rows_of_a_dump_do_not_make_it_slow() -> None:
    rows = "INSERT INTO t VALUES " + ",".join(f"({i},'text ''{i}''; x')" for i in range(200_000))
    start = time.perf_counter()
    found = read_schema(f"CREATE TABLE t (id int, x text);\n{rows};\n", "mysql")
    assert list(found.tables) == ["t"]
    assert time.perf_counter() - start < 20


# -- using a file --------------------------------------------------------------


def test_the_file_and_its_database_give_the_same_data(tmp_path) -> None:
    connection = sqlite3.connect(tmp_path / "dev.db")
    connection.executescript(SHOP.read_text(encoding="utf-8"))
    connection.close()
    config = {"generation": {"seed": 5}, "tables": {"orders": {"count": 300}}}
    with SchemaViz(f"sqlite:///{(tmp_path / 'dev.db').as_posix()}", config) as real:
        expected = real.generate().to_dict()
    with SchemaViz.from_file(SHOP, config, dialect="sqlite") as viz:
        assert viz.generate().to_dict() == expected


def test_a_file_cannot_be_written_to_or_verified(tmp_path) -> None:
    with SchemaViz.from_file(SHOP, dialect="sqlite") as viz:
        with pytest.raises(ConfigError, match="not a database"):
            viz.apply(confirm="shop.sql")
        with pytest.raises(ConfigError, match="not a database"):
            viz.verify()
    existing = {"tables": {"users": {"use_existing": True}}}
    with (
        SchemaViz.from_file(SHOP, existing, dialect="sqlite") as viz,
        pytest.raises(ConfigError, match="no rows to read"),
    ):
        viz.preview()
    with pytest.raises(ConfigError, match="not both"):
        SchemaViz("sqlite:///x.db", schema_file=SHOP)
    with (
        SchemaViz.from_file(tmp_path / "none.sql") as viz,
        pytest.raises(ConfigError, match="found"),
    ):
        _ = viz.schema


def run(*args: str) -> str:
    result = CliRunner().invoke(app, list(args))
    if result.exception and not isinstance(result.exception, SystemExit):
        raise result.exception
    return result.output


def test_the_command_line_works_from_a_file(tmp_path) -> None:
    script = str(SHOP)
    assert "order_items" in run("inspect", "--schema-file", script, "--dialect", "postgresql")
    run("init", "--schema-file", script, "--dialect", "postgresql")
    assert "dialect: postgresql" in (tmp_path / "schemaviz.yaml").read_text(encoding="utf-8")
    run("generate", "--format", "sql", "--rows", "10")
    assert "OVERRIDING SYSTEM VALUE" not in (tmp_path / "schemaviz-data" / "data.sql").read_text(
        encoding="utf-8"
    )
    # Commands that need rows use the database, never the file of the configuration.
    with pytest.raises(ConfigError, match="DATABASE_URL"):
        run("verify")
    with pytest.raises(ConfigError, match="not both"):
        run("plan", "--schema-file", script, "--url", "sqlite:///x.db")
    with pytest.raises(ConfigError, match="names its own"):
        run("plan", "--dialect", "mysql", "--url", "sqlite:///x.db")


@pytest.mark.parametrize(
    "database",
    [
        {"file": "a.sql", "url": "sqlite:///x.db"},
        {"dialect": "mysql"},
        {"file": "a", "dialect": "x"},
    ],
)
def test_contradicting_configuration_is_refused(database) -> None:
    with pytest.raises(ConfigError):
        SchemaViz("sqlite:///x.db", {"database": database})
