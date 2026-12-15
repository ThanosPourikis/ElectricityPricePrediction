-- migrate:up
-- A daily value is one row at the start of the Brussels delivery day. Its resolution is the length
-- of that day: 1380 (23 hours), 1440 (24 hours) or 1500 minutes (25 hours).
ALTER TABLE observation DROP CONSTRAINT observation_resolution_minutes_check;
ALTER TABLE observation ADD CONSTRAINT observation_resolution_minutes_check
    CHECK (resolution_minutes IN (15, 30, 60, 1380, 1440, 1500));

INSERT INTO series (id, source, unit, description) VALUES
    ('admie.mandatory_hydro', 'admie', 'MW', 'Mandatory hydro generation, sum of the units (ADMIE ISP1Requirements)'),
    ('admie.commissioning', 'admie', 'MW', 'Units in commissioning, sum of the units; batteries can be negative (ADMIE ISP1Requirements)'),
    ('admie.reserve_up', 'admie', 'MW', 'Upward reserve requirement, FCR + aFRR + mFRR (ADMIE ISP1Requirements)'),
    ('admie.reserve_down', 'admie', 'MW', 'Downward reserve requirement, FCR + aFRR + mFRR (ADMIE ISP1Requirements)'),
    ('admie.available_lignite', 'admie', 'MW', 'Estimated max available lignite capacity of the delivery day, one value per day (ADMIE ISP1UnitAvailabilities)'),
    ('admie.available_gas', 'admie', 'MW', 'Estimated max available gas capacity of the delivery day, one value per day (ADMIE ISP1UnitAvailabilities)'),
    ('admie.available_hydro', 'admie', 'MW', 'Estimated max available hydro capacity of the delivery day, one value per day (ADMIE ISP1UnitAvailabilities)'),
    ('henex.volume.lignite', 'henex', 'MW', 'Day-ahead lignite supply, Sell minus Buy (HEnEx DAM results)'),
    ('henex.volume.natural_gas', 'henex', 'MW', 'Day-ahead natural gas supply, Sell minus Buy (HEnEx DAM results)'),
    ('henex.volume.hydro', 'henex', 'MW', 'Day-ahead big hydro supply, Sell minus Buy (HEnEx DAM results)'),
    ('henex.volume.res', 'henex', 'MW', 'Day-ahead RES and Crete renewables supply, Sell minus Buy (HEnEx DAM results)'),
    ('henex.volume.crete_conventional', 'henex', 'MW', 'Day-ahead Crete conventional supply, Sell minus Buy (HEnEx DAM results)'),
    ('henex.volume.load', 'henex', 'MW', 'Day-ahead load, Buy minus Sell (HEnEx DAM results)'),
    ('henex.volume.storage', 'henex', 'MW', 'Day-ahead batteries, Sell minus Buy: positive when they supply, negative when they charge (HEnEx DAM results)'),
    ('henex.volume.other', 'henex', 'MW', 'Day-ahead rows that fit no other volume series, Sell minus Buy (HEnEx DAM results)'),
    ('henex.net_import.al', 'henex', 'MW', 'Day-ahead net import from Albania, imports minus exports (HEnEx DAM results)'),
    ('henex.net_import.bg', 'henex', 'MW', 'Day-ahead net import from Bulgaria, imports minus exports (HEnEx DAM results)'),
    ('henex.net_import.it', 'henex', 'MW', 'Day-ahead net import from Italy, imports minus exports (HEnEx DAM results)'),
    ('henex.net_import.mk', 'henex', 'MW', 'Day-ahead net import from North Macedonia, imports minus exports (HEnEx DAM results)'),
    ('henex.net_import.tr', 'henex', 'MW', 'Day-ahead net import from Turkey, imports minus exports (HEnEx DAM results)');

-- migrate:down
DELETE FROM observation WHERE series_id IN (
    'admie.mandatory_hydro', 'admie.commissioning', 'admie.reserve_up', 'admie.reserve_down',
    'admie.available_lignite', 'admie.available_gas', 'admie.available_hydro',
    'henex.volume.lignite', 'henex.volume.natural_gas', 'henex.volume.hydro', 'henex.volume.res',
    'henex.volume.crete_conventional', 'henex.volume.load', 'henex.volume.storage',
    'henex.volume.other',
    'henex.net_import.al', 'henex.net_import.bg', 'henex.net_import.it', 'henex.net_import.mk',
    'henex.net_import.tr'
);
DELETE FROM series WHERE id IN (
    'admie.mandatory_hydro', 'admie.commissioning', 'admie.reserve_up', 'admie.reserve_down',
    'admie.available_lignite', 'admie.available_gas', 'admie.available_hydro',
    'henex.volume.lignite', 'henex.volume.natural_gas', 'henex.volume.hydro', 'henex.volume.res',
    'henex.volume.crete_conventional', 'henex.volume.load', 'henex.volume.storage',
    'henex.volume.other',
    'henex.net_import.al', 'henex.net_import.bg', 'henex.net_import.it', 'henex.net_import.mk',
    'henex.net_import.tr'
);
ALTER TABLE observation DROP CONSTRAINT observation_resolution_minutes_check;
ALTER TABLE observation ADD CONSTRAINT observation_resolution_minutes_check
    CHECK (resolution_minutes IN (15, 30, 60));
