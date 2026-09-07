# Outcome timing integrity rollout

Completed September 4, 2026 (Detroit); final data audit at September 5, 03:32:57 UTC.

Production opportunity weights, scoring formula, cooldown and threshold are unchanged. Existing uncommitted work was preserved. No tables, columns, volumes or historical rows were deleted or recreated.

## Changes deployed

- `backend/app/services/outcome_timing.py`: shared horizon delays, grace, UTC conventions, finite-number validation and derived timing categories.
- `backend/app/services/candidate_outcome_service.py`: exact-pair and base-token validation; per-horizon observation windows; request start/receipt logs; atomic price/return/capture/status persistence; per-signal row locks; due-only selection with open windows prioritized. Existing outcome values are never normalized or backfilled.
- `backend/app/services/backtest_summary_service.py`: one report timestamp; eligibility computed from detected_at plus delay; separate not-yet-due, pending-due, retryable, missed and invalid counts. Stored statuses are retained separately from time-derived reporting states. Reports include overall compatibility returns and separate VERIFIED_TIMING, LEGACY_UNVERIFIED_TIMING, INVALID_TIMING and INVALID_DATA statistics.
- `backend/app/models/candidate_signal.py`: four nullable capture timestamps, database-aligned string widths and status server defaults.
- `backend/app/models/pair.py`: nullable request-start/response-receipt provenance for cached prices.
- `backend/app/scanners/discovery.py` and `backend/app/scanners/dexscreener.py`: stamp the HTTP response that actually supplied each price, including discovery fallback responses.
- `backend/app/services/token_service.py`: preserve those timestamps through delayed database saves. Uninstrumented input cannot certify cache freshness.
- `backend/app/workers/candidate_outcome_worker.py`: request timing logging and expanded cycle counters.
- `backend/app/db/migrations/outcome_capture_timing.py`: explicit transactional, idempotent additive migration.
- `diagnostics/outcome_timing_audit.py`: repeatable-read snapshots and checks for historical preservation/schema consistency.
- Tests: `tests/test_outcome_integrity.py`, `tests/test_market_receipt.py`, `tests/test_timing_migration.py`, `tests/test_postgres_capture.py`.
- Reports: baseline, immediate post-migration audit, final live audit and this document.

No edits were made during this task to main.py, init_db.py, docker-compose.yml, candidate_signal_service.py or any production scorer. Main.py SHA-256 remains `58f0483fdd63f85b252ad407470c08cb983e8a1ae9d25063e07718bf88a8829e`.

## Database changes

Added, without defaults or backfill:

- candidate_signals: captured_at_15m, captured_at_1h, captured_at_6h, captured_at_24h.
- pairs: price_request_started_at, price_observed_at.

All are nullable TIMESTAMP WITHOUT TIME ZONE and represent UTC, consistent with existing project timestamps. Capture times remain NULL until an actual time-qualified capture is written.

Set candidate_signals.entry_price_usd and opportunity_score to NOT NULL only after a locked recheck confirmed no NULLs. Widened ORM string definitions to match the existing database: token/pair addresses 128, symbol/dex 64, categorical fields 32. No database strings were narrowed. Status fields remain VARCHAR(20), NOT NULL, with PENDING client/server defaults. The final audit found no candidate model/schema width or nullability mismatches.

The migration uses one transaction, a five-second lock timeout and a 30-second statement timeout. It aborts rather than filling missing required values. It was applied explicitly; future existing installations should run this migration before starting updated code. Fresh installations obtain the new columns/defaults from their model definitions.

## Preservation and live verification

Baseline: `outcome_timing_baseline_20260905T033113Z.json`.
Immediate post-migration audit: `outcome_timing_audit_20260905T033120Z.json`.
Final live audit: `outcome_timing_audit_20260905T033257Z.json`.

All 982 baseline signal rows remain present. All 3,221 existing raw outcomes retain their prices, returns, statuses and unknown capture timestamps. There were zero unexpected changes to existing entry/score/identity/market-condition fields. The migration performed no historical DML.

After restart, four previously pending 15-minute checkpoints on signal IDs 977–980 completed from real exact-pair HTTP requests. Their captured_at values are September 5, 03:31:27 UTC, approximately 16m08s after their signal times: within the 15m–30m allowed window. Those are four legitimate updates to pending outcomes, not rewrites of historical completions. There are no fabricated old captures. Cache ingestion has now populated response provenance for 152 pairs.

