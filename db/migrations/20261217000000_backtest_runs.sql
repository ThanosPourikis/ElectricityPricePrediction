-- migrate:up
-- One row per backtest run, inserted after its report is written, never updated.
CREATE TABLE backtest_run (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at       timestamptz      NOT NULL DEFAULT now(),
    git_sha          text             NOT NULL,
    git_dirty        boolean          NOT NULL,
    lock_sha256      text             NOT NULL,  -- of ml-python/uv.lock
    data_cutoff      timestamptz      NOT NULL,  -- only vintages with retrieved_at <= this were read
    data_sha256      text             NOT NULL,  -- of the inputs, the baselines and the actual prices
    window_start     date             NOT NULL,
    window_end       date             NOT NULL,  -- exclusive
    duration_seconds double precision NOT NULL,
    peak_memory_mb   double precision NOT NULL,
    folder           text             NOT NULL UNIQUE  -- name of the report folder
);

CREATE TABLE backtest_score (
    run_id       bigint           NOT NULL REFERENCES backtest_run (id),
    model        text             NOT NULL,
    scope        text             NOT NULL,
    days         integer          NOT NULL,
    mae          double precision NOT NULL,
    rmse         double precision NOT NULL,
    rmae         double precision NOT NULL,
    pinball_loss double precision,  -- NULL where the report has no interval score for the scope
    coverage     double precision,
    PRIMARY KEY (run_id, model, scope)
);

CREATE TABLE backtest_model (
    run_id bigint NOT NULL REFERENCES backtest_run (id),
    model  text   NOT NULL,
    config jsonb  NOT NULL,  -- the spec of the model: its kind and every setting
    PRIMARY KEY (run_id, model)
);

-- migrate:down
DROP TABLE backtest_model;
DROP TABLE backtest_score;
DROP TABLE backtest_run;
