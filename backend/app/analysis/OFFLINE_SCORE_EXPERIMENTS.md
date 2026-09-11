# Offline scoring experiments v1

**OFFLINE FIT IS NOT PRODUCTION APPROVAL.** This module has no production caller,
no model training, no grid search, no network market lookups, and no database writes.
It does not alter live scoring, weights, thresholds, workers, or historical rows.

## Run and reproduce

The normal module interface is:

```sh
python -B -m backend.app.analysis.offline_score_experiments
python -B -m backend.app.analysis.offline_score_experiments --json
```

The running API uses its built image and does not mount new workspace analysis files.
Run the module in a temporary container from that **same API image**, with the workspace
mounted read-only. This neither rebuilds nor restarts the live API or workers:

```sh
docker compose run --rm --no-deps \
  -v /Users/myronud/Projects/meme-sniper-ai:/research:ro \
  -w /research api python -B -m backend.app.analysis.offline_score_experiments
```

The default command reads a single PostgreSQL `REPEATABLE READ, READ ONLY`
transaction using its UTC transaction timestamp. No experiment invokes `watchlist`
or signal recording: those code paths may have side effects and require live inputs.

To save a new immutable snapshot, mount only the artifact directory writable and use
a new filename. `--snapshot-out` refuses to overwrite an existing snapshot:

```sh
docker compose run --rm --no-deps \
  -v /Users/myronud/Projects/meme-sniper-ai:/research:ro \
  -v /Users/myronud/Projects/meme-sniper-ai/reports:/artifacts \
  -w /research api python -B -m backend.app.analysis.offline_score_experiments \
  --snapshot-out /artifacts/offline_score_snapshot_NEW_TIMESTAMP.json --json
```

Replay the delivered snapshot, with **no database connection**:

```sh
docker compose run --rm --no-deps \
  -v /Users/myronud/Projects/meme-sniper-ai:/research:ro \
  -w /research api python -B -m backend.app.analysis.offline_score_experiments \
  --snapshot-in reports/offline_score_snapshot_20260907.json --json
```

Identical snapshot, code, and protocol produce identical canonical results. Live runs
naturally change as workers capture more data. The snapshot contains stored signal
fields, not credentials; its checksum detects accidental changes. Reports include
input, protocol, hypothesis and source hashes. The adjacent v1 freeze manifest records
these code dependencies before validation starts. Any drift blocks validation
judgments. Editing a manifest does not legitimize reusing a holdout: after inspecting
validation outcomes, any changed formula/protocol requires a new version and a new
future holdout. Do not repeatedly extend a validation window until a desired result appears.

## Fixed protocol, UTC

| Split | Entry interval, end exclusive | Use |
|---|---|---|
| TRAIN | 2026-09-05 00:00 → 2026-09-06 00:00 | Exposed exploratory reference; no coefficients fitted |
| DEVELOPMENT | 2026-09-06 00:00 → 2026-09-08 00:00 | Exposed exploratory checks; fixed formulations |
| VALIDATION | 2026-09-08 00:00 → 2026-09-15 00:00 | Future holdout, not yet observed at framework creation |

The prior component review already examined the available September 5–7 outcomes.
Calling a subset of those observations untouched validation would be leakage. TRAIN
and DEVELOPMENT are explicitly hypothesis-exposed; poor train size is not repaired
by borrowing validation data. No thresholds, caps, or coefficients are estimated
from outcomes in this framework. The fixed numbers below are pilot formulations,
not estimates of optimal weights.

Assign token ownership from the earliest chronologically retained signal in **all
stored history**, before eligibility, completion, timing, quality or lifecycle filters.
Signals within 30 minutes of the last retained token observation are excluded
analytically. DISCOVERY is the first retained signal; all subsequent ones are REENTRY.
The first retained re-entry is flagged before any outcome/variant filter.

