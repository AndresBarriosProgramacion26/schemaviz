from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from ..core.model import Check, Column, Kind
from ..ddl import type_facts
from .base import Adapter

# A domain may be based on another one, so follow the chain down to a real type.
_DOMAIN = """
WITH RECURSIVE chain AS (
    SELECT t.oid, t.typbasetype, t.typtypmod, 1 AS depth
    FROM pg_attribute a
    JOIN pg_class c ON c.oid = a.attrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    JOIN pg_type t ON t.oid = a.atttypid
    WHERE c.relname = :t AND a.attname = :c AND n.nspname = coalesce(:s, current_schema())
      AND t.typtype = 'd'
    UNION ALL
    SELECT t.oid, t.typbasetype, t.typtypmod, chain.depth + 1
    FROM chain JOIN pg_type t ON t.oid = chain.typbasetype WHERE t.typtype = 'd'
)
SELECT format_type(chain.typbasetype, chain.typtypmod), k.conname, pg_get_constraintdef(k.oid)
FROM chain LEFT JOIN pg_constraint k ON k.contypid = chain.oid AND k.contype = 'c'
ORDER BY chain.depth, k.conname
"""


class PostgreSQLAdapter(Adapter):
    dialect = "postgresql"
    default_driver = "psycopg"
    driver_help = 'Install it with: pip install "schemaviz[postgres]"'
    supports_deferral = True

    def _begin_read_only(self, connection: Connection) -> None:
        connection.execute(sa.text("SET TRANSACTION READ ONLY"))

    def _column(
        self, connection: Connection, table: str, raw: dict[str, Any], primary: tuple[str, ...]
    ) -> tuple[Column, list[Check]]:
        column, checks = super()._column(connection, table, raw, primary)
        if type(raw["type"]).__name__ != "DOMAIN":
            return column, checks
        # Reflection drops the size of the type and all constraints of a domain but one.
        names = {"t": table, "c": column.name, "s": self.requested_schema}
        rows = connection.execute(sa.text(_DOMAIN), names).all()
        quoted = '"' + column.name.replace('"', '""') + '"'
        for _, name, definition in rows:
            if definition:
                text = re.sub(r"\bVALUE\b", lambda _: quoted, definition)
                checks.append(Check(text, name))
        facts = type_facts(rows[-1][0], self.dialect) if rows else {"kind": Kind.UNKNOWN}
        if facts["kind"] is not Kind.UNKNOWN:
            column = replace(column, **facts)
        return column, checks

    def _extra_notes(self, connection: Connection, name: str) -> list[str]:
        row = connection.execute(
            sa.text(
                "SELECT (SELECT count(*) FROM pg_trigger"
                " WHERE tgrelid = c.oid AND NOT tgisinternal),"
                " (SELECT count(*) FROM pg_constraint WHERE conrelid = c.oid AND contype = 'x'),"
                " c.relrowsecurity"
                " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
                " WHERE c.relname = :t AND n.nspname = coalesce(:s, current_schema())"
            ),
            {"t": name, "s": self.requested_schema},
        ).first()
        notes: list[str] = []
        if row is None:
            return notes
        if row[0]:
            notes.append(
                f"{row[0]} trigger(s) may change or reject rows; triggers are not analyzed."
            )
        if row[1]:
            notes.append(f"{row[1]} exclusion constraint(s) are not taken into account.")
        if row[2]:
            notes.append("row-level security is enabled and may reject inserts.")
        return notes
