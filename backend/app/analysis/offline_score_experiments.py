"""Read-only, fixed-hypothesis research. Offline fit is not production approval.

Run in the API image; see OFFLINE_SCORE_EXPERIMENTS.md for replay and limitations.
Nothing in production imports this module. Selection uses entry features only.
"""
import argparse
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
import hashlib
import json
import math
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import select, text

from backend.app.analysis.backtest_readiness import classify_outcome, timing_metrics, VERIFIED, LEGACY
from backend.app.db.database import SessionLocal
from backend.app.models.candidate_signal import CandidateSignal
from backend.app.services.backtest_summary_service import _deduplicate_signals
from backend.app.services.outcome_timing import HORIZONS, finite_float, utc_naive

HOUR = next(h for h in HORIZONS if h['name'] == '1h')
MATURITY = timedelta(minutes=75)
LIFECYCLES = ('DISCOVERY', 'REENTRY')
PERIODS = ('TRAIN', 'DEVELOPMENT', 'VALIDATION')
INSUFFICIENT = 'INSUFFICIENT_VALIDATION_SAMPLE'
METRICS = ('median_return_percent', 'average_return_percent', 'win_rate_percent',
           'loss_50_rate_percent', 'loss_80_rate_percent', 'gain_25_rate_percent',
           'gain_50_rate_percent', 'gain_100_rate_percent')


@dataclass(frozen=True)
class Protocol:
    version: str = 'offline-v1-20260907'
    start: str = '2026-09-05T00:00:00'
    development_start: str = '2026-09-06T00:00:00'
    validation_start: str = '2026-09-08T00:00:00'
    validation_end: str = '2026-09-15T00:00:00'
    minimum_observations: int = 30
    minimum_tokens: int = 20
    minimum_retention_percent: float = 25.0
    minimum_loss50_improvement_pp: float = 5.0
    maximum_upside_rate_decline_pp: float = 5.0
    maximum_completion_gap_pp: float = 5.0

    def bounds(self):
        dates = [parse_time(x) for x in (self.start, self.development_start,
                                        self.validation_start, self.validation_end)]
        if not all(a < b for a, b in zip(dates, dates[1:])):
            raise ValueError('Protocol boundaries must be strictly chronological')
        return dict(zip(PERIODS, zip(dates, dates[1:])))


PROTOCOL = Protocol()
# Fixed, explainable perturbations, not fitted coefficients or production changes.
HYPOTHESES = {
    'DISCOVERY': {
        'BASELINE': 'Stored production opportunity_score; retain every recorded eligible signal.',
        'D_CAP_MOMENTUM': 'S - 0.25*max(momentum-70, 0); cap extreme momentum reward.',
        'D_CAP_ATTENTION': 'S - 0.25*max(attention-25, 0); cap extreme attention reward.',
        'D_CHASE_RISK': 'S - 10 when attention>=25 AND (prior 1h change>=50% OR 5m>=20%).',
        'D_EXTRA_PENALTY': 'S - opportunity_penalty; one extra application of the recorded penalty.',
        'D_DEEMPHASIZE_RAW': '50 + 0.25*(S-50) - opportunity_penalty; less raw reward relative to risk.',
    },
    'REENTRY': {
        'BASELINE': 'Stored production opportunity_score; retain every recorded eligible signal.',
        'R_CLEAN': 'Require entry_quality=CLEAN; retain production score and order.',
        'R_EXTRA_PENALTY': 'S - opportunity_penalty; zero-penalty CLEAN rows remain unchanged.',
        'R_CLEAN_MIDBAND': 'Require CLEAN and 55<=S<60; compare also against R_CLEAN.',
    },
}


def parse_time(value):
    return utc_naive(datetime.fromisoformat(value.replace('Z', '+00:00')))


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def utc_text(value):
    return utc_naive(value).isoformat() + 'Z'


