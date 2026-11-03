"""Frozen validation v2: read-only, fixed-hypothesis research. Offline fit is not production approval.

Reuses the v1 machinery (offline_score_experiments.py) unchanged and adds three hypotheses, a pass
screen whose loss-rate requirement is attainable for re-entry, a wider file fingerprint, and a window
that shows counts only until it closes. Read OFFLINE_SCORE_EXPERIMENTS_V2.md first.

Nothing in production imports this module. Selection uses entry-time features only.
"""
import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path

from backend.app.analysis import offline_score_experiments as v1
from backend.app.analysis.backtest_readiness import classify_outcome, timing_metrics
from backend.app.services.outcome_timing import finite_float, utc_naive, utcnow

VERSION = 'offline-v2'
HOUR = v1.HOUR
LIFECYCLES = v1.LIFECYCLES
INSUFFICIENT = v1.INSUFFICIENT
METRICS = v1.METRICS
SETTLE = timedelta(hours=2)        # outcome statuses may still change just after the window ends
LOCK_NOTICE = timedelta(hours=24)  # the window opens at least this long after the lock
MANIFEST_PATH = Path(__file__).with_name('offline_score_experiments_v2_manifest.json')
APPROVAL = 'OFFLINE FIT IS NOT PRODUCTION APPROVAL. No formula is deployed or imported into live scoring.'

# The original eight rules come from v1 unchanged. Three simple rules are added; their numbers are fixed here.
NEW_HYPOTHESES = {
    'DISCOVERY': {
        'D_LOW_ATTENTION': 'Keep only first-time coins with organic_attention_score < 25 '
                           '(the existing high-attention line); production score and order unchanged.',
        'D_LOW_SCORE': 'Keep only first-time coins with stored opportunity_score from 50 up to, '
                       'not including, 54; tests whether the lowest-scored coins do better.',
    },
    'REENTRY': {
        'R_LOW_ATTENTION': 'Keep only returning coins with organic_attention_score < 10; '
                           'production score and order unchanged.',
    },
}
HYPOTHESES = {life: {**v1.HYPOTHESES[life], **NEW_HYPOTHESES[life]} for life in LIFECYCLES}

# Code that scores coins, records signals and captures outcomes. Any change blocks the verdict.
FROZEN_FILES = ('backend/app/main.py', 'backend/app/analysis/backtest_readiness.py',
                'backend/app/analysis/offline_score_experiments.py',
                'backend/app/analysis/offline_score_experiments_v2.py')
FROZEN_GLOBS = ('backend/app/analyzers/*.py', 'backend/app/models/*.py', 'backend/app/scanners/*.py',
                'backend/app/services/*.py', 'backend/app/workers/*.py')


@dataclass(frozen=True)
class Protocol:
    version: str = VERSION
    exposed_start: str = '2026-09-05T00:00:00'
    exposed_split: str = '2026-09-06T00:00:00'
    window_start: str = ''
    window_end: str = ''
    minimum_observations: int = 30
    minimum_tokens: int = 20
    minimum_retention_percent: float = 25.0
    minimum_loss50_improvement_pp: float = 5.0
    relative_loss50_fraction: float = 0.25
    maximum_upside_rate_decline_pp: float = 5.0
    maximum_completion_gap_pp: float = 5.0

    def bounds(self):
        """Everything before the window is exposed history. v1's period logic is reused as is,
        and only its last period (the v2 window) is ever analysed."""
        return v1.Protocol(version=self.version, start=self.exposed_start,
                           development_start=self.exposed_split, validation_start=self.window_start,
                           validation_end=self.window_end).bounds()


def window_state(now, protocol):
    start, end = protocol.bounds()['VALIDATION']
    now = utc_naive(now)
    if now < start:
        return 'NOT_STARTED'
    if now < end:
        return 'OPEN'
    return 'SETTLING' if now < end + SETTLE else 'CLOSED'


def candidate_score(row, lifecycle, variant):
    """Return (score, retained, feature_complete); outcomes are never accessed."""
    if variant not in HYPOTHESES[lifecycle]:
        raise ValueError('Variant cannot cross lifecycle boundaries')
    if variant not in NEW_HYPOTHESES[lifecycle]:
        return v1.candidate_score(row, lifecycle, variant)
    s = finite_float(row.opportunity_score)
    if s is None:
        return None, False, False
    if variant == 'D_LOW_SCORE':
        return s, 50 <= s < 54, True
    attention = finite_float(getattr(row, 'organic_attention_score', None))
    if attention is None:
        return None, False, False
    limit = 10 if variant == 'R_LOW_ATTENTION' else 25
    return s, s >= 50 and attention < limit, True


