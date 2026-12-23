# Reproducibility

The same schema, configuration, seed, SchemaViz version and Faker version produce the same rows, and
byte-identical files. A test checks this. The manifest of each export records all five, with a
checksum for each file and no timestamp.

- **Changes stay local.** Every column has its own random stream. Adding a table or a column leaves
  unrelated columns as they were. Changing the row count of a table changes the references of its
  children.
- **`batch_size` has no effect** on the data.
- **Dates do not depend on today.** They fall inside `generation.start` and `generation.end`.

## Limits

- Names, companies and similar values come from Faker, whose lists change between versions. Pin
  Faker if you compare files.
- Before 1.0, a minor version of SchemaViz may change what a seed produces. The changelog says so.
- Keys assigned by the database continue from its own counter, so `apply` can store other ids than
  `preview` shows. The relationships are the same.
- Application-assigned integer keys continue after the highest existing key.
- `use_existing` depends on the rows in the database.
