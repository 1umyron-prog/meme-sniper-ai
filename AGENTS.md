# MemeSniper AI operating manual

## Project identity

MemeSniper AI is a Solana meme-coin research and screening system that discovers tokens, evaluates safety/rug risk, analyzes momentum and attention, ranks candidates, records signals, and prospectively measures real outcomes. It is a screening/research system, not a guaranteed price predictor. Do not overstate model accuracy. Production scoring changes must be evidence-backed.

## Local project

- Repository directory: `~/Projects/meme-sniper-ai`
- GitHub: https://github.com/1umyron-prog/meme-sniper-ai
- Primary development environment: macOS, VS Code, Docker Desktop, Docker Compose, PostgreSQL 16, Redis 7, FastAPI, and Python.

## Docker services

`docker-compose.yml` defines these six services:

| Service | Container |
|---|---|
| `api` | `meme_api` |
| `scanner` | `meme_scanner` |
| `signal_worker` | `meme_signal_worker` |
| `outcome_worker` | `meme_outcome_worker` |
| `postgres` | `meme_postgres` |
| `redis` | `meme_redis` |

Project Python commands should normally run inside Docker: host Python may not contain project dependencies. Prefer `docker compose exec -T api python ...`. Use `docker compose run --rm api ...` when an isolated temporary container is more appropriate. Do not assume Mac `python3` has SQLAlchemy, FastAPI, or httpx installed.

The scanner, signal worker, and outcome worker mount the workspace at `/app`; the API uses its built image. Inspect container contents when current workspace files are absent from the API. Tests can run against the mounted workspace with `docker compose exec -T scanner python -B -m unittest discover -s tests` and `docker compose exec -T scanner python -B -m unittest diagnostics.test_score_components`. PostgreSQL integration tests are opt-in; inspect their isolation before enabling them.

## Safety rules

- Inspect existing files before editing and run `git status` before significant work. Preserve unrelated user changes.
- Preserve PostgreSQL historical data. Never wipe Docker volumes without explicit approval.
- Never run `git reset --hard` or `git clean -fd` without explicit approval.
- Never drop/recreate `candidate_signals` or invent historical capture timestamps.
- Never silently substitute a different trading pair during outcome measurement. Use the exact original pair associated with the candidate signal.
- Avoid destructive migrations; prefer additive/safe migrations.
- Run appropriate tests before declaring work complete; report failures and skipped checks honestly.

When manual coding instructions are unavoidable, prefer complete whole-file replacements over asking the user to locate tiny sections. When Codex edits files directly, coherent targeted edits are fine.

## Current architecture

Paths describe the current working tree; inspect them again before changes.

| Area | Important paths and responsibilities |
|---|---|
| API | `backend/app/main.py`: health, database health, candidates, watchlist, search, and rug analysis routes |
| Database/models | `backend/app/db/database.py`, `backend/app/db/init_db.py`; `backend/app/models/` contains token, pair, profile, attention/social snapshot models and `candidate_signal.py` |
| Timing migration | `backend/app/db/migrations/outcome_capture_timing.py`: additive capture timing support |
| Scanners | `backend/app/scanners/discovery.py`: Solana profile discovery and pair retrieval; `backend/app/scanners/dexscreener.py`: DexScreener search integration |
| Candidate signals | `backend/app/models/candidate_signal.py`, `backend/app/services/candidate_signal_service.py`: persisted entry/score/outcome fields and eligibility/cooldown recording |
| Outcomes | `backend/app/services/candidate_outcome_service.py`: exact-pair capture, including direct DexScreener pair lookup; `backend/app/services/outcome_timing.py`: shared horizons and timing rules |
| Backtest summaries | `backend/app/services/backtest_summary_service.py`: historical deduplication and return summaries |
| Other services | `backend/app/services/token_service.py`, `profile_service.py`, `attention_service.py`, `social_service.py`, `social_collector.py`: market/profile/snapshot persistence and collection |
| Workers | `backend/app/workers/scanner_worker.py`, `candidate_signal_worker.py`, `candidate_outcome_worker.py`; `social_worker.py` exists but is not a configured Compose service |
| Analyzers | `backend/app/analyzers/candidate_scorer.py`, `opportunity_adjuster.py`, `momentum_analyzer.py`, `attention_analyzer.py`, `popularity_analyzer.py`, `social_velocity_analyzer.py` |
| Safety analyzers | `backend/app/analyzers/safety_engine.py`, `rug_analyzer.py`, `solana_safety.py`, `adjusted_holder_analyzer.py`, `owner_classifier.py` |
| Analysis | `backend/app/analysis/backtest_readiness.py` and its `README.md`; `diagnostics/score_components.py`, `diagnostics/outcome_timing_audit.py` |
| Reports | `reports/score_component_findings.md`, `reports/outcome_timing_rollout.md`, and timestamped JSON/Markdown audits: historical evidence, not current health snapshots |
| Tests | `tests/test_backtest_readiness.py`, `test_outcome_integrity.py`, `test_market_receipt.py`, `test_timing_migration.py`, `test_postgres_capture.py`; `diagnostics/test_score_components.py` |

## Backtesting rules

