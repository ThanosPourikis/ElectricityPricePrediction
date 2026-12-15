Run 2, git 0fda3cb7a58f, data cut-off 2026-12-16T00:00:00+02:00, data 08c06e7338ff

# Backtest 2024-01-01 to 2026-07-01

Delivery days from 2024-01-01 up to, not including, 2026-07-01: 912 days, 912 scored and 0 excluded. A day is excluded for every model when a forecast, a band or an actual price is missing. Each forecast is issued at 10:00 Athens time on the day before, and only uses what was known then. Prices are in EUR/MWh.

## Scores

rMAE is the MAE divided by the MAE of epf_naive on the same intervals, so below 1 beats the EPF naive.

| scope | model | MAE | RMSE | rMAE | days |
|---|---|---|---|---|---|
| all | yesterday | 23.71 | 40.27 | 1.013 | 912 |
| all | last_week | 28.31 | 47.50 | 1.209 | 912 |
| all | epf_naive | 23.42 | 39.52 | 1.000 | 912 |
| all | ridge | 19.35 | 31.13 | 0.826 | 912 |
| all | ridge_henex | 19.13 | 30.90 | 0.817 | 912 |
| all | lear | 18.51 | 30.78 | 0.791 | 912 |
| all | xgboost | 18.31 | 31.28 | 0.782 | 912 |
| all | lightgbm | 18.31 | 31.55 | 0.782 | 912 |
| all | xgboost_henex | 17.85 | 30.35 | 0.762 | 912 |
| all | lightgbm_henex | 17.81 | 30.85 | 0.761 | 912 |
| 2024 | yesterday | 23.68 | 44.21 | 1.036 | 366 |
| 2024 | last_week | 27.15 | 52.25 | 1.188 | 366 |
| 2024 | epf_naive | 22.86 | 43.05 | 1.000 | 366 |
| 2024 | ridge | 19.10 | 35.33 | 0.835 | 366 |
| 2024 | ridge_henex | 18.95 | 35.26 | 0.829 | 366 |
| 2024 | lear | 19.08 | 35.70 | 0.835 | 366 |
| 2024 | xgboost | 18.88 | 35.89 | 0.826 | 366 |
| 2024 | lightgbm | 18.78 | 36.16 | 0.822 | 366 |
| 2024 | xgboost_henex | 18.41 | 34.89 | 0.806 | 366 |
| 2024 | lightgbm_henex | 18.33 | 35.68 | 0.802 | 366 |
| 2025 | yesterday | 23.31 | 36.76 | 1.000 | 365 |
| 2025 | last_week | 28.90 | 43.55 | 1.240 | 365 |
| 2025 | epf_naive | 23.31 | 36.28 | 1.000 | 365 |
| 2025 | ridge | 18.96 | 27.80 | 0.814 | 365 |
| 2025 | ridge_henex | 18.87 | 27.71 | 0.810 | 365 |
| 2025 | lear | 17.45 | 26.69 | 0.749 | 365 |
| 2025 | xgboost | 17.43 | 27.44 | 0.748 | 365 |
| 2025 | lightgbm | 17.34 | 27.45 | 0.744 | 365 |
| 2025 | xgboost_henex | 16.97 | 26.55 | 0.728 | 365 |
| 2025 | lightgbm_henex | 16.89 | 26.63 | 0.725 | 365 |
| 2026 | yesterday | 24.61 | 38.63 | 0.994 | 181 |
| 2026 | last_week | 29.48 | 45.00 | 1.190 | 181 |
| 2026 | epf_naive | 24.77 | 38.32 | 1.000 | 181 |
| 2026 | ridge | 20.63 | 28.28 | 0.833 | 181 |
| 2026 | ridge_henex | 20.01 | 27.34 | 0.808 | 181 |
| 2026 | lear | 19.50 | 27.54 | 0.787 | 181 |
| 2026 | xgboost | 18.92 | 28.42 | 0.764 | 181 |
| 2026 | lightgbm | 19.31 | 29.20 | 0.779 | 181 |
| 2026 | xgboost_henex | 18.49 | 27.51 | 0.746 | 181 |
| 2026 | lightgbm_henex | 18.63 | 28.14 | 0.752 | 181 |
| before 2025-10-01 | yesterday | 23.24 | 40.72 | 1.027 | 639 |
| before 2025-10-01 | last_week | 27.35 | 47.97 | 1.209 | 639 |
| before 2025-10-01 | epf_naive | 22.62 | 39.75 | 1.000 | 639 |
| before 2025-10-01 | ridge | 18.87 | 32.13 | 0.834 | 639 |
| before 2025-10-01 | ridge_henex | 18.64 | 31.96 | 0.824 | 639 |
| before 2025-10-01 | lear | 18.15 | 31.76 | 0.803 | 639 |
| before 2025-10-01 | xgboost | 18.13 | 32.28 | 0.801 | 639 |
| before 2025-10-01 | lightgbm | 18.05 | 32.53 | 0.798 | 639 |
| before 2025-10-01 | xgboost_henex | 17.63 | 31.34 | 0.780 | 639 |
| before 2025-10-01 | lightgbm_henex | 17.56 | 31.90 | 0.776 | 639 |
| from 2025-10-01 | yesterday | 24.83 | 39.19 | 0.982 | 273 |
| from 2025-10-01 | last_week | 30.56 | 46.41 | 1.209 | 273 |
| from 2025-10-01 | epf_naive | 25.28 | 38.98 | 1.000 | 273 |
| from 2025-10-01 | ridge | 20.46 | 28.65 | 0.809 | 273 |
| from 2025-10-01 | ridge_henex | 20.28 | 28.25 | 0.802 | 273 |
| from 2025-10-01 | lear | 19.35 | 28.35 | 0.765 | 273 |
| from 2025-10-01 | xgboost | 18.73 | 28.82 | 0.741 | 273 |
| from 2025-10-01 | lightgbm | 18.91 | 29.14 | 0.748 | 273 |
| from 2025-10-01 | xgboost_henex | 18.37 | 27.87 | 0.726 | 273 |
| from 2025-10-01 | lightgbm_henex | 18.41 | 28.25 | 0.728 | 273 |

