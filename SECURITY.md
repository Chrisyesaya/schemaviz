# Security policy

## Supported versions

Only the latest version receives fixes while SchemaViz is in alpha.

## Report a vulnerability

Please do not open a public issue. Use **Security → Report a vulnerability** on the GitHub
repository. If that button is not available, open an issue that says only that you have a security
report, without details, and a maintainer will arrange a private channel.

Especially relevant: a way around the production guard, credentials in output or files, SQL
injection through schema names or generated values, partial writes after a failure, and code
execution through a configuration file or a schema, and access to `schemaviz ui` from another website or user.

## Trust model

- Schema names, constraint expressions and generated values are treated as untrusted.
- Configuration files cannot execute code. `--plugin MODULE` does execute that module, so only use
  it with code that you trust.
- `schemaviz ui` serves the local machine only and needs the token in its address. Saved connections
  never contain passwords.
- SQL exports are meant for the database they were generated from. Review a script before running
  it with elevated rights, as you would with any script.
