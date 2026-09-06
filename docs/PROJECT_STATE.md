# MemeSniper AI — project state

## Current date/time

Snapshot generated at **2026-09-06T02:03:50.877791Z (UTC)**, using the live readiness monitor's PostgreSQL transaction timestamp. Health and test checks were performed immediately before this snapshot. Counts will change as workers continue.

## Current system health

`docker compose ps` showed all six configured services running:

| Service / container | Observed status |
|---|---|
| `api` / `meme_api` | Up 22 hours; port 8000 published |
| `scanner` / `meme_scanner` | Up 23 hours |
| `signal_worker` / `meme_signal_worker` | Up 23 hours |
| `outcome_worker` / `meme_outcome_worker` | Up 23 hours |
| `postgres` / `meme_postgres` | Up 2 weeks; PostgreSQL 16, port 5432 published |
| `redis` / `meme_redis` | Up 2 weeks; Redis 7, port 6379 published |

Read-only checks: API `/health` returned `{"status":"healthy"}`; `/health/database` returned `{"database":"connected"}`; `docker compose exec -T redis redis-cli ping` returned `PONG`. Compose defines no healthchecks; running containers and endpoint responses do not certify uninterrupted worker processing.

Tests against the mounted scanner workspace: `python -B -m unittest discover -s tests` ran 56 tests: 53 passed, three opt-in PostgreSQL tests skipped. `python -B -m unittest diagnostics.test_score_components` passed six tests. The initial API-container test discovery failed because its image lacks an importable `tests` directory; no rebuild was performed. No tests or application files were changed.

## Current dataset

Ran `docker compose exec -T api python -m backend.app.analysis.backtest_readiness` and its JSON form. The final compact extraction used the same monitor's read-only `load_report()` at the timestamp above; headline counts were unchanged.

| Dataset measure | Count |
|---|---:|
| Raw signals | 1,046 |
| Analyzed signals | 1,039 |
| Historical duplicates excluded | 7 |
| Invalid identity/time rows excluded | 0 |
| Unique tokens | 202 |

| Horizon, ALL reference cohort | Verified completed | Verified completed unique tokens | Legacy completed | Legacy completed unique tokens |
|---|---:|---:|---:|---:|
| 15m | 46 | 24 | 948 | 179 |
| 1h | 47 | 21 | 864 | 132 |
| 6h | 5 | 5 | 754 | 84 |
| 24h | 11 | 9 | 639 | 72 |

| Verified 1h cohort | Completed | Completed unique tokens | Readiness |
|---|---:|---:|---|
| DISCOVERY | 8 | 8 | NOT_READY |
| REENTRY | 39 | 18 | NOT_READY |
| CLEAN + HIGH DISCOVERY | 1 | 1 | NOT_READY |
| CLEAN + HIGH REENTRY | 23 | 9 | NOT_READY |

CLEAN + HIGH rows are subsets, not additional observations. ALL 15m and 1h meet EARLY sample minimums, but global diagnostic readiness is **NOT_READY** because the important separate 1h cohorts do not. Overall monitor status: **NOT_READY FOR SCORE RECALIBRATION**. None of the four cohort states is blocked by integrity.

Timing integrity alerts: **none**. The raw audit found zero outside-window, future, malformed, or noncompleted timestamped captures across all four horizons; no quarantined invalid data/timing alerts were reported. This verifies recorded local timing, not provider quote freshness.

Verified 15m coverage was 4.49% and 1h coverage 4.59%, each over 1,024 due signals. These denominators include legacy-era signals; these are not prospective capture-success rates. Legacy counts above remain separate from verified outcomes and must not be used as equally reliable timing evidence.

## Current phase

**Verified prospective data collection / pre-recalibration**

Production scoring is intentionally frozen while trustworthy prospective outcomes accumulate. Existing formulas, opportunity weights, and thresholds are not being tuned from legacy associations.

## What is complete

Present in the inspected working tree:

- Dockerized six-service environment, FastAPI API, PostgreSQL persistence, and Redis service.
- Solana token/pair discovery through DexScreener and a recurring scanner.
- Safety/rug analysis, token authority and holder checks.
- Attention, momentum, popularity/profile-presence analysis, promotion awareness, and profile enrichment.
- Candidate scoring and candidate/watchlist API routes.
- Candidate signal recording and a 30-minute cooldown that score changes cannot bypass.
- Outcome worker for 15m/1h/6h/24h; exact original pair/token capture.
- Timing-integrity rules, per-horizon capture timestamps, and additive timing migration support.
- Verified-versus-legacy classification and discovery/re-entry cohort classification.
- Read-only readiness monitor and automated integrity, receipt, readiness, migration, capture, and diagnostic tests.

See the actual paths in `../AGENTS.md`. The initial Git status contained substantial pre-existing modified and untracked implementation/report/test files; this snapshot describes that working tree, not just committed HEAD.

## Known limitations

- The verified prospective dataset is still young; key 1h cohorts remain NOT_READY.
- Historical outcome timing is unverified. Existing completed records cannot be upgraded by inventing capture times.
- Local HTTP receipt timestamps do not prove upstream exchange quote freshness. Outcomes are snapshots, not executable fills or net trading returns.
- Social/external mention velocity remains limited: a GDELT web/news collector, social snapshots, analyzer, and worker exist, but X/Reddit/Telegram providers are unconfigured and no social worker is in Compose. Profile links and market attention are not genuine social mention velocity.
- Raw opportunity scoring is not yet prospectively recalibrated.
- Unique-token discovery accumulation is slower than repeated re-entry observations; repeated tokens are correlated.
- This is screening/research, not guaranteed prediction.

## Do not do yet

- Do not tune production score weights.
- Do not raise the opportunity threshold merely based on legacy results.
- Do not merge discovery and re-entry performance into one conclusion.
- Do not treat legacy and verified results as equally reliable timing evidence.
- Do not delete historical data.

## Next trigger

Score diagnostics become more meaningful when readiness progresses beyond NOT_READY, especially toward READY_FOR_DIAGNOSTICS for the important verified 1h cohorts. Continue collecting and inspecting capture quality; meeting diagnostic thresholds still requires human/model review before any recalibration decision.
