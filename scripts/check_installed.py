"""Use an installed SchemaViz the way a new user does, in an empty directory.

    python scripts/check_installed.py 0.1.0

Run it with the Python of the environment that SchemaViz was installed into. It uses the standard
library only, and refuses to test a source checkout, because that would hide packaging mistakes.
"""

from __future__ import annotations

import csv
import json
import os
import re
import sqlite3
import subprocess
import sys
import sysconfig
import tempfile
import urllib.request
from collections.abc import Iterator
from contextlib import closing, contextmanager
from importlib import resources
from importlib.metadata import version
from pathlib import Path

import schemaviz

COMMAND = Path(sysconfig.get_path("scripts")) / (
    "schemaviz.exe" if os.name == "nt" else "schemaviz"
)


def run(*args: str, database: Path) -> str:
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{database.name}", "PYTHONUTF8": "1"}
    done = subprocess.run(  # noqa: S603
        [str(COMMAND), *args],
        cwd=database.parent,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    if done.returncode:
        sys.exit(f"schemaviz {' '.join(args)} failed:\n{done.stdout}\n{done.stderr}")
    print("ok  schemaviz", *args)
    return done.stdout


def load(folder: Path, script: str) -> Path:
    database = folder / "shop_dev.db"
    with closing(sqlite3.connect(database)) as connection:
        connection.executescript(script)
    return database


def rows(database: Path, table: str) -> int:
    with closing(sqlite3.connect(database)) as connection:
        broken = connection.execute("PRAGMA foreign_key_check").fetchall()
        assert broken == [], broken
        count = connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608
    return int(count)


@contextmanager
def interface(folder: Path) -> Iterator[tuple[str, str]]:
    """Start `schemaviz ui` and yield its address and token."""
    process = subprocess.Popen(  # noqa: S603
        [str(COMMAND), "ui", "--no-browser"], cwd=folder, stdout=subprocess.PIPE, text=True
    )
    try:
        assert process.stdout
        line = process.stdout.readline()
        found = re.search(r"(http://127\.0\.0\.1:\d+)/#token=(\S+)", line)
        assert found, line
        yield found[1], found[2]
    finally:
        # The launcher on Windows starts a second process, which has to end as well.
        if os.name == "nt":
            subprocess.run(  # noqa: S603
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],  # noqa: S607
                capture_output=True,
            )
        else:
            process.terminate()
        process.wait(timeout=20)


def fetch(url: str, token: str | None = None) -> bytes:
    request = urllib.request.Request(url)  # noqa: S310
    if token:
        request.data = b"{}"
        request.add_header("Content-Type", "application/json")
        request.add_header("X-SchemaViz-Token", token)
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
        body: bytes = response.read()
    return body


def main(expected: str) -> None:
    location = Path(schemaviz.__file__).resolve()
    assert "site-packages" in location.parts, f"not an installed package: {location}"
    assert version("schemaviz") == schemaviz.__version__ == expected
    print(f"ok  schemaviz {expected} from {location.parent}, Python {sys.version.split()[0]}")

    script = (resources.files("schemaviz") / "gui" / "example.sql").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        folder = Path(name)
        database = load(folder, script)
        assert expected in run("--version", database=database)
        run("--help", database=database)
        run("inspect", database=database)
        run("init", database=database)
        run("plan", database=database)
        run("preview", database=database)
        for kind in ("csv", "json", "sql"):
            run("generate", "--format", kind, "--out", kind, database=database)
        assert rows(database, "users") == 0, "generate must not write to the database"

        with (folder / "csv" / "users.csv").open(encoding="utf-8", newline="") as file:
            assert len(list(csv.DictReader(file))) == 100
        users = json.loads((folder / "json" / "users.json").read_text(encoding="utf-8"))
        assert len(users) == 100
        # The exported script has to load into an empty copy of the schema.
        (folder / "copy").mkdir()
        copy = load(folder / "copy", script)
        for exported in sorted((folder / "sql").glob("*.sql")):
            with closing(sqlite3.connect(copy)) as connection:
                connection.executescript(exported.read_text(encoding="utf-8"))
        assert rows(copy, "orders") == 100
        print("ok  CSV, JSON and SQL files")

        # A script instead of a database, and what the generated values look like.
        (folder / "schema.sql").write_text(script, encoding="utf-8")
        source = ("--schema-file", "schema.sql", "--dialect", "sqlite")
        run("generate", *source, "--out", "offline", "--distribution", database=database)
        for name in ("users.json", "order_items.json"):
            assert (folder / "offline" / name).read_bytes() == (folder / "json" / name).read_bytes()
        manifest = json.loads((folder / "offline" / "manifest.json").read_text(encoding="utf-8"))
        shown = json.loads(run("distribution", *source, "--json", database=database))
        assert manifest["distribution"] == shown
        assert shown["tables"]["users"]["columns"]["status"]["observations"] == 100
        print("ok  schema file and distribution")

        run("apply", "--confirm", "shop_dev.db", database=database)
        run("verify", "--expect", "users=100", database=database)
        assert rows(database, "order_items") == 100
        print("ok  foreign keys in the database")

        with interface(folder) as (address, token):
            assert b"SchemaViz" in fetch(f"{address}/")
            page = fetch(f"{address}/").decode()
            for asset in re.findall(r'(?:src|href)="/?([\w.-]+\.(?:js|css|svg))"', page):
                assert fetch(f"{address}/{asset}")
            static = resources.files("schemaviz") / "gui" / "static"
            for item in static.iterdir():  # modules that the page loads later
                assert fetch(f"{address}/{item.name}") == item.read_bytes()
            schema = json.loads(fetch(f"{address}/api/example", token))
            assert "order_items" in json.dumps(schema)
        print("ok  graphical interface")


if __name__ == "__main__":
    main(sys.argv[1])
