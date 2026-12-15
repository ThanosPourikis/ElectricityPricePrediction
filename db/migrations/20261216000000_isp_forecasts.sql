-- migrate:up
INSERT INTO series (id, source, unit, description) VALUES
    ('admie.res_forecast_isp', 'admie', 'MW', 'Day-ahead RES forecast, the "RES Forecast" section of the ISP requirements (ADMIE ISP1Requirements)'),
    ('admie.load_forecast_isp', 'admie', 'MW', 'Day-ahead non-dispatchable load forecast without losses, the "Non-Dispatcheble Load" row of the ISP requirements (ADMIE ISP1Requirements)');

-- migrate:down
DELETE FROM observation WHERE series_id IN ('admie.res_forecast_isp', 'admie.load_forecast_isp');
DELETE FROM series WHERE id IN ('admie.res_forecast_isp', 'admie.load_forecast_isp');
