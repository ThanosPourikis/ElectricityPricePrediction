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
