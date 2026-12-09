CREATE TABLE IF NOT EXISTS employee (
    employee_id    TEXT        NOT NULL,
    valid_from     DATE        NOT NULL,
    first_name     TEXT        NOT NULL,
    last_name      TEXT        NOT NULL,
    email          TEXT        NOT NULL,
    store_id       TEXT        NOT NULL,
    role           TEXT        NOT NULL,
    status         TEXT        NOT NULL,
    contract_type  TEXT        NOT NULL,
    contract_hours NUMERIC(5,2) NOT NULL CHECK (contract_hours >= 0 AND contract_hours <= 40),
    hourly_rate    NUMERIC(8,2) NOT NULL DEFAULT 0,
    start_date     DATE        NOT NULL,
    end_date       DATE,
    last_modified  TIMESTAMPTZ NOT NULL,
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (employee_id, valid_from)
);
CREATE INDEX IF NOT EXISTS employee_store_idx ON employee (store_id);

CREATE TABLE IF NOT EXISTS sync_run (
    run_id      TEXT PRIMARY KEY,
    mode        TEXT        NOT NULL,
    started_at  TIMESTAMPTZ NOT NULL,
    finished_at TIMESTAMPTZ,
    status      TEXT        NOT NULL,
    extracted   INTEGER     NOT NULL DEFAULT 0,
    loaded      INTEGER     NOT NULL DEFAULT 0,
    rejected    INTEGER     NOT NULL DEFAULT 0,
    pushed      INTEGER     NOT NULL DEFAULT 0,
    failed      INTEGER     NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS watermark (
    source     TEXT PRIMARY KEY,
    value      TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS idempotency_key (
    key        TEXT PRIMARY KEY,
    scope      TEXT        NOT NULL,
    response   JSONB       NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
