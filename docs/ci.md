# CI/CD

Create the schema with your own migrations, then fill it. `verify` returns exit code 1 when a
constraint is violated or a row count is too low.

## GitHub Actions

```yaml
jobs:
  test:
    runs-on: ubuntu-latest
    services:
      postgres:
        image: postgres:17
        env: { POSTGRES_PASSWORD: ci-only, POSTGRES_DB: shop_test }
        ports: ["5432:5432"]
        options: --health-cmd pg_isready --health-interval 5s --health-retries 20
    env:
      DATABASE_URL: postgresql://postgres:ci-only@localhost:5432/shop_test
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.12" }
      - run: ./run-your-migrations.sh
      # Until the first release, install from the repository instead of PyPI.
      - run: pip install "schemaviz[postgres] @ git+https://github.com/Chrisyesaya/schemaviz"
      - run: schemaviz apply --seed 42 --confirm shop_test
      - run: schemaviz verify
      - run: ./run-your-tests.sh
```

## GitLab CI

The database is a service with its own host name, so allow that host explicitly.

```yaml
test:
  image: python:3.12
  services: [postgres:17]
  variables:
    POSTGRES_PASSWORD: ci-only
    POSTGRES_DB: shop_test
    DATABASE_URL: postgresql://postgres:ci-only@postgres:5432/shop_test
  script:
    - ./run-your-migrations.sh
    - pip install "schemaviz[postgres] @ git+https://github.com/Chrisyesaya/schemaviz"
    - schemaviz apply --seed 42 --confirm shop_test --allow-host postgres
    - schemaviz verify
    - ./run-your-tests.sh
```

For a complete container setup, see [Docker](docker.md).

## Locally, with pytest

```python
import pytest
from schemaviz import SchemaViz


@pytest.fixture(scope="session")
def filled_database(migrated_url):
    with SchemaViz(migrated_url, "schemaviz.yaml") as viz:
        viz.apply(confirm=viz.target.database)
        assert viz.verify().ok
    return migrated_url
```
