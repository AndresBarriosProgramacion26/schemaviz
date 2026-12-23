# Schema files

New in 0.3. SchemaViz can read your tables from an SQL script, so you can generate files without a
running database:

```bash
schemaviz generate --schema-file db/schema.sql --format csv
```

The script can be a file you wrote, all migrations joined into one, or a dump:

```bash
pg_dump --schema-only shop_dev > schema.sql
mysqldump --no-data shop_dev > schema.sql
sqlite3 shop_dev.db .schema > schema.sql
```

In SQL Server Management Studio, use *Generate Scripts*.

## The type of database

SQL differs between databases, and the same word can mean different things. When the script shows
which one it is for, SchemaViz uses that. Otherwise it asks instead of guessing:

```bash
schemaviz plan --schema-file schema.sql --dialect postgresql
```

The dialects are `sqlite`, `postgresql`, `mysql`, `mariadb` and `mssql`. In `schemaviz.yaml`:

```yaml
database:
  file: db/schema.sql
  dialect: postgresql
  url_env: DATABASE_URL    # still used by apply, verify and connect
```

In Python: `SchemaViz.from_file("db/schema.sql", dialect="postgresql")`. In the interface, enter the
path of the script instead of a database URL.

## What works

| Command | With a file |
| --- | --- |
| `inspect`, `init`, `plan`, `preview`, `generate` | yes |
| `connect`, `apply`, `verify` | no, they need a database |

To load the result, generate with `--format sql` and run `data.sql` on empty tables.

## How a script is read

The script is **never executed**. SchemaViz follows it from top to bottom, so later changes count:

- `CREATE TABLE` with keys, references, `CHECK`, defaults, identity and computed columns
- `ALTER TABLE` that adds, changes, renames or drops columns and constraints
- `CREATE UNIQUE INDEX`, `DROP TABLE`, and enumerations and domains of PostgreSQL

Views, functions, permissions and rows are passed over. These are left out with a note in `inspect`
and `plan`:

- tables made from another one (`LIKE`, `AS SELECT`), partitions, virtual tables
- tables in other schemas; choose one with `--schema`

Triggers are mentioned, but not analyzed. A table that inherits its columns stops with an error.

The tests run the same scripts on real servers of all five kinds, and compare every column, key and
constraint with what SchemaViz finds in the text.
