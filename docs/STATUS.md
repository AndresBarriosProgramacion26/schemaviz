# Status

Updated 2026-12-23. Read this first when you resume work.

## State

0.1.0 is prepared for release on `main`. PyPI needs the one-time setup in
[releasing.md](releasing.md#pypi-setup-once) before the draft release is published.

- Command line, Python SDK and graphical interface work and share one engine.
- CI covers Python 3.10 to 3.14 on Linux, 3.12 on Windows and macOS, real PostgreSQL 14 and 17,
  MySQL 8.4, MariaDB 11.4 and SQL Server 2022 servers, the interface in Chromium, the built wheel in a
  clean environment, and the Docker example.
- Evidence for each requirement is in the [PRD](PRD.md#requirements-and-evidence).

## Not verified

- The GitLab CI example has not been run.
- The upload to PyPI has not run yet.
- The interface was tested in Chromium and Edge, not in Firefox or Safari.
- No user outside the project has tried it yet.

## Waiting for the owner

- Add the pending publisher on PyPI, then publish the draft release.

## Next steps

See [ROADMAP.md](ROADMAP.md).
