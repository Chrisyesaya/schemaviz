# Known limitations

SchemaViz reports what it cannot do in `inspect` and `plan`. This page is the full list.

**Constraints**

- CHECK expressions support comparisons, `AND`/`OR`/`NOT`, `IN`, `BETWEEN`, `LIKE`, `IS NULL`,
  arithmetic, casts and a few functions. Others, such as regular expressions, are reported and need
  a rule from you.
- Triggers, exclusion constraints and row-level security are detected (see the notes in `inspect`)
  but not analyzed.
- Unique indexes on expressions are reported and left to the database. Partial unique indexes are
  treated as if they covered all rows.
- When several unique keys overlap in one table, only the tightest is enumerated. The others use a
  bounded number of attempts and can fail close to their capacity.

**Relationships**

- One schema per run. References to other schemas stay NULL, or stop the plan when mandatory.
- Circular references need a nullable column. Mandatory cycles work only as described in the
  [database guide](DATABASE_SUPPORT.md).
- A mandatory self-reference to a database-generated key cannot be satisfied.

**Values**

- Arrays, intervals, geometry and other special types are not generated: they stay NULL or use their
  default, or need a `constant` or `choice` rule.
- Product names, titles, descriptions and categories are English in every locale.
- States, cities and postal codes are coherent for a built-in list of places in 15 countries. Street
  names come from Faker and are not checked against the city.
- Phone numbers are guaranteed fictional only for `en_US` and `en_CA`. For other locales, Faker
  invents them.

**Interface**

- `schemaviz ui` holds one connection at a time and does not run in a container.
- A preview generates the whole dataset, so large ones are loaded on request.

**Scale**

- Keys of referenced tables, and values of unique columns, are kept in memory; whole rows are not.
  See [performance](performance.md).
- `verify` reports violations and row counts. It does not judge value distributions.
