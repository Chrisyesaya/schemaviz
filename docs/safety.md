# Safety

Only `apply` writes to a database. It inserts rows, and updates rows that it inserted itself when
they are part of a circular reference or a hierarchy. It never drops, truncates, alters or deletes,
and it never disables a constraint.

Before writing, all of these must hold:

1. **The target does not look like production.** The words `prod`, `prd`, `production`, `live` or
   `master` in the host, database, schema or user name block the run. So does a variable such as
   `APP_ENV`, `NODE_ENV` or `SCHEMAVIZ_ENV` that says production. There is no override. Export with
   `generate --format sql` if the guard is wrong about your database.
2. **A remote host is listed.** Anything other than your own machine must be in
   `safety.allowed_hosts` or `--allow-host`.
3. **You name the database.** Type its name at the prompt, or pass `--confirm NAME`. Without a
   terminal there is no prompt, so a CI job must pass the name.
4. **The plan has no errors**, and every table supports transactions.

The guard recognizes names. It cannot know that a database called `shop` is your live one, so set
`SCHEMAVIZ_ENV=production` on machines that can reach production, and prefer a database user
without write access there.

## If something fails

Everything happens in one transaction. An error, a lost connection or Ctrl+C rolls back the whole
run, including rows of earlier tables. The message names the table and repeats what the database
said. Sequence and identity counters do not roll back in most databases, so gaps in ids are normal.

A long transaction holds locks and grows the log. For very large datasets, generate files and use
the bulk loader of your database.

## Credentials

Passwords are removed from messages, and SQL parameters are hidden. A configuration file with a
password is rejected. URLs belong in environment variables; `--url` with a password is possible but
stays in your shell history.

## Network

SchemaViz connects to the database you name and to nothing else.
