# Roadmap

## Done: 0.1.0 (MVP)

Core engine, five database adapters, CLI, Python SDK, local graphical interface, exports,
transactional bulk insert, verification.

## Done: 0.2.0

A more readable interface, also on phones, and `schemaviz generators --json`.

## Done: 0.3.0

Schema files as input, without a running database. PostgreSQL arrays and intervals. The distribution of
generated values in the terminal, the interface and the manifest.

## Next: 0.4

- Faster inserts on SQL Server, where the driver is the limit
- Several schemas in one run

## Later

- Oracle and CockroachDB
- Parquet export
- Optional AI-assisted rules, never required and never on by default

## Good first issues

- Add cities for another country in `core/pools.py`
- Recognize more column names in `core/infer.py`, for example `iban` or `timezone`
- Localized product names and categories
- Support `POSITION`, `ROUND` or `CONCAT` in CHECK constraints
