# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/). Before 1.0, a minor version may change the data that a
seed produces; such changes are always listed here.

## [Unreleased]

## [0.2.0] - 2026-12-23

The same settings and seed still produce the same data as in 0.1.0.

### Added

- `schemaviz generators --json` lists parameters and required fields for scripts.
- Interface: the border between the column rules and the preview can be moved.
- Python 3.14 is listed as supported.

### Changed

- Interface: larger text in the diagram, and table names that stay readable from far away.
- Interface: the *Generate* page shows more columns and rows. The preview follows the open table, and
  locale, dates and batch size moved into one menu.
- Interface: on a phone, every page is in a bar at the bottom, and the diagram starts at a readable
  size.

### Fixed

- Interface: double-clicking a table in the diagram opens its details.
- Interface: long paths stay inside the connection form on small screens.
- Interface: closing the page during a request no longer prints a traceback in the terminal.

## [0.1.0] - 2026-12-23

First version.

### Added

- Read-only schema inspection for SQLite, PostgreSQL, MySQL, MariaDB and SQL Server, including
  native enums, JSON, time zones, domains, money and computed columns.
- Generation plans with dependency order, warnings and suggested fixes.
- Composite, shared, self-referencing and circular foreign keys, with uniform, even or skewed
  distribution over parents.
- Unique combinations without open-ended retries.
- A safe interpreter for common CHECK constraints.
- More than 50 value generators, custom generators, and rules in YAML.
- Export to JSON, CSV and SQL with a manifest and a validation report.
- Transactional bulk inserts with a production guard and confirmation by database name.
- Verification of every constraint in a live database.
- Command line interface, typed Python SDK, and a local graphical interface with a relationship
  diagram that can be saved as an image, a schema explorer and a generation workspace.