Horizons are **15m, 1h, 6h, 24h**. Each target is `detected_at + horizon`. The current inclusive capture window is target through target + 15 minutes, as defined in `outcome_timing.py`.

| Status | Meaning |
|---|---|
| `PENDING` | Awaiting an eligible capture/checkpoint |
| `COMPLETED` | Outcome recorded; timing classification must still be checked |
| `STALE` | No acceptable fresh observation/transient failure; retryable within the window |
| `NO_PAIR` | Exact pair unavailable or identity mismatch; retryable within the window |
| `MISSED` | Capture window expired without an acceptable outcome |
| `INVALID_ENTRY` | Entry price is invalid for return calculation |

Completed prospective outcomes have per-horizon `captured_at_15m`, `captured_at_1h`, `captured_at_6h`, and `captured_at_24h` timestamps. Observations must satisfy the allowed capture window. Requests must begin at/after the checkpoint; receipt must be within the window and not in the future. Local cached observations must not predate the checkpoint and must have trustworthy request/receipt provenance, matching token/pair identity, matching refresh/receipt times, and at most ten minutes of age. Late external responses outside the capture window must not be accepted. A qualifying cached observation may be saved after the deadline if still fresh: observation time and persistence time differ.

Use the exact original pair only. Never replace missing history with another pool or use shared `outcome_updated_at` to fabricate per-horizon capture times.

- `VERIFIED_PROSPECTIVE`: valid completed price/return arithmetic with a trustworthy capture timestamp in the allowed window, no later than report time.
- `LEGACY_UNVERIFIED`: valid historical completed outcomes with no capture timestamp. Preserve them, but classify separately.

Invalid timestamped outcomes are quarantined, not relabeled legacy. Never silently mix verified and legacy results in performance claims. Local HTTP receipt timing does not prove upstream exchange quote freshness or executable fills.

## Signal cohorts

- `DISCOVERY`: first eligible signal for a unique token; implemented as the first chronologically retained signal after historical 30-minute deduplication, before quality/outcome/timing filters.
- `REENTRY`: later eligible retained signals after the token's first eligible signal.
- `ALL`: reference view only.

Old observations inside the 30-minute cooldown are excluded analytically, never deleted from PostgreSQL. A later verified or CLEAN + HIGH signal cannot replace the original discovery. CLEAN + HIGH requires both `entry_quality == CLEAN` and `data_confidence == HIGH`. Repeated observations of one token are correlated.

## Important historical findings

These are historical findings, largely from legacy data, not permanent truths or verified prospective predictions. See `reports/score_component_findings.md` and related component reports; reevaluate with verified prospective outcomes.

- CLEAN entry quality historically showed much lower catastrophic-loss rates than CAUTION/POOR.
- HIGH confidence historically performed better than MEDIUM as a risk filter.
- Raw opportunity scores roughly 50–69 did not show monotonic predictive performance. Simply raising the opportunity threshold is not currently justified.
- Momentum, organic attention, base opportunity, and final opportunity score showed potentially adverse/nonmonotonic historical associations.
- Opportunity penalty appeared useful as a risk-warning feature.
- First-token discovery signals historically performed materially worse than later/re-entry observations.
- Production scoring weights remain unchanged while verified prospective data accumulates.

## Readiness thresholds

Readiness uses verified completed observations and distinct tokens among those completions, with the highest tier meeting **both** minimums:

| State | Completed observations | Completed unique tokens |
|---|---:|---:|
| `NOT_READY` | Fewer than 30 **or** | Fewer than 20 |
| `EARLY` | 30–74 in the usual progression | At least 20 |
| `DEVELOPING` | 75–149 in the usual progression | At least 40 |
| `READY_FOR_DIAGNOSTICS` | At least 150 | At least 75 |

The ranges describe the usual progression, not upper caps: 150 completions/40 tokens remains DEVELOPING; 75 completions/20 tokens remains EARLY. Integrity problems block affected cohorts. Global diagnostic readiness is the lowest state among verified 1h DISCOVERY, REENTRY, CLEAN + HIGH DISCOVERY, and CLEAN + HIGH REENTRY, with raw timing alerts also blocking it.

There is intentionally no automatic `READY_FOR_RECALIBRATION` state. A human/model review must decide whether recalibration is justified; diagnostic thresholds alone do not authorize it.

## Primary readiness command

```sh
docker compose exec -T api python -m backend.app.analysis.backtest_readiness
docker compose exec -T api python -m backend.app.analysis.backtest_readiness --json
```

The monitor uses a read-only repeatable-read PostgreSQL snapshot. Completion percentages use all due cohort signals, including legacy-era signals; they are coverage shares, not prospective-era capture-success rates. Do not sum shared coverage across timing categories.

## Current development philosophy

- Data quality before model optimization; verified prospective evidence over legacy assumptions.
- Analyze discovery and re-entry separately.
- Use median and downside-tail metrics: meme-coin returns contain extreme outliers.
- Do not optimize from tiny samples.
- Keep development on a low/no-cost path where practical. External paid social APIs are not required for the current phase.

See `docs/PROJECT_STATE.md` for a dated handoff and `docs/ROADMAP.md` for the ordered plan.
