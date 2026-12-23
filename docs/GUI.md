# Graphical interface

```bash
schemaviz ui
```

This opens your browser. The interface uses the same engine, settings and safety rules as the command
line, needs no internet access, and stops when you press Ctrl+C in the terminal. Use `--port 8765` for
a fixed port, and `--no-browser` to only print the address.

## Connect

![The first page, with one field for an address and the example diagram](images/gui-welcome.png)

Paste a database URL or the path of a SQLite file, and press Enter. The relationship diagram opens
right away. *Try an example database* creates a small shop database in the settings folder.

The path of an [SQL script](schema-files.md) works as well. There is no database behind it, so you
can see the diagram and export files, but not insert or verify.

*Add a connection step by step* opens a form instead. It can also read the URL from an environment
variable, which you need for URLs with extra options. *Test connection* reports the server version and
suggests schemas. Passwords stay in memory until you stop SchemaViz; they are never written to disk.

## Diagram

![The diagram with one table selected](images/gui-diagram.png)

Parents stand to the left of the tables that reference them, and lines run between tables, never behind
them. Colors show the role of a table: referenced by others, connected in both directions, junction,
detail, or standalone.

- **Select a table** to highlight its relationships and see its columns. *Show only related tables* hides
  everything else, which helps most in a large schema. The links in the panel take you from table to table.
- **Find a table** by typing part of its name.
- **Columns shown** switches between all columns, only keys, and only names. Schemas with more than 40
  tables start with keys, and those with more than 12 get a small map to move around in.
- **Double-click** a table to open all its details.
- **Drag** tables to where you want them. Your browser remembers the positions; *Arrange* restores the
  automatic layout.
- **Save as** a PNG or SVG image, or as Mermaid text for a README.

A dashed line is an optional reference. The end at the child shows a crow's foot for "any number" and a
bar for "at most one", which is known only when a unique key covers the reference.

Keyboard: arrow keys move, `+` and `-` zoom, `0` fits everything, `Tab` goes through the tables, `Enter`
selects one, and `Escape` clears the selection.

## Schema

![Schema explorer](images/gui-schema.png)

Search finds tables, columns and types. The filter narrows the list to tables with references, CHECK
constraints or limitations.

## Generate

![Generation workspace](images/gui-generate.png)

1. Choose tables and row counts. *needed* marks a table that another one requires.
2. Select a table and change how its columns are filled. *Because of* explains each choice.
3. Watch the preview of that table. It shows the first rows of the real dataset. *Plan* lists problems
   and fixes. Drag the border above the preview to give it more or less room.
   *Distribution* shows [how the values are spread](distribution.md), column by column.
4. *Export files*, or *Insert into database*, which asks you to type the name of the database.

The menu next to the seed holds the locale, the range of dates and the batch size.

Settings are kept in your browser for each connection. *Configuration* shows them as YAML for
`schemaviz.yaml`, and accepts YAML in return.

Closing the progress window does not stop a run. *Cancel* does, and then nothing is kept.

## Where things are stored

Connections without passwords, and the last 50 runs, are in `connections.json` and `activity.json`:
`%APPDATA%\schemaviz` on Windows, `~/Library/Application Support/schemaviz` on macOS, and
`~/.config/schemaviz` on Linux. Set `SCHEMAVIZ_HOME` to use another folder.

## Security

The server listens on `127.0.0.1` only. Each start creates a random token that is part of the printed
address, and requests without it are refused, as are requests from other websites. Do not share the
address. It is not meant to be reached from other machines or from outside a container.
