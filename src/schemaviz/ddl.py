"""Read CREATE TABLE statements from a file, without a database.

The text is tokenized and interpreted; nothing in it is executed. Statements that do not
describe tables are passed over. What cannot be understood is reported in the notes of a
table or of the schema, never dropped silently.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from typing import Any

from .core.model import Check, Column, DatabaseSchema, ForeignKey, Kind, Table, UniqueKey
from .errors import ConfigError

DIALECTS = ("sqlite", "postgresql", "mysql", "mariadb", "mssql")
_DEFAULT_SCHEMA = {"postgresql": "public", "mssql": "dbo"}

# -- tokens ----------------------------------------------------------------------


@dataclass(frozen=True)
class Token:
    kind: str  # "word", "name" (quoted), "string", "number" or "symbol"
    text: str
    start: int
    end: int

    @property
    def upper(self) -> str:
        """The keyword, or nothing for a quoted name, which is never a keyword."""
        return self.text.upper() if self.kind == "word" else ""


def _scanner(dialect: str) -> re.Pattern[str]:
    mysql = dialect in {"mysql", "mariadb"}
    comment = r"--[^\n]*|/\*.*?\*/" + (r"|\#[^\n]*|\*/" if mysql else "")
    string = (
        r"'(?:[^'\\]|\\.|'')*'"
        if mysql
        else r"[eE]'(?:[^'\\]|\\.|'')*'|[nN]?'(?:[^']|'')*'"
        r"|(?P<tag>\$(?:[A-Za-z_]\w*)?\$).*?(?P=tag)"
        if dialect == "postgresql"
        else r"[nN]?'(?:[^']|'')*'"
    )
    name = r'"(?:[^"]|"")*"|`(?:[^`]|``)*`'
    if dialect in {"mssql", "sqlite"}:
        name += r"|\[(?:[^\]]|\]\])*\]"
    return re.compile(
        rf"(?P<skip>\s+|{comment})|(?P<string>{string})|(?P<name>{name})"
        r"|(?P<number>\d+(?:\.\d+)?)|(?P<word>[^\W\d][\w$\#@]*)|(?P<symbol>::|<>|[<>!]=|.)",
        re.DOTALL,
    )


def _unquote(text: str) -> str:
    closing = text[-1]
    return text[1:-1].replace(closing * 2, closing)


def _string_value(token: Token, dialect: str) -> str:
    text = token.text[token.text.index("'") + 1 : -1].replace("''", "'")
    if dialect in {"mysql", "mariadb"} or token.text[0] in "eE":
        text = re.sub(r"\\(.)", r"\1", text)
    return text


def _prepare(text: str, dialect: str) -> str:
    """Blank out what is not SQL, and keep every offset so that line numbers stay right."""

    def blank(match: re.Match[str]) -> str:
        return re.sub(r"[^\n]", " ", match.group())

    if dialect == "postgresql":
        text = re.sub(
            r"^COPY\b[^;]*\bFROM\s+stdin\b[^;]*;\n.*?^\\\.$", blank, text, flags=re.M | re.S | re.I
        )
        text = re.sub(r"^\\.*$", blank, text, flags=re.M)
    elif dialect in {"mysql", "mariadb"}:
        # /*!80016 ... */ is code for servers of that version, not a comment.
        text = re.sub(r"/\*M?!\d*", blank, text)
        text = re.sub(
            r"^DELIMITER[ \t]+(?!;[ \t]*$)\S+.*?(?:^DELIMITER[ \t]+;[ \t]*$|\Z)",
            lambda m: _only_trigger_heads(m.group()),
            text,
            flags=re.M | re.S | re.I,
        )
    elif dialect == "mssql":
        text = re.sub(
            r"^[ \t]*GO(?:[ \t]+\d+)?[ \t]*$",
            lambda m: ";".ljust(len(m.group())),
            text,
            flags=re.M | re.I,
        )
    return text


def _only_trigger_heads(block: str) -> str:
    """Bodies of routines contain semicolons. Keep only "CREATE TRIGGER ... ON table;"."""
    result = list(re.sub(r"[^\n]", " ", block))
    for match in re.finditer(r"\bTRIGGER\b(?:(?!\bFOR\b).)*", block, re.S | re.I):
        head = f"CREATE {match.group()}"
        start = match.start() - 7
        if start >= 0:
            result[start : match.end()] = head
            result[min(match.end(), len(result) - 1)] = ";"
    return "".join(result)


def _statements(text: str, dialect: str) -> Iterator[list[Token]]:
    scanner = _scanner(dialect)
    current: list[Token] = []
    head = ""
    cases = 0
    skipping = False
    for match in scanner.finditer(text):
        kind = match.lastgroup or ""
        if kind == "tag":  # a dollar-quoted string: the outer group closed last
            kind = "string"
        if kind == "skip":
            continue
        value = match.group()
        if kind == "symbol" and value == ";":
            # The body of a trigger in SQLite holds statements of its own, up to END.
            if head == "TRIGGER" and dialect == "sqlite" and cases >= 0:
                continue
            if current:
                yield current
            current, head, cases, skipping = [], "", 0, False
            continue
        if skipping:
            continue
        token = Token(kind, _unquote(value) if kind == "name" else value, *match.span())
        if head == "TRIGGER" and dialect == "sqlite":
            cases += {"CASE": 1, "END": -1}.get(token.upper, 0)
        current.append(token)
        if not head:
            if len(current) == 1 and token.upper not in {"CREATE", "ALTER", "DROP"}:
                # Not about structure, for example the rows of a dump. Do not store them.
                skipping, current = True, []
            elif token.upper in {"TABLE", "INDEX", "TYPE", "DOMAIN", "TRIGGER"}:
                head = token.upper
            elif token.upper in {"PROCEDURE", "PROC", "FUNCTION", "VIEW", "SEQUENCE"}:
                if dialect == "mssql":  # the body runs to the end of the batch
                    head = "ROUTINE"
                else:
                    skipping, current = True, []
    if current:
        yield current


# -- types -----------------------------------------------------------------------

_INT_BITS = {
    "INT": 32, "INTEGER": 32, "INT4": 32, "BIGINT": 64, "INT8": 64, "SMALLINT": 16, "INT2": 16,
    "TINYINT": 8, "MEDIUMINT": 24, "INT3": 24, "INT1": 8, "MIDDLEINT": 24,
}  # fmt: skip
_SERIAL = {
    "SERIAL": 32,
    "SERIAL4": 32,
    "BIGSERIAL": 64,
    "SERIAL8": 64,
    "SMALLSERIAL": 16,
    "SERIAL2": 16,
}
_TEXT = {
    "TEXT", "TINYTEXT", "MEDIUMTEXT", "LONGTEXT", "NTEXT", "CLOB", "CITEXT", "NAME", "LONG VARCHAR",
}  # fmt: skip
_SIZED_TEXT = {
    "VARCHAR", "CHAR", "CHARACTER", "CHARACTER VARYING", "CHAR VARYING", "NVARCHAR", "NCHAR",
    "BPCHAR", "VARCHAR2", "NVARCHAR2", "NATIONAL CHARACTER VARYING", "NATIONAL CHARACTER",
    "NATIONAL CHAR", "NATIONAL VARCHAR", "NATIVE CHARACTER", "VARYING CHARACTER", "SYSNAME",
}  # fmt: skip
_FLOATS = {"FLOAT", "REAL", "DOUBLE", "DOUBLE PRECISION", "FLOAT4", "FLOAT8"}
_DECIMALS = {"DECIMAL", "NUMERIC", "DEC", "FIXED"}
_BINARY = {
    "BLOB", "BYTEA", "BINARY", "VARBINARY", "TINYBLOB", "MEDIUMBLOB", "LONGBLOB", "IMAGE",
    "BINARY VARYING",
}  # fmt: skip
_DATETIMES = {
    "TIMESTAMP",
    "DATETIME",
    "DATETIME2",
    "SMALLDATETIME",
    "TIMESTAMPTZ",
    "DATETIMEOFFSET",
}


def _integer(bits: int, unsigned: bool = False) -> dict[str, Any]:
    if unsigned:
        return {"kind": Kind.INTEGER, "min_int": 0, "max_int": 2**bits - 1}
    return {"kind": Kind.INTEGER, "min_int": -(2 ** (bits - 1)), "max_int": 2 ** (bits - 1) - 1}


def interval_facts(fields: str | None) -> dict[str, Any]:
    """INTERVAL YEAR TO MONTH and similar types drop what a duration consists of."""
    known = not fields or fields.strip().upper().endswith("SECOND")
    return {"kind": Kind.INTERVAL if known else Kind.UNKNOWN}


def array_facts(facts: dict[str, Any]) -> dict[str, Any]:
    if facts["kind"] in {Kind.UNKNOWN, Kind.ARRAY, Kind.JSON, Kind.BINARY}:
        return {"kind": Kind.UNKNOWN}
    return {"kind": Kind.ARRAY, "item": Column(name="", nullable=False, **facts)}


def _type_facts(words: list[str], args: list[str], dialect: str) -> dict[str, Any]:
    """Kind and limits of a type, the same as inspecting a real column would give."""
    if words[-1:] == ["[]"]:
        return array_facts(_type_facts(words[:-1], args, dialect))
    if words[:1] == ["INTERVAL"] and dialect == "postgresql":
        return interval_facts(" ".join(words[1:]))
    mysql = dialect in {"mysql", "mariadb"}
    extra = {"UNSIGNED", "SIGNED", "ZEROFILL"}
    unsigned = "UNSIGNED" in words or "ZEROFILL" in words
    name = " ".join(w for w in words if w not in extra)
    zone = name.endswith("WITH TIME ZONE") or name in {"TIMESTAMPTZ", "TIMETZ", "DATETIMEOFFSET"}
    name = re.sub(r" (WITH|WITHOUT) (LOCAL )?TIME ZONE$", "", name)
    numbers = [int(a) for a in args if a.isdigit()]
    first = numbers[0] if numbers else None

    if name in _SERIAL and dialect == "postgresql":
        return _integer(_SERIAL[name])
    if name == "SERIAL" and mysql:
        return _integer(64, unsigned=True)
    if name in {"BOOL", "BOOLEAN"} or (mysql and name == "TINYINT" and first == 1):
        return {"kind": Kind.BOOLEAN}
    if name == "BIT" and dialect == "mssql":
        return {"kind": Kind.BOOLEAN}
    if name in _INT_BITS:
        if name == "TINYINT" and dialect == "mssql":
            return _integer(8, unsigned=True)
        return _integer(_INT_BITS[name], unsigned)
    if name == "YEAR" and mysql:
        return {"kind": Kind.INTEGER, "min_int": 1970, "max_int": 2026}
    if name in _DECIMALS:
        default = {"mssql": (18, 0), "mysql": (10, 0), "mariadb": (10, 0)}.get(
            dialect, (None, None)
        )
        precision = first if first is not None else default[0]
        scale = numbers[1] if len(numbers) > 1 else 0 if first is not None else default[1]
        if dialect == "sqlite" and len(numbers) < 2:
            scale = None
        return {"kind": Kind.DECIMAL, "precision": precision, "scale": scale}
    if name in {"MONEY", "SMALLMONEY"} and dialect in {"postgresql", "mssql"}:
        return {"kind": Kind.DECIMAL, "precision": 10 if name == "SMALLMONEY" else 17, "scale": 2}
    if name in _FLOATS:
        return {"kind": Kind.FLOAT}
    if (name == "TIMESTAMP" and dialect == "mssql") or name == "ROWVERSION":
        return {"kind": Kind.BINARY, "generated": True}
    if name in _DATETIMES:
        # DATETIMEOFFSET gets values without an offset, which SQL Server stores as UTC.
        return {"kind": Kind.DATETIME, "timezone": zone and dialect != "mssql"}
    if name == "DATE":
        return {"kind": Kind.DATE}
    if name in {"TIME", "TIMETZ"}:
        return {"kind": Kind.TIME}
    if name in {"JSON", "JSONB"}:
        return {"kind": Kind.JSON}
    if name in {"UUID", "UNIQUEIDENTIFIER"}:
        return {"kind": Kind.UUID}
    if name in _TEXT or (name == "XML" and dialect == "mssql"):
        return {"kind": Kind.STRING, "length": None}
    if name in _SIZED_TEXT:
        if name == "SYSNAME":
            return {"kind": Kind.STRING, "length": 128}
        varying = "VAR" in name
        implied = None if (varying and dialect != "mssql") or dialect == "sqlite" else 1
        return {"kind": Kind.STRING, "length": None if "MAX" in args else first or implied}
    if name in _BINARY:
        sized = "BINARY" in name
        implied = 1 if sized and dialect != "sqlite" else None
        return {"kind": Kind.BINARY, "length": None if "MAX" in args else first or implied}
    if dialect == "sqlite":  # the rules for type affinity
        if "INT" in name:
            return _integer(32)
        if any(w in name for w in ("CHAR", "CLOB", "TEXT")):
            return {"kind": Kind.STRING, "length": None}
        if any(w in name for w in ("REAL", "FLOA", "DOUB")):
            return {"kind": Kind.FLOAT}
        if name and "BLOB" not in name:
            return {"kind": Kind.DECIMAL, "precision": None, "scale": None}
    return {"kind": Kind.UNKNOWN}


def type_facts(text: str, dialect: str) -> dict[str, Any]:
    """Kind and limits of a type as a database writes it, such as "numeric(10,2)"."""
    if text.endswith("[]"):
        return array_facts(type_facts(text[:-2], dialect))
    match = re.fullmatch(r"([^(]+?)\s*(?:\(([^)]*)\))?(\s+with(?:out)? time zone)?", text.strip())
    if not match:
        return {"kind": Kind.UNKNOWN}
    name, size, zone = match.groups()
    words = (name + (zone or "")).upper().split()
    return _type_facts(words, [a.strip() for a in (size or "").split(",") if a], dialect)


# -- reading ---------------------------------------------------------------------

_COLUMN_WORDS = {
    "CONSTRAINT", "NOT", "NULL", "DEFAULT", "PRIMARY", "UNIQUE", "CHECK", "REFERENCES", "GENERATED",
    "AS", "COLLATE", "AUTO_INCREMENT", "AUTOINCREMENT", "IDENTITY", "COMMENT", "ON", "CHARSET",
    "STORAGE", "KEY", "INVISIBLE", "VISIBLE", "ROWGUIDCOL", "SPARSE", "FIRST", "AFTER",
    "DEFERRABLE", "INITIALLY", "COMPRESSION", "CLUSTERED", "NONCLUSTERED", "PERSISTED", "VIRTUAL",
    "STORED", "ENFORCED", "ASCII", "UNICODE", "USING", "MASKED", "ENCRYPTED", "MATCH",
}  # fmt: skip


_ALTERATIONS = (
    "DROP", "ALTER", "MODIFY", "CHANGE", "RENAME", "ENABLE", "DISABLE", "OWNER", "SET", "CHECK",
    "NOCHECK", "ENGINE", "AUTO_INCREMENT", "VALIDATE", "ATTACH", "DETACH", "FORCE", "CLUSTER",
    "REPLICA", "INHERIT", "NO", "RESET", "COMMENT", "CONVERT", "ORDER", "SWITCH", "REBUILD",
)  # fmt: skip


class _NotUnderstood(Exception):
    """A statement about a table that this reader cannot follow."""


@dataclass
class _Reference:
    columns: list[str]
    table: str
    ref_columns: list[str]
    name: str | None = None
    schema: str | None = None
    deferrable: bool = False


@dataclass
class _Draft:
    """A table while its statements are read."""

    name: str
    schema: str | None
    columns: dict[str, Column] = field(default_factory=dict)
    primary: list[str] = field(default_factory=list)
    unique: list[UniqueKey] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)
    references: list[_Reference] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    #: SQLite numbers the rows itself only for a column of this exact type.
    exact_integer: set[str] = field(default_factory=set)
    without_rowid: bool = False
    triggers: int = 0


@dataclass(frozen=True)
class _UserType:
    facts: dict[str, Any]
    name: str
    nullable: bool = True
    checks: tuple[Check, ...] = ()


class _Cursor:
    """The tokens of one statement, or of one part between brackets."""

    def __init__(self, tokens: list[Token], source: str) -> None:
        self.tokens = tokens
        self.source = source
        self.pos = 0

    def peek(self, offset: int = 0) -> Token:
        index = self.pos + offset
        return self.tokens[index] if index < len(self.tokens) else Token("end", "", 0, 0)

    @property
    def done(self) -> bool:
        return self.pos >= len(self.tokens)

    def next(self) -> Token:
        token = self.peek()
        self.pos += 1
        return token

    def accept(self, *words: str) -> bool:
        """Consume these keywords or symbols when they come next, all of them or none."""
        for offset, word in enumerate(words):
            token = self.peek(offset)
            if (token.upper or (token.text if token.kind == "symbol" else "")) != word:
                return False
        self.pos += len(words)
        return True

    def is_next(self, *words: str) -> bool:
        return self.peek().upper in words

    def identifier(self) -> str:
        token = self.next()
        if token.kind == "word" or token.kind == "name":
            return token.text
        if token.kind == "string":  # 'name' is accepted by SQLite and MySQL
            return token.text.strip("'")
        raise _NotUnderstood(f"expected a name near '{token.text}'")

    def group(self) -> _Cursor:
        """What stands between the brackets that start here."""
        if not self.accept("("):
            raise _NotUnderstood(f"expected '(' near '{self.peek().text}'")
        start, depth = self.pos, 1
        while depth:
            if self.done:
                raise _NotUnderstood("a bracket is not closed")
            token = self.next()
            if token.kind == "symbol":
                depth += {"(": 1, ")": -1}.get(token.text, 0)
        return _Cursor(self.tokens[start : self.pos - 1], self.source)

    def text(self) -> str:
        """The original text, for expressions that others interpret."""
        if not self.tokens:
            return ""
        return self.source[self.tokens[0].start : self.tokens[-1].end]

    def split(self) -> list[_Cursor]:
        """The parts between commas, outside of inner brackets."""
        parts: list[list[Token]] = [[]]
        depth = 0
        for token in self.tokens[self.pos :]:
            if token.kind == "symbol":
                depth += {"(": 1, "[": 1, ")": -1, "]": -1}.get(token.text, 0)
                if token.text == "," and depth == 0:
                    parts.append([])
                    continue
            parts[-1].append(token)
        return [_Cursor(p, self.source) for p in parts if p]


def _key(name: str) -> str:
    return name.lower()


class _Reader:
    def __init__(self, text: str, dialect: str) -> None:
        self.dialect = dialect
        self.mysql = dialect in {"mysql", "mariadb"}
        self.text = _prepare(text, dialect)
        self.tables: dict[tuple[str | None, str], _Draft] = {}
        self.types: dict[str, _UserType] = {}
        self.notes: list[str] = []

    def read(self) -> None:
        for tokens in _statements(self.text, self.dialect):
            cursor = _Cursor(tokens, self.text)
            verb = cursor.next().upper
            try:
                {"CREATE": self.create, "ALTER": self.alter, "DROP": self.drop}[verb](cursor)
            except _NotUnderstood as exc:
                line = self.text.count("\n", 0, tokens[0].start) + 1
                raise ConfigError(
                    f"Line {line} of the schema file could not be read: {exc}.",
                    suggestion="Check the dialect. If it is right, remove or simplify this "
                    "statement, or report it with the statement as an example.",
                ) from None

    # -- names ---------------------------------------------------------------
    def fold(self, token_text: str, kind: str) -> str:
        """PostgreSQL turns names without quotes into lower case."""
        return token_text.lower() if self.dialect == "postgresql" and kind == "word" else token_text

    def name(self, cursor: _Cursor) -> str:
        kind = cursor.peek().kind
        return self.fold(cursor.identifier(), kind)

    def qualified(self, cursor: _Cursor) -> tuple[str | None, str]:
        parts = [self.name(cursor)]
        while cursor.accept("."):
            parts.append("" if cursor.peek().text == "." else self.name(cursor))
        schema = parts[-2] if len(parts) > 1 else None
        if schema is not None and schema.lower() == _DEFAULT_SCHEMA.get(self.dialect):
            schema = schema.lower()
        return schema or None, parts[-1]

    def find(self, schema: str | None, name: str) -> _Draft | None:
        found = self.tables.get((schema, _key(name)))
        if found is None and (schema is None or schema == _DEFAULT_SCHEMA.get(self.dialect)):
            other = None if schema else _DEFAULT_SCHEMA.get(self.dialect)
            found = self.tables.get((other, _key(name)))
        return found

    def names(self, cursor: _Cursor) -> list[str]:
        """Names in brackets, without the direction, length or collation of each one."""
        return [self.name(part) for part in cursor.group().split()]

    # -- statements ----------------------------------------------------------
    def create(self, cursor: _Cursor) -> None:
        unique = temporary = False
        while not cursor.done:
            word = cursor.next().upper
            if word in {"TEMP", "TEMPORARY"}:
                temporary = True
            elif word == "UNIQUE":
                unique = True
            elif word == "VIRTUAL":
                if cursor.accept("TABLE"):
                    self.if_not_exists(cursor)
                    self.notes.append(f"virtual table {self.qualified(cursor)[1]} was left out.")
                return
            elif word == "TABLE":
                if not temporary:
                    self.create_table(cursor)
                return
            elif word == "INDEX":
                if unique:
                    self.create_index(cursor)
                return
            elif word == "TYPE":
                self.create_type(cursor)
                return
            elif word == "DOMAIN":
                self.create_domain(cursor)
                return
            elif word == "TRIGGER":
                self.create_trigger(cursor)
                return
            elif word in {"VIEW", "SEQUENCE", "FUNCTION", "PROCEDURE", "PROC", "SCHEMA"}:
                return

    def if_not_exists(self, cursor: _Cursor) -> bool:
        return cursor.accept("IF", "NOT", "EXISTS") or cursor.accept("IF", "EXISTS")

    def create_table(self, cursor: _Cursor) -> None:
        optional = self.if_not_exists(cursor)
        schema, name = self.qualified(cursor)
        if self.dialect == "mssql" and name.startswith("#"):
            return
        if cursor.accept("PARTITION", "OF"):
            self.notes.append(f"{name} is a partition; rows go through its parent table.")
            return
        if cursor.peek().text != "(" or cursor.peek(1).upper in {"LIKE", "SELECT"}:
            self.notes.append(
                f"{name} was left out: it copies another table, so its columns are not known here."
            )
            return
        if self.find(schema, name):
            if optional:
                return
            raise _NotUnderstood(f"table {name} is created twice")
        draft = _Draft(name, schema)
        for part in cursor.group().split():
            self.table_part(draft, part)
        while not cursor.done:
            if cursor.accept("WITHOUT", "ROWID"):
                draft.without_rowid = True
            elif cursor.accept("INHERITS"):
                raise _NotUnderstood(f"table {name} inherits columns, which is not supported")
            elif cursor.is_next("AS", "SELECT"):
                draft.notes.append(
                    "columns that come from the query behind this table are not known."
                )
                break
            else:
                cursor.next()
        self.tables[schema, _key(name)] = draft

    def table_part(self, draft: _Draft, part: _Cursor) -> None:
        if not self.constraint(draft, part):
            self.column(draft, part)

    def constraint(self, draft: _Draft, part: _Cursor) -> bool:
        """A constraint of the table. False when this part defines a column."""
        start = part.pos
        name = None
        if part.accept("CONSTRAINT"):
            name = (
                None if part.is_next("PRIMARY", "UNIQUE", "CHECK", "FOREIGN") else self.name(part)
            )
        if part.is_next("PERIOD", "EXCLUDE") and part.peek(1).upper in {"FOR", "USING"}:
            if part.is_next("EXCLUDE"):
                draft.notes.append("1 exclusion constraint(s) are not taken into account.")
            return True
        if part.accept("PRIMARY", "KEY"):
            self.skip_to_columns(part)
            draft.primary = self.names(part)
            return True
        if part.is_next("UNIQUE") and (
            part.peek(1).text == "("
            or part.peek(1).upper in {"KEY", "INDEX", "CLUSTERED", "NONCLUSTERED", "NULLS"}
            or part.peek(2).text == "("
        ):
            part.next()
            self.skip_to_columns(part)
            self.unique_key(draft, part, name)
            return True
        if part.accept("CHECK"):
            self.check(draft, part, name)
            return True
        if part.accept("FOREIGN", "KEY"):
            self.skip_to_columns(part)
            columns = self.names(part)
            if not part.accept("REFERENCES"):
                raise _NotUnderstood("FOREIGN KEY without REFERENCES")
            self.reference(draft, part, columns, name)
            return True
        if self.mysql and part.is_next("KEY", "INDEX", "FULLTEXT", "SPATIAL"):
            after = part.peek(1)
            if (
                after.text == "("
                or part.peek(2).text == "("
                or after.upper in {"KEY", "INDEX"}
                or part.peek(2).upper == "USING"
            ):
                return True
        if self.dialect == "mssql" and part.is_next("INDEX"):
            return True
        if self.dialect == "mssql" and part.accept("DEFAULT"):  # DEFAULT (0) FOR [column]
            self.default(part, False)
            if part.accept("FOR"):
                key = _key(self.name(part))
                if key in draft.columns:
                    draft.columns[key] = replace(draft.columns[key], has_default=True)
            return True
        if name is not None:
            raise _NotUnderstood(f"constraint {name} is of an unknown kind")
        part.pos = start
        return False

    def skip_to_columns(self, part: _Cursor) -> None:
        while not part.done and part.peek().text != "(":
            part.next()

    def unique_key(self, draft: _Draft, part: _Cursor, name: str | None) -> None:
        columns = []
        for item in part.group().split():
            if item.peek().text == "(" or (
                item.peek(1).text == "(" and item.peek(2).kind != "number"
            ):
                draft.notes.append(
                    f"unique index {name} uses an expression and is not enforced "
                    "during generation; the database will reject duplicates."
                )
                return
            columns.append(self.name(item))
        while not part.done:
            if part.accept("WHERE"):
                draft.notes.append(
                    f"partial unique index {name} is treated as unique for all rows."
                )
                break
            part.next()
        draft.unique.append(UniqueKey(tuple(columns), name))

    def check(self, draft: _Draft, part: _Cursor, name: str | None) -> None:
        part.accept("NOT", "FOR", "REPLICATION")
        text = part.group().text()
        if part.accept("NOT", "ENFORCED"):
            return
        draft.checks.append(Check(text, name))

    def reference(self, draft: _Draft, part: _Cursor, columns: list[str], name: str | None) -> None:
        schema, table = self.qualified(part)
        ref_columns = self.names(part) if part.peek().text == "(" else []
        found = _Reference(columns, table, ref_columns, name, schema)
        draft.references.append(found)
        while not part.done:
            if part.accept("ON", "DELETE") or part.accept("ON", "UPDATE"):
                if not (part.accept("SET") or part.accept("NO")):
                    part.next()
                else:
                    part.next()
            elif part.accept("MATCH"):
                part.next()
            elif part.accept("NOT", "DEFERRABLE"):
                found.deferrable = False
            elif part.accept("DEFERRABLE"):
                found.deferrable = True
            elif part.accept("INITIALLY"):
                found.deferrable = found.deferrable or part.is_next("DEFERRED")
                part.next()
            else:
                break

    # -- columns -------------------------------------------------------------
    def read_type(self, part: _Cursor) -> tuple[list[str], list[str], str, str]:
        """Words, arguments and the text of a type, and the name of a type of the user."""
        first = part.pos
        words: list[str] = []
        args: list[str] = []
        plain = ""
        array = False
        while not part.done:
            token = part.peek()
            follows = token.upper
            if token.kind == "symbol":
                if token.text == "(" and words and not args:
                    inner = part.group()
                    args = [
                        _string_value(t, self.dialect) if t.kind == "string" else t.text.upper()
                        for t in inner.tokens
                        if t.text != ","
                    ]
                    continue
                if token.text == "." and words:  # a schema in front of the name
                    words = []
                    part.next()
                    continue
                if token.text in {"[", "]"} and words:
                    array = True
                    part.next()
                    continue
                break
            if token.kind == "number" and array:
                part.next()
                continue
            if token.kind not in {"word", "name"}:
                break
            timed = follows in {"WITH", "WITHOUT"} and part.peek(1).upper in {"TIME", "LOCAL"}
            if words and (
                follows in _COLUMN_WORDS
                or (follows in {"WITH", "WITHOUT"} and not timed)
                or (follows == "CHARACTER" and part.peek(1).upper == "SET")
            ):
                break
            if not words and follows in _COLUMN_WORDS:
                break
            if token.kind == "name" and words:
                break
            plain = self.fold(token.text, token.kind)
            words.append(token.text.upper())
            part.next()
        text = (
            self.text[part.tokens[first].start : part.tokens[part.pos - 1].end]
            if part.pos > first
            else ""
        )
        if words[-1:] == ["ARRAY"]:  # the long form: integer ARRAY[4]
            words.pop()
            array = True
        if array:
            words.append("[]")
        return words, args, text, plain

    def column(self, draft: _Draft, part: _Cursor) -> None:
        name = self.name(part)
        words, args, type_text, plain = self.read_type(part)
        nullable, auto, default, generated = True, False, False, False
        facts: dict[str, Any]
        user = self.types.get(_key(plain)) if len(words) == 1 else None
        listed = self.types.get(_key(plain)) if len(words) == 2 and words[1] == "[]" else None
        if listed:
            # The rules of a domain also hold for each element, but are not read here.
            facts = array_facts(listed.facts) if not listed.checks else {"kind": Kind.UNKNOWN}
        elif user:
            facts, nullable, type_text = user.facts, user.nullable, user.name
            for item in user.checks:
                text = re.sub(r"\bVALUE\b", f'"{name}"', item.sql, flags=re.I)
                draft.checks.append(Check(text, item.name))
        elif self.mysql and words and words[0] in {"ENUM", "SET"}:
            facts = {"kind": Kind.ENUM, "enum_values": tuple(args)}
        else:
            facts = dict(_type_facts(words, args, self.dialect))
        generated = bool(facts.get("generated"))
        if words and words[0] in _SERIAL and (self.dialect == "postgresql" or self.mysql):
            auto, nullable = True, False
            if self.mysql:
                draft.unique.append(UniqueKey((name,), name))
        if words == ["INTEGER"]:
            draft.exact_integer.add(_key(name))

        label = None
        order = [k for k in draft.columns if k != _key(name)]
        place = len(order)
        while not part.done:
            if part.accept("CONSTRAINT"):
                label = self.name(part)
                continue
            if self.mysql and part.accept("FIRST"):
                place = 0
                continue
            if self.mysql and part.accept("AFTER"):
                before = _key(self.name(part))
                place = order.index(before) + 1 if before in order else place
                continue
            if part.accept("NOT", "NULL"):
                nullable = False
            elif part.accept("NULL"):
                nullable = True
            elif part.accept("DEFAULT"):
                auto, default = self.default(part, auto)
            elif part.accept("PRIMARY", "KEY") or (self.mysql and part.accept("KEY")):
                draft.primary = [name]
            elif part.accept("UNIQUE"):
                part.accept("KEY")
                draft.unique.append(UniqueKey((name,), label))
            elif part.accept("CHECK"):
                self.check(draft, part, label)
            elif part.accept("REFERENCES"):
                self.reference(draft, part, [name], label)
                if self.dialect == "mysql":
                    draft.notes.append(
                        f"MySQL before version 9 ignores REFERENCES next to a column ({name}); "
                        "use FOREIGN KEY to have it enforced."
                    )
            elif part.accept("AUTO_INCREMENT"):
                auto = True
            elif self.dialect == "mssql" and part.accept("IDENTITY"):
                auto, nullable = True, False
                if part.peek().text == "(":
                    part.group()
            elif part.accept("GENERATED"):
                if not part.accept("ALWAYS"):
                    part.accept("BY", "DEFAULT")
                    part.accept("ON", "NULL")
                part.accept("AS")
                if part.accept("IDENTITY"):
                    auto, nullable = True, False
                    if part.peek().text == "(":
                        part.group()
                elif part.peek().text == "(":
                    part.group()
                    generated = True
                else:  # GENERATED ALWAYS AS ROW START, of a temporal table
                    generated = True
            elif part.accept("AS"):
                part.group()
                generated = True
            else:  # collation, comment, storage: nothing that generated rows depend on
                part.next()
                if part.peek(-1).upper == "ON" and part.is_next("UPDATE"):
                    part.next()
                    part.next()
                if part.peek().text == "(":
                    part.group()
                continue
            label = None
        facts.pop("generated", None) if not user else None
        draft.columns[_key(name)] = Column(
            name=name,
            type_name=type_text,
            nullable=nullable,
            has_default=default and not auto,
            auto=auto,
            generated=generated,
            **facts,
        )
        if place < len(order):
            order.insert(place, _key(name))
            draft.columns = {k: draft.columns[k] for k in order}

    def default(self, part: _Cursor, auto: bool) -> tuple[bool, bool]:
        """Whether a sequence fills the column, and whether it has another default."""
        start = part.pos
        if part.peek().text == "(":
            part.group()
        else:
            if part.peek().text in {"-", "+"}:
                part.next()
            part.next()
            if part.peek().text == "(":
                part.group()
        while True:  # casts and operators, such as '{}'::text[] or now() + interval '1 day'
            if part.accept("::"):
                self.read_type(part)
            elif part.accept("AT", "TIME", "ZONE"):
                part.next()
            elif part.accept("."):
                part.next()
                if part.peek().text == "(":
                    part.group()
            elif part.peek().kind == "symbol" and part.peek().text in "+-*/|":
                part.next()
                part.next()
                if part.peek(-1).upper == "INTERVAL" and part.peek().kind == "string":
                    part.next()
                if part.peek().text == "(":
                    part.group()
            else:
                break
        value = part.tokens[start : part.pos]
        if any(t.upper == "NEXTVAL" for t in value):
            return True, False
        words = [t.upper for t in value if t.text not in "()"]
        empty = words[:1] == ["NULL"] and self.dialect not in {"sqlite", "mssql"}
        return auto, not empty

    # -- other statements ----------------------------------------------------
    def create_index(self, cursor: _Cursor) -> None:
        while not cursor.done and not cursor.is_next("ON"):
            if cursor.is_next(
                "CONCURRENTLY", "CLUSTERED", "NONCLUSTERED", "INDEX", "IF", "NOT", "EXISTS"
            ):
                cursor.next()
                continue
            _, name = self.qualified(cursor)
            while not cursor.done and not cursor.is_next("ON"):
                cursor.next()
            break
        else:
            name = "without a name"
        cursor.accept("ON")
        cursor.accept("ONLY")
        draft = self.find(*self.qualified(cursor))
        if draft is None:
            return
        self.skip_to_columns(cursor)
        self.unique_key(draft, cursor, name)

    def create_type(self, cursor: _Cursor) -> None:
        _, name = self.qualified(cursor)
        if cursor.accept("AS", "ENUM"):
            values = tuple(
                _string_value(t, self.dialect) for t in cursor.group().tokens if t.kind == "string"
            )
            self.types[_key(name)] = _UserType({"kind": Kind.ENUM, "enum_values": values}, name)
        elif cursor.accept("FROM"):  # an alias in SQL Server
            words, args, _, _ = self.read_type(cursor)
            nullable = not cursor.accept("NOT", "NULL")
            self.types[_key(name)] = _UserType(
                _type_facts(words, args, self.dialect), name, nullable
            )

    def create_domain(self, cursor: _Cursor) -> None:
        _, name = self.qualified(cursor)
        cursor.accept("AS")
        words, args, _, plain = self.read_type(cursor)
        base = self.types.get(_key(plain)) if len(words) == 1 else None
        facts = base.facts if base else _type_facts(words, args, self.dialect)
        nullable, checks = True, list(base.checks) if base else []
        label = None
        while not cursor.done:
            if cursor.accept("CONSTRAINT"):
                label = self.name(cursor)
            elif cursor.accept("NOT", "NULL"):
                nullable = False
            elif cursor.accept("CHECK"):
                checks.append(Check(cursor.group().text(), label))
            else:
                cursor.next()
        self.types[_key(name)] = _UserType(facts, name, nullable, tuple(checks))

    def create_trigger(self, cursor: _Cursor) -> None:
        while not cursor.done:
            if cursor.accept("ON"):
                draft = self.find(*self.qualified(cursor))
                if draft:
                    draft.triggers += 1
                return
            cursor.next()

    def drop(self, cursor: _Cursor) -> None:
        if not cursor.accept("TABLE"):
            return
        self.if_not_exists(cursor)
        for part in cursor.split():
            draft = self.find(*self.qualified(part))
            if draft:
                del self.tables[draft.schema, _key(draft.name)]

    def alter(self, cursor: _Cursor) -> None:
        if cursor.accept("TYPE"):
            _, name = self.qualified(cursor)
            known = self.types.get(_key(name))
            if known and cursor.accept("ADD", "VALUE"):
                cursor.accept("IF", "NOT", "EXISTS")
                value = _string_value(cursor.next(), self.dialect)
                facts = {**known.facts, "enum_values": (*known.facts["enum_values"], value)}
                self.types[_key(name)] = replace(known, facts=facts)
                for draft in self.tables.values():
                    for key, column in draft.columns.items():
                        if column.type_name == known.name and column.kind is Kind.ENUM:
                            draft.columns[key] = replace(column, enum_values=facts["enum_values"])
            return
        if not cursor.accept("TABLE"):
            return
        self.if_not_exists(cursor)
        cursor.accept("ONLY")
        found = self.find(*self.qualified(cursor))
        if found is None:
            return
        draft = found
        cursor.accept("*")
        for with_, state in ("WITH", "CHECK"), ("WITH", "NOCHECK"):
            cursor.accept(with_, state)
        adding = False
        for part in cursor.split():
            if part.accept("ADD"):
                adding = True
            elif part.is_next(*_ALTERATIONS) and not (adding and part.peek(1).text == "("):
                self.alter_part(draft, part)
                continue
            elif not adding:
                continue
            self.add_part(draft, part)

    def add_part(self, draft: _Draft, part: _Cursor) -> None:
        if part.accept("COLUMN") or not self.constraint(draft, part):
            self.if_not_exists(part)
            if self.constraint(draft, part):
                return
            if part.is_next("PARTITION", "VALUE"):
                return
            if part.peek().text == "(":  # MySQL: ADD (a INT, b INT)
                for inner in part.group().split():
                    self.table_part(draft, inner)
                return
            self.column(draft, part)

    def alter_part(self, draft: _Draft, part: _Cursor) -> None:
        if part.accept("DROP"):
            self.drop_part(draft, part)
        elif part.accept("RENAME"):
            self.rename(draft, part)
        elif part.accept("MODIFY") or part.accept("CHANGE"):
            changing = part.peek(-1).upper == "CHANGE"
            part.accept("COLUMN")
            old = self.name(part) if changing else part.peek().text
            if changing and _key(old) != _key(part.peek().text):
                self.rename_column(draft, old, part.peek().text)
            self.replace_column(draft, part)
        elif part.accept("ALTER"):
            part.accept("COLUMN")
            if self.dialect == "mssql":
                self.replace_column(draft, part)
            else:
                self.alter_column(draft, part)
        elif part.accept("ENABLE", "ROW", "LEVEL", "SECURITY"):
            draft.notes.append("row-level security is enabled and may reject inserts.")

    def replace_column(self, draft: _Draft, part: _Cursor) -> None:
        """MODIFY and ALTER COLUMN repeat the definition, but not keys and constraints."""
        key = _key(part.peek().text)
        before, order = draft.columns.get(key), list(draft.columns)
        self.column(draft, part)
        if before and self.dialect == "mssql":  # identity and default stay
            now = draft.columns[key]
            draft.columns[key] = replace(now, auto=before.auto, has_default=before.has_default)
        if not any(token.upper in {"FIRST", "AFTER"} for token in part.tokens):
            draft.columns = {k: draft.columns[k] for k in [*order, key] if k in draft.columns}

    def alter_column(self, draft: _Draft, part: _Cursor) -> None:
        key = _key(self.name(part))
        column = draft.columns.get(key)
        if column is None:
            return
        if part.accept("SET", "NOT", "NULL"):
            column = replace(column, nullable=False)
        elif part.accept("DROP", "NOT", "NULL"):
            column = replace(column, nullable=True)
        elif part.accept("SET", "DEFAULT"):
            auto, default = self.default(part, False)
            column = replace(column, auto=auto, has_default=default)
        elif part.accept("DROP", "DEFAULT"):
            column = replace(column, auto=False, has_default=False)
        elif part.accept("DROP", "IDENTITY"):
            column = replace(column, auto=False)
        elif part.accept("ADD", "GENERATED"):
            column = replace(column, auto=True, has_default=False, nullable=False)
        elif part.accept("TYPE") or part.accept("SET", "DATA", "TYPE"):
            words, args, text, plain = self.read_type(part)
            user = self.types.get(_key(plain)) if len(words) == 1 else None
            facts = user.facts if user else _type_facts(words, args, self.dialect)
            column = Column(
                name=column.name,
                type_name=user.name if user else text,
                nullable=column.nullable,
                has_default=column.has_default,
                auto=column.auto,
                **facts,
            )
        draft.columns[key] = column

    def drop_part(self, draft: _Draft, part: _Cursor) -> None:
        if part.accept("PRIMARY", "KEY"):
            draft.primary = []
            return
        named = part.accept("CONSTRAINT") or part.accept("FOREIGN", "KEY") or part.accept("INDEX")
        named = named or part.accept("KEY") or part.accept("CHECK")
        part.accept("COLUMN")
        self.if_not_exists(part)
        if part.done or part.is_next("PARTITION"):
            return
        name = _key(self.name(part))
        if named:
            draft.unique = [k for k in draft.unique if _key(k.name or "") != name]
            draft.checks = [c for c in draft.checks if _key(c.name or "") != name]
            draft.references = [r for r in draft.references if _key(r.name or "") != name]
            return
        draft.columns.pop(name, None)
        draft.unique = [k for k in draft.unique if name not in map(_key, k.columns)]
        draft.references = [r for r in draft.references if name not in map(_key, r.columns)]

    def rename(self, draft: _Draft, part: _Cursor) -> None:
        if part.accept("TO") or part.accept("AS"):
            _, new = self.qualified(part)
            del self.tables[draft.schema, _key(draft.name)]
            for other in [*self.tables.values(), draft]:
                for link in other.references:
                    if _key(link.table) == _key(draft.name):
                        link.table = new
            draft.name = new
            self.tables[draft.schema, _key(new)] = draft
        elif not part.is_next("CONSTRAINT", "INDEX", "KEY"):
            part.accept("COLUMN")
            old = self.name(part)
            if part.accept("TO"):
                self.rename_column(draft, old, self.name(part))

    def rename_column(self, draft: _Draft, old: str, new: str) -> None:
        def changed(names: Any) -> list[str]:
            return [new if _key(n) == _key(old) else n for n in names]

        draft.columns = {
            (_key(new) if k == _key(old) else k): replace(c, name=new) if k == _key(old) else c
            for k, c in draft.columns.items()
        }
        draft.primary = changed(draft.primary)
        draft.unique = [replace(k, columns=tuple(changed(k.columns))) for k in draft.unique]
        for other in self.tables.values():
            for link in other.references:
                if other is draft:
                    link.columns = changed(link.columns)
                if _key(link.table) == _key(draft.name):
                    link.ref_columns = changed(link.ref_columns)
        if any(re.search(rf"\b{re.escape(old)}\b", c.sql, re.I) for c in draft.checks):
            draft.notes.append(f"a CHECK constraint still uses the old name of {new}.")

    # -- result --------------------------------------------------------------
    def finish(self, wanted: str | None) -> DatabaseSchema:
        default = _DEFAULT_SCHEMA.get(self.dialect)
        names = {d.schema for d in self.tables.values()}
        if wanted is None:
            effective = {n or default for n in names}
            if len(effective) > 1:
                if default in effective:
                    wanted = default
                else:
                    found = ", ".join(sorted(str(n) for n in effective if n))
                    raise ConfigError(
                        f"The file has tables in several schemas: {found}.",
                        suggestion="Choose one with --schema.",
                    )
            else:
                wanted = next(iter(effective), None)
        elif not any(wanted.lower() == (n or default or wanted).lower() for n in names):
            raise ConfigError(f"The file has no tables in the schema '{wanted}'.")
        own = [
            d
            for d in self.tables.values()
            if (d.schema or default or wanted or "").lower() == (wanted or "").lower()
        ]
        left = len(self.tables) - len(own)
        if left:
            self.notes.append(
                f"{left} table(s) in other schemas were left out; choose with --schema."
            )
        by_name = {_key(d.name): d for d in own}
        tables = {d.name: self.table(d, by_name, wanted) for d in sorted(own, key=lambda d: d.name)}
        # Write the schema into exported SQL only when the file names it as well.
        shown = wanted if any(d.schema for d in own) else None
        return DatabaseSchema(self.dialect, tables, name=shown, notes=tuple(self.notes))

    def table(self, draft: _Draft, others: dict[str, _Draft], wanted: str | None) -> Table:
        def real(names: list[str] | tuple[str, ...], owner: _Draft) -> tuple[str, ...]:
            result = []
            for name in names:
                column = owner.columns.get(_key(name))
                if column is None:
                    raise ConfigError(
                        f"A constraint of {draft.name} uses the column {owner.name}.{name}, "
                        "which the schema file does not define."
                    )
                result.append(column.name)
            return tuple(result)

        primary = real(draft.primary, draft)
        notes = list(draft.notes)
        keys: list[ForeignKey] = []
        for link in draft.references:
            columns = real(link.columns, draft)
            foreign = (
                link.schema
                and link.schema.lower()
                != (draft.schema or _DEFAULT_SCHEMA.get(self.dialect) or wanted or "").lower()
            )
            target = None if foreign else others.get(_key(link.table))
            if target is None:
                shown = f"{link.schema}.{link.table}" if foreign else link.table
                notes.append(
                    f"({', '.join(columns)}) references {shown}; "
                    + (
                        "references to other schemas are not generated."
                        if foreign
                        else "the file does not define that table."
                    )
                )
                keys.append(
                    ForeignKey(
                        columns,
                        shown,
                        tuple(link.ref_columns) or columns,
                        link.name,
                        link.schema if foreign else None,
                    )
                )
                continue
            keys.append(
                ForeignKey(
                    columns,
                    target.name,
                    real(link.ref_columns or target.primary, target),
                    link.name,
                    deferrable=link.deferrable or self.dialect == "sqlite",
                )
            )
        if any(len(k.columns) != len(k.ref_columns) for k in keys):
            raise ConfigError(
                f"A foreign key of {draft.name} does not match the key it references."
            )
        unique: dict[frozenset[str], UniqueKey] = {}
        for key in draft.unique:
            columns = real(key.columns, draft)
            unique.setdefault(frozenset(columns), UniqueKey(columns, key.name))
        if draft.triggers:
            notes.append(
                f"{draft.triggers} trigger(s) may change or reject rows; triggers are not analyzed."
            )
        rowid = (
            self.dialect == "sqlite"
            and len(primary) == 1
            and not draft.without_rowid
            and _key(primary[0]) in draft.exact_integer
        )
        columns_ = []
        for column in draft.columns.values():
            nullable = column.nullable and column.name not in primary
            auto = rowid and column.name == primary[0] if self.dialect == "sqlite" else column.auto
            columns_.append(replace(column, nullable=nullable, auto=auto))
        return Table(
            draft.name,
            tuple(columns_),
            primary,
            tuple(keys),
            tuple(unique.values()),
            tuple(draft.checks),
            tuple(dict.fromkeys(notes)),
        )


# -- entry points ----------------------------------------------------------------

_MARKERS = {
    "postgresql": r"\b(?:big|small)?serial\b|\bjsonb\b|\btimestamptz\b|\bbytea\b|::|\bcitext\b"
    r"|\bcharacter varying\b|\bas\s+enum\b|\bowner\s+to\b|\bpg_catalog\b|\bas\s+identity\b"
    r"|\btext\s*\[\s*\]|\bcreate\s+domain\b",
    "mysql": r"\bauto_increment\b|\bengine\s*=|\bunsigned\b|(?<!\bas )\benum\s*\(|\bmediumint\b"
    r"|\b(?:medium|long|tiny)(?:text|blob)\b",
    "mssql": r"\bidentity\s*\(\s*\d|\bnvarchar\b|\buniqueidentifier\b|\bdatetime(?:2|offset)\b"
    r"|^\s*go\s*$|\[dbo\]|\bnonclustered\b",
    "sqlite": r"\bautoincrement\b|\bwithout\s+rowid\b|^\s*pragma\b",
}


def detect_dialect(text: str) -> str | None:
    """The dialect, when only one of them uses what stands in the text. Never a guess."""
    dump = re.search(r"^-- (PostgreSQL database|MySQL|MariaDB) dump\b", text, re.M)
    if dump:  # the tools that write dumps say so at the top
        return {"P": "postgresql", "M": "mysql"}[dump[1][0]] if dump[1] != "MariaDB" else "mariadb"
    code = re.sub(r"--[^\n]*|/\*(?!!).*?\*/|'(?:[^'\\]|\\.|'')*'", " ", text, flags=re.S)
    found = [d for d, pattern in _MARKERS.items() if re.search(pattern, code, re.I | re.M)]
    return found[0] if len(found) == 1 else None


def decode(data: bytes) -> str:
    """The text of a script. SQL Server Management Studio saves UTF-16."""
    encoding = "utf-16" if data[:2] in {b"\xff\xfe", b"\xfe\xff"} else "utf-8-sig"
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError:
        raise ConfigError(
            "The schema file is not UTF-8 or UTF-16 text.",
            suggestion="Save it as UTF-8. A SQLite database is opened with --url sqlite:///FILE.",
        ) from None
    return text.replace("\r\n", "\n")


def read_schema(text: str, dialect: str | None = None, schema: str | None = None) -> DatabaseSchema:
    """Understand the tables that a script leaves behind when it is run from top to bottom."""
    chosen = dialect or detect_dialect(text)
    if chosen is None:
        raise ConfigError(
            "The type of database is not clear from this file.",
            suggestion=f"Name it with --dialect, one of: {', '.join(DIALECTS)}.",
        )
    if chosen not in DIALECTS:
        raise ConfigError(
            f"Unknown dialect '{chosen}'.", suggestion=f"Use one of: {', '.join(DIALECTS)}."
        )
    reader = _Reader(text, chosen)
    reader.read()
    return reader.finish(schema)


__all__ = ["DIALECTS", "decode", "detect_dialect", "read_schema"]
