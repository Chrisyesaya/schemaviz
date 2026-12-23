# Docker

The example starts PostgreSQL, creates a schema, and fills it. CI runs exactly these commands.

```bash
docker compose -f examples/docker/compose.yaml run --rm seed
docker compose -f examples/docker/compose.yaml run --rm seed verify
docker compose -f examples/docker/compose.yaml down --volumes    # deletes the example database
```

The files are in [examples/docker](../examples/docker). To use them in a project, replace
`schema.sql` with your migrations, and keep `--allow-host` with the name of your database service:
inside a container the database is a remote host, so SchemaViz asks you to confirm it.

To use the image with a database on your own machine:

```bash
docker build -f examples/docker/Dockerfile -t schemaviz .
docker run --rm -e DATABASE_URL=postgresql://postgres:password@host.docker.internal:5432/shop_dev schemaviz inspect
```

The graphical interface is not available in a container, because it listens only on the local machine.