def pack_rows(rows):
    """Only model fields; no database credentials or live market calls in artifacts."""
    def encode(v):
        if isinstance(v, datetime):
            return utc_text(v)
        if isinstance(v, float) and not math.isfinite(v):
            return str(v)  # retain malformed numeric evidence; finite_float rejects it
        return v
    return [{c.name: encode(getattr(r, c.name, None)) for c in CandidateSignal.__table__.columns}
            for r in sorted(rows, key=lambda r: r.id)]


def unpack_rows(data):
    rows = []
    for raw in data:
        fields = dict(raw)
        for key, value in fields.items():
            if value is not None and (key == 'detected_at' or key.startswith('captured_at_')
                                      or key == 'outcome_updated_at'):
                try:
                    fields[key] = parse_time(value)
                except (ValueError, TypeError, AttributeError):
                    pass  # the integrity classifier must see malformed timestamps
        rows.append(SimpleNamespace(**fields))
    return rows


def load_snapshot():
    with SessionLocal() as db:
        db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
        now = db.scalar(text("SELECT timezone('UTC', transaction_timestamp())"))
        rows = list(db.scalars(select(CandidateSignal).order_by(CandidateSignal.detected_at,
                                                               CandidateSignal.id)))
        payload = {'schema_version': 1, 'snapshot_utc': utc_text(now), 'rows': pack_rows(rows)}
    return {**payload, 'sha256': digest(payload)}


def read_snapshot(path):
    snapshot = json.loads(Path(path).read_text())
    payload = {k: snapshot[k] for k in ('schema_version', 'snapshot_utc', 'rows')}
    if payload['schema_version'] != 1 or snapshot['sha256'] != digest(payload):
        raise ValueError('Unsupported or corrupted snapshot')
    return snapshot


@dataclass(frozen=True)
class Observation:
    row: object
    lifecycle: str
    first_reentry: bool


def prepare(raw_rows, now, protocol=PROTOCOL):
    """Assign identities, lifecycle and ownership BEFORE score/outcome filters.

    Earliest-ever token ownership is global, across both lifecycles. Later-period
    observations of an earlier token are excluded, never reassigned or sampled.
    """
    bounds = protocol.bounds()
    ordered = sorted((r for r in raw_rows if r.token_address and
                      isinstance(r.detected_at, datetime) and utc_naive(r.detected_at) <= now),
                     key=lambda r: (utc_naive(r.detected_at), r.id))
    if len({r.id for r in raw_rows}) != len(raw_rows):
        raise ValueError('Duplicate signal IDs')
    retained, duplicates = _deduplicate_signals(ordered)
    seen, reentered, owners = set(), set(), {}
    splits = {p: {life: [] for life in LIFECYCLES} for p in PERIODS}
    exclusions = Counter()
    audit = []
    for row in retained:
        token, detected = row.token_address, utc_naive(row.detected_at)
        life = 'REENTRY' if token in seen else 'DISCOVERY'
        first_reentry = life == 'REENTRY' and token not in reentered
        seen.add(token)
        if life == 'REENTRY':
            reentered.add(token)
        owner = ('TRAIN' if detected < bounds['TRAIN'][1] else
                 'DEVELOPMENT' if detected < bounds['DEVELOPMENT'][1] else 'VALIDATION')
        owners.setdefault(token, owner)
        period = next((p for p, (start, end) in bounds.items() if start <= detected < end), None)
        reason = None
        if period is None:
            reason = 'OUTSIDE_PROTOCOL_PERIODS'
        elif owners[token] != period:
            reason = 'CROSS_BOUNDARY_TOKEN'
        elif detected + MATURITY >= bounds[period][1]:
            reason = 'BOUNDARY_OUTCOME_PURGE'
        elif detected + MATURITY > now:
            reason = 'NOT_FULLY_MATURE'
        elif finite_float(row.opportunity_score) is None or float(row.opportunity_score) < 50:
            reason = 'NOT_RECORDED_BASELINE_ELIGIBLE'
        if reason:
            exclusions[reason] += 1
        else:
            splits[period][life].append(Observation(row, life, first_reentry))
        audit.append({'id': row.id, 'token': token, 'lifecycle': life, 'first_reentry': first_reentry,
                      'period': period, 'owner': owners[token], 'excluded': reason})
    token_sets = {p: {o.row.token_address for g in splits[p].values() for o in g} for p in PERIODS}
    overlaps = {a + '/' + b: sorted(token_sets[a] & token_sets[b])
                for i, a in enumerate(PERIODS) for b in PERIODS[i+1:]}
    if any(overlaps.values()):
        raise AssertionError('Token leakage across periods')
    return splits, {'raw': len(raw_rows), 'retained': len(retained), 'duplicates_excluded': duplicates,
                    'invalid_identity_time_or_future': len(raw_rows)-len(ordered),
                    'exclusions': dict(sorted(exclusions.items())), 'token_overlaps': overlaps,
                    'leakage_count': sum(map(len, overlaps.values())), 'assignments': audit}


