# Leaderboard

15 models on the 912 delivery days from 2024-01-01 to 2026-06-30 that every run scored. Actual prices are read at the data cut-off of the runs, 2026-12-16T00:00:00+02:00. Prices are in EUR/MWh. The runs have 912 days and none is excluded.

- `2024-01-01_2026-07-01_20261215T231505Z`: Run 2, git 0fda3cb7a58f, data cut-off 2026-12-16T00:00:00+02:00, data 08c06e7338ff. Models: yesterday, last_week, epf_naive, ridge, ridge_henex, lear, xgboost, lightgbm, xgboost_henex, lightgbm_henex.
- `2024-01-01_2026-07-01_20261216T005044Z`: Run 3, git 8a9fbb8267b1, data cut-off 2026-12-16T00:00:00+02:00, data 08c06e7338ff. Models: yesterday, last_week, epf_naive, ridge, lear, lightgbm_henex, chronos.
- `2024-01-01_2026-07-01_20261216T015116Z`: Run 4, git c327822f8326, data cut-off 2026-12-16T00:00:00+02:00, data d58eae69617c. Models: yesterday, last_week, epf_naive, ridge, lear, ddnn, ddnn_long.
- `2024-01-01_2026-07-01_20261218T115732Z`: Run 5, git 80f1eba45690, data cut-off 2026-12-16T00:00:00+02:00, data 11d2bf37e0db. Models: yesterday, last_week, epf_naive, ridge, lear, chronos, tabpfn.
- `2024-01-01_2026-07-01_20261222T135317Z`: Run 8, git e548a5df677e, data cut-off 2026-12-16T00:00:00+02:00, data 11d2bf37e0db. Models: yesterday, last_week, epf_naive, ridge, lear, chronos, tabpfn, average.

rMAE is the MAE divided by the MAE of epf_naive, so below 1 beats the EPF naive. The pinball loss is the mean of the P10 and P90 losses, and coverage is the share of prices inside P10 to P90 (80% if the band is right). The Diebold-Mariano tests are on the daily mean absolute errors, two-sided, Newey-West variance with 7 lags, normal distribution. A model beats another when its MAE is lower with a p-value below 0.05. The p-values are not adjusted for the number of tests, so a p-value close to 0.05 is weak evidence. The best model is chosen on the same days it is tested on, so the tests of the best against each other one are somewhat optimistic.

## All common days

| model | MAE | rMAE | pinball loss | coverage % | days |
|---|---|---|---|---|---|
| average | 15.92 | 0.680 | 3.83 | 81.8 | 912 |
| chronos | 16.70 | 0.713 | 4.18 | 80.1 | 912 |
| tabpfn | 17.26 | 0.737 | 4.12 | 74.9 | 912 |
| lightgbm_henex | 17.81 | 0.761 | 4.86 | 77.6 | 912 |
| xgboost_henex | 17.85 | 0.762 | 4.83 | 77.6 | 912 |
| lightgbm | 18.31 | 0.782 | 4.97 | 77.4 | 912 |
| xgboost | 18.31 | 0.782 | 4.94 | 77.5 | 912 |
| lear | 18.51 | 0.791 | 4.77 | 78.4 | 912 |
| ddnn | 18.56 | 0.793 | 4.58 | 77.7 | 912 |
| ddnn_long | 18.67 | 0.797 | 4.62 | 78.3 | 912 |
| ridge_henex | 19.13 | 0.817 | 4.77 | 77.4 | 912 |
| ridge | 19.35 | 0.826 | 4.80 | 77.4 | 912 |
| epf_naive | 23.42 | 1.000 | 6.72 | 78.6 | 912 |
| yesterday | 23.71 | 1.013 | 6.82 | 78.9 | 912 |
| last_week | 28.31 | 1.209 | 7.93 | 78.3 | 912 |

Diebold-Mariano tests, all: statistic and, in brackets, p-value. A negative statistic means the model named first in the column header has the lower error.

