"""Verified backtest readiness. Run with python -m backend.app.analysis.backtest_readiness.

Lifecycle is assigned to chronologically retained signals before outcome/quality
filtering. Category completion rates share the cohort's timestamp-based due
population: no rollout epoch exists for assigning incomplete rows to a timing
category. They are coverage shares, not prospective-era capture success rates.
"""
import argparse
from collections import Counter
from datetime import datetime
import json
from math import ceil
from statistics import median

from sqlalchemy import select, text

from backend.app.db.database import SessionLocal
from backend.app.models.candidate_signal import CandidateSignal
from backend.app.services.backtest_summary_service import _deduplicate_signals, _return_statistics
from backend.app.services.outcome_timing import (
    ACTIVE_STATUSES, CAPTURE_GRACE_MINUTES, HORIZONS, finite_float,
    positive_float, timing_category, utc_naive, window,
)

VERIFIED = 'VERIFIED_PROSPECTIVE'
LEGACY = 'LEGACY_UNVERIFIED'
RETAINED_STATUSES = ('PENDING', 'MISSED', 'STALE', 'NO_PAIR', 'INVALID_ENTRY')
COMPONENTS = ('safety_score', 'momentum_score', 'organic_attention_score', 'popularity_score',
              'base_opportunity_score', 'opportunity_penalty', 'opportunity_score')
COHORTS = ('ALL', 'DISCOVERY', 'REENTRY', 'CLEAN_HIGH_ALL', 'CLEAN_HIGH_DISCOVERY', 'CLEAN_HIGH_REENTRY')
IMPORTANT = ('DISCOVERY', 'CLEAN_HIGH_DISCOVERY', 'REENTRY', 'CLEAN_HIGH_REENTRY')
STATES = ('NOT_READY', 'EARLY', 'DEVELOPING', 'READY_FOR_DIAGNOSTICS')
THRESHOLDS = (('READY_FOR_DIAGNOSTICS', 150, 75), ('DEVELOPING', 75, 40), ('EARLY', 30, 20))


def readiness_state(completed, unique_tokens):
    """Highest tier for which BOTH minimums are met; no gap between tiers."""
    return next((state for state, n, tokens in THRESHOLDS
                 if completed >= n and unique_tokens >= tokens), 'NOT_READY')


def classify_outcome(row, horizon, now):
    """Never turn invalid timestamped outcomes into unverified historical returns."""
    status = getattr(row, horizon['status_field'], None)
    target, end = window(row, horizon)
    if status != 'COMPLETED':
        if status in ACTIVE_STATUSES:
            return 'PENDING' if now < target else ('MISSED' if now > end else status)
        return status if status in RETAINED_STATUSES else 'INVALID_DATA'
    # Validate both arithmetic and timing rather than trusting COMPLETED alone.
    value = finite_float(getattr(row, horizon['return_field'], None))
    entry = positive_float(row.entry_price_usd)
    price = positive_float(getattr(row, horizon['price_field'], None))
    computed = finite_float((price / entry - 1) * 100) if entry and price else None
    if (value is None or computed is None or not row.pair_address
            or abs(value - computed) > .011):
        return 'INVALID_DATA'
    captured = getattr(row, horizon['captured_field'], None)
    if captured is not None and not isinstance(captured, datetime):
        return 'INVALID_TIMING'
    category = timing_category(row, horizon, now)
    if category == 'INVALID_TIMING' or now < target:
        return 'INVALID_TIMING'
    return VERIFIED if category == 'VERIFIED_TIMING' else LEGACY


def percentile90(values):
    """Nearest-rank p90 (ceil(0.9*N)); no extrapolation for small samples."""
    return sorted(values)[ceil(.9 * len(values)) - 1] if values else None


