Run 8, git e548a5df677e, data cut-off 2026-12-16T00:00:00+02:00, data 11d2bf37e0db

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
| all | chronos | 16.70 | 29.20 | 0.713 | 912 |
| all | tabpfn | 17.26 | 31.03 | 0.737 | 912 |
| all | average | 15.92 | 28.21 | 0.680 | 912 |
| 2024 | yesterday | 23.68 | 44.21 | 1.036 | 366 |
| 2024 | last_week | 27.15 | 52.25 | 1.188 | 366 |
| 2024 | epf_naive | 22.86 | 43.05 | 1.000 | 366 |
| 2024 | ridge | 19.10 | 35.33 | 0.835 | 366 |
| 2024 | lear | 19.08 | 35.70 | 0.835 | 366 |
| 2024 | chronos | 16.79 | 33.29 | 0.734 | 366 |
| 2024 | tabpfn | 17.81 | 36.97 | 0.779 | 366 |
| 2024 | average | 16.23 | 32.80 | 0.710 | 366 |
| 2025 | yesterday | 23.31 | 36.76 | 1.000 | 365 |
| 2025 | last_week | 28.90 | 43.55 | 1.240 | 365 |
| 2025 | epf_naive | 23.31 | 36.28 | 1.000 | 365 |
| 2025 | ridge | 18.96 | 27.80 | 0.814 | 365 |
| 2025 | lear | 17.45 | 26.69 | 0.749 | 365 |
| 2025 | chronos | 16.39 | 25.84 | 0.703 | 365 |
| 2025 | tabpfn | 16.56 | 25.94 | 0.710 | 365 |
| 2025 | average | 15.46 | 24.40 | 0.663 | 365 |
| 2026 | yesterday | 24.61 | 38.63 | 0.994 | 181 |
| 2026 | last_week | 29.48 | 45.00 | 1.190 | 181 |
| 2026 | epf_naive | 24.77 | 38.32 | 1.000 | 181 |
| 2026 | ridge | 20.63 | 28.28 | 0.833 | 181 |
| 2026 | lear | 19.50 | 27.54 | 0.787 | 181 |
| 2026 | chronos | 17.16 | 26.62 | 0.693 | 181 |
| 2026 | tabpfn | 17.54 | 27.06 | 0.708 | 181 |
| 2026 | average | 16.20 | 25.16 | 0.654 | 181 |
| before 2025-10-01 | yesterday | 23.24 | 40.72 | 1.027 | 639 |
| before 2025-10-01 | last_week | 27.35 | 47.97 | 1.209 | 639 |
| before 2025-10-01 | epf_naive | 22.62 | 39.75 | 1.000 | 639 |
| before 2025-10-01 | ridge | 18.87 | 32.13 | 0.834 | 639 |
| before 2025-10-01 | lear | 18.15 | 31.76 | 0.803 | 639 |
| before 2025-10-01 | chronos | 16.48 | 30.11 | 0.729 | 639 |
| before 2025-10-01 | tabpfn | 17.15 | 32.53 | 0.758 | 639 |
| before 2025-10-01 | average | 15.77 | 29.30 | 0.697 | 639 |
| from 2025-10-01 | yesterday | 24.83 | 39.19 | 0.982 | 273 |
| from 2025-10-01 | last_week | 30.56 | 46.41 | 1.209 | 273 |
| from 2025-10-01 | epf_naive | 25.28 | 38.98 | 1.000 | 273 |
| from 2025-10-01 | ridge | 20.46 | 28.65 | 0.809 | 273 |
| from 2025-10-01 | lear | 19.35 | 28.35 | 0.765 | 273 |
| from 2025-10-01 | chronos | 17.20 | 26.95 | 0.680 | 273 |
| from 2025-10-01 | tabpfn | 17.51 | 27.19 | 0.692 | 273 |
| from 2025-10-01 | average | 16.27 | 25.48 | 0.643 | 273 |
| from 2025-11-01 | yesterday | 23.60 | 37.33 | 0.971 | 242 |
| from 2025-11-01 | last_week | 29.29 | 44.36 | 1.205 | 242 |
| from 2025-11-01 | epf_naive | 24.31 | 37.63 | 1.000 | 242 |
| from 2025-11-01 | ridge | 20.08 | 27.74 | 0.826 | 242 |
| from 2025-11-01 | lear | 18.69 | 26.80 | 0.769 | 242 |
| from 2025-11-01 | chronos | 16.58 | 25.80 | 0.682 | 242 |
| from 2025-11-01 | tabpfn | 17.04 | 26.37 | 0.701 | 242 |
| from 2025-11-01 | average | 15.71 | 24.48 | 0.646 | 242 |

## MAE per hour

The hour is the Brussels hour of the delivery day.