Final statistics below exclude the seven pre-existing duplicate signals, leaving 975 analyzed observations:

| Horizon | Due | Not yet due | Completed | New verified | Legacy unverified | Missed | Completion / due | Terminal miss / due |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 15m | 972 | 3 | 952 | 4 | 948 | 20 | 97.94% | 2.06% |
| 1h | 947 | 28 | 864 | 0 | 864 | 83 | 91.24% | 8.76% |
| 6h | 902 | 73 | 754 | 0 | 754 | 148 | 83.59% | 16.41% |
| 24h | 829 | 146 | 639 | 0 | 639 | 190 | 77.08% | 22.92% |

At that snapshot, pending-due, stale/retryable, no-pair/retryable, invalid-entry, invalid-timing and invalid-completed-data counts were all zero. Counts will evolve as the normal workers continue. Completion percentages above include preserved legacy outcomes and are not verified-only rates; the report exposes verified-only rates separately.

The API image was rebuilt and recreated; scanner, signal worker and outcome worker were restarted to load the changes. All six services are running. API /health and /health/database pass, PostgreSQL pg_isready passes and Redis returns PONG. The first new outcome cycle completed four captures without errors. Scanner and signal cycles also report zero errors. PostgreSQL and Redis were never restarted.

## Tests

38 tests passed; zero failures:

- 32 integrity tests, including real PostgreSQL migration and capture-transaction tests on temporary tables. Coverage includes all ten requested cases plus inclusive boundaries, future timestamps, pre-target request starts, legacy caches, wrong/missing token identity, nonfinite prices, request failures crossing the deadline, retry recovery, queue starvation by future horizons, delayed saves, response instrumentation and repeated-worker immutability.
- Six existing score diagnostics tests passed.
- Python compileall passed for backend, diagnostics and tests inside Docker.
- git diff --check passed.

Commands executed:

```sh
docker compose exec -T -e MEMESNIPER_TEST_POSTGRES=1 scanner python -m unittest discover -s tests
docker compose exec -T scanner python -m unittest diagnostics.test_score_components
docker compose exec -T scanner python -m compileall -q backend diagnostics tests
```

Temporary PostgreSQL test tables shadow production names only within their test connection. They do not use production sequences; their outer transactions are rolled back. Production signal data was never used as a mutation fixture.

## Semantics and remaining limitations

A capture is accepted only if the request began at/after target and its response was received no later than target plus the unchanged 15-minute grace. The request-start check is conservative: an in-flight request begun before target is rejected even when its response arrives just after target. Cached prices additionally require matching original pair/token, trustworthy provenance, last_refreshed_at equal to receipt time, no future timestamps and no more than ten minutes of age. Old caches lacking provenance trigger an exact-pair refresh.

A cached observation genuinely obtained inside a window can be persisted shortly after the window closes, provided it is still fresh. A new external response arriving after the window closes is rejected. These cases differ by observation time, not by persistence time. Transient failures remain STALE while the window is open; successful absence/identity mismatch remains NO_PAIR; expiration becomes MISSED only once the end has passed. Not-yet-due checkpoints remain PENDING. Historical completed data is untouched.

VERIFIED_TIMING verifies our UTC HTTP receipt against the configured window, not upstream exchange quote freshness. Provider-side caching or reporting lag cannot be established from the data captured here. Accurate system clocks remain necessary. Request timings are in worker logs, while the per-horizon receipt timestamp is persisted; log retention is still Docker's configured policy.

Existing historical outcomes cannot be upgraded to verified timing without trustworthy contemporaneous observations. Do not use outcome_updated_at as a substitute. The compatibility `returns` aggregate continues to show historical finite returns; calibration should explicitly select the appropriate `returns_by_timing` category. Invalid rows are separately exposed rather than silently relabeled verified.

The five-minute worker cycle, 15-minute grace, ten-minute local freshness limit and external lookup budget remain operational constraints. This backtest measures response-time snapshots in the allowed window, not exact-to-the-second target prices, executable fills or transaction costs. Legacy misses and repeated-token dependence still matter statistically.

The integrity layer is ready to collect a defensible prospective dataset. It is **not yet sufficient to recalibrate production weights**: only four verified 15m outcomes and no verified 1h/6h/24h outcomes existed at this audit. Collect a meaningful verified sample, keep discovery separate from monitoring/re-entry, and evaluate on held-out tokens/time periods before changing the model.
