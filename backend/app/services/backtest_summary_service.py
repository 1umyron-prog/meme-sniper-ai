"""Read-only backtest reporting with timestamp-based eligibility and timing provenance."""
from collections import Counter
from datetime import datetime, timedelta
from statistics import mean, median

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models.candidate_signal import CandidateSignal
from backend.app.services.outcome_timing import (
    ACTIVE_STATUSES, HORIZONS as OUTCOME_HORIZONS, KNOWN_STATUSES,
    finite_float, positive_float, timing_category, utc_naive, utcnow, window,
)

COOLDOWN_MINUTES = 30
HORIZONS = {h['name']: h for h in OUTCOME_HORIZONS}
TIMING_CATEGORIES = ('VERIFIED_TIMING', 'LEGACY_UNVERIFIED_TIMING', 'INVALID_TIMING', 'INVALID_DATA')


def build_backtest_summary(db: Session, *, now: datetime | None = None) -> dict:
    # One report time for every group and horizon. Caller may supply its snapshot time.
    now = utc_naive(now or utcnow())
    raw_rows = list(db.scalars(select(CandidateSignal).order_by(
        CandidateSignal.detected_at, CandidateSignal.id)))
    rows, duplicates = _deduplicate_signals(raw_rows)
    result = {
        'generated_at_utc': now.isoformat(),
        'timing_definition': 'UTC HTTP response receipt; legacy NULL timestamps are unverified',
        'dataset': {'raw_signals': len(raw_rows), 'signals_analyzed': len(rows),
                    'duplicates_excluded': duplicates,
                    'unique_tokens': len({r.token_address for r in rows}),
                    'cooldown_minutes': COOLDOWN_MINUTES},
        'overall': _group_summary(rows, now),
        'score_bands': _score_band_summary(rows, now),
    }
    for name, field in [('entry_quality', 'entry_quality'), ('confidence', 'data_confidence'),
                        ('opportunity_level', 'opportunity_level'), ('promotion_level', 'promotion_level')]:
        result[name] = _category_summary(rows, field, now)
    return result


def _group_summary(rows, now=None):
    now = utc_naive(now or utcnow())
    scores = [v for r in rows if (v := finite_float(r.opportunity_score)) is not None]
    return {'signals': len(rows), 'average_opportunity_score': round(mean(scores), 2) if scores else None,
            'horizons': {name: _horizon_summary(rows, h, now=now) for name, h in HORIZONS.items()}}


def _horizon_summary(rows, config, *, now=None):
    now = utc_naive(now or utcnow())
    stored = Counter({s: 0 for s in KNOWN_STATUSES})
    effective = Counter({s: 0 for s in KNOWN_STATUSES})
    timing_counts = Counter({s: 0 for s in TIMING_CATEGORIES})
    timing_returns = {s: [] for s in TIMING_CATEGORIES}
    returns = []
    due = completed_due = terminal_misses = terminal_invalid = 0
    not_due = pending_due = stale_retryable = no_pair_retryable = 0
    completed_without_return = status_return_disagreements = premature_completed = 0
    expired_active = premature_missed = invalid_data = 0
    for row in rows:
        target, end = window(row, config)
        is_due = now >= target
        due += is_due
        not_due += not is_due
        status = (getattr(row, config['status_field'], None) or 'UNKNOWN').strip().upper()
        if status not in KNOWN_STATUSES:
            status = 'UNKNOWN'
        stored[status] += 1
        value = finite_float(getattr(row, config['return_field'], None))
        has_return = value is not None
        status_return_disagreements += (status == 'COMPLETED') != has_return
        completed_without_return += status == 'COMPLETED' and not has_return
        entry = positive_float(row.entry_price_usd)
        price = positive_float(getattr(row, config['price_field'], None))
        computed = finite_float((price / entry - 1) * 100) if entry and price else None
        valid_data = (has_return and computed is not None and bool(row.pair_address)
                      and abs(value - computed) <= .011)
        if has_return or status == 'COMPLETED':
            category = timing_category(row, config, now) if valid_data else 'INVALID_DATA'
            timing_counts[category] += 1
            invalid_data += not valid_data
            if is_due and has_return:
                # Compatibility aggregate includes legacy values, clearly separated below.
                returns.append(value)
                timing_returns[category].append(value)
            if is_due and valid_data and category in ('VERIFIED_TIMING', 'LEGACY_UNVERIFIED_TIMING'):
                completed_due += 1
        if not is_due:
            effective['PENDING'] += 1
            premature_completed += has_return or status == 'COMPLETED'
            premature_missed += status == 'MISSED'
            continue
        if has_return or status == 'COMPLETED':
            effective['COMPLETED'] += 1
        elif status == 'INVALID_ENTRY' or entry is None:
            effective['INVALID_ENTRY'] += 1
            terminal_invalid += 1
        elif now > end and status in (*ACTIVE_STATUSES, 'MISSED'):
            # Derive expired state without writing to the DB or trusting stale worker metadata.
            effective['MISSED'] += 1
            terminal_misses += 1
            expired_active += status in ACTIVE_STATUSES
        else:
            effective[status] += 1
            pending_due += status == 'PENDING'
            stale_retryable += status == 'STALE'
            no_pair_retryable += status == 'NO_PAIR'
            premature_missed += status == 'MISSED'
    return {
        'total_signals': len(rows), 'eligible_signals': due, 'due_signals': due,
        'not_yet_due_signals': not_due, 'completed_due_signals': completed_due,
        'pending_due_signals': pending_due, 'missed_signals': terminal_misses,
        'stale_retryable_signals': stale_retryable, 'no_pair_retryable_signals': no_pair_retryable,
        'invalid_entry_due_signals': terminal_invalid,
        'status_counts': dict(effective), 'stored_status_counts': dict(stored),
        'capture_quality': {
            'completion_rate_of_due_percent': _percent(completed_due, due),
            'verified_completion_rate_of_due_percent': _percent(len(timing_returns['VERIFIED_TIMING']), due),
            'missed_rate_of_due_percent': _percent(terminal_misses, due),
            'terminal_miss_rate_of_due_percent': _percent(terminal_misses, due),
            'terminal_failure_rate_of_due_percent': _percent(terminal_misses + terminal_invalid, due),
            'retryable_now': pending_due + stale_retryable + no_pair_retryable,
            'completed_without_return': completed_without_return,
        },
        'integrity': {'status_return_disagreements': status_return_disagreements,
                      'completed_before_due': premature_completed,
                      'missed_before_window_end': premature_missed,
                      'expired_active_statuses': expired_active, 'invalid_completed_data': invalid_data},
        'timing_verification': dict(timing_counts),
        'returns': _return_statistics(returns),
        'returns_by_timing': {name: _return_statistics(values) for name, values in timing_returns.items()},
    }


