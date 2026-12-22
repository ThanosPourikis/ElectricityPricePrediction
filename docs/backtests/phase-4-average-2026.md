Run 7, git e548a5df677e, data cut-off 2026-12-16T00:00:00+02:00, data c6d1411e4ded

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
| all | lear | 19.48 | 27.55 | 0.786 | 181 |
| all | lightgbm_full | 18.15 | 27.85 | 0.733 | 181 |
| all | chronos | 17.16 | 26.62 | 0.693 | 181 |
| all | tabpfn_full | 16.05 | 25.92 | 0.648 | 181 |
| all | average_full | 15.82 | 25.03 | 0.639 | 181 |
| 2026 | yesterday | 24.61 | 38.63 | 0.994 | 181 |
| 2026 | last_week | 29.48 | 45.00 | 1.190 | 181 |
| 2026 | epf_naive | 24.77 | 38.32 | 1.000 | 181 |
| 2026 | ridge | 20.59 | 28.33 | 0.831 | 181 |
| 2026 | lear | 19.48 | 27.55 | 0.786 | 181 |
| 2026 | lightgbm_full | 18.15 | 27.85 | 0.733 | 181 |
| 2026 | chronos | 17.16 | 26.62 | 0.693 | 181 |
| 2026 | tabpfn_full | 16.05 | 25.92 | 0.648 | 181 |
| 2026 | average_full | 15.82 | 25.03 | 0.639 | 181 |
| from 2025-10-01 | yesterday | 24.61 | 38.63 | 0.994 | 181 |
| from 2025-10-01 | last_week | 29.48 | 45.00 | 1.190 | 181 |
| from 2025-10-01 | epf_naive | 24.77 | 38.32 | 1.000 | 181 |
| from 2025-10-01 | ridge | 20.59 | 28.33 | 0.831 | 181 |
| from 2025-10-01 | lear | 19.48 | 27.55 | 0.786 | 181 |
| from 2025-10-01 | lightgbm_full | 18.15 | 27.85 | 0.733 | 181 |
| from 2025-10-01 | chronos | 17.16 | 26.62 | 0.693 | 181 |
| from 2025-10-01 | tabpfn_full | 16.05 | 25.92 | 0.648 | 181 |
| from 2025-10-01 | average_full | 15.82 | 25.03 | 0.639 | 181 |
| from 2025-11-01 | yesterday | 24.61 | 38.63 | 0.994 | 181 |
| from 2025-11-01 | last_week | 29.48 | 45.00 | 1.190 | 181 |
| from 2025-11-01 | epf_naive | 24.77 | 38.32 | 1.000 | 181 |
| from 2025-11-01 | ridge | 20.59 | 28.33 | 0.831 | 181 |
| from 2025-11-01 | lear | 19.48 | 27.55 | 0.786 | 181 |
| from 2025-11-01 | lightgbm_full | 18.15 | 27.85 | 0.733 | 181 |
| from 2025-11-01 | chronos | 17.16 | 26.62 | 0.693 | 181 |
| from 2025-11-01 | tabpfn_full | 16.05 | 25.92 | 0.648 | 181 |
| from 2025-11-01 | average_full | 15.82 | 25.03 | 0.639 | 181 |

## MAE per hour

The hour is the Brussels hour of the delivery day.

