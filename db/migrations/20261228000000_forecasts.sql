-- migrate:up
-- The daily forecasts: one run per model and delivery day, replaced by a rerun.
CREATE TABLE forecast_run (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    model        text        NOT NULL,
    delivery_day date        NOT NULL,  -- Brussels
    issue_time   timestamptz NOT NULL,  -- 10:00 Athens on the day before
    created_at   timestamptz NOT NULL DEFAULT now(),
    data_cutoff  timestamptz NOT NULL,  -- only vintages with retrieved_at <= this were read
    fallback     boolean     NOT NULL,  -- the forecast is the EPF naive one
    git_sha      text        NOT NULL,
    git_dirty    boolean     NOT NULL,
    lock_sha256  text        NOT NULL,  -- of ml-python/uv.lock
    config       jsonb       NOT NULL,
    UNIQUE (model, delivery_day)
);

CREATE TABLE forecast (
    run_id bigint           NOT NULL REFERENCES forecast_run (id) ON DELETE CASCADE,
    ts_utc timestamptz      NOT NULL,
    p10    double precision NOT NULL,
    p50    double precision NOT NULL,
    p90    double precision NOT NULL,
    PRIMARY KEY (run_id, ts_utc),
    CHECK (p10 <= p50 AND p50 <= p90)
);

CREATE TABLE forecast_score (
    run_id       bigint           PRIMARY KEY REFERENCES forecast_run (id) ON DELETE CASCADE,
    scored_at    timestamptz      NOT NULL DEFAULT now(),
    mae          double precision NOT NULL,
    naive_mae    double precision NOT NULL,  -- of the EPF naive forecast on the same intervals
    rmae         double precision,           -- NULL when naive_mae is 0
    pinball_loss double precision NOT NULL,  -- mean of the P10 and P90 losses
    coverage     double precision NOT NULL   -- percent of the prices inside P10 to P90
);

-- migrate:down
DROP TABLE forecast_score;
DROP TABLE forecast;
DROP TABLE forecast_run;
