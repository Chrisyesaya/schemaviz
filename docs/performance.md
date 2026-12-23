# Performance

Generation speed depends on the number of columns and constraints; insert speed on your server and
network. These numbers show the order of magnitude, not a promise. Reproduce them with
`python benchmarks/run.py`, which uses five tables with generated keys, a hierarchy, a junction table
and unique columns.

## SQLite, local file

Windows 11 laptop, Python 3.14.

| Rows | Generate | Generate, validate, write CSV | Generate, insert | Peak memory |
| ---: | ---: | ---: | ---: | ---: |
| 1,000 | under 0.1 s | 0.1 s | under 0.1 s | under 1 MB |
| 10,000 | 0.4 s | 0.3 s | 0.3 s | 1 MB |
| 100,000 | 1.5 s | 2.1 s | 3.2 s | 11 MB |

Peak memory is for generation. It grows with the number of keys, not with the size of the rows.

## Servers

20,000 rows, generated and inserted in one transaction, on shared GitHub runners with the database on
the same machine. Repeated runs differ by up to a factor of two.

| Server | Time |
| --- | ---: |
| MySQL 8.4 | 0.6 s |
| MariaDB 11.4 | 0.6 s |
| PostgreSQL 17 | 0.9 s |
| PostgreSQL 14 | 1.0 s |
| SQL Server 2022 | 3.5 s |

Rows are sent in bulk, so the number of round trips stays small on a remote server. On SQL Server most
of the time goes into compiling the large INSERT statements that its driver sends; bulk updates did not
make the total faster there. For millions of rows, export CSV and use the bulk loader of your database.

CI repeats this measurement for each server and shows it in the summary of the job.

## Interface

With a schema of 200 tables, the diagram and the workspace appeared in about one second on the same
laptop. Previews of more than 20,000 rows are loaded on request.
