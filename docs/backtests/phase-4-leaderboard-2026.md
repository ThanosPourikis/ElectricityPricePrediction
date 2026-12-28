# Leaderboard

14 models on the 181 delivery days from 2026-01-01 to 2026-06-30 that every run scored. Actual prices are read at the data cut-off of the runs, 2026-12-16T00:00:00+02:00. Prices are in EUR/MWh. The runs have 181 days and none is excluded.

- `2026-01-01_2026-07-01_20261215T223520Z`: Run 1, git 0fda3cb7a58f, data cut-off 2026-12-16T00:00:00+02:00, data c6d1411e4ded. Models: yesterday, last_week, epf_naive, ridge, ridge_full, lear, xgboost, lightgbm, xgboost_full, lightgbm_full.
- `2026-01-01_2026-07-01_20261218T125600Z`: Run 6, git 2f0fb7421fa6, data cut-off 2026-12-16T00:00:00+02:00, data c6d1411e4ded. Models: yesterday, last_week, epf_naive, ridge, lear, lightgbm_full, chronos, tabpfn, tabpfn_full.
- `2026-01-01_2026-07-01_20261222T123815Z`: Run 7, git e548a5df677e, data cut-off 2026-12-16T00:00:00+02:00, data c6d1411e4ded. Models: yesterday, last_week, epf_naive, ridge, lear, lightgbm_full, chronos, tabpfn_full, average_full.

rMAE is the MAE divided by the MAE of epf_naive, so below 1 beats the EPF naive. The pinball loss is the mean of the P10 and P90 losses, and coverage is the share of prices inside P10 to P90 (80% if the band is right). The Diebold-Mariano tests are on the daily mean absolute errors, two-sided, Newey-West variance with 7 lags, normal distribution. A model beats another when its MAE is lower with a p-value below 0.05. The p-values are not adjusted for the number of tests, so a p-value close to 0.05 is weak evidence. The best model is chosen on the same days it is tested on, so the tests of the best against each other one are somewhat optimistic.

## All common days

| model | MAE | rMAE | pinball loss | coverage % | days |
|---|---|---|---|---|---|
| average_full | 15.82 | 0.639 | 3.88 | 82.5 | 181 |
| tabpfn_full | 16.05 | 0.648 | 3.88 | 77.6 | 181 |
| chronos | 17.16 | 0.693 | 4.39 | 80.9 | 181 |
| tabpfn | 17.54 | 0.708 | 4.25 | 73.7 | 181 |
| lightgbm_full | 18.15 | 0.733 | 4.99 | 77.0 | 181 |
| xgboost_full | 18.26 | 0.737 | 4.97 | 77.6 | 181 |
| xgboost | 18.86 | 0.761 | 5.11 | 76.9 | 181 |
| lightgbm | 19.23 | 0.776 | 5.25 | 76.9 | 181 |
| lear | 19.48 | 0.786 | 4.74 | 76.5 | 181 |
| ridge_full | 20.24 | 0.817 | 4.78 | 77.4 | 181 |
| ridge | 20.59 | 0.831 | 4.88 | 76.9 | 181 |
| yesterday | 24.61 | 0.994 | 7.41 | 76.9 | 181 |
| epf_naive | 24.77 | 1.000 | 7.34 | 77.5 | 181 |
| last_week | 29.48 | 1.190 | 8.43 | 78.1 | 181 |

Diebold-Mariano tests, all: statistic and, in brackets, p-value. A negative statistic means the model named first in the column header has the lower error.

| model | model vs lear | model vs epf_naive | average_full vs model |
|---|---|---|---|
| average_full | -8.15 (<0.001) | -14.28 (<0.001) |  |
| tabpfn_full | -7.56 (<0.001) | -13.83 (<0.001) | -1.42 (0.156) |
| chronos | -4.72 (<0.001) | -11.91 (<0.001) | -8.16 (<0.001) |
| tabpfn | -4.26 (<0.001) | -10.96 (<0.001) | -4.75 (<0.001) |
| lightgbm_full | -3.00 (0.003) | -10.90 (<0.001) | -6.07 (<0.001) |
| xgboost_full | -2.48 (0.013) | -11.09 (<0.001) | -6.22 (<0.001) |
| xgboost | -1.35 (0.177) | -10.24 (<0.001) | -8.60 (<0.001) |
| lightgbm | -0.52 (0.605) | -9.27 (<0.001) | -9.05 (<0.001) |
| lear |  | -7.97 (<0.001) | -8.15 (<0.001) |
| ridge_full | 2.77 (0.006) | -7.90 (<0.001) | -9.50 (<0.001) |
| ridge | 2.79 (0.005) | -6.52 (<0.001) | -8.79 (<0.001) |
| yesterday | 5.74 (<0.001) | -0.23 (0.821) | -13.22 (<0.001) |
| epf_naive | 7.97 (<0.001) |  | -14.28 (<0.001) |
| last_week | 7.27 (<0.001) | 3.75 (<0.001) | -9.96 (<0.001) |