def _return_statistics(values):
    n = len(values)
    result = {'observations': n, 'winners': sum(v > 0 for v in values),
              'losers': sum(v < 0 for v in values), 'flat': sum(v == 0 for v in values),
              'win_rate_percent': _percent(sum(v > 0 for v in values), n),
              'average_return_percent': round(mean(values), 2) if n else None,
              'median_return_percent': round(median(values), 2) if n else None,
              'best_return_percent': round(max(values), 2) if n else None,
              'worst_return_percent': round(min(values), 2) if n else None}
    for threshold in (50, 80):
        count = sum(v <= -threshold for v in values)
        result[f'loss_{threshold}_percent_or_worse'] = count
        result[f'loss_{threshold}_rate_percent'] = _percent(count, n)
    for threshold in (25, 50, 100):
        count = sum(v >= threshold for v in values)
        result[f'gain_{threshold}_percent_or_better'] = count
        result[f'gain_{threshold}_rate_percent'] = _percent(count, n)
    return result


def _score_band_summary(rows, now=None):
    groups = {name: [] for name in ('below_50', '50_54_99', '55_59_99', '60_64_99', '65_69_99', '70_plus')}
    for row in rows:
        score = finite_float(row.opportunity_score)
        if score is None:
            continue
        name = next((name for upper, name in [(50, 'below_50'), (55, '50_54_99'), (60, '55_59_99'),
                                              (65, '60_64_99'), (70, '65_69_99')] if score < upper), '70_plus')
        groups[name].append(row)
    return {name: _group_summary(group, now) for name, group in groups.items()}


def _category_summary(rows, field_name, now=None):
    groups = {}
    for row in rows:
        category = str(getattr(row, field_name, None) or 'UNKNOWN').strip().upper()
        groups.setdefault(category, []).append(row)
    return {name: _group_summary(group, now) for name, group in sorted(groups.items())}


def _deduplicate_signals(rows):
    """Rows must be chronological. Keep the first, then >=30m from last retained."""
    clean, last_kept, excluded = [], {}, 0
    for row in rows:
        if not row.token_address or row.detected_at is None:
            continue
        previous = last_kept.get(row.token_address)
        if previous is not None and row.detected_at - previous < timedelta(minutes=COOLDOWN_MINUTES):
            excluded += 1
            continue
        clean.append(row)
        last_kept[row.token_address] = row.detected_at
    return clean, excluded


def _percent(numerator, denominator):
    return round(100 * numerator / denominator, 2) if denominator > 0 else None