| model | model vs lear | model vs epf_naive | average vs model |
|---|---|---|---|
| average | -12.14 (<0.001) | -17.96 (<0.001) |  |
| chronos | -7.09 (<0.001) | -15.75 (<0.001) | -6.63 (<0.001) |
| tabpfn | -5.21 (<0.001) | -14.53 (<0.001) | -9.08 (<0.001) |
| lightgbm_henex | -2.98 (0.003) | -14.18 (<0.001) | -9.98 (<0.001) |
| xgboost_henex | -3.01 (0.003) | -14.04 (<0.001) | -9.96 (<0.001) |
| lightgbm | -0.84 (0.401) | -12.76 (<0.001) | -11.40 (<0.001) |
| xgboost | -0.90 (0.370) | -12.98 (<0.001) | -11.72 (<0.001) |
| lear |  | -10.83 (<0.001) | -12.14 (<0.001) |
| ddnn | 0.26 (0.793) | -10.19 (<0.001) | -9.91 (<0.001) |
| ddnn_long | 0.67 (0.501) | -10.44 (<0.001) | -11.24 (<0.001) |
| ridge_henex | 2.50 (0.012) | -10.53 (<0.001) | -15.66 (<0.001) |
| ridge | 3.12 (0.002) | -9.94 (<0.001) | -15.55 (<0.001) |
| epf_naive | 10.83 (<0.001) |  | -17.96 (<0.001) |
| yesterday | 11.30 (<0.001) | 0.73 (0.466) | -20.37 (<0.001) |
| last_week | 14.24 (<0.001) | 9.95 (<0.001) | -17.99 (<0.001) |

- Beat lear: average, chronos, tabpfn, lightgbm_henex, xgboost_henex. Do not beat lear: lightgbm, xgboost, ddnn, ddnn_long, ridge_henex, ridge, epf_naive, yesterday, last_week.
- Beat epf_naive: average, chronos, tabpfn, lightgbm_henex, xgboost_henex, lightgbm, xgboost, lear, ddnn, ddnn_long, ridge_henex, ridge. Do not beat epf_naive: yesterday, last_week.
- Lowest MAE: average. Not clearly better than: no other model.

## From 2025-10-01 (15 minute prices)

| model | MAE | rMAE | pinball loss | coverage % | days |
|---|---|---|---|---|---|
| average | 16.27 | 0.643 | 3.88 | 83.6 | 273 |
| chronos | 17.20 | 0.680 | 4.35 | 82.5 | 273 |
| tabpfn | 17.51 | 0.692 | 4.13 | 74.4 | 273 |
| xgboost_henex | 18.37 | 0.726 | 4.91 | 78.1 | 273 |
| lightgbm_henex | 18.41 | 0.728 | 4.97 | 77.8 | 273 |
| xgboost | 18.73 | 0.741 | 5.05 | 78.1 | 273 |
| lightgbm | 18.91 | 0.748 | 5.11 | 77.9 | 273 |
| ddnn | 19.21 | 0.760 | 4.65 | 74.1 | 273 |
| lear | 19.35 | 0.765 | 4.80 | 77.3 | 273 |
| ddnn_long | 19.52 | 0.772 | 4.73 | 75.7 | 273 |
| ridge_henex | 20.28 | 0.802 | 4.79 | 76.8 | 273 |
| ridge | 20.46 | 0.809 | 4.85 | 77.1 | 273 |
| yesterday | 24.83 | 0.982 | 7.30 | 78.2 | 273 |
| epf_naive | 25.28 | 1.000 | 7.28 | 78.1 | 273 |
| last_week | 30.56 | 1.209 | 8.45 | 78.0 | 273 |

Diebold-Mariano tests, from 2025-10-01: statistic and, in brackets, p-value. A negative statistic means the model named first in the column header has the lower error.

| model | model vs lear | model vs epf_naive | average vs model |
|---|---|---|---|
| average | -9.66 (<0.001) | -15.64 (<0.001) |  |
| chronos | -6.13 (<0.001) | -14.22 (<0.001) | -5.98 (<0.001) |
| tabpfn | -4.80 (<0.001) | -11.91 (<0.001) | -5.93 (<0.001) |
| xgboost_henex | -3.01 (0.003) | -12.24 (<0.001) | -7.05 (<0.001) |
| lightgbm_henex | -2.52 (0.012) | -11.41 (<0.001) | -6.75 (<0.001) |
| xgboost | -1.79 (0.074) | -11.41 (<0.001) | -7.76 (<0.001) |
| lightgbm | -1.17 (0.240) | -10.46 (<0.001) | -7.84 (<0.001) |
| ddnn | -0.69 (0.488) | -10.36 (<0.001) | -8.16 (<0.001) |
| lear |  | -10.01 (<0.001) | -9.66 (<0.001) |
| ddnn_long | 0.74 (0.459) | -10.68 (<0.001) | -8.82 (<0.001) |
| ridge_henex | 2.48 (0.013) | -8.26 (<0.001) | -11.27 (<0.001) |
| ridge | 2.99 (0.003) | -7.53 (<0.001) | -11.03 (<0.001) |
| yesterday | 7.66 (<0.001) | -0.76 (0.449) | -13.47 (<0.001) |
| epf_naive | 10.01 (<0.001) |  | -15.64 (<0.001) |
| last_week | 10.64 (<0.001) | 5.77 (<0.001) | -13.50 (<0.001) |

