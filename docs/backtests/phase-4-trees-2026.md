Run 1, git 0fda3cb7a58f, data cut-off 2026-12-16T00:00:00+02:00, data c6d1411e4ded

# Backtest 2026-01-01 to 2026-07-01

Delivery days from 2026-01-01 up to, not including, 2026-07-01: 181 days, 181 scored and 0 excluded. A day is excluded for every model when a forecast, a band or an actual price is missing. Each forecast is issued at 10:00 Athens time on the day before, and only uses what was known then. Prices are in EUR/MWh.

## Scores

rMAE is the MAE divided by the MAE of epf_naive on the same intervals, so below 1 beats the EPF naive.

| scope | model | MAE | RMSE | rMAE | days |
|---|---|---|---|---|---|
| all | yesterday | 24.61 | 38.63 | 0.994 | 181 |
| all | last_week | 29.48 | 45.00 | 1.190 | 181 |
| all | epf_naive | 24.77 | 38.32 | 1.000 | 181 |
| all | ridge | 20.59 | 28.33 | 0.831 | 181 |
| all | ridge_full | 20.24 | 27.72 | 0.817 | 181 |
| all | lear | 19.48 | 27.55 | 0.786 | 181 |
| all | xgboost | 18.86 | 28.46 | 0.761 | 181 |
| all | lightgbm | 19.23 | 29.25 | 0.776 | 181 |
| all | xgboost_full | 18.26 | 27.59 | 0.737 | 181 |
| all | lightgbm_full | 18.15 | 27.85 | 0.733 | 181 |
| 2026 | yesterday | 24.61 | 38.63 | 0.994 | 181 |
| 2026 | last_week | 29.48 | 45.00 | 1.190 | 181 |
| 2026 | epf_naive | 24.77 | 38.32 | 1.000 | 181 |
| 2026 | ridge | 20.59 | 28.33 | 0.831 | 181 |
| 2026 | ridge_full | 20.24 | 27.72 | 0.817 | 181 |
| 2026 | lear | 19.48 | 27.55 | 0.786 | 181 |
| 2026 | xgboost | 18.86 | 28.46 | 0.761 | 181 |
| 2026 | lightgbm | 19.23 | 29.25 | 0.776 | 181 |
| 2026 | xgboost_full | 18.26 | 27.59 | 0.737 | 181 |
| 2026 | lightgbm_full | 18.15 | 27.85 | 0.733 | 181 |
| from 2025-10-01 | yesterday | 24.61 | 38.63 | 0.994 | 181 |
| from 2025-10-01 | last_week | 29.48 | 45.00 | 1.190 | 181 |
| from 2025-10-01 | epf_naive | 24.77 | 38.32 | 1.000 | 181 |
| from 2025-10-01 | ridge | 20.59 | 28.33 | 0.831 | 181 |
| from 2025-10-01 | ridge_full | 20.24 | 27.72 | 0.817 | 181 |
| from 2025-10-01 | lear | 19.48 | 27.55 | 0.786 | 181 |
| from 2025-10-01 | xgboost | 18.86 | 28.46 | 0.761 | 181 |
| from 2025-10-01 | lightgbm | 19.23 | 29.25 | 0.776 | 181 |
| from 2025-10-01 | xgboost_full | 18.26 | 27.59 | 0.737 | 181 |
| from 2025-10-01 | lightgbm_full | 18.15 | 27.85 | 0.733 | 181 |

## MAE per hour

The hour is the Brussels hour of the delivery day.