def candidate_score(row, lifecycle, variant):
    """Return (score, retained, feature_complete); outcomes are never accessed."""
    if variant not in HYPOTHESES[lifecycle]:
        raise ValueError('Variant cannot cross lifecycle boundaries')
    s = finite_float(row.opportunity_score)
    if s is None:
        return None, False, False
    fields = {
        'D_CAP_MOMENTUM': ('momentum_score',), 'D_CAP_ATTENTION': ('organic_attention_score',),
        'D_CHASE_RISK': ('organic_attention_score', 'price_change_1h', 'price_change_5m'),
        'D_EXTRA_PENALTY': ('opportunity_penalty',),
        'D_DEEMPHASIZE_RAW': ('opportunity_penalty',), 'R_EXTRA_PENALTY': ('opportunity_penalty',),
    }.get(variant, ())
    values = {f: finite_float(getattr(row, f, None)) for f in fields}
    if any(v is None for v in values.values()):
        return None, False, False
    keep = True
    if variant == 'D_CAP_MOMENTUM':
        s -= .25 * max(values['momentum_score']-70, 0)
    elif variant == 'D_CAP_ATTENTION':
        s -= .25 * max(values['organic_attention_score']-25, 0)
    elif variant == 'D_CHASE_RISK':
        if values['organic_attention_score'] >= 25 and (values['price_change_1h'] >= 50 or
                                                       values['price_change_5m'] >= 20):
            s -= 10
    elif variant in ('D_EXTRA_PENALTY', 'R_EXTRA_PENALTY'):
        s -= values['opportunity_penalty']
    elif variant == 'D_DEEMPHASIZE_RAW':
        s = 50 + .25*(s-50) - values['opportunity_penalty']
    elif variant in ('R_CLEAN', 'R_CLEAN_MIDBAND'):
        quality = getattr(row, 'entry_quality', None)
        if quality is None:
            return None, False, False
        keep = quality == 'CLEAN' and (variant != 'R_CLEAN_MIDBAND' or 55 <= s < 60)
    # Do not round before decisions; BASELINE's stored score is never recomputed.
    return s, keep and s >= 50, True


def stats(observations, token_weighted=False):
    counts = Counter(o.row.token_address for o in observations)
    values = sorted((float(o.row.return_1h_percent),
                     1 / counts[o.row.token_address] if token_weighted else 1)
                    for o in observations)
    result = {'N': len(values), 'unique_tokens': len(counts)}
    if not values:
        return {**result, **dict.fromkeys(METRICS)}
    total = math.fsum(w for _, w in values)
    cumulative = 0
    for i, (v, w) in enumerate(values):
        cumulative += w
        if cumulative >= total/2 - 1e-10:
            med = (v+values[i+1][0])/2 if math.isclose(cumulative, total/2, rel_tol=0, abs_tol=1e-10) and i+1 < len(values) else v
            break
    tests = (lambda x: x > 0, lambda x: x <= -50, lambda x: x <= -80,
             lambda x: x >= 25, lambda x: x >= 50, lambda x: x >= 100)
    results = [med, math.fsum(v*w for v, w in values)/total]
    results.extend(100*math.fsum(w for v, w in values if condition(v))/total for condition in tests)
    return {**result, **dict(zip(METRICS, (round(v, 6) for v in results)))}