- Beat lear: average, chronos, tabpfn, xgboost_henex, lightgbm_henex. Do not beat lear: xgboost, lightgbm, ddnn, ddnn_long, ridge_henex, ridge, yesterday, epf_naive, last_week.
- Beat epf_naive: average, chronos, tabpfn, xgboost_henex, lightgbm_henex, xgboost, lightgbm, ddnn, lear, ddnn_long, ridge_henex, ridge. Do not beat epf_naive: yesterday, last_week.
- Lowest MAE: average. Not clearly better than: no other model.

## From 2025-11-01 (unseen by the pretrained weights)

| model | MAE | rMAE | pinball loss | coverage % | days |
|---|---|---|---|---|---|
| average | 15.71 | 0.646 | 3.78 | 83.3 | 242 |
| chronos | 16.58 | 0.682 | 4.21 | 82.0 | 242 |
| tabpfn | 17.04 | 0.701 | 4.06 | 74.1 | 242 |
| xgboost_henex | 17.78 | 0.731 | 4.76 | 79.0 | 242 |
| lightgbm_henex | 17.83 | 0.733 | 4.82 | 78.6 | 242 |
| xgboost | 18.16 | 0.747 | 4.90 | 78.8 | 242 |
| ddnn | 18.41 | 0.757 | 4.46 | 74.4 | 242 |
| lightgbm | 18.42 | 0.758 | 4.99 | 78.5 | 242 |
| lear | 18.69 | 0.769 | 4.60 | 78.4 | 242 |
| ddnn_long | 18.84 | 0.775 | 4.58 | 75.5 | 242 |
| ridge_henex | 19.87 | 0.817 | 4.61 | 78.0 | 242 |
| ridge | 20.08 | 0.826 | 4.69 | 78.1 | 242 |
| yesterday | 23.60 | 0.971 | 7.04 | 79.3 | 242 |
| epf_naive | 24.31 | 1.000 | 7.09 | 79.3 | 242 |
| last_week | 29.29 | 1.205 | 8.17 | 79.4 | 242 |

Diebold-Mariano tests, from 2025-11-01: statistic and, in brackets, p-value. A negative statistic means the model named first in the column header has the lower error.

| model | model vs lear | model vs epf_naive | average vs model |
|---|---|---|---|
| average | -8.43 (<0.001) | -15.23 (<0.001) |  |
| chronos | -5.47 (<0.001) | -13.67 (<0.001) | -5.20 (<0.001) |
| tabpfn | -3.91 (<0.001) | -11.30 (<0.001) | -5.85 (<0.001) |
| xgboost_henex | -2.51 (0.012) | -11.64 (<0.001) | -6.29 (<0.001) |
| lightgbm_henex | -2.07 (0.038) | -10.77 (<0.001) | -6.00 (<0.001) |
| xgboost | -1.36 (0.173) | -10.99 (<0.001) | -7.13 (<0.001) |
| ddnn | -1.42 (0.155) | -10.03 (<0.001) | -7.20 (<0.001) |
| lightgbm | -0.67 (0.505) | -9.99 (<0.001) | -7.30 (<0.001) |
| lear |  | -9.49 (<0.001) | -8.43 (<0.001) |
| ddnn_long | 0.60 (0.550) | -10.20 (<0.001) | -7.77 (<0.001) |
| ridge_henex | 2.96 (0.003) | -7.74 (<0.001) | -10.67 (<0.001) |
| ridge | 3.54 (<0.001) | -6.79 (<0.001) | -10.55 (<0.001) |
| yesterday | 6.91 (<0.001) | -1.18 (0.238) | -13.50 (<0.001) |
| epf_naive | 9.49 (<0.001) |  | -15.23 (<0.001) |
| last_week | 9.73 (<0.001) | 5.12 (<0.001) | -12.51 (<0.001) |

- Beat lear: average, chronos, tabpfn, xgboost_henex, lightgbm_henex. Do not beat lear: xgboost, ddnn, lightgbm, ddnn_long, ridge_henex, ridge, yesterday, epf_naive, last_week.
- Beat epf_naive: average, chronos, tabpfn, xgboost_henex, lightgbm_henex, xgboost, ddnn, lightgbm, lear, ddnn_long, ridge_henex, ridge. Do not beat epf_naive: yesterday, last_week.
- Lowest MAE: average. Not clearly better than: no other model.