## MAE per hour

The hour is the Brussels hour of the delivery day.

| hour | yesterday | last_week | epf_naive | ridge | ridge_henex | lear | xgboost | lightgbm | xgboost_henex | lightgbm_henex |
|---|---|---|---|---|---|---|---|---|---|---|
| 00 | 13.77 | 17.32 | 15.43 | 11.40 | 11.33 | 8.97 | 11.34 | 11.25 | 11.00 | 10.80 |
| 01 | 13.22 | 16.45 | 14.92 | 11.27 | 11.16 | 9.18 | 10.94 | 10.94 | 10.59 | 10.56 |
| 02 | 13.06 | 16.24 | 14.75 | 11.50 | 11.40 | 10.13 | 11.25 | 11.26 | 11.00 | 10.84 |
| 03 | 13.43 | 16.86 | 15.25 | 11.77 | 11.46 | 10.40 | 11.42 | 11.34 | 11.18 | 11.09 |
| 04 | 13.36 | 16.88 | 14.91 | 11.88 | 11.57 | 10.34 | 11.45 | 11.42 | 11.10 | 11.12 |
| 05 | 14.09 | 16.78 | 14.46 | 12.27 | 11.90 | 11.46 | 11.59 | 11.60 | 11.27 | 11.14 |
| 06 | 22.91 | 21.80 | 19.18 | 16.19 | 15.43 | 15.36 | 15.73 | 15.67 | 15.33 | 14.97 |
| 07 | 32.31 | 32.88 | 26.91 | 21.72 | 21.41 | 21.37 | 21.57 | 21.64 | 21.27 | 21.21 |
| 08 | 32.25 | 36.15 | 30.01 | 22.15 | 22.12 | 22.96 | 22.03 | 21.99 | 21.88 | 21.62 |
| 09 | 27.67 | 31.87 | 26.10 | 19.99 | 19.60 | 21.04 | 18.81 | 18.78 | 18.60 | 18.53 |
| 10 | 24.97 | 31.40 | 24.07 | 18.87 | 18.72 | 19.75 | 17.95 | 17.77 | 17.51 | 17.38 |
| 11 | 24.59 | 31.25 | 24.34 | 18.60 | 18.20 | 18.84 | 18.02 | 17.95 | 17.52 | 17.39 |
| 12 | 22.84 | 28.95 | 22.95 | 17.99 | 17.51 | 18.20 | 16.94 | 16.91 | 16.56 | 16.36 |
| 13 | 21.81 | 26.84 | 20.94 | 17.50 | 17.08 | 18.42 | 16.19 | 16.08 | 15.94 | 15.77 |
| 14 | 24.05 | 28.88 | 22.70 | 18.93 | 18.81 | 19.72 | 18.01 | 18.08 | 17.75 | 17.82 |
| 15 | 26.19 | 30.64 | 23.87 | 20.98 | 21.03 | 21.83 | 19.58 | 19.57 | 19.46 | 19.30 |
| 16 | 32.45 | 35.53 | 30.38 | 25.68 | 26.39 | 25.11 | 23.56 | 23.64 | 23.23 | 23.36 |
| 17 | 31.38 | 35.33 | 30.50 | 26.18 | 25.69 | 24.18 | 23.66 | 24.20 | 22.90 | 23.33 |
| 18 | 37.15 | 45.06 | 36.23 | 31.84 | 31.57 | 29.25 | 29.55 | 29.88 | 28.78 | 29.07 |
| 19 | 43.05 | 52.55 | 42.41 | 38.86 | 38.94 | 34.41 | 35.65 | 35.74 | 34.16 | 34.63 |
| 20 | 35.07 | 44.07 | 36.77 | 32.10 | 32.06 | 29.70 | 29.55 | 29.63 | 28.23 | 28.66 |
| 21 | 21.84 | 29.15 | 24.31 | 20.71 | 20.32 | 18.87 | 19.37 | 19.22 | 18.62 | 18.63 |
| 22 | 14.65 | 19.67 | 16.51 | 13.66 | 13.30 | 12.60 | 13.24 | 13.04 | 12.97 | 12.57 |
| 23 | 13.03 | 16.86 | 14.11 | 12.30 | 12.10 | 12.18 | 11.93 | 11.72 | 11.62 | 11.36 |