def choose(observations, lifecycle, variant):
    """Entry-time retention only. Returns (kept observations, ids missing a required feature)."""
    kept, missing = [], []
    for o in observations:
        _, keep, complete = candidate_score(o.row, lifecycle, variant)
        if not complete:
            missing.append(o.row.id)
        elif keep:
            kept.append(o)
    return kept, missing


def required_loss50_drop(baseline_view, lifecycle, protocol):
    """Points by which the share losing half or more must fall.

    First-time coins: a flat 5 points, as in v1. Returning coins: the smaller of 5 points and a
    quarter of the starting rate. v1's flat 5 points was unattainable when the starting rate is
    only a few percent."""
    flat = protocol.minimum_loss50_improvement_pp
    rate = baseline_view.get('loss_50_rate_percent')
    if lifecycle != 'REENTRY' or rate is None:
        return flat
    return min(flat, protocol.relative_loss50_fraction * rate)


def compare(candidate, baseline, lifecycle, protocol):
    """v1's conservative multi-objective directional screen with the attainable loss-rate rule."""
    views = ['observation_weighted'] if lifecycle == 'DISCOVERY' else [
        'observation_weighted', 'token_weighted', 'first_reentry_per_token']
    deltas = {v: {k: round(candidate['views'][v][k] - baseline['views'][v][k], 6)
                  if candidate['views'][v][k] is not None and baseline['views'][v][k] is not None else None
                  for k in METRICS} for v in views}
    reasons = []
    if any(not v1.sufficient(report['views'][v], protocol) for report in (candidate, baseline) for v in views):
        reasons.append(INSUFFICIENT)
    if candidate['retention_percent'] is None or candidate['retention_percent'] < protocol.minimum_retention_percent:
        reasons.append('LOW_RETENTION')
    if (candidate['verified_completion_percent'] is None or baseline['verified_completion_percent'] is None
            or abs(candidate['verified_completion_percent'] - baseline['verified_completion_percent'])
            > protocol.maximum_completion_gap_pp):
        reasons.append('COMPLETION_SELECTION_IMBALANCE')
    upside = ('win_rate_percent', 'gain_25_rate_percent', 'gain_50_rate_percent', 'gain_100_rate_percent')
    support = all(
        d['loss_50_rate_percent'] is not None and d['loss_50_rate_percent'] < 0
        and d['loss_50_rate_percent'] <= -required_loss50_drop(baseline['views'][v], lifecycle, protocol)
        and d['median_return_percent'] >= 0 and d['loss_80_rate_percent'] <= 0
        and all(d[k] >= -protocol.maximum_upside_rate_decline_pp for k in upside)
        for v, d in deltas.items())
    adverse = all(d['loss_50_rate_percent'] is not None and d['loss_50_rate_percent'] > 0
                  and d['median_return_percent'] < 0 for d in deltas.values())
    status = (INSUFFICIENT if INSUFFICIENT in reasons else 'INCONCLUSIVE' if reasons
              else 'DIRECTIONALLY_SUPPORTED' if support
              else 'DIRECTIONALLY_CONTRADICTED' if adverse else 'INCONCLUSIVE')
    return {'status': status, 'reasons': reasons, 'candidate_minus_baseline_pp': deltas,
            'interpretation': 'Descriptive multi-metric screen; no statistical superiority or production approval.'}


def source_hashes(root=None):
    """Fingerprint the code that scores coins, records signals and captures outcomes."""
    root = Path(root) if root else Path(__file__).resolve().parents[3]
    names = set(FROZEN_FILES)
    for pattern in FROZEN_GLOBS:
        names.update(path.relative_to(root).as_posix() for path in root.glob(pattern))
    return {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in sorted(names)}


def load_protocol(path=MANIFEST_PATH):
    """The window dates come from the one-time manifest; every other number comes from this file."""
    path = Path(path)
    if not path.exists():
        return None
    saved = json.loads(path.read_text())['protocol']
    return Protocol(window_start=saved['window_start'], window_end=saved['window_end'])