def component_diagnostics(rows, horizon, category):
    n = len(rows)
    result = {'status': 'INSUFFICIENT_SAMPLE' if n < 30 else 'DESCRIPTIVE_ONLY',
              'completed': n, 'completed_unique_tokens': len({r.token_address for r in rows}),
              'conclusions': None, 'components': {}}
    for component in COMPONENTS:
        available = [r for r in rows if finite_float(getattr(r, component, None)) is not None]
        count = len(available)
        item = {'observations': count, 'missing_scores': n-count, 'quintiles': []}
        if count == 0 or (category == VERIFIED and count < 30):
            item['status'] = 'INSUFFICIENT_SAMPLE'
        else:
            item['status'] = 'DESCRIPTIVE_ONLY' if count >= 30 else 'SMALL_SAMPLE'
            values = sorted(float(getattr(r, component)) for r in available)
            cuts = sorted({values[ceil(count*q/5)-1] for q in range(1, 5)} - {values[-1]})
            lower = float('-inf')
            for upper in cuts + [float('inf')]:
                band = [r for r in available if lower < float(getattr(r, component)) <= upper]
                if band:
                    tokens = len({r.token_address for r in band})
                    item['quintiles'].append({
                        'score_min': min(float(getattr(r, component)) for r in band),
                        'score_max': max(float(getattr(r, component)) for r in band),
                        'N': len(band), 'unique_tokens': tokens,
                        'small_sample': len(band) < 30 or tokens < 20,
                        **_return_statistics([getattr(r, horizon['return_field']) for r in band]),
                    })
                lower = upper
        result['components'][component] = item
    return result


def timing_metrics(rows, verified, horizon, now):
    delays = [(utc_naive(getattr(r, horizon['captured_field'])) - window(r, horizon)[0]).total_seconds()
              for r in verified]
    outside, future, malformed, incomplete = [], [], [], []
    # Audit every recorded timestamp, including ones excluded from VERIFIED.
    # Looking only at accepted captures would make outside-window counts tautologically zero.
    for r in rows:
        captured = getattr(r, horizon['captured_field'], None)
        if captured is None:
            continue
        if not isinstance(captured, datetime):
            malformed.append(r.id)
            continue
        captured = utc_naive(captured)
        target, end = window(r, horizon)
        if not target <= captured <= end:
            outside.append(r.id)
        if captured > now:
            future.append(r.id)
        if getattr(r, horizon['status_field'], None) != 'COMPLETED':
            incomplete.append(r.id)
    return {'observations': len(delays), 'unit': 'seconds', 'p90_method': 'nearest_rank',
            'minimum_capture_delay': min(delays) if delays else None,
            'median_capture_delay': median(delays) if delays else None,
            'p90_capture_delay': percentile90(delays),
            'maximum_capture_delay': max(delays) if delays else None,
            'captures_outside_allowed_window': len(outside), 'outside_window_signal_ids': outside,
            'future_captures': len(future), 'future_capture_signal_ids': future,
            'malformed_capture_timestamps': len(malformed),
            'captured_noncompleted_outcomes': len(incomplete),
            'audit_population': 'all recorded timestamps in this cohort, including quarantined outcomes'}


def horizon_report(rows, horizon, now):
    buckets = {key: [] for key in (VERIFIED, LEGACY, *RETAINED_STATUSES, 'INVALID_TIMING', 'INVALID_DATA')}
    for row in rows:
        buckets[classify_outcome(row, horizon, now)].append(row)
    due = sum(now >= window(r, horizon)[0] for r in rows)
    coverage = {'signals': len(rows), 'unique_tokens': len({r.token_address for r in rows}),
                'eligible_due': due, 'not_yet_due': len(rows)-due,
                **{s.lower(): len(buckets[s]) for s in RETAINED_STATUSES},
                'invalid_timing': len(buckets['INVALID_TIMING']), 'invalid_data': len(buckets['INVALID_DATA'])}
    timing = timing_metrics(rows, buckets[VERIFIED], horizon, now)
    groups = {}
    for category in (VERIFIED, LEGACY):
        completed = buckets[category]
        groups[category] = {
            **coverage,
            'count_scope': 'signals, unique_tokens, due and noncompleted counts refer to the shared cohort',
            'completed': len(completed),
            'completed_unique_tokens': len({r.token_address for r in completed}),
            'completion_rate_percent': round(100*len(completed)/due, 2) if due else None,
            'completion_rate_denominator': 'all eligible/due signals in this cohort, not an inferred rollout era',
            'returns': _return_statistics([getattr(r, horizon['return_field']) for r in completed]),
            'component_diagnostics': component_diagnostics(completed, horizon, category),
        }
    sample_state = readiness_state(len(buckets[VERIFIED]), groups[VERIFIED]['completed_unique_tokens'])
    blocked = any(timing[k] for k in ('captures_outside_allowed_window', 'future_captures',
                  'malformed_capture_timestamps', 'captured_noncompleted_outcomes')) or bool(
                      coverage['invalid_timing'] or coverage['invalid_data'])
    groups[VERIFIED]['capture_timing'] = timing
    groups[VERIFIED]['readiness'] = {'state': 'NOT_READY' if blocked else sample_state,
        'sample_state': sample_state, 'blocked_by_integrity': blocked,
        'completed': len(buckets[VERIFIED]), 'unique_tokens': groups[VERIFIED]['completed_unique_tokens']}
    return {'coverage': coverage,
            'stored_status_counts': dict(Counter(getattr(r, horizon['status_field'], None) or 'UNKNOWN' for r in rows)),
            'classification_counts': {k: len(v) for k, v in buckets.items()}, 'categories': groups}