| hour | yesterday | last_week | epf_naive | ridge | lear | chronos | tabpfn | average |
|---|---|---|---|---|---|---|---|---|
| 00 | 13.77 | 17.32 | 15.43 | 11.40 | 8.97 | 8.71 | 10.81 | 8.81 |
| 01 | 13.22 | 16.45 | 14.92 | 11.27 | 9.18 | 8.35 | 10.63 | 8.69 |
| 02 | 13.06 | 16.24 | 14.75 | 11.50 | 10.13 | 8.47 | 10.54 | 8.82 |
| 03 | 13.43 | 16.86 | 15.25 | 11.77 | 10.40 | 8.83 | 10.95 | 9.12 |
| 04 | 13.36 | 16.88 | 14.91 | 11.88 | 10.34 | 9.14 | 10.87 | 9.29 |
| 05 | 14.09 | 16.78 | 14.46 | 12.27 | 11.46 | 9.53 | 11.21 | 9.54 |
| 06 | 22.91 | 21.80 | 19.18 | 16.19 | 15.36 | 13.99 | 15.10 | 13.39 |
| 07 | 32.31 | 32.88 | 26.91 | 21.72 | 21.37 | 20.05 | 19.96 | 18.63 |
| 08 | 32.25 | 36.15 | 30.01 | 22.15 | 22.96 | 20.46 | 19.94 | 19.17 |
| 09 | 27.67 | 31.87 | 26.10 | 19.99 | 21.04 | 17.72 | 16.40 | 16.10 |
| 10 | 24.97 | 31.40 | 24.07 | 18.87 | 19.75 | 16.31 | 15.21 | 14.83 |
| 11 | 24.59 | 31.25 | 24.34 | 18.60 | 18.84 | 16.19 | 15.28 | 14.85 |
| 12 | 22.84 | 28.95 | 22.95 | 17.99 | 18.20 | 15.37 | 14.44 | 13.99 |
| 13 | 21.81 | 26.84 | 20.94 | 17.50 | 18.42 | 15.20 | 14.14 | 13.89 |
| 14 | 24.05 | 28.88 | 22.70 | 18.93 | 19.72 | 16.98 | 15.84 | 15.63 |
| 15 | 26.19 | 30.64 | 23.87 | 20.98 | 21.83 | 18.82 | 17.77 | 17.40 |
| 16 | 32.45 | 35.53 | 30.38 | 25.68 | 25.11 | 22.82 | 21.88 | 21.31 |
| 17 | 31.38 | 35.33 | 30.50 | 26.18 | 24.18 | 23.00 | 23.52 | 21.86 |
| 18 | 37.15 | 45.06 | 36.23 | 31.84 | 29.25 | 28.45 | 29.22 | 27.23 |
| 19 | 43.05 | 52.55 | 42.41 | 38.86 | 34.41 | 33.32 | 36.20 | 32.29 |
| 20 | 35.07 | 44.07 | 36.77 | 32.10 | 29.70 | 28.54 | 30.25 | 27.50 |
| 21 | 21.84 | 29.15 | 24.31 | 20.71 | 18.87 | 17.77 | 19.27 | 17.52 |
| 22 | 14.65 | 19.67 | 16.51 | 13.66 | 12.60 | 12.14 | 13.00 | 11.74 |
| 23 | 13.03 | 16.86 | 14.11 | 12.30 | 12.18 | 10.64 | 11.69 | 10.44 |

## Prediction intervals

The band of a day is the forecast plus the 10% and 90% quantiles of the model's own errors (actual minus forecast) in the 56 days before it, per Brussels hour. The pinball loss is the mean of the P10 and P90 losses. Coverage is the share of prices inside P10 to P90, 80% if the band is right. chronos, tabpfn, average have its own band: the 10%, 50% and 90% quantiles of its forecast distribution, and the band of the EPF naive forecast on a day that fell back.

| scope | model | pinball loss | coverage % |
|---|---|---|---|
| all | yesterday | 6.82 | 78.9 |
| all | last_week | 7.93 | 78.3 |
| all | epf_naive | 6.72 | 78.6 |
| all | ridge | 4.80 | 77.4 |
| all | lear | 4.77 | 78.4 |
| all | chronos | 4.18 | 80.1 |
| all | tabpfn | 4.12 | 74.9 |
| all | average | 3.83 | 81.8 |
| from 2025-10-01 | yesterday | 7.30 | 78.2 |
| from 2025-10-01 | last_week | 8.45 | 78.0 |
| from 2025-10-01 | epf_naive | 7.28 | 78.1 |
| from 2025-10-01 | ridge | 4.85 | 77.1 |
| from 2025-10-01 | lear | 4.80 | 77.3 |
| from 2025-10-01 | chronos | 4.35 | 82.5 |
| from 2025-10-01 | tabpfn | 4.13 | 74.4 |
| from 2025-10-01 | average | 3.88 | 83.6 |
| from 2025-11-01 | yesterday | 7.04 | 79.3 |
| from 2025-11-01 | last_week | 8.17 | 79.4 |
| from 2025-11-01 | epf_naive | 7.09 | 79.3 |
| from 2025-11-01 | ridge | 4.69 | 78.1 |
| from 2025-11-01 | lear | 4.60 | 78.4 |
| from 2025-11-01 | chronos | 4.21 | 82.0 |
| from 2025-11-01 | tabpfn | 4.06 | 74.1 |
| from 2025-11-01 | average | 3.78 | 83.3 |