A token first seen before September 6 belongs to TRAIN; one first seen September 6–7
belongs to DEVELOPMENT; new tokens from September 8 onward belong to VALIDATION.
An older token's observations after a boundary are excluded from the later split,
not moved into a past split. Ownership applies **across both lifecycles**: discovery
in TRAIN cannot leak through re-entry in DEVELOPMENT/VALIDATION. This evaluates
new-token generalization; it intentionally does not validate future monitoring of
old tokens. There is no shuffled-observation or overlapping-token fallback.

Purge entry observations whose full 1h + 15m capture window reaches or crosses the
split end. Also require the full window to have elapsed at snapshot time for all
eligible signals, even if a completed outcome was available sooner. This avoids
favoring quickly completed labels. Future signals and invalid identity/times are
excluded and surfaced; raw 1h timing anomalies (including cooldown duplicates) and
invalid completed outcomes block validation judgments.

## Baseline and experimental selection

BASELINE retains all mature, split-eligible **recorded production signals** with a
finite stored opportunity score >=50, and uses that exact stored score descending.
It never reconstructs a baseline from experimental formulas or from today's market
state. Current production's score sort was inspected in `backend/app/main.py`.

The recorded universe already passed the live worker's screening, top-25 selection
and cooldown. Rejected tokens, exact scan-batch membership and original tie order
were not persisted. Thus this is a **post-screen retention experiment**, not a full
replay of the historical watchlist or proof that a new top-25 ranker would work.
Display ties use detected_at then id deterministically. All within-split rankings
are descriptive; they are never used to choose a fraction of future observations.
Retention decisions use only the individual signal's entry-time features.

Every variant uses the fixed offline decision floor 50 on its experimental value,
plus any listed predicate. This does not change the production threshold. The
perturbations are explicitly defined in score units; component caps are not a replay
of production's missing-component normalization. Missing required features reject
that variant observation, remain in baseline/coverage, are listed by ID, and prevent
a supported comparison. Missing features are never filled with zero.

Let S be stored production `opportunity_score`, P stored `opportunity_penalty`,
M momentum, A organic attention, H prior-1h price change %, F prior-5m change %.

| Lifecycle | Variant | Fixed offline formulation |
|---|---|---|
| DISCOVERY | D_CAP_MOMENTUM | S − 0.25 max(M−70, 0) |
| DISCOVERY | D_CAP_ATTENTION | S − 0.25 max(A−25, 0) |
| DISCOVERY | D_CHASE_RISK | S − 10 if A≥25 and (H≥50 or F≥20), otherwise S |
| DISCOVERY | D_EXTRA_PENALTY | S − P |
| DISCOVERY | D_DEEMPHASIZE_RAW | 50 + 0.25(S−50) − P |
| REENTRY | R_CLEAN | S, require CLEAN |
| REENTRY | R_EXTRA_PENALTY | S − P (zero-penalty CLEAN signals unchanged) |
| REENTRY | R_CLEAN_MIDBAND | S, require CLEAN and 55≤S<60 |

Five discovery and three re-entry hypotheses, no cross-products or weight sweep.
No uniform momentum reversal or universal raw-score reversal is tested. R_CLEAN
uses CLEAN alone because HIGH's independent benefit is not established; CLEAN + HIGH
is reported separately. R_CLEAN_MIDBAND is also compared to R_CLEAN to avoid crediting
the score interval for a quality-filter effect. D_DEEMPHASIZE_RAW tests raw reward
relative to penalties, not raw score's isolated causal effect.

## Evaluation and evidence labels

Only the shared readiness classifier's **VERIFIED_PROSPECTIVE** completed 1h returns
enter primary metrics. Prices/arithmetic and per-horizon timing must pass. Missing,
legacy and invalid outcomes never become wins, zeros, or substituted-pair returns.
Legacy return statistics are a separate contextual field and never feed a comparison.
Stored capture timestamps do not independently prove upstream freshness, executable
fills, or every original request/provenance check. No historical as-of persistence
state or scoring version can be inferred if it was not recorded.

