Run 4, git c327822f8326, data cut-off 2026-12-16T00:00:00+02:00, data d58eae69617c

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
| all | lear | 18.51 | 30.78 | 0.791 | 912 |
| all | ddnn | 18.56 | 31.27 | 0.793 | 912 |
| all | ddnn_long | 18.67 | 31.16 | 0.797 | 912 |
| 2024 | yesterday | 23.68 | 44.21 | 1.036 | 366 |
| 2024 | last_week | 27.15 | 52.25 | 1.188 | 366 |
| 2024 | epf_naive | 22.86 | 43.05 | 1.000 | 366 |
| 2024 | ridge | 19.10 | 35.33 | 0.835 | 366 |
| 2024 | lear | 19.08 | 35.70 | 0.835 | 366 |
| 2024 | ddnn | 19.14 | 35.79 | 0.837 | 366 |
| 2024 | ddnn_long | 18.84 | 35.72 | 0.824 | 366 |
| 2025 | yesterday | 23.31 | 36.76 | 1.000 | 365 |
| 2025 | last_week | 28.90 | 43.55 | 1.240 | 365 |
| 2025 | epf_naive | 23.31 | 36.28 | 1.000 | 365 |
| 2025 | ridge | 18.96 | 27.80 | 0.814 | 365 |
| 2025 | lear | 17.45 | 26.69 | 0.749 | 365 |
| 2025 | ddnn | 17.63 | 27.94 | 0.757 | 365 |
| 2025 | ddnn_long | 18.01 | 27.61 | 0.773 | 365 |
| 2026 | yesterday | 24.61 | 38.63 | 0.994 | 181 |
| 2026 | last_week | 29.48 | 45.00 | 1.190 | 181 |
| 2026 | epf_naive | 24.77 | 38.32 | 1.000 | 181 |
| 2026 | ridge | 20.63 | 28.28 | 0.833 | 181 |
| 2026 | lear | 19.50 | 27.54 | 0.787 | 181 |
| 2026 | ddnn | 19.27 | 27.62 | 0.778 | 181 |
| 2026 | ddnn_long | 19.63 | 27.85 | 0.793 | 181 |
| before 2025-10-01 | yesterday | 23.24 | 40.72 | 1.027 | 639 |
| before 2025-10-01 | last_week | 27.35 | 47.97 | 1.209 | 639 |
| before 2025-10-01 | epf_naive | 22.62 | 39.75 | 1.000 | 639 |
| before 2025-10-01 | ridge | 18.87 | 32.13 | 0.834 | 639 |
| before 2025-10-01 | lear | 18.15 | 31.76 | 0.803 | 639 |
| before 2025-10-01 | ddnn | 18.29 | 32.24 | 0.808 | 639 |
| before 2025-10-01 | ddnn_long | 18.30 | 32.16 | 0.809 | 639 |
| from 2025-10-01 | yesterday | 24.83 | 39.19 | 0.982 | 273 |
| from 2025-10-01 | last_week | 30.56 | 46.41 | 1.209 | 273 |
| from 2025-10-01 | epf_naive | 25.28 | 38.98 | 1.000 | 273 |
| from 2025-10-01 | ridge | 20.46 | 28.65 | 0.809 | 273 |
| from 2025-10-01 | lear | 19.35 | 28.35 | 0.765 | 273 |
| from 2025-10-01 | ddnn | 19.21 | 28.88 | 0.760 | 273 |
| from 2025-10-01 | ddnn_long | 19.52 | 28.71 | 0.772 | 273 |

## MAE per hour

The hour is the Brussels hour of the delivery day.

| hour | yesterday | last_week | epf_naive | ridge | lear | ddnn | ddnn_long |
|---|---|---|---|---|---|---|---|
| 00 | 13.77 | 17.32 | 15.43 | 11.40 | 8.97 | 10.63 | 10.85 |
| 01 | 13.22 | 16.45 | 14.92 | 11.27 | 9.18 | 10.18 | 10.65 |
| 02 | 13.06 | 16.24 | 14.75 | 11.50 | 10.13 | 10.30 | 10.89 |
| 03 | 13.43 | 16.86 | 15.25 | 11.77 | 10.40 | 10.35 | 11.06 |
| 04 | 13.36 | 16.88 | 14.91 | 11.88 | 10.34 | 10.46 | 10.90 |
| 05 | 14.09 | 16.78 | 14.46 | 12.27 | 11.46 | 11.23 | 11.45 |
| 06 | 22.91 | 21.80 | 19.18 | 16.19 | 15.36 | 15.10 | 14.97 |
| 07 | 32.31 | 32.88 | 26.91 | 21.72 | 21.37 | 21.20 | 21.23 |
| 08 | 32.25 | 36.15 | 30.01 | 22.15 | 22.96 | 22.70 | 22.97 |
| 09 | 27.67 | 31.87 | 26.10 | 19.99 | 21.04 | 20.41 | 20.52 |
| 10 | 24.97 | 31.40 | 24.07 | 18.87 | 19.75 | 18.92 | 19.46 |
| 11 | 24.59 | 31.25 | 24.34 | 18.60 | 18.84 | 18.12 | 18.56 |
| 12 | 22.84 | 28.95 | 22.95 | 17.99 | 18.20 | 17.24 | 17.50 |
| 13 | 21.81 | 26.84 | 20.94 | 17.50 | 18.42 | 16.91 | 17.27 |
| 14 | 24.05 | 28.88 | 22.70 | 18.93 | 19.72 | 19.38 | 19.36 |
| 15 | 26.19 | 30.64 | 23.87 | 20.98 | 21.83 | 22.34 | 22.08 |
| 16 | 32.45 | 35.53 | 30.38 | 25.68 | 25.11 | 25.65 | 24.88 |
| 17 | 31.38 | 35.33 | 30.50 | 26.18 | 24.18 | 24.88 | 24.53 |
| 18 | 37.15 | 45.06 | 36.23 | 31.84 | 29.25 | 29.62 | 29.08 |
| 19 | 43.05 | 52.55 | 42.41 | 38.86 | 34.41 | 35.14 | 34.22 |
| 20 | 35.07 | 44.07 | 36.77 | 32.10 | 29.70 | 30.32 | 29.91 |
| 21 | 21.84 | 29.15 | 24.31 | 20.71 | 18.87 | 19.32 | 19.91 |
| 22 | 14.65 | 19.67 | 16.51 | 13.66 | 12.60 | 13.30 | 13.62 |
| 23 | 13.03 | 16.86 | 14.11 | 12.30 | 12.18 | 11.84 | 12.10 |

