-- A small shop with the features that usually break seed scripts: composite keys,
-- a hierarchy, a circular reference, unique pairs and CHECK constraints.
CREATE TABLE users (
    id          INTEGER PRIMARY KEY,
    first_name  VARCHAR(50)  NOT NULL,
    last_name   VARCHAR(50)  NOT NULL,
    email       VARCHAR(120) NOT NULL UNIQUE,
    status      VARCHAR(10)  NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    age         INTEGER      CHECK (age >= 18 AND age <= 99),
    referrer_id INTEGER      REFERENCES users (id),
    created_at  TIMESTAMP    NOT NULL
);

CREATE TABLE regions (
    country_code CHAR(2)     NOT NULL,
    region_code  VARCHAR(5)  NOT NULL,
    name         VARCHAR(50) NOT NULL,
    PRIMARY KEY (country_code, region_code)
);

CREATE TABLE stores (
    id           INTEGER PRIMARY KEY,
    name         VARCHAR(80) NOT NULL,
    country_code CHAR(2)     NOT NULL,
    region_code  VARCHAR(5)  NOT NULL,
    manager_id   INTEGER     REFERENCES employees (id),
    FOREIGN KEY (country_code, region_code) REFERENCES regions (country_code, region_code)
);

CREATE TABLE employees (
    id        INTEGER PRIMARY KEY,
    full_name VARCHAR(100) NOT NULL,
    store_id  INTEGER      NOT NULL REFERENCES stores (id),
    hired_at  DATE         NOT NULL
);

CREATE TABLE products (
    id          INTEGER PRIMARY KEY,
    sku         VARCHAR(12)    NOT NULL UNIQUE,
    name        VARCHAR(80)    NOT NULL,
    price       NUMERIC(10, 2) NOT NULL CHECK (price > 0),
    description TEXT
);

CREATE TABLE orders (
    id           INTEGER PRIMARY KEY,
    user_id      INTEGER        NOT NULL REFERENCES users (id),
    store_id     INTEGER        NOT NULL REFERENCES stores (id),
    total_amount NUMERIC(10, 2) NOT NULL CHECK (total_amount >= 0),
    created_at   TIMESTAMP      NOT NULL,
    shipped_at   TIMESTAMP,
    CHECK (shipped_at IS NULL OR shipped_at >= created_at)
);

CREATE TABLE order_items (
    order_id   INTEGER NOT NULL REFERENCES orders (id),
    product_id INTEGER NOT NULL REFERENCES products (id),
    quantity   INTEGER NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (order_id, product_id)
);

CREATE TABLE payments (
    id             INTEGER PRIMARY KEY,
    order_id       INTEGER        NOT NULL UNIQUE REFERENCES orders (id),
    amount         NUMERIC(10, 2) NOT NULL,
    payment_method VARCHAR(20)    NOT NULL,
    paid_at        TIMESTAMP      NOT NULL
);
