# Phase 4: a better band or a better average? No candidate passed (2026-12-28)

Two questions, on the recorded forecasts only (no model was run again, no GPU, no day from 2026-07-01): can the P10 to P90 band of `average` be corrected with recent errors, and does a larger or weighted average beat `average` (`chronos` and `tabpfn`)?

## Rule, written before any candidate was scored

- Choose on 2024-07-01 to 2025-12-31 (549 days; the first half of 2024 is warm-up for the methods that learn from past errors). Confirm once on 2026-01-01 to 2026-06-30 (181 days).
- At day D a method sees errors up to D-1 only.
- The candidate with the lowest loss of its family is accepted only if it gains at least 1% on the choosing days, its Diebold-Mariano p-value (daily loss, Newey-West, 7 lags) is below 0.05 after a Holm correction over the family, and it gains at least 1% on the confirming days.
- The loss is the pinball loss of P10 and P90 for the band and the MAE for the point forecast. Coverage is no ground to accept.

The choice of candidates was not blind: the scores of the members on all days, 2026 included, were already known from the leaderboard.

## Band

Baseline pinball loss: 4.166 choosing, 3.954 confirming. A positive gain is a lower loss.

| candidate | gain choosing % | p (Holm) | gain confirming % | coverage choosing | coverage confirming |
|---|---|---|---|---|---|
| baseline: mean of the members' quantiles | | | | 81.7 | 82.4 |
| quantile tracking per hour, step 0.1 | 0.19 | 1.00 | 1.10 | 80.0 | 78.9 |
| mean of baseline and quantile regression averaging | 0.06 | 1.00 | -2.80 | 81.0 | 80.5 |
| recalibration per hour, 182 days | -0.07 | 1.00 | 0.56 | 79.8 | 76.9 |
| recalibration, all hours, 56 days | -0.25 | 0.98 | 0.26 | 79.5 | 78.9 |
| recalibration per hour, mean of 28, 56, 182 days | -0.27 | 1.00 | 0.97 | 78.8 | 77.0 |
| recalibration per hour, 56 days | -0.90 | 0.65 | 0.53 | 77.8 | 76.5 |
| adaptive conformal inference | -2.57 | 0.02 (worse) | -0.40 | 80.1 | 79.3 |
| quantile tracking per hour, step 0.5 | -2.94 | <0.001 (worse) | -0.90 | 79.7 | 79.0 |
| mean of baseline and error quantiles | -3.26 | <0.001 (worse) | -3.56 | 81.5 | 81.7 |
| quantile regression averaging per hour, 182 days | -8.82 | <0.001 (worse) | -14.13 | 76.6 | 75.1 |
| the point forecast plus its own error quantiles | -16.65 | <0.001 (worse) | -15.01 | 78.4 | 77.0 |

Seen, but not a ground to accept: quantile tracking with step 0.1 evens out the coverage without costing pinball loss. Over the choosing and confirming days together its coverage is 79.2% to 80.3% in every hour of the day (baseline 73.2% to 87.1%) and 75.0% to 85.1% in every month (baseline 75.7% to 87.5%), with about the same pinball loss in each.

## Point forecast

Baseline MAE: 17.360 choosing, 16.202 confirming. The six members are `chronos`, `tabpfn`, `lightgbm_henex`, `xgboost_henex`, `lear` and `ddnn`.

| candidate | gain choosing % | p (Holm) | gain confirming % |
|---|---|---|---|
| non-negative weights of the six, last 182 days | 0.28 | 1.00 | -0.13 |
| chronos, tabpfn, ddnn | 0.17 | 1.00 | -3.02 |
| the same weights per hour | 0.11 | 1.00 | 1.79 |
| chronos, tabpfn, lear | -0.08 | 1.00 | -3.04 |
| half average, half lightgbm_henex, lear and ddnn | -0.24 | 1.00 | -3.80 |
| chronos, tabpfn, lightgbm_henex, lear | -0.66 | 1.00 | -3.79 |
| chronos, tabpfn, lightgbm_henex | -0.70 | 0.67 | -2.33 |
| inverse MAE weights of the six, 56 days | -1.43 | 0.41 | -5.41 |
| all six, equal weights | -1.58 | 0.33 | -5.70 |
| median of the six | -2.02 | 0.28 | -5.47 |

On the confirming days most additions are clearly worse than `average` (unadjusted p below 0.001 for several).

## Per year and from 2025-11-01

No candidate gains 1% in both the second half of 2024 and 2025. On the days from 2025-11-01 the best gains are 1.1% (quantile tracking with step 0.1, band) and 1.4% (weights per hour, point forecast), and neither was selected by the rule.

## What the number of candidates does

With 11 band and 10 point candidates, about one of the 21 would be expected to look better or worse at p < 0.05 by chance alone if none differed. Holm asks the best of a family for a p-value near 0.005 instead of 0.05. It did not decide anything here: the best candidate of each family gains below 1% and has an unadjusted p above 0.4. The 1.8% of the weights per hour on the confirming days (p 0.03, one of 10 candidates, 0.1% on the choosing days) is not evidence.

## Chronos-2 with a longer history

Not run. The model reads at most 8192 steps and `chronos` already gives it 8064 quarter-hours. A longer history is only possible at a coarser resolution, which is a different forecast.

## Result

Keep `average` and its band as they are. Not tested: `average_full`, which has forecasts for 2026 only, so nothing could be chosen on it. All numbers are on the development window, and the pretrained models may have seen prices before 2025-11-01.