For each split, lifecycle and variant, JSON repeats BASELINE results and rankings,
entry-feature completeness, retained IDs, classification counts, and candidate-minus-
baseline metric deltas. Human output places BASELINE alongside the variant rows.
All requested return metrics are included: N, distinct tokens, median, mean, win >0,
loss ≤−50 and ≤−80, and gain ≥25, ≥50 and ≥100. Apply boundaries before rounding.

Coverage is retained mature signals / all eligible mature recorded signals, selected
**before filtering outcomes**. Verified completion coverage is reported separately.
This is not prospective-era capture success when a split also contains legacy rows.
Retained % in the human table applies to the whole variant, shared across its views.
Do not compare completion-only retention fractions to this denominator.

REENTRY includes observation-weighted, equal-token and first-reentry views. Each token
gets weight 1/n within the selected verified observations; weighted median is the
weighted empirical outcome median (average adjacent values at an exact half split).
Tail rates average token-specific rates. This controls frequency, not changing token
composition. First-reentry means the **first-ever retained re-entry**: if it was missed,
legacy, excluded by the boundary, or rejected by a variant, a later verified re-entry
cannot replace it. This is stricter than the earlier review's first-verified sensitivity.
CLEAN + HIGH metrics are an additional subset; they never replace discovery results.

`INSUFFICIENT_VALIDATION_SAMPLE` means fewer than 30 verified observations **or** 20
verified tokens for the relevant view. The same warning is printed on small exploratory
slices; it does not turn TRAIN/DEVELOPMENT into validation. For re-entry, all three
views must meet the floor before directional support can be assigned. This sample
floor is a triage heuristic, not statistical power or READY_FOR_DIAGNOSTICS.

A directional screen requires all relevant views to show:

- ≥5 percentage point reduction in ≤−50% rate;
- no worsening of median or ≤−80% rate;
- no more than 5 points deterioration in win or any reported upside rate;
- ≥25% overall retention, no missing required entry features, and baseline/candidate
  verified-completion coverage differing by at most 5 points.

Mean is reported, never the optimization target. Worsening median and catastrophic
loss in all relevant views is `DIRECTIONALLY_CONTRADICTED`; other mixed evidence is
`INCONCLUSIVE`. These are descriptive multi-metric screens, not significance tests:
no token-cluster uncertainty interval or multiple-comparison-adjusted superiority
claim is implemented. Directionally supported closed validation can only trigger
**human shadow-design review**, never deployment or automatic production approval.
No judgment passes while validation is still open, integrity/freeze checks fail,
or a required slice is insufficient. Re-entry midband also needs support versus CLEAN.

The freeze manifest is a reproducibility safeguard, not an external preregistration.
Future shadow selection should additionally assess uncertainty, market/time regimes,
completion-selection bias and an independent prospective test; thresholds alone do
not authorize recalibration. All eight formulations can remain offline research
comparators without choosing a single winner.

## Tests and syntax checks in the API environment

```sh
docker compose run --rm --no-deps \
  -v /Users/myronud/Projects/meme-sniper-ai:/research:ro -w /research \
  api python -B -m unittest discover -s tests

docker compose run --rm --no-deps \
  -v /Users/myronud/Projects/meme-sniper-ai:/research:ro -w /research \
  api python -B -m unittest diagnostics.test_score_components

docker compose run --rm --no-deps \
  -v /Users/myronud/Projects/meme-sniper-ai:/research:ro -w /research \
  api python -B -c "import ast,pathlib; [ast.parse(pathlib.Path(p).read_text(),filename=p) for p in ['backend/app/analysis/offline_score_experiments.py','tests/test_offline_score_experiments.py']]; print('Syntax checks passed')"
```

The three opt-in PostgreSQL integration tests remain disabled to avoid database writes.
