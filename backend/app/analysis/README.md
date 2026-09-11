# Verified backtest readiness

From the project directory:

```sh
docker compose exec -T api python -m backend.app.analysis.backtest_readiness
docker compose exec -T api python -m backend.app.analysis.backtest_readiness --json
```

The default report is compact. JSON contains every horizon, all six cohorts,
separate verified/legacy return statistics and component tables. The module uses
a read-only repeatable-read PostgreSQL snapshot and does not write any data.

Discovery means the first signal retained by the existing 30-minute historical
deduplication rule, before filtering by quality, completion, or timing category.
Later retained signals are re-entry. ALL is only a reference view. CLEAN + HIGH
requires both exact category values. A first historical observation does not
become a new discovery merely because a later observation has verified timing.

VERIFIED_PROSPECTIVE requires COMPLETED, finite price/return arithmetic and a
capture timestamp inside the deployed horizon window, no later than report
time. LEGACY_UNVERIFIED contains valid completed outcomes with NULL capture
times. Invalid data or timestamps are quarantined, never reclassified as legacy.
Pending, missed and retryable outcomes never contribute returns, even when a
stray return field exists. Active statuses past their deadline are reported as
MISSED without changing the stored status; stored counts are also available.

Each timing category includes the shared cohort coverage fields (signals, total
unique tokens, due, and incomplete statuses). Its completed count, completed
unique tokens, returns and component tables are category-specific. Completion
rate is category completions divided by **all due cohort signals**. It is a
coverage share, not a prospective-era capture-success rate: the database has no
persistent era marker for assigning incomplete outcomes. Shared coverage fields
must not be summed across categories. Readiness uses completed verified tokens,
not the shared population's token count.

Readiness uses the highest tier meeting both minimums:

| State | Completed verified | Distinct completed verified tokens |
|---|---:|---:|
| EARLY | 30 | 20 |
| DEVELOPING | 75 | 40 |
| READY_FOR_DIAGNOSTICS | 150 | 75 |

Below EARLY is NOT_READY. For example, 150 observations from 40 tokens remains
DEVELOPING, and 150 from 19 tokens remains NOT_READY. Invalid outcomes or timing
alerts block the affected cohort's readiness. Global diagnostic readiness is the
lowest of the four dedicated 1h cohort states, with raw timing alerts blocking it.
There is no recalibration-ready state or automatic scoring change.

Verified capture delays are seconds after target. P90 uses nearest rank,
ceil(0.9*N). Outside-window audits examine *all* timestamped outcomes, including
quarantined outcomes; a raw audit also includes excluded duplicates. Restricting
the audit to accepted verified outcomes would conceal timing errors.

Component tables are descriptive only and never assign predictive conclusions.
Verified components need at least 30 nonmissing completed observations; otherwise
they report INSUFFICIENT_SAMPLE. Nearest-rank quintile boundaries are computed
separately for each timing category/cohort/horizon, with tied scores kept together.
Small bands are flagged, including bands with fewer than 20 distinct tokens.
Repeated observations are correlated; none of these thresholds guarantees a
statistically reliable result or authorizes production recalibration.

Timestamp verification establishes local HTTP receipt timing, not upstream
exchange quote freshness. Historical outcomes remain useful but unverified.