def sufficient(metrics, protocol=PROTOCOL):
    return metrics['N'] >= protocol.minimum_observations and metrics['unique_tokens'] >= protocol.minimum_tokens


def evaluation(selected, eligible, now, protocol=PROTOCOL):
    verified = [o for o in selected if classify_outcome(o.row, HOUR, now) == VERIFIED]
    views = {'observation_weighted': stats(verified), 'token_weighted': stats(verified, True),
             # First-ever retained REENTRY is fixed before completion and filtering.
             'first_reentry_per_token': stats([o for o in verified if o.first_reentry]),
             'clean_high': stats([o for o in verified if o.row.entry_quality == 'CLEAN' and
                                  o.row.data_confidence == 'HIGH'])}
    return {'eligible_signals': len(eligible), 'retained_signals': len(selected),
            'retained_unique_tokens': len({o.row.token_address for o in selected}),
            'retention_percent': round(100*len(selected)/len(eligible), 6) if eligible else None,
            'verified_completion_percent': round(100*len(verified)/len(selected), 6) if selected else None,
            'classification_counts': dict(sorted(Counter(classify_outcome(o.row, HOUR, now)
                                                        for o in selected).items())),
            'views': views, 'sample_warnings': {view: None if sufficient(m, protocol) else INSUFFICIENT
                                               for view, m in views.items()}}


def compare(candidate, baseline, lifecycle, protocol=PROTOCOL):
    """Conservative multi-objective directional screen, never an approval gate."""
    views = ['observation_weighted'] if lifecycle == 'DISCOVERY' else [
        'observation_weighted', 'token_weighted', 'first_reentry_per_token']
    deltas = {v: {k: round(candidate['views'][v][k]-baseline['views'][v][k], 6)
                  if candidate['views'][v][k] is not None and baseline['views'][v][k] is not None else None
                  for k in METRICS} for v in views}
    reasons = []
    if any(not sufficient(report['views'][v], protocol) for report in (candidate, baseline) for v in views):
        reasons.append(INSUFFICIENT)
    if candidate['retention_percent'] is None or candidate['retention_percent'] < protocol.minimum_retention_percent:
        reasons.append('LOW_RETENTION')
    if candidate['verified_completion_percent'] is None or baseline['verified_completion_percent'] is None or abs(
            candidate['verified_completion_percent']-baseline['verified_completion_percent']) > protocol.maximum_completion_gap_pp:
        reasons.append('COMPLETION_SELECTION_IMBALANCE')
    support = all(d['loss_50_rate_percent'] is not None and
                  d['loss_50_rate_percent'] <= -protocol.minimum_loss50_improvement_pp and
                  d['median_return_percent'] >= 0 and d['loss_80_rate_percent'] <= 0 and
                  all(d[k] >= -protocol.maximum_upside_rate_decline_pp for k in
                      ('win_rate_percent', 'gain_25_rate_percent', 'gain_50_rate_percent', 'gain_100_rate_percent'))
                  for d in deltas.values())
    adverse = all(d['loss_50_rate_percent'] is not None and d['loss_50_rate_percent'] > 0 and
                  d['median_return_percent'] < 0 for d in deltas.values())
    status = (INSUFFICIENT if INSUFFICIENT in reasons else
              'INCONCLUSIVE' if reasons else 'DIRECTIONALLY_SUPPORTED' if support else
              'DIRECTIONALLY_CONTRADICTED' if adverse else 'INCONCLUSIVE')
    return {'status': status, 'reasons': reasons, 'candidate_minus_baseline_pp': deltas,
            'interpretation': 'Descriptive multi-metric screen; no statistical superiority or production approval.'}