| hour | yesterday | last_week | epf_naive | ridge | lear | lightgbm_full | chronos | tabpfn_full | average_full |
|---|---|---|---|---|---|---|---|---|---|
| 00 | 19.26 | 23.92 | 21.76 | 15.43 | 12.22 | 14.33 | 11.79 | 13.22 | 11.98 |
| 01 | 16.05 | 19.82 | 18.42 | 14.34 | 10.46 | 12.30 | 9.81 | 11.57 | 10.12 |
| 02 | 16.65 | 20.41 | 18.87 | 15.65 | 12.10 | 12.69 | 10.22 | 12.04 | 10.50 |
| 03 | 17.22 | 20.97 | 19.82 | 15.89 | 12.53 | 12.85 | 10.85 | 12.12 | 10.80 |
| 04 | 17.74 | 21.79 | 20.22 | 15.96 | 12.47 | 13.92 | 11.53 | 12.71 | 11.49 |
| 05 | 17.50 | 20.92 | 18.68 | 14.94 | 13.60 | 14.02 | 12.12 | 12.86 | 11.92 |
| 06 | 25.85 | 25.41 | 23.81 | 18.33 | 16.71 | 17.09 | 17.00 | 16.91 | 15.85 |
| 07 | 35.25 | 37.57 | 33.23 | 24.63 | 23.84 | 23.45 | 23.47 | 20.82 | 21.01 |
| 08 | 38.03 | 47.32 | 40.76 | 30.25 | 32.50 | 28.48 | 25.88 | 21.17 | 22.87 |
| 09 | 27.00 | 34.23 | 25.00 | 24.70 | 26.63 | 19.29 | 18.96 | 13.76 | 15.75 |
| 10 | 24.09 | 30.91 | 22.29 | 20.81 | 21.96 | 15.22 | 15.97 | 12.63 | 13.78 |
| 11 | 24.96 | 30.37 | 24.79 | 21.22 | 20.39 | 16.36 | 16.43 | 13.54 | 14.40 |
| 12 | 21.91 | 28.08 | 21.54 | 19.68 | 18.05 | 15.18 | 15.22 | 12.48 | 13.25 |
| 13 | 20.84 | 27.27 | 20.13 | 18.72 | 17.81 | 15.15 | 15.66 | 13.21 | 13.78 |
| 14 | 24.32 | 31.18 | 23.77 | 21.83 | 22.36 | 18.85 | 18.75 | 15.96 | 16.75 |
| 15 | 27.77 | 36.01 | 27.78 | 24.58 | 26.84 | 21.60 | 20.99 | 18.24 | 18.92 |
| 16 | 34.06 | 38.91 | 31.62 | 27.66 | 29.95 | 25.63 | 25.81 | 22.70 | 23.27 |
| 17 | 32.00 | 37.34 | 31.06 | 26.85 | 25.15 | 25.15 | 23.80 | 22.93 | 22.12 |
| 18 | 29.63 | 34.36 | 27.94 | 23.63 | 22.03 | 22.03 | 21.22 | 20.81 | 19.62 |
| 19 | 31.76 | 36.57 | 31.54 | 24.95 | 21.95 | 23.51 | 21.64 | 21.58 | 20.47 |
| 20 | 29.72 | 34.58 | 29.90 | 24.56 | 22.85 | 22.10 | 20.74 | 19.80 | 19.49 |
| 21 | 24.40 | 28.14 | 25.40 | 19.42 | 17.60 | 18.20 | 17.39 | 16.53 | 16.24 |
| 22 | 17.68 | 20.93 | 18.66 | 14.97 | 13.42 | 14.11 | 13.31 | 12.94 | 12.33 |
| 23 | 17.02 | 20.35 | 17.51 | 15.12 | 14.04 | 14.08 | 13.13 | 14.50 | 12.96 |

## Prediction intervals

The band of a day is the forecast plus the 10% and 90% quantiles of the model's own errors (actual minus forecast) in the 56 days before it, per Brussels hour. The pinball loss is the mean of the P10 and P90 losses. Coverage is the share of prices inside P10 to P90, 80% if the band is right. chronos, tabpfn_full, average_full have its own band: the 10%, 50% and 90% quantiles of its forecast distribution, and the band of the EPF naive forecast on a day that fell back.

| scope | model | pinball loss | coverage % |
|---|---|---|---|
| all | yesterday | 7.41 | 76.9 |
| all | last_week | 8.43 | 78.1 |
| all | epf_naive | 7.34 | 77.5 |
| all | ridge | 4.88 | 76.9 |
| all | lear | 4.74 | 76.5 |
| all | lightgbm_full | 4.99 | 77.0 |
| all | chronos | 4.39 | 80.9 |
| all | tabpfn_full | 3.88 | 77.6 |
| all | average_full | 3.88 | 82.5 |
| from 2025-10-01 | yesterday | 7.41 | 76.9 |
| from 2025-10-01 | last_week | 8.43 | 78.1 |
| from 2025-10-01 | epf_naive | 7.34 | 77.5 |
| from 2025-10-01 | ridge | 4.88 | 76.9 |
| from 2025-10-01 | lear | 4.74 | 76.5 |
| from 2025-10-01 | lightgbm_full | 4.99 | 77.0 |
| from 2025-10-01 | chronos | 4.39 | 80.9 |
| from 2025-10-01 | tabpfn_full | 3.88 | 77.6 |
| from 2025-10-01 | average_full | 3.88 | 82.5 |
| from 2025-11-01 | yesterday | 7.41 | 76.9 |
| from 2025-11-01 | last_week | 8.43 | 78.1 |
| from 2025-11-01 | epf_naive | 7.34 | 77.5 |
| from 2025-11-01 | ridge | 4.88 | 76.9 |
| from 2025-11-01 | lear | 4.74 | 76.5 |
| from 2025-11-01 | lightgbm_full | 4.99 | 77.0 |
| from 2025-11-01 | chronos | 4.39 | 80.9 |
| from 2025-11-01 | tabpfn_full | 3.88 | 77.6 |
| from 2025-11-01 | average_full | 3.88 | 82.5 |

## Pretrained models

chronos is not trained here. It uses the weights amazon/chronos-2 at commit 95a9710e2596287d08352589f42634fa5abdf0a7 (Apache-2.0), with chronos-forecasting 3.0.0, float32, on cuda. Its context is the 8064 quarter-hours (84 days) before each day. The weights were published on 2025-10-30. tabpfn_full is not trained here. It uses the weights Prior-Labs/TabPFN-v2-reg (TabPFN version 2) at commit 02a44705ff7790b50cded404bc59adb94da456a1, file tabpfn-v2-regressor.ckpt with sha256 2ab5a07d5c41dfe6db9aa7ae106fc6de898326c2765be66505a07e2868c10736 (Prior Labs License 1.1 (Apache-2.0 with an attribution clause)), with tabpfn 10.4.0, on cuda, seed 0. Its context is one quarter-hour per hour of the 365 days before each day, at most 10000 rows, read again for each day, so it sees the newest prices every day while the trained models are refitted every 7 days. The weights were published on 2025-01-05 and the model card does not state the data they were trained on. The weights may have seen the prices before they were published, so only the days from 2025-11-01 on are certain to be unseen by them: read the scope "from 2025-11-01" of the scores.

