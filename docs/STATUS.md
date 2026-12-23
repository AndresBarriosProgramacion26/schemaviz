# Status

Updated 2026-12-23. Read this first when you resume work.

## State

[0.1.0](https://github.com/Chrisyesaya/schemaviz/releases/tag/v0.1.0) is released on GitHub. It is not on
PyPI yet: the upload was refused with `invalid-publisher`, because PyPI does not know this repository.

- Command line, Python SDK and graphical interface work and share one engine.
- CI covers Python 3.10 to 3.14 on Linux, 3.12 on Windows and macOS, real PostgreSQL 14 and 17,
  MySQL 8.4, MariaDB 11.4 and SQL Server 2022 servers, the interface in Chromium, the built wheel in a
  clean environment, and the Docker example.
- Evidence for each requirement is in the [PRD](PRD.md#requirements-and-evidence).

## Not verified

- The GitLab CI example has not been run.
- No upload to PyPI has succeeded yet. The release files themselves pass
  [check_installed.py](../scripts/check_installed.py) in a clean environment.
- The interface was tested in Chromium and Edge, not in Firefox or Safari.
- No user outside the project has tried it yet.

## Waiting for the owner

- Add the [pending publisher](releasing.md#pypi-setup-once) on PyPI. Then run the failed publish job again,
  and the *Verify PyPI package* workflow with version 0.1.0. After that, remove the "Not on PyPI yet" notes
  from the README, the quickstart and the installation guide.

## Next steps

See [ROADMAP.md](ROADMAP.md).