def build_report(raw_rows, *, now):
    """Pure analysis: no row mutation. Lifecycle is independent of completion/quality."""
    now = utc_naive(now)
    ordered = sorted((r for r in raw_rows if r.token_address and isinstance(r.detected_at, datetime)),
                     key=lambda r: (utc_naive(r.detected_at), r.id))
    rows, duplicates = _deduplicate_signals(ordered)
    cohorts = {name: [] for name in COHORTS}
    seen = set()
    for row in rows:
        lifecycle = 'REENTRY' if row.token_address in seen else 'DISCOVERY'
        seen.add(row.token_address)
        cohorts['ALL'].append(row)
        cohorts[lifecycle].append(row)
        if row.entry_quality == 'CLEAN' and row.data_confidence == 'HIGH':
            cohorts['CLEAN_HIGH_ALL'].append(row)
            cohorts['CLEAN_HIGH_' + lifecycle].append(row)
    reports = {name: {'signals': len(group), 'unique_tokens': len({r.token_address for r in group}),
                     'horizons': {h['name']: horizon_report(group, h, now) for h in HORIZONS}}
               for name, group in cohorts.items()}
    readiness = {name: reports[name]['horizons']['1h']['categories'][VERIFIED]['readiness'] for name in IMPORTANT}
    # Raw timing audit additionally surfaces corrupt captures on excluded duplicates.
    raw_timing = {h['name']: timing_metrics(ordered, [], h, now) for h in HORIZONS}
    alerts = []
    for name, metrics in raw_timing.items():
        for field in ('captures_outside_allowed_window', 'future_captures',
                      'malformed_capture_timestamps', 'captured_noncompleted_outcomes'):
            if metrics[field]:
                alerts.append(f'{name}: {field}={metrics[field]} (raw signals)')
    for h in HORIZONS:
        coverage = reports['ALL']['horizons'][h['name']]['coverage']
        if coverage['invalid_data'] or coverage['invalid_timing']:
            alerts.append(f"{h['name']}: quarantined invalid_data={coverage['invalid_data']}, invalid_timing={coverage['invalid_timing']}")
    return {
        'schema_version': 1, 'generated_at_utc': now.isoformat() + 'Z',
        'dataset': {'raw_signals': len(raw_rows), 'analyzed': len(rows), 'duplicates_excluded': duplicates,
                    'invalid_identity_or_time_excluded': len(raw_rows)-len(ordered), 'unique_tokens': len(seen)},
        'definitions': {
            'lifecycle': 'first retained 30-minute-deduplicated signal per token is DISCOVERY, before any quality/outcome filter; later retained signals are REENTRY',
            'all': 'reference only; readiness decisions use separate DISCOVERY and REENTRY cohorts',
            'completion_rates': 'category completions / all due cohort signals; shared coverage is not additive across categories',
            'timing': 'UTC HTTP response receipt; does not establish upstream quote freshness',
            'capture_grace_minutes': CAPTURE_GRACE_MINUTES,
            'p90': 'nearest rank ceil(0.90*N)',
            'quintiles': 'computed separately within each completed timing category/cohort/horizon; equal scores never split',
            'readiness': 'highest tier meeting both observation and completed-token minimums; diagnostic use only',
        },
        'thresholds': {name: {'completed_minimum': n, 'unique_tokens_minimum': t} for name, n, t in THRESHOLDS},
        'cohorts': reports, 'verified_1h_readiness': readiness,
        'raw_timing_integrity': raw_timing, 'timing_integrity_alerts': alerts,
        'diagnostic_readiness': 'NOT_READY' if alerts else min((v['state'] for v in readiness.values()), key=STATES.index),
        'overall_status': 'NOT_READY FOR SCORE RECALIBRATION',
        'recommendation': 'Continue collecting verified prospective outcomes. Diagnostic readiness never authorizes production recalibration.',
    }


