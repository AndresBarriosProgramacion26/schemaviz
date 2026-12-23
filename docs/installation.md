# Installation

SchemaViz needs Python 3.10 or newer and is tested on 3.10 to 3.14. Your application does not need to use Python.

```bash
pip install schemaviz
```

Drivers are optional, so that you install only what you use:

| Database | Command | Driver |
| --- | --- | --- |
| SQLite | `pip install schemaviz` | part of Python |
| PostgreSQL | `pip install "schemaviz[postgres]"` | psycopg 3 |
| MySQL, MariaDB | `pip install "schemaviz[mysql]"` | PyMySQL |
| SQL Server | `pip install "schemaviz[mssql]"` | pymssql |

To install from a checkout instead, use `pip install .` in the root of the repository.

On a system that refuses to install packages globally, use a virtual environment, or
[pipx](https://pipx.pypa.io/): `pipx install schemaviz`.

Check the result with `schemaviz --version`, then follow the [quickstart](QUICKSTART.md).
