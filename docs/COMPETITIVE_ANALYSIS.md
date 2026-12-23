# Competitive analysis

Research date: 2026-12-23. Versions and activity come from PyPI and GitHub on that day. "Tried" means
that the tool was installed in a separate environment and run on the schema below; everything else is
taken from its own documentation and not verified.

## Direct competitors

| | sqlseed 0.2.7 | DBSprout 0.2.0 | ddl2data 0.3.0 | Katcha 0.1.0 |
| --- | --- | --- | --- | --- |
| Last release | 2026-11-12 | 2026-06-04 | 2026-04-16 | 2025-12-11 |
| GitHub stars | 4 | 0 | 1 | 0 |
| License | AGPL-3.0-or-later | AGPL-3.0-or-later | Apache-2.0 | MIT (PyPI); no license file detected on GitHub |
| Databases (documented) | SQLite, PostgreSQL | SQLite, PostgreSQL, MySQL, SQL Server | via SQLAlchemy; DynamoDB | not evaluated |
| Schema files as input | no | DDL, DBML, Mermaid, PlantUML, Prisma | DDL | not evaluated |
| Output | database | SQL, CSV, JSON, JSONL | SQL, JSON, CSV, Parquet, database | not evaluated |
| Interfaces | Python, CLI, web, MCP | CLI, TUI, web | CLI, Python | not evaluated |
| AI | optional | optional | no | not evaluated |

## What happened when we tried them

Schema: seven SQLite tables with a self-reference, a composite foreign key, a junction table, a
nullable cycle, and CHECK constraints with a list and a range. 60 rows per table, seed 1.

| Tool | Result |
| --- | --- |
| sqlseed | All seven tables filled, no foreign key violations. Tables were filled one at a time, parents first, by hand. It warned that CHECK compliance is not guaranteed for ranges. Emails used real providers such as yandex.com and gmail.com, and products received names of people. |
| DBSprout | Order and cycle detected correctly. The junction table contained a duplicate primary key; the tool reported it itself, and that file failed to load. The self-reference and the cycle were left NULL in the rows we looked at. Emails used real providers. |
| ddl2data | Direct insert failed with a traceback: duplicate `users.email`. Emails used `example.test`. |
| Katcha | Not tried: one release and no license file on GitHub. |

One schema and one seed is a small sample. It shows where problems occur, not how good a tool is.

## Other tools

- **Snaplet Seed**: TypeScript; released under MIT when the company closed
  ([announcement](https://supabase.com/blog/snaplet-is-now-open-source)).
- **Neosync**: anonymization and synthetic data platform; reported as archived in 2025.
- **Synth**: Rust CLI that generates from a model it can infer from existing data.
- **SynthDB** (PostgreSQL only) and **Seedbase** (pytest plugin): close in purpose, found late and not
  evaluated.
- **FixtureForge**: AI-driven test data harness. Different approach; its name is taken.
- **Faker** produces values, not relationships. SchemaViz uses it for names.

## Strengths to respect

- sqlseed is active, documented well, and has a web workbench. It handled our schema.
- DBSprout accepts many schema formats and validates its own output honestly.
- ddl2data works without a database and supports Parquet and DynamoDB.

SchemaViz does not read schema files and does not write Parquet.

## Gaps

1. Unique combinations near or at the capacity of the parents.
2. References that share a column, as in multi-tenant schemas.
3. A guard against writing to production. We found none in the source of the three tools we tried.
4. Email addresses that could belong to real people.
5. A permissive license together with the relational features.
6. The same tests on every supported server.

## Not a selling point

Foreign key ordering, seeds, YAML rules, offline use, a CLI and a Python API all exist elsewhere.
SchemaViz has to do them well, but they do not set it apart.

## Name

Checked on 2026-12-23:

| Place | Result |
| --- | --- |
| PyPI `schemaviz` | not registered |
| npm `schemaviz` | not registered; a similar package `schema-viz` exists |
| GitHub `Chrisyesaya/schemaviz` | was free, now this repository |
| GitHub search | 19 repositories match "schemaviz" |

**There is a real risk of confusion.** Most matching projects draw database diagrams. The most
prominent, `shashank025/schemaviz`, has 10 stars. `gitstq/SchemaViz` uses the same spelling and
describes itself as a schema visualization engine for the same databases. "Viz" also suggests
visualization to new users. Trademarks and domains were not checked.

The owner knows this and decided on 2026-12-23 to keep the name SchemaViz. The README therefore says
early that this is a test data generator. If the name ever has to change, names that say "data" rather than "diagram" would be
clearer, for example *Relseed*, *Schemaseed* or *Rowsmith*. Their availability has not been checked.
