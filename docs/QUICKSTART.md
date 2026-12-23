# Quickstart

Five minutes from an empty database to verified test data. You need Python 3.10 or newer.

## 1. Install

> **Not on PyPI yet.** Until the upload is done, install the release from GitHub:
> `pip install https://github.com/Chrisyesaya/schemaviz/releases/download/v0.1.0/schemaviz-0.1.0-py3-none-any.whl`, or with a driver
> `pip install "schemaviz[postgres] @ https://github.com/Chrisyesaya/schemaviz/releases/download/v0.1.0/schemaviz-0.1.0-py3-none-any.whl"`.

```bash
pip install schemaviz
```

For a server database, add its driver, for example `pip install "schemaviz[postgres]"`. See
[installation](installation.md).

## 2. Get a database

Use your own development database, or create the [example shop](../examples/shop.sql) that comes with the
package:

```bash
python -c "import sqlite3, importlib.resources as r; sqlite3.connect('shop_dev.db').executescript((r.files('schemaviz') / 'gui/example.sql').read_text())"
```

```bash
export DATABASE_URL=sqlite:///shop_dev.db              # macOS, Linux
$env:DATABASE_URL = "sqlite:///shop_dev.db"            # Windows PowerShell
```

## 3. Choose an interface

**Browser**

```bash
schemaviz ui
```

Add the connection, open *Generate*, and insert. The [interface guide](GUI.md) shows each page.

**Terminal**

```bash
schemaviz inspect
schemaviz preview
schemaviz apply --confirm shop_dev.db
schemaviz verify
```

**Python**

```python
from schemaviz import SchemaViz

with SchemaViz.from_env("DATABASE_URL") as app:
    dataset = app.generate(tables={"users": 100, "orders": 500}, seed=12345)
    dataset.export("json", "./fixtures")
```

## Next

- Change how a column is filled: [configuration](configuration.md)
- Use it in a pipeline: [CI/CD](ci.md)
- Understand what protects your data: [safety](safety.md)