## Prediction intervals

The band of a day is the forecast plus the 10% and 90% quantiles of the model's own errors (actual minus forecast) in the 56 days before it, per Brussels hour. The pinball loss is the mean of the P10 and P90 losses. Coverage is the share of prices inside P10 to P90, 80% if the band is right.

| scope | model | pinball loss | coverage % |
|---|---|---|---|
| all | yesterday | 6.82 | 78.9 |
| all | last_week | 7.93 | 78.3 |
| all | epf_naive | 6.72 | 78.6 |
| all | ridge | 4.80 | 77.4 |
| all | ridge_henex | 4.77 | 77.4 |
| all | lear | 4.77 | 78.4 |
| all | xgboost | 4.94 | 77.5 |
| all | lightgbm | 4.97 | 77.4 |
| all | xgboost_henex | 4.83 | 77.6 |
| all | lightgbm_henex | 4.86 | 77.6 |
| from 2025-10-01 | yesterday | 7.30 | 78.2 |
| from 2025-10-01 | last_week | 8.45 | 78.0 |
| from 2025-10-01 | epf_naive | 7.28 | 78.1 |
| from 2025-10-01 | ridge | 4.85 | 77.1 |
| from 2025-10-01 | ridge_henex | 4.79 | 76.8 |
| from 2025-10-01 | lear | 4.80 | 77.3 |
| from 2025-10-01 | xgboost | 5.05 | 78.1 |
| from 2025-10-01 | lightgbm | 5.11 | 77.9 |
| from 2025-10-01 | xgboost_henex | 4.91 | 78.1 |
| from 2025-10-01 | lightgbm_henex | 4.97 | 77.8 |

## Fallback days

Days on which a feature of the model was missing, so its forecast is the EPF naive forecast.

| model | days |
|---|---|
| ridge | 6 |
| ridge_henex | 6 |
| lear | 6 |
| xgboost | 6 |
| lightgbm | 6 |
| xgboost_henex | 6 |
| lightgbm_henex | 6 |

## Penalties

The Ridge penalty chosen before each block of 7 days, and how often.