## Averages

average_full is the mean of chronos and tabpfn_full, with equal weights, nothing fitted. The band of an average is the mean of the 10% and 90% quantiles of its members. On a day when a member fell back to the EPF naive forecast, the members that did not are used, and the EPF naive forecast when none is left.

## Fallback days

Days on which a feature of the model was missing, so its forecast is the EPF naive forecast.

| model | days |
|---|---|
| ridge | 0 |
| lear | 0 |
| lightgbm_full | 1 |
| chronos | 0 |
| tabpfn_full | 1 |
| average_full | 0 |

## Penalties

The Ridge penalty chosen before each block of 7 days, and how often.

| model | penalty | blocks |
|---|---|---|
| ridge | 0.1 | 2 |
| ridge | 10 | 2 |
| ridge | 100 | 13 |
| ridge | 1000 | 9 |

## Inputs kept

The mean number of inputs (of 247) with a non-zero weight in a LEAR slot model, over the blocks of 7 days.

| model | inputs kept |
|---|---|
| lear | 62.1 |

## Trees

The number of trees chosen before each block of 7 days that is scored, by early stopping (at most 2000): the minimum, the median and the maximum over the blocks. A maximum of 2000 means the search hit its upper limit.

| model | minimum | median | maximum |
|---|---|---|---|
| lightgbm_full | 23 | 239 | 514 |

## Training days

The number of complete training days before each block of 7 days that is scored: the minimum and the median over the blocks. A comparison between two variants is only fair when these are close.

| model | minimum | median |
|---|---|---|
| ridge | 363 | 365 |
| lear | 724 | 726 |
| lightgbm_full | 369 | 456.5 |
| tabpfn_full | 362 | 364 |

## Diebold-Mariano tests

On the daily mean absolute errors, two-sided, Newey-West variance with 7 lags, normal distribution. Each model is tested against epf_naive, each other learned model against ridge, and each one that is neither Ridge nor LEAR against lear, when those are in the run, and each average against its members. A negative statistic means the first model is better. A p-value below 0.05 means the difference is unlikely to be chance.

| pair | statistic | p-value | reading |
|---|---|---|---|
| yesterday vs epf_naive | -0.23 | 0.821 | No clear difference between yesterday and epf_naive. |
| last_week vs epf_naive | 3.75 | <0.001 | epf_naive has the lower error, and the difference is unlikely to be chance. |
| ridge vs epf_naive | -6.52 | <0.001 | ridge has the lower error, and the difference is unlikely to be chance. |
| lear vs epf_naive | -7.97 | <0.001 | lear has the lower error, and the difference is unlikely to be chance. |
| lightgbm_full vs epf_naive | -10.90 | <0.001 | lightgbm_full has the lower error, and the difference is unlikely to be chance. |
| chronos vs epf_naive | -11.91 | <0.001 | chronos has the lower error, and the difference is unlikely to be chance. |
| tabpfn_full vs epf_naive | -13.83 | <0.001 | tabpfn_full has the lower error, and the difference is unlikely to be chance. |
| average_full vs epf_naive | -14.28 | <0.001 | average_full has the lower error, and the difference is unlikely to be chance. |
| lear vs ridge | -2.79 | 0.005 | lear has the lower error, and the difference is unlikely to be chance. |
| lightgbm_full vs ridge | -5.10 | <0.001 | lightgbm_full has the lower error, and the difference is unlikely to be chance. |
| chronos vs ridge | -5.56 | <0.001 | chronos has the lower error, and the difference is unlikely to be chance. |
| tabpfn_full vs ridge | -9.04 | <0.001 | tabpfn_full has the lower error, and the difference is unlikely to be chance. |
| average_full vs ridge | -8.79 | <0.001 | average_full has the lower error, and the difference is unlikely to be chance. |
| lightgbm_full vs lear | -3.00 | 0.003 | lightgbm_full has the lower error, and the difference is unlikely to be chance. |
| chronos vs lear | -4.72 | <0.001 | chronos has the lower error, and the difference is unlikely to be chance. |
| tabpfn_full vs lear | -7.56 | <0.001 | tabpfn_full has the lower error, and the difference is unlikely to be chance. |
| average_full vs lear | -8.15 | <0.001 | average_full has the lower error, and the difference is unlikely to be chance. |
| average_full vs chronos | -8.16 | <0.001 | average_full has the lower error, and the difference is unlikely to be chance. |
| average_full vs tabpfn_full | -1.42 | 0.156 | No clear difference between average_full and tabpfn_full. |