- Beat lear: average_full, tabpfn_full, chronos, tabpfn, lightgbm_full, xgboost_full. Do not beat lear: xgboost, lightgbm, ridge_full, ridge, yesterday, epf_naive, last_week.
- Beat epf_naive: average_full, tabpfn_full, chronos, tabpfn, lightgbm_full, xgboost_full, xgboost, lightgbm, lear, ridge_full, ridge. Do not beat epf_naive: yesterday, last_week.
- Lowest MAE: average_full. Not clearly better than: tabpfn_full.

## From 2025-10-01 (15 minute prices)

The same days as "All common days" above.

## From 2025-11-01 (unseen by the pretrained weights)

The same days as "All common days" above.

## Price regimes

All common days, each interval in one regime. A spike is a price above the 95% quantile of the prices of the 365 days before its delivery day, so the threshold is known when the forecast is issued. Bias is the mean of forecast minus actual. The regime of an interval is only known from its price, and choosing intervals by the outcome makes the errors in the tails look large for every honest forecast (the forecaster's dilemma, Lerch et al., Statistical Science 32(1), 2017). Use these tables to see where the models differ, not to select a model.

### Negative or zero prices (price <= 0)

2529 intervals on 102 days.

| model | MAE | bias | pinball loss | coverage % |
|---|---|---|---|---|
| tabpfn_full | 4.79 | 3.47 | 1.50 | 83.4 |
| tabpfn | 5.22 | 4.35 | 1.66 | 80.3 |
| average_full | 7.50 | 6.27 | 2.28 | 84.9 |
| chronos | 10.76 | 9.08 | 3.19 | 81.7 |
| xgboost | 11.35 | 9.51 | 4.41 | 90.5 |
| lightgbm_full | 11.45 | 10.08 | 4.20 | 90.3 |
| lightgbm | 12.20 | 11.55 | 4.70 | 88.9 |
| xgboost_full | 12.33 | 10.03 | 4.15 | 90.9 |
| epf_naive | 16.02 | 12.70 | 7.41 | 86.9 |
| yesterday | 16.41 | 13.75 | 7.90 | 85.8 |
| ridge_full | 17.32 | 4.54 | 3.97 | 90.1 |
| ridge | 17.89 | 2.82 | 4.30 | 89.1 |
| lear | 21.38 | 5.66 | 4.88 | 83.9 |
| last_week | 24.67 | 21.61 | 9.91 | 85.0 |

### Ordinary prices (above 0, not a spike)

14202 intervals on 181 days.

| model | MAE | bias | pinball loss | coverage % |
|---|---|---|---|---|
| average_full | 15.98 | 0.53 | 3.88 | 82.6 |
| tabpfn_full | 16.68 | -0.67 | 3.98 | 77.3 |
| chronos | 16.99 | 1.70 | 4.32 | 81.1 |
| lightgbm_full | 17.67 | -0.21 | 4.68 | 76.1 |
| xgboost_full | 17.71 | 0.22 | 4.70 | 76.6 |
| lear | 17.86 | 0.82 | 4.31 | 76.7 |
| tabpfn | 18.38 | -1.82 | 4.37 | 73.1 |
| xgboost | 18.44 | -2.30 | 4.78 | 76.1 |
| lightgbm | 18.58 | -2.36 | 4.87 | 76.4 |
| ridge_full | 19.67 | -1.13 | 4.55 | 76.4 |
| ridge | 19.80 | -2.04 | 4.54 | 76.2 |
| yesterday | 24.64 | -0.75 | 6.91 | 76.5 |
| epf_naive | 25.05 | -1.10 | 6.95 | 76.9 |
| last_week | 28.55 | -1.36 | 7.73 | 78.2 |

### Spikes (above the threshold of the day)

641 intervals on 89 days.

| model | MAE | bias | pinball loss | coverage % |
|---|---|---|---|---|
| ridge_full | 44.32 | -40.61 | 13.02 | 48.2 |
| average_full | 45.07 | -41.80 | 10.20 | 71.0 |
| chronos | 46.09 | -44.25 | 10.74 | 72.9 |
| tabpfn_full | 46.35 | -39.52 | 11.09 | 62.4 |
| tabpfn | 47.41 | -36.07 | 11.86 | 59.9 |
| lear | 47.91 | -45.09 | 13.72 | 42.9 |
| ridge | 48.79 | -46.40 | 14.68 | 44.1 |
| epf_naive | 53.15 | -38.42 | 15.76 | 53.4 |
| xgboost_full | 53.97 | -52.65 | 14.35 | 47.1 |
| lightgbm_full | 55.29 | -54.02 | 14.92 | 43.7 |
| yesterday | 56.48 | -43.19 | 16.47 | 50.5 |
| xgboost | 57.94 | -56.96 | 15.05 | 39.9 |
| lightgbm | 61.42 | -60.88 | 16.06 | 40.1 |
| last_week | 68.94 | -62.65 | 18.19 | 47.7 |
