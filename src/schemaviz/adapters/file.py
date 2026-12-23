from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy.engine import URL, Connection

from ..core.model import DatabaseSchema
from ..ddl import decode, read_schema
from ..errors import ConfigError
from .base import Adapter, Target


class SchemaFileAdapter(Adapter):
    """Tables from a script with CREATE TABLE statements. There is no database behind it."""

    driver_help = ""

    def __init__(self, path: Path, dialect: str | None = None, schema: str | None = None) -> None:
        super().__init__(URL.create(dialect or "unknown"), schema)
        self.path = path
        self.dialect = dialect or ""

    @property
    def target(self) -> Target:
        return Target(self.dialect, None, None, self.path.name, self.requested_schema, None)

    def inspect(self) -> DatabaseSchema:
        try:
            data = self.path.read_bytes()
        except FileNotFoundError:
            raise ConfigError(
                f"Schema file not found: {self.path}",
                suggestion="Paths are relative to the current directory.",
            ) from None
        except OSError as exc:
            raise ConfigError(f"Cannot read {self.path}: {exc.strerror}.") from None
        found = read_schema(decode(data), self.dialect or None, self.requested_schema)
        self.dialect = found.dialect
        return found

    def server_version(self) -> str:
        return ""

    def schema_names(self) -> list[str]:
        return []

    def require_connection(self) -> None:
        raise ConfigError(
            f"{self.path.name} is a schema file, not a database: it has no rows to read "
            "and nothing can be inserted.",
            suggestion="Write files with 'generate', or connect to a database with a URL.",
        )

    @contextmanager
    def reading(self) -> Iterator[Connection]:
        self.require_connection()
        yield  # type: ignore[misc]  # pragma: no cover - never reached

    @contextmanager
    def writing(self) -> Iterator[Connection]:
        self.require_connection()
        yield  # type: ignore[misc]  # pragma: no cover - never reached
