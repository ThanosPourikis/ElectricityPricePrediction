# Baseline backtest 2024-01-01 to 2026-07-01

Delivery days from 2024-01-01 up to, not including, 2026-07-01: 912 days, 912 scored and 0 excluded. A day is excluded for every model when a forecast or an actual price is missing. Each forecast is issued at 10:00 Athens time on the day before, and only uses what was known then. Prices are in EUR/MWh.

## Scores

rMAE is the MAE divided by the MAE of epf_naive on the same intervals, so below 1 beats the EPF naive.

| scope | model | MAE | RMSE | rMAE | days |
|---|---|---|---|---|---|
| all | yesterday | 23.71 | 40.27 | 1.013 | 912 |
| all | last_week | 28.31 | 47.50 | 1.209 | 912 |
| all | epf_naive | 23.42 | 39.52 | 1.000 | 912 |
| 2024 | yesterday | 23.68 | 44.21 | 1.036 | 366 |
| 2024 | last_week | 27.15 | 52.25 | 1.188 | 366 |
| 2024 | epf_naive | 22.86 | 43.05 | 1.000 | 366 |
| 2025 | yesterday | 23.31 | 36.76 | 1.000 | 365 |
| 2025 | last_week | 28.90 | 43.55 | 1.240 | 365 |
| 2025 | epf_naive | 23.31 | 36.28 | 1.000 | 365 |
| 2026 | yesterday | 24.61 | 38.63 | 0.994 | 181 |
| 2026 | last_week | 29.48 | 45.00 | 1.190 | 181 |
| 2026 | epf_naive | 24.77 | 38.32 | 1.000 | 181 |
| before 2025-10-01 | yesterday | 23.24 | 40.72 | 1.027 | 639 |
| before 2025-10-01 | last_week | 27.35 | 47.97 | 1.209 | 639 |
| before 2025-10-01 | epf_naive | 22.62 | 39.75 | 1.000 | 639 |
| from 2025-10-01 | yesterday | 24.83 | 39.19 | 0.982 | 273 |
| from 2025-10-01 | last_week | 30.56 | 46.41 | 1.209 | 273 |
| from 2025-10-01 | epf_naive | 25.28 | 38.98 | 1.000 | 273 |

## MAE per hour

The hour is the Brussels hour of the delivery day.

| hour | yesterday | last_week | epf_naive |
|---|---|---|---|
| 00 | 13.77 | 17.32 | 15.43 |
| 01 | 13.22 | 16.45 | 14.92 |
| 02 | 13.06 | 16.24 | 14.75 |
| 03 | 13.43 | 16.86 | 15.25 |
| 04 | 13.36 | 16.88 | 14.91 |
| 05 | 14.09 | 16.78 | 14.46 |
| 06 | 22.91 | 21.80 | 19.18 |
| 07 | 32.31 | 32.88 | 26.91 |
| 08 | 32.25 | 36.15 | 30.01 |
| 09 | 27.67 | 31.87 | 26.10 |
| 10 | 24.97 | 31.40 | 24.07 |
| 11 | 24.59 | 31.25 | 24.34 |
| 12 | 22.84 | 28.95 | 22.95 |
| 13 | 21.81 | 26.84 | 20.94 |
| 14 | 24.05 | 28.88 | 22.70 |
| 15 | 26.19 | 30.64 | 23.87 |
| 16 | 32.45 | 35.53 | 30.38 |
| 17 | 31.38 | 35.33 | 30.50 |
| 18 | 37.15 | 45.06 | 36.23 |
| 19 | 43.05 | 52.55 | 42.41 |
| 20 | 35.07 | 44.07 | 36.77 |
| 21 | 21.84 | 29.15 | 24.31 |
| 22 | 14.65 | 19.67 | 16.51 |
| 23 | 13.03 | 16.86 | 14.11 |

## Diebold-Mariano tests

On the daily mean absolute errors, two-sided, Newey-West variance with 7 lags, normal distribution. A negative statistic means the first model is better. A p-value below 0.05 means the difference is unlikely to be chance.

| pair | statistic | p-value | reading |
|---|---|---|---|
| yesterday vs last_week | -6.65 | <0.001 | yesterday has the lower error, and the difference is unlikely to be chance. |
| yesterday vs epf_naive | 0.73 | 0.466 | No clear difference between yesterday and epf_naive. |
| last_week vs epf_naive | 9.95 | <0.001 | epf_naive has the lower error, and the difference is unlikely to be chance. |
