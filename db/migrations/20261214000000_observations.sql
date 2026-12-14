-- migrate:up
CREATE TABLE series (
    id          text PRIMARY KEY,
    source      text NOT NULL CHECK (source IN ('entsoe', 'openmeteo')),
    unit        text NOT NULL,
    description text NOT NULL
);

-- Append-only, bitemporal. One row per value per vintage. Never UPDATE or DELETE.
CREATE TABLE observation (
    series_id          text             NOT NULL REFERENCES series (id),
    ts_utc             timestamptz      NOT NULL,  -- start of the interval
    available_at       timestamptz      NOT NULL,  -- when this vintage could be known
    value              double precision NOT NULL,
    resolution_minutes smallint         NOT NULL CHECK (resolution_minutes IN (15, 30, 60)),
    issued_at          timestamptz,                -- model run time (weather); NULL for ENTSO-E
    retrieved_at       timestamptz      NOT NULL,
    PRIMARY KEY (series_id, ts_utc, available_at),
    CHECK (issued_at IS NULL OR issued_at <= available_at)
);

INSERT INTO series (id, source, unit, description) VALUES
    ('entsoe.day_ahead_price', 'entsoe', 'EUR/MWh', 'Day-ahead price, bidding zone 10YGR-HTSO-----Y (A44)'),
    ('entsoe.load_forecast_day_ahead', 'entsoe', 'MW', 'Day-ahead total load forecast (A65, A01)'),
    ('entsoe.solar_forecast_day_ahead', 'entsoe', 'MW', 'Day-ahead solar generation forecast (A69, A01, B16)'),
    ('entsoe.wind_onshore_forecast_day_ahead', 'entsoe', 'MW', 'Day-ahead wind onshore generation forecast (A69, A01, B19)'),
    ('openmeteo.ecmwf_ifs.athens.temperature_2m', 'openmeteo', 'degC', 'ECMWF IFS run, Temperature at 2 m, athens'),
    ('openmeteo.ecmwf_ifs.athens.wind_speed_10m', 'openmeteo', 'm/s', 'ECMWF IFS run, Wind speed at 10 m, athens'),
    ('openmeteo.ecmwf_ifs.athens.cloud_cover', 'openmeteo', '%', 'ECMWF IFS run, Cloud cover, athens'),
    ('openmeteo.ecmwf_ifs.athens.shortwave_radiation', 'openmeteo', 'W/m2', 'ECMWF IFS run, Shortwave radiation, athens'),
    ('openmeteo.ecmwf_ifs.thessaloniki.temperature_2m', 'openmeteo', 'degC', 'ECMWF IFS run, Temperature at 2 m, thessaloniki'),
    ('openmeteo.ecmwf_ifs.thessaloniki.wind_speed_10m', 'openmeteo', 'm/s', 'ECMWF IFS run, Wind speed at 10 m, thessaloniki'),
    ('openmeteo.ecmwf_ifs.thessaloniki.cloud_cover', 'openmeteo', '%', 'ECMWF IFS run, Cloud cover, thessaloniki'),
    ('openmeteo.ecmwf_ifs.thessaloniki.shortwave_radiation', 'openmeteo', 'W/m2', 'ECMWF IFS run, Shortwave radiation, thessaloniki'),
    ('openmeteo.ecmwf_ifs.patra.temperature_2m', 'openmeteo', 'degC', 'ECMWF IFS run, Temperature at 2 m, patra'),
    ('openmeteo.ecmwf_ifs.patra.wind_speed_10m', 'openmeteo', 'm/s', 'ECMWF IFS run, Wind speed at 10 m, patra'),
    ('openmeteo.ecmwf_ifs.patra.cloud_cover', 'openmeteo', '%', 'ECMWF IFS run, Cloud cover, patra'),
    ('openmeteo.ecmwf_ifs.patra.shortwave_radiation', 'openmeteo', 'W/m2', 'ECMWF IFS run, Shortwave radiation, patra'),
    ('openmeteo.ecmwf_ifs.pireas.temperature_2m', 'openmeteo', 'degC', 'ECMWF IFS run, Temperature at 2 m, pireas'),
    ('openmeteo.ecmwf_ifs.pireas.wind_speed_10m', 'openmeteo', 'm/s', 'ECMWF IFS run, Wind speed at 10 m, pireas'),
    ('openmeteo.ecmwf_ifs.pireas.cloud_cover', 'openmeteo', '%', 'ECMWF IFS run, Cloud cover, pireas'),
    ('openmeteo.ecmwf_ifs.pireas.shortwave_radiation', 'openmeteo', 'W/m2', 'ECMWF IFS run, Shortwave radiation, pireas'),
    ('openmeteo.ecmwf_ifs.hraklio.temperature_2m', 'openmeteo', 'degC', 'ECMWF IFS run, Temperature at 2 m, hraklio'),
    ('openmeteo.ecmwf_ifs.hraklio.wind_speed_10m', 'openmeteo', 'm/s', 'ECMWF IFS run, Wind speed at 10 m, hraklio'),
    ('openmeteo.ecmwf_ifs.hraklio.cloud_cover', 'openmeteo', '%', 'ECMWF IFS run, Cloud cover, hraklio'),
    ('openmeteo.ecmwf_ifs.hraklio.shortwave_radiation', 'openmeteo', 'W/m2', 'ECMWF IFS run, Shortwave radiation, hraklio'),
    ('openmeteo.ecmwf_ifs.larissa.temperature_2m', 'openmeteo', 'degC', 'ECMWF IFS run, Temperature at 2 m, larissa'),
    ('openmeteo.ecmwf_ifs.larissa.wind_speed_10m', 'openmeteo', 'm/s', 'ECMWF IFS run, Wind speed at 10 m, larissa'),
    ('openmeteo.ecmwf_ifs.larissa.cloud_cover', 'openmeteo', '%', 'ECMWF IFS run, Cloud cover, larissa'),
    ('openmeteo.ecmwf_ifs.larissa.shortwave_radiation', 'openmeteo', 'W/m2', 'ECMWF IFS run, Shortwave radiation, larissa');

-- migrate:down
DROP TABLE observation;
DROP TABLE series;