## Price regimes

All common days, each interval in one regime. A spike is a price above the 95% quantile of the prices of the 365 days before its delivery day, so the threshold is known when the forecast is issued. Bias is the mean of forecast minus actual. The regime of an interval is only known from its price, and choosing intervals by the outcome makes the errors in the tails look large for every honest forecast (the forecaster's dilemma, Lerch et al., Statistical Science 32(1), 2017). Use these tables to see where the models differ, not to select a model.

### Negative or zero prices (price <= 0)

4019 intervals on 181 days.

| model | MAE | bias | pinball loss | coverage % |
|---|---|---|---|---|
| tabpfn | 5.50 | 4.78 | 1.68 | 79.7 |
| average | 7.89 | 7.09 | 2.31 | 83.8 |
| chronos | 10.68 | 9.39 | 3.07 | 81.4 |
| lightgbm_henex | 11.74 | 10.96 | 4.31 | 89.5 |
| lightgbm | 12.12 | 11.05 | 4.35 | 88.9 |
| xgboost | 12.19 | 10.08 | 4.25 | 88.4 |
| xgboost_henex | 12.70 | 10.38 | 4.20 | 89.1 |
| yesterday | 16.09 | 13.86 | 7.43 | 85.3 |
| epf_naive | 16.70 | 14.11 | 7.13 | 85.0 |
| ridge | 18.41 | 4.29 | 4.20 | 84.1 |
| ridge_henex | 18.41 | 5.51 | 4.12 | 84.5 |
| ddnn | 19.31 | 14.10 | 4.50 | 87.5 |
| ddnn_long | 19.81 | 14.17 | 4.85 | 87.3 |
| lear | 22.94 | 5.21 | 5.15 | 77.6 |
| last_week | 25.25 | 23.15 | 9.31 | 82.5 |

### Ordinary prices (above 0, not a spike)

78807 intervals on 912 days.

| model | MAE | bias | pinball loss | coverage % |
|---|---|---|---|---|
| average | 13.55 | 1.22 | 3.26 | 82.3 |
| chronos | 14.18 | 2.31 | 3.59 | 80.6 |
| tabpfn | 14.86 | 0.13 | 3.48 | 75.4 |
| lightgbm_henex | 15.01 | 2.03 | 3.98 | 78.7 |
| xgboost_henex | 15.12 | 2.13 | 3.98 | 78.7 |
| ddnn | 15.33 | 3.33 | 3.64 | 78.5 |
| lear | 15.38 | 1.86 | 3.87 | 80.1 |
| lightgbm | 15.41 | 1.74 | 4.09 | 78.5 |
| xgboost | 15.46 | 1.61 | 4.07 | 78.6 |
| ddnn_long | 15.57 | 2.53 | 3.68 | 79.3 |
| ridge_henex | 16.46 | 2.88 | 3.94 | 78.6 |
| ridge | 16.62 | 2.07 | 3.96 | 78.6 |
| epf_naive | 20.87 | 1.79 | 5.80 | 79.6 |
| yesterday | 20.97 | 1.38 | 5.85 | 80.1 |
| last_week | 24.77 | 1.79 | 6.71 | 79.7 |

### Spikes (above the threshold of the day)

4722 intervals on 405 days.

| model | MAE | bias | pinball loss | coverage % |
|---|---|---|---|---|
| average | 62.32 | -45.51 | 14.57 | 71.8 |
| chronos | 63.94 | -41.24 | 14.99 | 71.9 |
| ridge_henex | 64.28 | -45.22 | 19.15 | 51.4 |
| ridge | 65.61 | -47.96 | 19.30 | 50.6 |
| lear | 67.04 | -55.25 | 19.42 | 50.0 |
| tabpfn | 67.20 | -49.78 | 16.88 | 62.6 |
| xgboost_henex | 67.82 | -52.86 | 19.46 | 50.3 |
| ddnn_long | 69.28 | -57.55 | 20.07 | 53.8 |
| lightgbm_henex | 69.79 | -56.84 | 19.93 | 50.3 |
| xgboost | 70.95 | -57.79 | 20.00 | 50.2 |
| epf_naive | 71.59 | -26.13 | 21.74 | 55.5 |
| lightgbm | 71.94 | -59.99 | 20.23 | 50.1 |
| ddnn | 71.96 | -58.92 | 20.36 | 56.4 |
| yesterday | 75.94 | -35.36 | 22.42 | 54.7 |
| last_week | 90.01 | -50.60 | 27.14 | 52.0 |
