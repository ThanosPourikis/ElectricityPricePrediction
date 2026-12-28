# How it works

A plain-language tour of what has been built so far. The links at the end lead to the details.

## What it does

The project forecasts the Greek day-ahead electricity price for each quarter-hour of the next day. It makes the forecast at 10:00 Athens time on the day before, from what has been published by then, and gives a range for each price: a low guess (P10) and a high guess (P90). It checks itself by replaying the past: for each day since January 2024, what would it have forecast at 10:00 the day before, and how far was that from the real price?

## Where the data comes from

- **HEnEx** (the Hellenic Energy Exchange) runs the market. Its daily result file holds the price of each period, the energy traded by fuel and the flows over the borders. Files exist from 2020-11-01. Prices were hourly until 2025-09-30 and are quarter-hourly since 2025-10-01, when the EU market moved to 15-minute periods.
- **ADMIE** (also called IPTO) runs the grid. We take its next-day forecast of demand ("load") and of wind and solar output ("RES"), its "requirements" file (hydro that must run, plants being switched on, reserve power) and the available power per fuel. Files exist from 2020-11. Requirements and availability are loaded for 2025-01 to 2026-06, plus the few earlier days where the normal forecast file is missing. They did not help Ridge (see Results), so the rest was left out.
- **Open-Meteo** supplies the ECMWF weather forecast (temperature, wind, cloud cover, sunshine) for six cities, since 2024-03-14. Nobody offers the older forecasts as they were issued, so there is no earlier weather.

Every published version of a file is kept, with the time it appeared. ADMIE, for example, publishes a forecast at about 09:25 and a revised one at about 13:25. A forecast made at 10:00 must see the first one only. If we kept just the latest version, we would use numbers that did not exist yet.

## How one forecast is made

Take delivery day D = 1 October 2025, the first day of 15-minute prices, forecast on D-1 = 30 September. The two ADMIE times come from the recorded file listings in the tests. The others are the typical times from [data-availability.md](data-availability.md).

| Time on 30 September (Athens) | What happens |
|---|---|
| 09:25 | ADMIE publishes the first load and RES forecasts for 1 October. |
| about 09:35 | ADMIE publishes the requirements and availability files. |
| 10:00 | **Forecast time.** The 00:00 UTC weather run is available. Prices up to 30 September are known. We forecast all 96 quarter-hours of 1 October. |
| 13:00 | **Gate closure.** Bids for 1 October are final. |
| 13:20 and 13:25 | ADMIE revises the RES and load forecasts. Too late for us. |
| about 14:15 | HEnEx publishes the real prices of 1 October, the answer key. They are never an input for that day. |

## How Ridge works

Ridge is linear regression with a brake: a weighted sum of inputs, with weights learned from past days. The brake is a penalty that keeps any weight from growing large, so the model does not fit noise.

A made-up example for the 19:00 hour: the price is about last week's price at that hour, higher when the load forecast is high and lower when the RES forecast is high. The inputs are the prices of the same time 1, 2 and 7 days ago, yesterday's mean, minimum and maximum, the mean of the last 7 days, the load and RES forecasts and their difference, the weekday, the Greek public holidays and the time of the year. There is one model per hour of the day, because the evening peak does not behave like 03:00.

- **Weekly retraining.** Every 7 days the models are refitted on the last 365 days. The penalty is chosen from six values (0.1 to 10000) by testing on the 28 days before the new week. The new week is never used.
- **The P10 to P90 range.** For each hour we take the 10% and 90% quantiles of the model's errors over the last 56 days and add them to the forecast. If it works, 80% of real prices fall inside. They do so 77% to 78% of the time, so the range is a little too narrow.
- **A late input.** A missing input is never filled with a guess. If the load or RES forecast is not out by 10:00, that day gets the simple forecast and is counted. It happened on 6 of 912 days. The simple forecast is the price of the same time a week ago on Monday, Saturday and Sunday, and yesterday's on other days (the standard "EPF naive" benchmark).

## The models that came after Ridge

Ridge was the first real model. Phase 4 built stronger ones and scored them on the same days:

- **LEAR**, the usual benchmark in research on electricity prices: a linear model that picks its own inputs.
- **XGBoost and LightGBM**: hundreds of small decision trees, each correcting the ones before it.
- **A neural network (DDNN)** that outputs a whole price distribution instead of one number.
- **Chronos-2 and TabPFN-2**: models that others trained on large collections of data. We do not train them. Each day they get the recent history and the inputs of the next day, and answer at once. They run on our own machine, and nothing is sent anywhere.