def ranking(observations, lifecycle, variant):
    ranked = []
    for o in observations:
        score, keep, complete = candidate_score(o.row, lifecycle, variant)
        ranked.append({'id': o.row.id, 'token': o.row.token_address, 'detected_at': utc_text(o.row.detected_at),
                       'production_score': float(o.row.opportunity_score), 'experimental_score': score,
                       'retained': keep, 'feature_complete': complete})
    return sorted(ranked, key=lambda r: (r['experimental_score'] is None,
                                         -(r['experimental_score'] or 0), r['detected_at'], r['id']))


def source_hashes():
    root = Path(__file__).resolve().parents[3]
    files = ('backend/app/main.py', 'backend/app/services/candidate_signal_service.py',
             'backend/app/workers/candidate_signal_worker.py',
             'backend/app/analysis/offline_score_experiments.py',
             'backend/app/analysis/backtest_readiness.py', 'backend/app/services/outcome_timing.py',
             'backend/app/services/backtest_summary_service.py')
    return {name: hashlib.sha256((root/name).read_bytes()).hexdigest() for name in files}


def freeze_check(protocol=PROTOCOL):
    """A changed formula/protocol/dependency cannot quietly reuse the holdout."""
    path = Path(__file__).with_name('offline_score_experiments_v1.json')
    if not path.exists():
        return {}, ['PROTOCOL_NOT_FROZEN']
    manifest = json.loads(path.read_text())
    alerts = []
    if (manifest.get('source_sha256') != source_hashes() or
            manifest.get('protocol_sha256') != digest(asdict(protocol)) or
            manifest.get('hypotheses_sha256') != digest(HYPOTHESES)):
        alerts.append('FROZEN_PROTOCOL_OR_SOURCE_DRIFT')
    if parse_time(manifest['frozen_at_utc']) >= protocol.bounds()['VALIDATION'][0]:
        alerts.append('FREEZE_NOT_BEFORE_VALIDATION')
    return manifest, alerts