def freeze_check(protocol, path=MANIFEST_PATH):
    """A changed rule, number or fingerprinted file cannot quietly reuse the window."""
    path = Path(path)
    if not path.exists():
        return {}, ['PROTOCOL_NOT_LOCKED']
    manifest = json.loads(path.read_text())
    alerts = []
    if (manifest.get('source_sha256') != source_hashes()
            or manifest.get('protocol_sha256') != v1.digest(asdict(protocol))
            or manifest.get('hypotheses_sha256') != v1.digest(HYPOTHESES)):
        alerts.append('FROZEN_PROTOCOL_OR_SOURCE_DRIFT')
    if v1.parse_time(manifest['frozen_at_utc']) >= protocol.bounds()['VALIDATION'][0]:
        alerts.append('FREEZE_NOT_BEFORE_WINDOW')
    return manifest, alerts


def lock(weeks=3, dry_run=False, now=None, path=MANIFEST_PATH):
    """Write the one-time manifest. The window opens at the first UTC midnight at least 24h from now."""
    if weeks < 1:
        raise ValueError('The window must last at least one week')
    now = utc_naive(now or utcnow()).replace(microsecond=0)
    earliest = now + LOCK_NOTICE
    start = earliest.replace(hour=0, minute=0, second=0, microsecond=0)
    if start < earliest:
        start += timedelta(days=1)
    end = start + timedelta(weeks=weeks)
    protocol = Protocol(window_start=start.isoformat(), window_end=end.isoformat())
    manifest = {'version': VERSION, 'frozen_at_utc': v1.utc_text(now), 'weeks': weeks,
                'protocol': asdict(protocol), 'protocol_sha256': v1.digest(asdict(protocol)),
                'hypotheses': HYPOTHESES, 'hypotheses_sha256': v1.digest(HYPOTHESES),
                'source_sha256': source_hashes()}
    if not dry_run:
        with Path(path).open('x') as stream:  # refuses to overwrite an existing lock
            json.dump(manifest, stream, sort_keys=True, indent=2, allow_nan=False)
            stream.write('\n')
    return manifest


def integrity_alerts(raw_rows, now, protocol):
    """Window-only checks. Any alert blocks the verdict."""
    start = protocol.bounds()['VALIDATION'][0]
    rows = [r for r in raw_rows if isinstance(r.detected_at, datetime) and utc_naive(r.detected_at) >= start]
    alerts = []
    timing = timing_metrics(rows, [], HOUR, now)
    for key in ('captures_outside_allowed_window', 'future_captures', 'malformed_capture_timestamps',
                'captured_noncompleted_outcomes'):
        if timing[key]:
            alerts.append(f'{key}={timing[key]}')
    invalid = [r.id for r in rows if classify_outcome(r, HOUR, now) in ('INVALID_DATA', 'INVALID_TIMING')]
    if invalid:
        alerts.append(f'quarantined_1h_outcomes={len(invalid)}')
    uncaptured = [r.id for r in rows if getattr(r, 'status_1h', None) == 'COMPLETED'
                  and getattr(r, 'captured_at_1h', None) is None]
    if uncaptured:
        alerts.append(f'completed_1h_without_capture_time={len(uncaptured)}')
    untokened = [r.id for r in rows if not r.token_address]
    if untokened:
        alerts.append(f'rows_without_token_address={len(untokened)}')
    future = [r.id for r in rows if utc_naive(r.detected_at) > now]
    if future:
        alerts.append(f'rows_dated_in_the_future={len(future)}')
    return alerts