| model | penalty | blocks |
|---|---|---|
| ridge | 0.1 | 7 |
| ridge | 1 | 1 |
| ridge | 10 | 26 |
| ridge | 100 | 49 |
| ridge | 1000 | 48 |
| ridge_henex | 0.1 | 11 |
| ridge_henex | 1 | 2 |
| ridge_henex | 10 | 12 |
| ridge_henex | 100 | 66 |
| ridge_henex | 1000 | 40 |

## Inputs kept

The mean number of inputs (of 247) with a non-zero weight in a LEAR slot model, over the blocks of 7 days.

| model | inputs kept |
|---|---|
| lear | 59.9 |

## Trees

The number of trees chosen before each block of 7 days that is scored, by early stopping (at most 2000): the minimum, the median and the maximum over the blocks. A maximum of 2000 means the search hit its upper limit.

| model | minimum | median | maximum |
|---|---|---|---|
| xgboost | 33 | 160 | 1771 |
| lightgbm | 28 | 140 | 1145 |
| xgboost_henex | 34 | 230 | 1681 |
| lightgbm_henex | 35 | 193 | 957 |

## Training days

The number of complete training days before each block of 7 days that is scored: the minimum and the median over the blocks. A comparison between two variants is only fair when these are close.

| model | minimum | median |
|---|---|---|
| ridge | 356 | 362 |
| ridge_henex | 356 | 362 |
| lear | 701 | 720 |
| xgboost | 701 | 720 |
| lightgbm | 701 | 720 |
| xgboost_henex | 701 | 720 |
| lightgbm_henex | 701 | 720 |

## Diebold-Mariano tests

On the daily mean absolute errors, two-sided, Newey-West variance with 7 lags, normal distribution. Each model is tested against epf_naive, each other Ridge, LEAR or tree model against ridge, and each tree model against lear when it is in the run. A negative statistic means the first model is better. A p-value below 0.05 means the difference is unlikely to be chance.

| pair | statistic | p-value | reading |
|---|---|---|---|
| yesterday vs epf_naive | 0.73 | 0.466 | No clear difference between yesterday and epf_naive. |
| last_week vs epf_naive | 9.95 | <0.001 | epf_naive has the lower error, and the difference is unlikely to be chance. |
| ridge vs epf_naive | -9.94 | <0.001 | ridge has the lower error, and the difference is unlikely to be chance. |
| ridge_henex vs epf_naive | -10.53 | <0.001 | ridge_henex has the lower error, and the difference is unlikely to be chance. |
| lear vs epf_naive | -10.83 | <0.001 | lear has the lower error, and the difference is unlikely to be chance. |
| xgboost vs epf_naive | -12.98 | <0.001 | xgboost has the lower error, and the difference is unlikely to be chance. |
| lightgbm vs epf_naive | -12.76 | <0.001 | lightgbm has the lower error, and the difference is unlikely to be chance. |
| xgboost_henex vs epf_naive | -14.04 | <0.001 | xgboost_henex has the lower error, and the difference is unlikely to be chance. |
| lightgbm_henex vs epf_naive | -14.18 | <0.001 | lightgbm_henex has the lower error, and the difference is unlikely to be chance. |
| ridge_henex vs ridge | -1.79 | 0.073 | No clear difference between ridge_henex and ridge. |
| lear vs ridge | -3.12 | 0.002 | lear has the lower error, and the difference is unlikely to be chance. |
| xgboost vs ridge | -4.93 | <0.001 | xgboost has the lower error, and the difference is unlikely to be chance. |
| lightgbm vs ridge | -5.05 | <0.001 | lightgbm has the lower error, and the difference is unlikely to be chance. |
| xgboost_henex vs ridge | -7.15 | <0.001 | xgboost_henex has the lower error, and the difference is unlikely to be chance. |
| lightgbm_henex vs ridge | -7.27 | <0.001 | lightgbm_henex has the lower error, and the difference is unlikely to be chance. |
| xgboost vs lear | -0.90 | 0.370 | No clear difference between xgboost and lear. |
| lightgbm vs lear | -0.84 | 0.401 | No clear difference between lightgbm and lear. |
| xgboost_henex vs lear | -3.01 | 0.003 | xgboost_henex has the lower error, and the difference is unlikely to be chance. |
| lightgbm_henex vs lear | -2.98 | 0.003 | lightgbm_henex has the lower error, and the difference is unlikely to be chance. |