def build_report(raw_rows, *, now, protocol=PROTOCOL):
    now = utc_naive(now)
    splits, audit = prepare(raw_rows, now, protocol)
    freeze, freeze_alerts = freeze_check(protocol)
    valid_time = [r for r in raw_rows if isinstance(r.detected_at, datetime)]
    timing = timing_metrics(valid_time, [], HOUR, now)
    integrity = [f'{k}={timing[k]}' for k in ('captures_outside_allowed_window', 'future_captures',
                 'malformed_capture_timestamps', 'captured_noncompleted_outcomes') if timing[k]]
    invalid = [r.id for r in valid_time if classify_outcome(r, HOUR, now) in ('INVALID_DATA', 'INVALID_TIMING')]
    if invalid:
        integrity.append(f'quarantined_1h_outcomes={len(invalid)}')
    if audit['invalid_identity_time_or_future']:
        integrity.append('invalid_identity_time_or_future_rows')
    report = {'protocol': asdict(protocol), 'protocol_sha256': digest(asdict(protocol)),
              'hypotheses': HYPOTHESES, 'hypotheses_sha256': digest(HYPOTHESES),
              'snapshot_utc': utc_text(now), 'input_rows_sha256': digest(pack_rows(raw_rows)),
              'source_sha256': source_hashes(), 'freeze_manifest': freeze, 'freeze_alerts': freeze_alerts,
              'audit': audit, 'integrity_alerts': integrity,
              'baseline_definition': 'Recorded production selections, unchanged stored opportunity_score; descending score. '
                  'Equal scores use detected_at/id only for deterministic display. Rejected watchlist candidates, '
                  'exact scan batches and original tie order were not persisted; full live watchlist replay is impossible.',
              'ranking_definition': 'Descriptive within-period rankings only, not simultaneous executable selections. '
                  'Retention uses fixed entry-time predicates, never future rankings or outcomes.',
              'training_definition': 'No fitting, grid search or outcome-derived cutpoints. TRAIN and DEVELOPMENT '
                  'are hypothesis-exposed exploratory checks. VALIDATION is future, frozen and token-disjoint.',
              'approval': 'OFFLINE FIT IS NOT PRODUCTION APPROVAL. No formula is deployed or imported into live scoring.',
              'periods': {}, 'validation_decisions': {}}
    for period in PERIODS:
        cohorts = {}
        for life in LIFECYCLES:
            eligible = splits[period][life]
            baseline = evaluation(eligible, eligible, now, protocol)
            variants = {}
            for variant in HYPOTHESES[life]:
                ranked = ranking(eligible, life, variant)
                selected_ids = {r['id'] for r in ranked if r['retained']}
                selected = [o for o in eligible if o.row.id in selected_ids]
                candidate = evaluation(selected, eligible, now, protocol)
                comparison = compare(candidate, baseline, life, protocol)
                missing = [r['id'] for r in ranked if not r['feature_complete']]
                if missing:
                    comparison['status'] = 'INCONCLUSIVE' if comparison['status'] != INSUFFICIENT else INSUFFICIENT
                    comparison['reasons'].append('MISSING_ENTRY_FEATURES')
                variants[variant] = {'results': candidate, 'baseline': baseline,
                                     'comparison': comparison, 'rankings': ranked,
                                     'baseline_rankings': ranking(eligible, life, 'BASELINE'),
                                     'missing_feature_ids': missing}
            # Isolate midband conditioning from the CLEAN gate.
            if life == 'REENTRY':
                variants['R_CLEAN_MIDBAND']['comparison_to_clean'] = compare(
                    variants['R_CLEAN_MIDBAND']['results'], variants['R_CLEAN']['results'], life, protocol)
            cohorts[life] = {'eligible_tokens': len({o.row.token_address for o in eligible}),
                             'eligible_ids_chronological': [o.row.id for o in eligible],
                             'legacy_context_only': stats([o for o in eligible if classify_outcome(o.row, HOUR, now) == LEGACY]),
                             'variants': variants}
        start, end = protocol.bounds()[period]
        report['periods'][period] = {'start_inclusive_utc': utc_text(start), 'end_exclusive_utc': utc_text(end),
                                     'eligible_unique_tokens': len({o.row.token_address for g in splits[period].values() for o in g}),
                                     'verified_unique_tokens': len({o.row.token_address for g in splits[period].values() for o in g
                                                                   if classify_outcome(o.row, HOUR, now) == VERIFIED}),
                                     'status': 'NOT_STARTED' if now < start else 'IN_PROGRESS' if now < end else 'CLOSED',
                                     'cohorts': cohorts}
    for life in LIFECYCLES:
        decisions = {}
        for name, variant in report['periods']['VALIDATION']['cohorts'][life]['variants'].items():
            if name == 'BASELINE':
                continue
            comparison = variant['comparison']
            status = comparison['status']
            if freeze_alerts:
                status = 'BLOCKED_BY_PROTOCOL_DRIFT'
            elif integrity:
                status = 'BLOCKED_BY_INTEGRITY'
            elif report['periods']['VALIDATION']['status'] != 'CLOSED':
                status = INSUFFICIENT if status == INSUFFICIENT else 'AWAITING_CLOSED_VALIDATION'
            # The nonlinear midband hypothesis must improve on CLEAN, not just on ALL.
            elif name == 'R_CLEAN_MIDBAND' and variant['comparison_to_clean']['status'] != 'DIRECTIONALLY_SUPPORTED':
                status = 'INCONCLUSIVE' if status != INSUFFICIENT else status
            decisions[name] = {'status': status, 'eligible_for_shadow_design_review': status == 'DIRECTIONALLY_SUPPORTED',
                               'production_approved': False}
        report['validation_decisions'][life] = decisions
    return report