def build_report(raw_rows, *, now, protocol):
    now = utc_naive(now)
    splits, audit = v1.prepare(raw_rows, now, protocol)
    freeze, freeze_alerts = freeze_check(protocol)
    start, end = protocol.bounds()['VALIDATION']
    state = window_state(now, protocol)
    integrity = integrity_alerts(raw_rows, now, protocol)
    cohorts = {}
    for life in LIFECYCLES:
        eligible = splits['VALIDATION'][life]
        baseline = v1.evaluation(eligible, eligible, now, protocol)
        variants = {}
        for name in HYPOTHESES[life]:
            kept, missing = choose(eligible, life, name)
            results = v1.evaluation(kept, eligible, now, protocol)
            comparison = compare(results, baseline, life, protocol)
            if missing:
                comparison['status'] = 'INCONCLUSIVE' if comparison['status'] != INSUFFICIENT else INSUFFICIENT
                comparison['reasons'].append('MISSING_ENTRY_FEATURES')
            variants[name] = {'results': results, 'comparison': comparison, 'missing_feature_ids': missing}
        if life == 'REENTRY':  # the mid-band must beat CLEAN alone, not only everything
            variants['R_CLEAN_MIDBAND']['comparison_to_clean'] = compare(
                variants['R_CLEAN_MIDBAND']['results'], variants['R_CLEAN']['results'], life, protocol)
        cohorts[life] = {'eligible_tokens': len({o.row.token_address for o in eligible}), 'variants': variants}
    decisions = {}
    for life in LIFECYCLES:
        decisions[life] = {}
        for name, variant in cohorts[life]['variants'].items():
            if name == 'BASELINE':
                continue
            status = variant['comparison']['status']
            if freeze_alerts:
                status = 'BLOCKED_BY_PROTOCOL_DRIFT'
            elif integrity:
                status = 'BLOCKED_BY_INTEGRITY'
            elif state != 'CLOSED':
                status = INSUFFICIENT if status == INSUFFICIENT else 'AWAITING_CLOSED_WINDOW'
            elif name == 'R_CLEAN_MIDBAND' and variant['comparison_to_clean']['status'] != 'DIRECTIONALLY_SUPPORTED':
                status = 'INCONCLUSIVE' if status != INSUFFICIENT else status
            decisions[life][name] = {'status': status,
                                     'eligible_for_shadow_design_review': status == 'DIRECTIONALLY_SUPPORTED',
                                     'production_approved': False}
    return {'protocol': asdict(protocol), 'protocol_sha256': v1.digest(asdict(protocol)),
            'hypotheses': HYPOTHESES, 'hypotheses_sha256': v1.digest(HYPOTHESES),
            'snapshot_utc': v1.utc_text(now), 'input_rows_sha256': v1.digest(v1.pack_rows(raw_rows)),
            'source_sha256': source_hashes(), 'freeze_manifest': freeze, 'freeze_alerts': freeze_alerts,
            'integrity_alerts': integrity,
            'window': {'start_utc': v1.utc_text(start), 'end_utc': v1.utc_text(end), 'state': state,
                       'weeks': round((end - start).days / 7, 1),
                       'days_remaining': max(0.0, round((end - now).total_seconds() / 86400, 1))},
            'audit': {k: v for k, v in audit.items() if k != 'assignments'},
            'baseline_definition': 'Recorded production signals with stored opportunity_score >= 50, using the '
                'stored score unchanged. Rejected candidates and scan batches were not persisted.',
            'approval': APPROVAL, 'cohorts': cohorts, 'validation_decisions': decisions}


def progress(report):
    """Counts only. Built field by field so that no return, rate or comparison can leak while the window is open."""
    cohorts = {}
    for life, block in report['cohorts'].items():
        variants = block['variants']
        base = variants['BASELINE']['results']
        view = base['views']['observation_weighted']
        cohorts[life] = {'eligible_signals': base['eligible_signals'], 'eligible_coins': block['eligible_tokens'],
                         'verified_results': view['N'], 'verified_coins': view['unique_tokens'],
                         'rules_keep_this_many_signals': {name: v['results']['retained_signals']
                                                          for name, v in variants.items() if name != 'BASELINE'}}
    window = report['window']
    return {'version': VERSION, 'state': window['state'], 'snapshot_utc': report['snapshot_utc'],
            'window_start_utc': window['start_utc'], 'window_end_utc': window['end_utc'],
            'days_remaining': window['days_remaining'], 'freeze_alerts': report['freeze_alerts'],
            'integrity_alerts': report['integrity_alerts'], 'cohorts': cohorts,
            'note': 'Counts only. Results, comparisons and verdicts stay hidden until the window closes and '
                    'settles. Do not edit any fingerprinted file while the window is open.'}


def human_progress(info):
    lines = ['# Frozen validation v2: progress (counts only)', '', info['note'], '',
             f"State: {info['state']}",
             f"Window: {info['window_start_utc']} through {info['window_end_utc']} (end exclusive)",
             f"Snapshot: {info['snapshot_utc']} | days remaining: {info['days_remaining']}",
             f"Freeze alerts: {info['freeze_alerts']}", f"Integrity alerts: {info['integrity_alerts']}"]
    for life, c in info['cohorts'].items():
        lines += ['', f'## {life}',
                  f"Eligible signals so far: {c['eligible_signals']} from {c['eligible_coins']} coins",
                  f"Verified 1h results so far: {c['verified_results']} from {c['verified_coins']} coins "
                  '(each view needs at least 30 results and 20 coins)',
                  'Signals each rule keeps (decided from entry data only):']
        lines += [f'  - {name}: {kept}' for name, kept in c['rules_keep_this_many_signals'].items()]
    return '\n'.join(lines) + '\n'


