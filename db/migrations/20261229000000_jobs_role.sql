-- migrate:up
-- The role of the scheduled jobs (DEC-052): it reads everything, adds observations and writes the
-- forecast tables. It owns nothing and cannot create or alter anything. It has no password and no
-- login here: `make jobs-role` sets both. A new table needs its grant in its own migration.
-- Roles belong to the cluster, not to one database, so it may exist already.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'epp_jobs') THEN
        CREATE ROLE epp_jobs NOLOGIN;
    END IF;
    -- Temporary tables are DDL too, and every role may create them by default.
    EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());
END
$$;

GRANT SELECT ON ALL TABLES IN SCHEMA public TO epp_jobs;
GRANT INSERT ON observation TO epp_jobs;
GRANT INSERT, UPDATE, DELETE ON forecast_run, forecast, forecast_score TO epp_jobs;

-- migrate:down
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM epp_jobs;
DO $$
BEGIN
    EXECUTE format('GRANT TEMPORARY ON DATABASE %I TO PUBLIC', current_database());
END
$$;
DROP ROLE epp_jobs;
