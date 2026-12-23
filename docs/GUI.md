# Graphical interface

```bash
schemaviz ui
```

This opens your browser. The interface uses the same engine, settings and safety rules as the command
line, needs no internet access, and stops when you press Ctrl+C in the terminal. Use `--port 8765` for
a fixed port, and `--no-browser` to only print the address.

## Connections

![Connection form](images/gui-connections.png)

Enter the details, or name an environment variable that holds the URL. *Test connection* reports the
server version and suggests schemas. Passwords stay in memory until you stop SchemaViz; they are never
written to disk.

## Schema and diagram

![Schema explorer](images/gui-schema.png)

Search finds tables, columns and types. The filter narrows the list to tables with references, CHECK
constraints or limitations.

![Relationship diagram](images/gui-diagram.png)

Select a table to follow its relationships, drag tables to arrange them, and double-click to open one.
A dashed line is an optional reference. The end at the child shows a crow's foot for "any number" and a
bar for "at most one", which is known only when a unique key covers the reference.

Keyboard: arrow keys move, `+` and `-` zoom, `0` fits everything, `Tab` goes through the tables, and
`Escape` clears the selection.

## Generate

![Generation workspace](images/gui-generate.png)

1. Choose tables and row counts. *needed* marks a table that another one requires.
2. Select a table and change how its columns are filled. *Because of* explains each choice.
3. Watch the preview. It shows the first rows of the real dataset. *Plan* lists problems and fixes.
4. *Export files*, or *Insert into database*, which asks you to type the name of the database.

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