def human_report(report):
    window = report['window']
    lines = ['# Frozen validation v2', '', report['approval'], '',
             f"Window: {window['start_utc']} through {window['end_utc']} (end exclusive) | state: {window['state']}",
             f"Snapshot: {report['snapshot_utc']}", f"Freeze alerts: {report['freeze_alerts']}",
             f"Integrity alerts: {report['integrity_alerts']}", '',
             'Only coins first seen inside the window count. Older coins are excluded even if they keep trading.',
             'Percentages use verified 1h completions; coverage (Kept %) uses all mature eligible signals.',
             'Eleven rules were tested, so a lucky pass is possible. A pass means worth a closer look, '
             'never an automatic change.']
    for life, block in report['cohorts'].items():
        views = ['observation_weighted'] if life == 'DISCOVERY' else [
            'observation_weighted', 'token_weighted', 'first_reentry_per_token']
        lines += ['', f'## {life}', '', f"Eligible coins: {block['eligible_tokens']}", '',
                  '| Rule / view | N | Coins | Median % | Mean % | Win % | <=-50 % | <=-80 % | >=25 % | >=50 % | >=100 % | Kept % | Warning |',
                  '|---|' + '---:|' * 11 + '---|']
        for name, variant in block['variants'].items():
            results = variant['results']
            for view in views:
                m = results['views'][view]
                numbers = [m['N'], m['unique_tokens']] + [m[k] for k in METRICS] + [results['retention_percent']]
                lines.append('| ' + name + ' / ' + view + ' | '
                             + ' | '.join('-' if x is None else f'{x:.2f}' for x in numbers)
                             + ' | ' + (results['sample_warnings'][view] or 'DESCRIPTIVE_ONLY') + ' |')
        lines.append('')
        for name, variant in block['variants'].items():
            if name != 'BASELINE':
                lines.append(f"- {name}: {variant['comparison']['status']}; reasons={variant['comparison']['reasons']}")
    lines += ['', '## Hypotheses (fixed before the window opened)', '']
    for life, rules in report['hypotheses'].items():
        lines.extend(f'- {life} {name}: {text}' for name, text in rules.items() if name != 'BASELINE')
    lines += ['', '## Decisions', '', '```json', json.dumps(report['validation_decisions'], indent=2), '```']
    return '\n'.join(lines) + '\n'


def human_lock(manifest, dry_run):
    saved = manifest['protocol']
    rules = sum(len(r) - 1 for r in manifest['hypotheses'].values())
    lines = ['DRY RUN: nothing was written.' if dry_run else 'LOCKED. The manifest was written once and cannot be overwritten.',
             '', f"Window opens:  {saved['window_start']} UTC",
             f"Window closes: {saved['window_end']} UTC ({manifest['weeks']} weeks)",
             f"Rules: {rules} | files fingerprinted: {len(manifest['source_sha256'])}"]
    if not dry_run:
        lines += ['', 'Next: save (git add, commit, push) the manifest, the v2 module, its tests and its notes '
                      'BEFORE the window opens.']
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--lock', action='store_true', help='write the one-time manifest')
    parser.add_argument('--dry-run', action='store_true', help='with --lock: show the dates, write nothing')
    parser.add_argument('--weeks', type=int, default=3, help='with --lock: window length')
    parser.add_argument('--snapshot-in', help='replay a saved snapshot; no database connection')
    parser.add_argument('--snapshot-out', help='save an immutable snapshot of the inputs; refuses overwriting')
    args = parser.parse_args(argv)
    if args.lock:
        print(human_lock(lock(args.weeks, args.dry_run), args.dry_run))
        return
    protocol = load_protocol()
    if protocol is None:
        print('v2 is NOT LOCKED yet, so there is nothing to report. See OFFLINE_SCORE_EXPERIMENTS_V2.md '
              '(start with --lock --dry-run).')
        return
    snapshot = v1.read_snapshot(args.snapshot_in) if args.snapshot_in else v1.load_snapshot()
    if args.snapshot_out:
        with Path(args.snapshot_out).open('x') as stream:
            json.dump(snapshot, stream, sort_keys=True, indent=2, allow_nan=False)
    report = build_report(v1.unpack_rows(snapshot['rows']), now=v1.parse_time(snapshot['snapshot_utc']),
                          protocol=protocol)
    report['snapshot_sha256'] = snapshot['sha256']
    if report['window']['state'] == 'CLOSED':
        print(json.dumps(report, sort_keys=True, indent=2, allow_nan=False) if args.json else human_report(report))
    else:
        info = progress(report)
        info['snapshot_sha256'] = snapshot['sha256']
        print(json.dumps(info, sort_keys=True, indent=2, allow_nan=False) if args.json else human_progress(info))


if __name__ == '__main__':
    main()
