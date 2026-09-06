# MemeSniper AI roadmap

Ordered plan based on the working tree inspected on 2026-09-06 UTC. Checked items are implemented foundations, not claims of predictive accuracy or full production hardening. Production scoring stays frozen during verified prospective collection.

## Phase 1 — Core scanner and safety

- [x] Dockerized API, scanner, PostgreSQL, and Redis environment.
- [x] Discover relevant Solana token profiles and pairs through DexScreener.
- [x] Persist tokens/pairs and refresh monitored market data.
- [x] Analyze rug risk, authorities, holder concentration, and safety.
- [x] Screen and rank candidate tokens through API services.

## Phase 2 — Market intelligence

- [x] Momentum analysis from market activity.
- [x] Attention snapshots and attention-change analysis.
- [x] Popularity analysis from profile quality and social/web presence.
- [x] Promotion awareness, boost context, and opportunity penalties.
- [x] Token profile enrichment and explanatory candidate fields.
- [x] Initial social snapshot/velocity infrastructure and GDELT web/news collector.
- [ ] Validate reliable external mention coverage; current social infrastructure is limited and its worker is not a Compose service.

## Phase 3 — Signal and backtesting infrastructure

- [x] Record candidate signals with entry and score context.
- [x] Enforce the 30-minute signal cooldown.
- [x] Measure 15m, 1h, 6h, and 24h outcomes through the outcome worker.
- [x] Capture the exact original pair without substituting another pool.
- [x] Record per-horizon capture timestamps.
- [x] Enforce checkpoint timing windows, local observation provenance, and late-response rejection.
- [x] Support PENDING, COMPLETED, STALE, NO_PAIR, MISSED, and INVALID_ENTRY statuses.
- [x] Separate VERIFIED_PROSPECTIVE and LEGACY_UNVERIFIED outcomes; quarantine invalid timing/data.
- [x] Analyze DISCOVERY and REENTRY separately, retaining ALL as reference only.
- [x] Exclude historical cooldown duplicates analytically while preserving database rows.
- [x] Provide a read-only readiness monitor and automated integrity/readiness tests.

## Phase 4 — Verified prospective validation — CURRENT

- [ ] Accumulate enough verified 1h outcomes across independent tokens.
- [ ] Accumulate unique-token discovery observations, including CLEAN + HIGH discovery.
- [ ] Continuously monitor capture quality and worker coverage.
- [ ] Inspect timing alerts and investigate anomalies without rewriting history.
- [ ] Reach diagnostic readiness thresholds for the important separate 1h cohorts.
- [ ] Run verified component diagnostics with adequate cohort/token samples and downside-tail metrics.
- [ ] Compare legacy conclusions with verified prospective evidence.
- [ ] Decide through human/model review whether scoring recalibration is justified.

These are ongoing validation goals; preliminary descriptive tables already exist. The monitor has no automatic READY_FOR_RECALIBRATION state. See `../AGENTS.md` for threshold and fallback rules and `PROJECT_STATE.md` for the dated counts.

## Phase 5 — Scoring recalibration

- [ ] Diagnose individual component predictive direction using verified data.
- [ ] Recalibrate momentum behavior if verified data confirms inversion.
- [ ] Recalibrate attention weighting if justified.
- [ ] Evaluate the opportunity penalty subsystem as a risk-warning feature.
- [ ] Calibrate opportunity score to actual outcome probability/risk.
- [ ] Treat discovery and re-entry as separate models/rules if evidence supports it.
- [ ] Prospectively validate proposed scoring on held-out tokens/time periods before production adoption.

Do not raise thresholds merely because of legacy results, optimize from tiny samples, or mark recalibration complete before validation.

## Phase 6 — User-facing product

Candidate and watchlist API endpoints exist; the following user-facing product work remains future scope:

- [ ] Usable dashboard and candidate ranking UI.
- [ ] Token detail pages.
- [ ] Clear risk explanations.
- [ ] Clear entry-quality explanations.
- [ ] Verified historical performance display with visible timing/cohort distinctions.
- [ ] Alerts/notifications.
- [ ] User-facing watchlists.

## Phase 7 — Production hardening

- [ ] Review secrets and remove/rotate exposed credentials if applicable.
- [ ] Establish backups and test restoration.
- [ ] Formalize additive database migration discipline and rollback planning.
- [ ] Add operational monitoring and actionable failure alerts.
- [ ] Test restart/recovery behavior.
- [ ] Harden rate-limit handling and common external API failure recovery.
- [ ] Review API security and access controls.
- [ ] Improve structured logging and retention.
- [ ] Prepare deployment and operational runbooks.
- [ ] Maintain documentation and refresh handoff snapshots as the system evolves.

Existing restart policies, error handling, and logs are foundations; these checkboxes represent operational validation and hardening still to do.

## Deferred / optional

- [ ] Genuine external social mention velocity across social platforms.
- [ ] Paid API integrations, only if their value justifies cost.
- [ ] Advanced ML models after sufficient trustworthy evidence exists.
- [ ] Automated trading/execution.

Automated trade execution is **not required for MemeSniper v1**. Keep the current phase on a low/no-cost path where practical; paid social APIs are optional.

## V1 definition

A realistic MemeSniper v1:

- Reliably discovers relevant Solana meme tokens.
- Filters obvious/high-risk candidates.
- Ranks candidates with explainable, evidence-backed signals.
- Distinguishes discovery from re-entry setups.
- Records auditable, prospectively timed outcomes.
- Provides a usable dashboard/watchlist.
- Shows historical/verified performance honestly, without overstating prediction accuracy.
- Survives restarts and common API failures.
- Does not require automated trade execution.