The two pretrained models are the best single ones, and their average is better still. The average, called `average_full`, makes the daily forecast for now. The final choice is still open.

## The daily run

`epp forecast` makes the forecast of the next day and stores it, `epp score` compares it with the real prices once they are out, and `epp export` writes the files that the website reads. If a model fails, the simple forecast takes its place and the site says so. A forecast made after 13:00 is marked as made afterwards and is never scored, because by then the real prices could have been seen.

## How we know it does not cheat

- **Only what was published by 10:00.** Each forecast reads the stored data as of its own 10:00, by the publication time of each row. The target of a training day is the price known by the next 10:00.
- **Leakage tests** (the future slipping into the past). One rewrites everything published after the forecast time and checks that no input, forecast or range changes. Another checks that every input row is dated at or before the forecast time. Others check that the rescaling and the penalty see only training days.
- **Untouched days.** Days from 2026-07-01 are held back. Models are built on 2024-01-01 to 2026-06-30, and the backtest command refuses to run past 2026-07-01. No model has been tested on them. The daily forecasts, which began with delivery day 2026-12-29, fall in this period, but they are scored only if they were made before the real prices existed. One caveat: before the cut-off was set, the yearly price statistics of all 2026 were looked at.

## Results

January to June 2026, 181 days:

| Forecast | Error | Compared with the simple forecast |
|---|---|---|
| Average of Chronos-2 and TabPFN-2 | 15.82 | 36% lower |
| LightGBM | 18.15 | 27% lower |
| LEAR | 19.48 | 21% lower |
| Ridge | 20.59 | 17% lower |
| Simple forecast | 24.77 | |

All models are in the [leaderboard](backtests/phase-4-leaderboard-2026.md).

**Where the average is weak.** It misses price spikes by 45 on average, almost always too low, against 16 on ordinary prices. Every model does this. At zero and negative prices it is good (7.5).

### Ridge in detail

Error is the mean absolute error (MAE) in EUR/MWh: the typical gap between forecast and real price, either direction. Lower is better. Source: [phase-3-ridge.md](backtests/phase-3-ridge.md), 912 days.

| Delivery year | Simple forecast | Ridge | Ridge divided by simple |
|---|---|---|---|
| 2024 | 22.86 | 19.10 | 0.835 |
| 2025 | 23.31 | 18.96 | 0.814 |
| 2026 (January to June) | 24.77 | 20.63 | 0.833 |
| All | 23.42 | 19.35 | 0.826 |

Ridge's error is about 17% lower, and a Diebold-Mariano test (are two forecasters' errors really different?) says that is not chance (p < 0.001).

![Average error per year, simple forecast against Ridge](images/how-it-works/error-per-year.svg)

![Average error per hour of the day, simple forecast against Ridge](images/how-it-works/error-per-hour.svg)

**The extra data.** Weather, requirements and availability gave no clear gain (weather: 19.19 against 19.23, p = 0.665). Training on all history instead of 365 days was worse. The HEnEx volumes helped a little: 19.13 against 19.35 over the full window (p = 0.073, not clear) and 19.94 against 20.59 in January to June 2026 (p = 0.006). Be careful with that one. It is one of six comparisons on the same days, and the storage input was dropped after its first days were seen to spoil two forecasts (DEC-024). It stays a candidate until the untouched days decide.

**Where it is weak.** The error is largest in the evening peak: at 19:00 Brussels time it is 38.86 for Ridge against 42.41 for the simple forecast, a small gain. The morning rise at 07:00 and 08:00 is also hard. The range is too narrow. The 2026 error is the highest, in a half year when 14.6% of prices were at or below zero (DEC-021).

## What comes next

1. Run it every day on its own and watch the live scores.
2. Pick the final model, then test it once on the untouched days.
3. Settle what the public site may show. The HEnEx terms forbid republishing their prices, so for now real prices are shown only on the maintainer's own machine.
4. Put the site online from the maintainer's own machine, behind a Cloudflare Tunnel.

## Where to read more

- [README.md](../README.md): setup, ingest and backtest commands.
- [PLAN.md](PLAN.md): the plan and the phases.
- [decisions.md](decisions.md): why each choice was made.
- [data-availability.md](data-availability.md): what each source publishes, and when.
- Backtest reports: [baselines](backtests/phase-3-baselines.md), [ridge](backtests/phase-3-ridge.md), [ridge with weather](backtests/phase-3-ridge-weather.md), [all variants](backtests/phase-3-ridge-variants.md), [all models](backtests/phase-4-leaderboard.md), [a better band or average](backtests/phase-4-band-and-average.md).
- [AGENTS.md](../AGENTS.md): rules for contributors and agents.