## Prediction intervals

The band of a day is the forecast plus the 10% and 90% quantiles of the model's own errors (actual minus forecast) in the 56 days before it, per Brussels hour. The pinball loss is the mean of the P10 and P90 losses. Coverage is the share of prices inside P10 to P90, 80% if the band is right. ddnn, ddnn_long have its own band: the 10%, 50% and 90% quantiles of its forecast distribution, and the band of the EPF naive forecast on a day that fell back.

| scope | model | pinball loss | coverage % |
|---|---|---|---|
| all | yesterday | 6.82 | 78.9 |
| all | last_week | 7.93 | 78.3 |
| all | epf_naive | 6.72 | 78.6 |
| all | ridge | 4.80 | 77.4 |
| all | lear | 4.77 | 78.4 |
| all | ddnn | 4.58 | 77.7 |
| all | ddnn_long | 4.62 | 78.3 |
| from 2025-10-01 | yesterday | 7.30 | 78.2 |
| from 2025-10-01 | last_week | 8.45 | 78.0 |
| from 2025-10-01 | epf_naive | 7.28 | 78.1 |
| from 2025-10-01 | ridge | 4.85 | 77.1 |
| from 2025-10-01 | lear | 4.80 | 77.3 |
| from 2025-10-01 | ddnn | 4.65 | 74.1 |
| from 2025-10-01 | ddnn_long | 4.73 | 75.7 |

## Fallback days

Days on which a feature of the model was missing, so its forecast is the EPF naive forecast.

| model | days |
|---|---|
| ridge | 6 |
| lear | 6 |
| ddnn | 6 |
| ddnn_long | 6 |

## Penalties

The Ridge penalty chosen before each block of 7 days, and how often.

| model | penalty | blocks |
|---|---|---|
| ridge | 0.1 | 7 |
| ridge | 1 | 1 |
| ridge | 10 | 26 |
| ridge | 100 | 49 |
| ridge | 1000 | 48 |

## Inputs kept

The mean number of inputs (of 247) with a non-zero weight in a LEAR slot model, over the blocks of 7 days.

| model | inputs kept |
|---|---|
| lear | 59.9 |

## Epochs

The number of epochs of the weights a DDNN kept (the best epoch of each member, averaged over its members), per block of 7 days that is scored: the minimum, the median and the maximum over the blocks. A maximum near 1500 means the training hit its upper limit.

| model | minimum | median | maximum |
|---|---|---|---|
| ddnn | 25.0 | 38.0 | 78.8 |
| ddnn_long | 38.0 | 57.5 | 89.2 |

## Training days

The number of complete training days before each block of 7 days that is scored: the minimum and the median over the blocks. A comparison between two variants is only fair when these are close.

| model | minimum | median |
|---|---|---|
| ridge | 356 | 362 |
| lear | 701 | 720 |
| ddnn | 701 | 720 |
| ddnn_long | 1111 | 1418 |

## Diebold-Mariano tests

On the daily mean absolute errors, two-sided, Newey-West variance with 7 lags, normal distribution. Each model is tested against epf_naive, each other Ridge, LEAR or tree model against ridge, and each tree model against lear when it is in the run. A negative statistic means the first model is better. A p-value below 0.05 means the difference is unlikely to be chance.

| pair | statistic | p-value | reading |
|---|---|---|---|
| yesterday vs epf_naive | 0.73 | 0.466 | No clear difference between yesterday and epf_naive. |
| last_week vs epf_naive | 9.95 | <0.001 | epf_naive has the lower error, and the difference is unlikely to be chance. |
| ridge vs epf_naive | -9.94 | <0.001 | ridge has the lower error, and the difference is unlikely to be chance. |
| lear vs epf_naive | -10.83 | <0.001 | lear has the lower error, and the difference is unlikely to be chance. |
| ddnn vs epf_naive | -10.19 | <0.001 | ddnn has the lower error, and the difference is unlikely to be chance. |
| ddnn_long vs epf_naive | -10.44 | <0.001 | ddnn_long has the lower error, and the difference is unlikely to be chance. |
| lear vs ridge | -3.12 | 0.002 | lear has the lower error, and the difference is unlikely to be chance. |
| ddnn vs ridge | -2.76 | 0.006 | ddnn has the lower error, and the difference is unlikely to be chance. |
| ddnn_long vs ridge | -2.50 | 0.012 | ddnn_long has the lower error, and the difference is unlikely to be chance. |
| ddnn vs lear | 0.26 | 0.793 | No clear difference between ddnn and lear. |
| ddnn_long vs lear | 0.67 | 0.501 | No clear difference between ddnn_long and lear. |