| hour | yesterday | last_week | epf_naive | ridge | ridge_full | lear | xgboost | lightgbm | xgboost_full | lightgbm_full |
|---|---|---|---|---|---|---|---|---|---|---|
| 00 | 19.26 | 23.92 | 21.76 | 15.43 | 15.72 | 12.22 | 15.48 | 15.54 | 14.74 | 14.33 |
| 01 | 16.05 | 19.82 | 18.42 | 14.34 | 14.62 | 10.46 | 13.30 | 13.31 | 12.72 | 12.30 |
| 02 | 16.65 | 20.41 | 18.87 | 15.65 | 15.40 | 12.10 | 13.62 | 13.53 | 13.07 | 12.69 |
| 03 | 17.22 | 20.97 | 19.82 | 15.89 | 15.47 | 12.53 | 13.51 | 13.40 | 13.22 | 12.85 |
| 04 | 17.74 | 21.79 | 20.22 | 15.96 | 16.16 | 12.47 | 14.34 | 14.34 | 13.81 | 13.92 |
| 05 | 17.50 | 20.92 | 18.68 | 14.94 | 15.33 | 13.60 | 14.33 | 14.67 | 13.98 | 14.02 |
| 06 | 25.85 | 25.41 | 23.81 | 18.33 | 18.02 | 16.71 | 18.51 | 19.00 | 17.29 | 17.09 |
| 07 | 35.25 | 37.57 | 33.23 | 24.63 | 23.79 | 23.84 | 24.71 | 25.45 | 22.94 | 23.45 |
| 08 | 38.03 | 47.32 | 40.76 | 30.25 | 29.37 | 32.50 | 28.67 | 29.66 | 27.44 | 28.48 |
| 09 | 27.00 | 34.23 | 25.00 | 24.70 | 24.14 | 26.63 | 20.60 | 21.17 | 19.46 | 19.29 |
| 10 | 24.09 | 30.91 | 22.29 | 20.81 | 19.82 | 21.96 | 16.66 | 17.44 | 16.07 | 15.22 |
| 11 | 24.96 | 30.37 | 24.79 | 21.22 | 20.05 | 20.39 | 17.51 | 17.91 | 16.77 | 16.36 |
| 12 | 21.91 | 28.08 | 21.54 | 19.68 | 18.52 | 18.05 | 16.13 | 16.52 | 15.85 | 15.18 |
| 13 | 20.84 | 27.27 | 20.13 | 18.72 | 18.25 | 17.81 | 15.70 | 15.97 | 15.91 | 15.15 |
| 14 | 24.32 | 31.18 | 23.77 | 21.83 | 21.37 | 22.36 | 18.91 | 19.66 | 19.33 | 18.85 |
| 15 | 27.77 | 36.01 | 27.78 | 24.58 | 25.02 | 26.84 | 21.83 | 22.08 | 21.72 | 21.60 |
| 16 | 34.06 | 38.91 | 31.62 | 27.66 | 28.96 | 29.95 | 25.50 | 26.00 | 25.50 | 25.63 |
| 17 | 32.00 | 37.34 | 31.06 | 26.85 | 26.35 | 25.15 | 25.39 | 26.17 | 25.44 | 25.15 |
| 18 | 29.63 | 34.36 | 27.94 | 23.63 | 23.86 | 22.03 | 22.39 | 23.56 | 21.89 | 22.03 |
| 19 | 31.76 | 36.57 | 31.54 | 24.95 | 25.50 | 21.95 | 23.68 | 24.27 | 23.07 | 23.51 |
| 20 | 29.72 | 34.58 | 29.90 | 24.56 | 23.92 | 22.85 | 23.01 | 22.89 | 21.79 | 22.10 |
| 21 | 24.40 | 28.14 | 25.40 | 19.42 | 18.09 | 17.60 | 19.27 | 19.03 | 18.17 | 18.20 |
| 22 | 17.68 | 20.93 | 18.66 | 14.97 | 13.48 | 13.42 | 14.71 | 14.78 | 14.07 | 14.11 |
| 23 | 17.02 | 20.35 | 17.51 | 15.12 | 14.45 | 14.04 | 14.92 | 15.20 | 14.04 | 14.08 |

## Prediction intervals

The band of a day is the forecast plus the 10% and 90% quantiles of the model's own errors (actual minus forecast) in the 56 days before it, per Brussels hour. The pinball loss is the mean of the P10 and P90 losses. Coverage is the share of prices inside P10 to P90, 80% if the band is right.

| scope | model | pinball loss | coverage % |
|---|---|---|---|
| all | yesterday | 7.41 | 76.9 |
| all | last_week | 8.43 | 78.1 |
| all | epf_naive | 7.34 | 77.5 |
| all | ridge | 4.88 | 76.9 |
| all | ridge_full | 4.78 | 77.4 |
| all | lear | 4.74 | 76.5 |
| all | xgboost | 5.11 | 76.9 |
| all | lightgbm | 5.25 | 76.9 |
| all | xgboost_full | 4.97 | 77.6 |
| all | lightgbm_full | 4.99 | 77.0 |
| from 2025-10-01 | yesterday | 7.41 | 76.9 |
| from 2025-10-01 | last_week | 8.43 | 78.1 |
| from 2025-10-01 | epf_naive | 7.34 | 77.5 |
| from 2025-10-01 | ridge | 4.88 | 76.9 |
| from 2025-10-01 | ridge_full | 4.78 | 77.4 |
| from 2025-10-01 | lear | 4.74 | 76.5 |
| from 2025-10-01 | xgboost | 5.11 | 76.9 |
| from 2025-10-01 | lightgbm | 5.25 | 76.9 |
| from 2025-10-01 | xgboost_full | 4.97 | 77.6 |
| from 2025-10-01 | lightgbm_full | 4.99 | 77.0 |