def human_report(report):
    lines = ['# Offline scoring experiments', '', report['approval'], '',
             'Snapshot: '+report['snapshot_utc'], 'Protocol: '+report['protocol']['version'],
             'Token leakage count: '+str(report['audit']['leakage_count']),
             'Integrity alerts: '+str(report['integrity_alerts']),
             'Freeze alerts: '+str(report['freeze_alerts']), '', report['baseline_definition'], '',
             report['ranking_definition'], '', report['training_definition'], '',
             'All percentages below use verified 1h completions; coverage uses all mature eligible signals, '
             'including missing/legacy outcomes. Retained % is the overall variant coverage, shared across its metric views. '
             'First re-entry is first-ever retained re-entry, with no replacement.',
             'Metric sample warning: fewer than 30 verified observations or 20 verified tokens. '
             'Direction screens also require >=25% retention, comparable completion coverage and multi-metric agreement.']
    for period, block in report['periods'].items():
        lines += ['', '## '+period+' — '+block['status'], '',
                  block['start_inclusive_utc']+' through '+block['end_exclusive_utc']+' (exclusive; last 75m purged).']
        for life, cohort in block['cohorts'].items():
            lines += ['', '### '+life, '', f"Eligible tokens: {cohort['eligible_tokens']}", '',
                      '| Variant / view | N | Tokens | Median % | Mean % | Win % | ≤−50 % | ≤−80 % | ≥25 % | ≥50 % | ≥100 % | Retained % | Warning |',
                      '|---|'+'---:|'*11+'---|']
            for name, variant in cohort['variants'].items():
                results = variant['results']
                views = ['observation_weighted'] if life == 'DISCOVERY' else [
                    'observation_weighted', 'token_weighted', 'first_reentry_per_token']
                for view in views:
                    m = results['views'][view]
                    numbers = [m['N'], m['unique_tokens']] + [m[k] for k in METRICS] + [results['retention_percent']]
                    lines.append('| '+name+' / '+view+' | '+' | '.join('—' if x is None else f'{x:.2f}' for x in numbers)+
                                 ' | '+(results['sample_warnings'][view] or 'DESCRIPTIVE_ONLY')+' |')
            lines.append('')
            for name, variant in cohort['variants'].items():
                if name != 'BASELINE':
                    lines.append(f"- {name}: {variant['comparison']['status']}; reasons={variant['comparison']['reasons']}. "
                                 'BASELINE in the table; paired baseline results and rankings repeated in JSON.')
    lines += ['', '## Hypotheses (fixed before validation)', '']
    for life, hypotheses in report['hypotheses'].items():
        lines.extend(f'- {life} {name}: {formula}' for name, formula in hypotheses.items() if name != 'BASELINE')
    lines += ['', '## Validation decisions', '', '```json', json.dumps(report['validation_decisions'], indent=2), '```',
              '', 'Exact assignments, exclusions, all rankings, CLEAN + HIGH slices, legacy-only context and metric deltas are in --json.',
              'No superiority claim from a tiny slice. Directional support is a research triage rule, not a significance test.']
    return '\n'.join(lines) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--snapshot-in', help='Replay frozen JSON; no database connection')
    parser.add_argument('--snapshot-out', help='Save immutable input snapshot; refuses overwriting')
    args = parser.parse_args(argv)
    snapshot = read_snapshot(args.snapshot_in) if args.snapshot_in else load_snapshot()
    if args.snapshot_out:
        with Path(args.snapshot_out).open('x') as stream:
            json.dump(snapshot, stream, sort_keys=True, indent=2, allow_nan=False)
    report = build_report(unpack_rows(snapshot['rows']), now=parse_time(snapshot['snapshot_utc']))
    report['snapshot_sha256'] = snapshot['sha256']
    print(json.dumps(report, sort_keys=True, indent=2, allow_nan=False) if args.json else human_report(report))


if __name__ == '__main__':
    main()