## Pretrained models

chronos is not trained here. It uses the weights amazon/chronos-2 at commit 95a9710e2596287d08352589f42634fa5abdf0a7 (Apache-2.0), with chronos-forecasting 3.0.0, float32, on cuda. Its context is the 8064 quarter-hours (84 days) before each day. The weights were published on 2025-10-30. tabpfn is not trained here. It uses the weights Prior-Labs/TabPFN-v2-reg (TabPFN version 2) at commit 02a44705ff7790b50cded404bc59adb94da456a1, file tabpfn-v2-regressor.ckpt with sha256 2ab5a07d5c41dfe6db9aa7ae106fc6de898326c2765be66505a07e2868c10736 (Prior Labs License 1.1 (Apache-2.0 with an attribution clause)), with tabpfn 10.4.0, on cuda, seed 0. Its context is one quarter-hour per hour of the 365 days before each day, at most 10000 rows, read again for each day, so it sees the newest prices every day while the trained models are refitted every 7 days. The weights were published on 2025-01-05 and the model card does not state the data they were trained on. The weights may have seen the prices before they were published, so only the days from 2025-11-01 on are certain to be unseen by them: read the scope "from 2025-11-01" of the scores.

## Averages

average is the mean of chronos and tabpfn, with equal weights, nothing fitted. The band of an average is the mean of the 10% and 90% quantiles of its members. On a day when a member fell back to the EPF naive forecast, the members that did not are used, and the EPF naive forecast when none is left.

## Fallback days

Days on which a feature of the model was missing, so its forecast is the EPF naive forecast.

| model | days |
|---|---|
| ridge | 6 |
| lear | 6 |
| chronos | 6 |
| tabpfn | 6 |
| average | 6 |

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

## Training days

The number of complete training days before each block of 7 days that is scored: the minimum and the median over the blocks. A comparison between two variants is only fair when these are close.

| model | minimum | median |
|---|---|---|
| ridge | 356 | 362 |
| lear | 701 | 720 |
| tabpfn | 356 | 362 |

## Diebold-Mariano tests

On the daily mean absolute errors, two-sided, Newey-West variance with 7 lags, normal distribution. Each model is tested against epf_naive, each other learned model against ridge, and each one that is neither Ridge nor LEAR against lear, when those are in the run, and each average against its members. A negative statistic means the first model is better. A p-value below 0.05 means the difference is unlikely to be chance.

| pair | statistic | p-value | reading |
|---|---|---|---|
| yesterday vs epf_naive | 0.73 | 0.466 | No clear difference between yesterday and epf_naive. |
| last_week vs epf_naive | 9.95 | <0.001 | epf_naive has the lower error, and the difference is unlikely to be chance. |
| ridge vs epf_naive | -9.94 | <0.001 | ridge has the lower error, and the difference is unlikely to be chance. |
| lear vs epf_naive | -10.83 | <0.001 | lear has the lower error, and the difference is unlikely to be chance. |
| chronos vs epf_naive | -15.75 | <0.001 | chronos has the lower error, and the difference is unlikely to be chance. |
| tabpfn vs epf_naive | -14.53 | <0.001 | tabpfn has the lower error, and the difference is unlikely to be chance. |
| average vs epf_naive | -17.96 | <0.001 | average has the lower error, and the difference is unlikely to be chance. |
| lear vs ridge | -3.12 | 0.002 | lear has the lower error, and the difference is unlikely to be chance. |
| chronos vs ridge | -9.75 | <0.001 | chronos has the lower error, and the difference is unlikely to be chance. |
| tabpfn vs ridge | -9.23 | <0.001 | tabpfn has the lower error, and the difference is unlikely to be chance. |
| average vs ridge | -15.55 | <0.001 | average has the lower error, and the difference is unlikely to be chance. |
| chronos vs lear | -7.09 | <0.001 | chronos has the lower error, and the difference is unlikely to be chance. |
| tabpfn vs lear | -5.21 | <0.001 | tabpfn has the lower error, and the difference is unlikely to be chance. |
| average vs lear | -12.14 | <0.001 | average has the lower error, and the difference is unlikely to be chance. |
| average vs chronos | -6.63 | <0.001 | average has the lower error, and the difference is unlikely to be chance. |
| average vs tabpfn | -9.08 | <0.001 | average has the lower error, and the difference is unlikely to be chance. |