def load_report():
    with SessionLocal() as db:
        db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
        now = db.scalar(text("SELECT timezone('UTC', transaction_timestamp())"))
        rows = list(db.scalars(select(CandidateSignal).order_by(CandidateSignal.detected_at, CandidateSignal.id)))
        return build_report(rows, now=now)


def human_report(report):
    data = report['dataset']
    lines = ['# MemeSniper Verified Backtest Readiness', report['generated_at_utc'], '',
             f"Dataset: raw {data['raw_signals']} | analyzed {data['analyzed']} | duplicates excluded {data['duplicates_excluded']} | unique tokens {data['unique_tokens']}"]
    for h in ('15m', '1h'):
        group = report['cohorts']['ALL']['horizons'][h]['categories'][VERIFIED]
        rate = group['completion_rate_percent']
        rate_text = 'n/a' if rate is None else f'{rate:.2f}%'
        lines += [f"Verified {h}: completed {group['completed']} | unique tokens {group['completed_unique_tokens']} | completion {rate_text} of {group['eligible_due']} due"]
    lines += ['Completion rates use all due signals, including legacy-era signals.', '', 'VERIFIED 1H READINESS']
    for name, state in report['verified_1h_readiness'].items():
        label = name.replace('CLEAN_HIGH', 'CLEAN + HIGH').replace('_', ' ')
        lines.append(f"{label}: {state['state']} (completed {state['completed']}, unique tokens {state['unique_tokens']})")
    lines += ['', 'Timing integrity']
    for h in ('15m', '1h'):
        counts = report['raw_timing_integrity'][h]
        timing = report['cohorts']['ALL']['horizons'][h]['categories'][VERIFIED]['capture_timing']
        lines.append(f"{h} outside-window captures: {counts['captures_outside_allowed_window']} | verified delay seconds min/median/p90/max: "
                     + '/'.join('n/a' if timing[k] is None else f'{timing[k]:.2f}' for k in (
                         'minimum_capture_delay', 'median_capture_delay', 'p90_capture_delay', 'maximum_capture_delay')))
    if report['timing_integrity_alerts']:
        lines.append('ALERT: ' + '; '.join(report['timing_integrity_alerts']))
    statuses = [report['cohorts']['ALL']['horizons'][h]['categories'][VERIFIED]['component_diagnostics']['status'] for h in ('15m', '1h')]
    lines += ['', 'Verified component diagnostics: ' + ('INSUFFICIENT_SAMPLE' if all(s == 'INSUFFICIENT_SAMPLE' for s in statuses)
              else '15m ' + statuses[0] + '; 1h ' + statuses[1] + ' (tables in --json)'),
              'Legacy historical data (separate statistics in --json):']
    for h in ('15m', '1h', '6h', '24h'):
        legacy = report['cohorts']['ALL']['horizons'][h]['categories'][LEGACY]
        lines.append(f"{h}: {legacy['completed']} completed, {legacy['completed_unique_tokens']} unique tokens")
    lines += ['', 'Overall status: ' + report['overall_status'], report['recommendation']]
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', action='store_true', help='print the complete structured report')
    args = parser.parse_args(argv)
    report = load_report()
    print(json.dumps(report, indent=2, allow_nan=False) if args.json else human_report(report))


if __name__ == '__main__':
    main()
