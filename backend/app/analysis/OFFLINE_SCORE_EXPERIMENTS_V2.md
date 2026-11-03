# Frozen validation v2

**OFFLINE FIT IS NOT PRODUCTION APPROVAL.** This module has no production caller, no model
training, no grid search, no market lookups and no database writes. It never changes live
scoring, weights, thresholds, workers or historical rows.

## What this is

A second test on fresh data, with the rules written down and locked in git before that data
exists. v1 (closed 2026-09-15) is untouched and still replays exactly. v2 reuses v1's code and
differs only where listed under "What is different from v1".

Everything seen before the lock is **exposed history**: the v1 weeks and the exploratory tables
made afterwards. None of it can confirm anything. Only the v2 window can.

## Files

| File | Purpose |
|---|---|
| `offline_score_experiments_v2.py` | the test |
| `offline_score_experiments_v2_manifest.json` | written once by `--lock`: window dates, rules, file fingerprints. Never edit it. |
| `tests/test_offline_score_experiments_v2.py` | unit tests |

## Who counts

- A coin counts only if its first-ever retained signal (in all stored history) falls inside the
  window. Older coins are excluded even if they keep trading.
- DISCOVERY is that first signal. REENTRY is the same coin's later signals. They are never pooled.
- Signals within 30 minutes of the previous retained signal are excluded in analysis, never deleted.
- Entries in the last 75 minutes before the window ends are purged, and every entry must be fully
  mature when the report runs.
- Only VERIFIED_PROSPECTIVE 1h outcomes enter any return metric. Legacy and invalid ones never do.
- BASELINE = every recorded production signal with a stored opportunity_score of 50 or more,
  using the stored score. Rejected candidates and scan batches were never saved, so this is a
  post-screen retention test, not a replay of the live watchlist.

## The eleven rules (fixed once locked)

The original eight come from v1 unchanged (see `OFFLINE_SCORE_EXPERIMENTS.md`):
D_CAP_MOMENTUM, D_CAP_ATTENTION, D_CHASE_RISK, D_EXTRA_PENALTY, D_DEEMPHASIZE_RAW (first-time
coins) and R_CLEAN, R_EXTRA_PENALTY, R_CLEAN_MIDBAND (returning coins).

Three simple rules are added. They come from patterns seen in exposed history, and the numbers
below are fixed now.

| Rule | Coins | Keep only |
|---|---|---|
| D_LOW_ATTENTION | first-time | organic_attention_score below 25 (the line the old rules already call "high attention") |
| D_LOW_SCORE | first-time | stored opportunity_score from 50 up to, not including, 54 |
| R_LOW_ATTENTION | returning | organic_attention_score below 10 |

Every rule decides from entry-time data only and never reads outcomes. The stored score is never
recomputed. Boundaries are applied before any rounding.

## The pass screen

v1's screen, with one change. For every view that applies (first-time coins: one; returning coins:
three), a rule needs all of these:

- The share of results losing half or more falls by at least the required amount (see below),
  and does fall.
- The typical (median) result does not get worse, and the share losing 80% or more does not rise.
- The win rate and the 25%, 50% and 100% gain rates each fall by no more than 5 points.
- The rule keeps at least 25% of eligible signals.
- Its verified-completion coverage is within 5 points of the baseline's.
- At least 30 verified results from at least 20 coins in every view.

**Required fall in the share losing half or more:** first-time coins, 5 points (as in v1). Returning
coins, the smaller of 5 points and a quarter of the baseline's rate in that view. v1 demanded a flat
5 points, which was unattainable when the baseline rate was 4.66%.

Mean return is reported, never used. R_CLEAN_MIDBAND must also beat R_CLEAN alone.

`DIRECTIONALLY_SUPPORTED` means "worth a closer look" and nothing more. Eleven rules are tested, so
a lucky pass is possible. Support can only open a human shadow-design review. It never approves,
deploys or changes production scoring.

## What blocks a verdict

A blocked or insufficient window cannot be extended or repeated until a result looks better. The
answer is then "no verdict", and any retry needs a new version and a new future window.

- Any change to a fingerprinted file, to the rules or to the numbers (`BLOCKED_BY_PROTOCOL_DRIFT`).
  The fingerprint covers what scores coins (`analyzers/`), records signals and captures outcomes
  (`services/`, `workers/`, `scanners/`, `models/`), `main.py`, the readiness code, and the v1 and v2
  modules. Restarts, sleep, docs, tests, reports and database migrations do not count.
- Any timing or data problem inside the window, including a completed 1h outcome with no capture
  time (`BLOCKED_BY_INTEGRITY`).
- The window not yet closed and settled (`AWAITING_CLOSED_WINDOW`).
- Too few verified results or coins in any needed view (`INSUFFICIENT_VALIDATION_SAMPLE`).

## No peeking

While the window is open or settling, the command prints counts only: how many coins and verified
results so far, and how many signals each rule keeps. Returns, rates, comparisons and verdicts are
hidden until the window has closed plus 2 hours for outcome statuses to settle. There is no
override. Do not run any other analysis that reads returns for signals detected on or after the
window start (for example the readiness report's `--json` output or component tables).

## Commands (run in `meme_outcome_worker`, which reads the live files)

```sh
# preview the window dates; writes nothing
docker exec meme_outcome_worker python -m backend.app.analysis.offline_score_experiments_v2 --lock --dry-run

# lock, once. Then commit and push the manifest, module, tests and this note BEFORE the window opens.
docker exec meme_outcome_worker python -m backend.app.analysis.offline_score_experiments_v2 --lock

# while the window is open: counts only
docker exec meme_outcome_worker python -m backend.app.analysis.offline_score_experiments_v2

# after the window has closed and settled: one run, saving the inputs
docker exec meme_outcome_worker python -m backend.app.analysis.offline_score_experiments_v2 \
  --snapshot-out /app/reports/offline_v2_snapshot_FINAL.json | tee reports/offline_v2_report_FINAL.txt

# unit tests
docker run --rm -v "$PWD:/app" -w /app --entrypoint python meme-sniper-ai-api -B -m unittest discover -s tests
```

The window opens at the first UTC midnight at least 24 hours after the lock and lasts three weeks
by default (`--weeks N`).

## What is different from v1

1. Three new rules (above).
2. The attainable loss-rate requirement for returning coins.
3. A much wider fingerprint. v1 hashed seven files and missed the data-table and capture code.
4. Integrity checks restricted to the window, plus a check for completed outcomes without capture times.
5. Counts only until the window closes and settles.
6. One-time lock manifest that refuses to be overwritten.

## Limits

No uncertainty intervals or multiple-comparison correction. Capture timing is HTTP receipt, not an
upstream quote time or an executable fill. Fees, slippage and liquidity are not modelled. Missing
outcomes (laptop sleep, outages, coins that stop trading) can bias results, so coverage is reported
for every rule. Repeated results from one coin are correlated, which is why returning coins are
judged three ways. Nothing here is a profitability claim.