## Fallback days

Days on which a feature of the model was missing, so its forecast is the EPF naive forecast.

| model | days |
|---|---|
| ridge | 0 |
| ridge_full | 1 |
| lear | 0 |
| xgboost | 0 |
| lightgbm | 0 |
| xgboost_full | 1 |
| lightgbm_full | 1 |

## Penalties

The Ridge penalty chosen before each block of 7 days, and how often.

| model | penalty | blocks |
|---|---|---|
| ridge | 0.1 | 2 |
| ridge | 10 | 2 |
| ridge | 100 | 13 |
| ridge | 1000 | 9 |
| ridge_full | 0.1 | 1 |
| ridge_full | 100 | 21 |
| ridge_full | 1000 | 4 |

## Inputs kept

The mean number of inputs (of 247) with a non-zero weight in a LEAR slot model, over the blocks of 7 days.

| model | inputs kept |
|---|---|
| lear | 62.1 |

## Trees

The number of trees chosen before each block of 7 days that is scored, by early stopping (at most 2000): the minimum, the median and the maximum over the blocks. A maximum of 2000 means the search hit its upper limit.

| model | minimum | median | maximum |
|---|---|---|---|
| xgboost | 33 | 139.5 | 493 |
| lightgbm | 29 | 122 | 538 |
| xgboost_full | 36 | 163.5 | 601 |
| lightgbm_full | 23 | 239 | 514 |

## Training days

The number of complete training days before each block of 7 days that is scored: the minimum and the median over the blocks. A comparison between two variants is only fair when these are close.

| model | minimum | median |
|---|---|---|
| ridge | 363 | 365 |
| ridge_full | 362 | 364 |
| lear | 724 | 726 |
| xgboost | 724 | 726 |
| lightgbm | 724 | 726 |
| xgboost_full | 369 | 456.5 |
| lightgbm_full | 369 | 456.5 |

## Diebold-Mariano tests

On the daily mean absolute errors, two-sided, Newey-West variance with 7 lags, normal distribution. Each model is tested against epf_naive, each other Ridge, LEAR or tree model against ridge, and each tree model against lear when it is in the run. A negative statistic means the first model is better. A p-value below 0.05 means the difference is unlikely to be chance.

| pair | statistic | p-value | reading |
|---|---|---|---|
| yesterday vs epf_naive | -0.23 | 0.821 | No clear difference between yesterday and epf_naive. |
| last_week vs epf_naive | 3.75 | <0.001 | epf_naive has the lower error, and the difference is unlikely to be chance. |
| ridge vs epf_naive | -6.52 | <0.001 | ridge has the lower error, and the difference is unlikely to be chance. |
| ridge_full vs epf_naive | -7.90 | <0.001 | ridge_full has the lower error, and the difference is unlikely to be chance. |
| lear vs epf_naive | -7.97 | <0.001 | lear has the lower error, and the difference is unlikely to be chance. |
| xgboost vs epf_naive | -10.24 | <0.001 | xgboost has the lower error, and the difference is unlikely to be chance. |
| lightgbm vs epf_naive | -9.27 | <0.001 | lightgbm has the lower error, and the difference is unlikely to be chance. |
| xgboost_full vs epf_naive | -11.09 | <0.001 | xgboost_full has the lower error, and the difference is unlikely to be chance. |
| lightgbm_full vs epf_naive | -10.90 | <0.001 | lightgbm_full has the lower error, and the difference is unlikely to be chance. |
| ridge_full vs ridge | -1.26 | 0.208 | No clear difference between ridge_full and ridge. |
| lear vs ridge | -2.79 | 0.005 | lear has the lower error, and the difference is unlikely to be chance. |
| xgboost vs ridge | -4.39 | <0.001 | xgboost has the lower error, and the difference is unlikely to be chance. |
| lightgbm vs ridge | -3.05 | 0.002 | lightgbm has the lower error, and the difference is unlikely to be chance. |
| xgboost_full vs ridge | -4.70 | <0.001 | xgboost_full has the lower error, and the difference is unlikely to be chance. |
| lightgbm_full vs ridge | -5.10 | <0.001 | lightgbm_full has the lower error, and the difference is unlikely to be chance. |
| xgboost vs lear | -1.35 | 0.177 | No clear difference between xgboost and lear. |
| lightgbm vs lear | -0.52 | 0.605 | No clear difference between lightgbm and lear. |
| xgboost_full vs lear | -2.48 | 0.013 | xgboost_full has the lower error, and the difference is unlikely to be chance. |
| lightgbm_full vs lear | -3.00 | 0.003 | lightgbm_full has the lower error, and the difference is unlikely to be chance. |
