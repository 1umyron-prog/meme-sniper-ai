"""Read-only, repeatable component diagnostics. Run in a project Docker container."""
import json
import math
from collections import Counter
from datetime import timedelta
from pathlib import Path
from statistics import mean, median

from sqlalchemy import inspect, select, text
from backend.app.db.database import SessionLocal
from backend.app.models.candidate_signal import CandidateSignal
from backend.app.services.backtest_summary_service import _deduplicate_signals, build_backtest_summary

COMPONENTS = ('safety_score', 'momentum_score', 'organic_attention_score', 'popularity_score',
              'base_opportunity_score', 'opportunity_penalty', 'opportunity_score')
HOURS = {'15m': .25, '1h': 1, '6h': 6, '24h': 24}
STATUSES = {'PENDING', 'COMPLETED', 'STALE', 'NO_PAIR', 'MISSED', 'INVALID_ENTRY'}


def finite(v):
    return isinstance(v, (int, float)) and math.isfinite(v)


def valid_entry(r):
    return bool(r.token_address and r.pair_address and r.detected_at and finite(r.entry_price_usd) and r.entry_price_usd > 0)


def completed(r):
    return (r.status_1h == 'COMPLETED' and finite(r.return_1h_percent)
            and finite(r.price_1h) and r.price_1h > 0
            and abs(r.return_1h_percent - (r.price_1h / r.entry_price_usd - 1) * 100) <= .011)


def stats(rows):
    values = [r.return_1h_percent for r in rows]
    n = len(values)
    return dict(n=n, tokens=len({r.token_address for r in rows}),
                median=round(median(values), 2) if n else None,
                average=round(mean(values), 2) if n else None,
                win=round(100 * sum(v > 0 for v in values) / n, 2) if n else None,
                loss50=round(100 * sum(v <= -50 for v in values) / n, 2) if n else None,
                gain50=round(100 * sum(v >= 50 for v in values) / n, 2) if n else None)


def bands(rows, component):
    """Nearest-rank quintile cutpoints, merging ties; never split equal scores."""
    values = sorted(getattr(r, component) for r in rows if finite(getattr(r, component)))
    if not values:
        return []
    cuts = sorted({values[math.ceil(len(values) * q / 5) - 1] for q in range(1, 5)})
    cuts = [v for v in cuts if v < values[-1]]
    result = []
    lower = -math.inf
    for upper in cuts + [math.inf]:
        group = [r for r in rows if finite(getattr(r, component)) and lower < getattr(r, component) <= upper]
        if group:
            s = stats([r for r in group if completed(r)])
            result.append(dict(low=min(getattr(r, component) for r in group),
                               high=max(getattr(r, component) for r in group), eligible=len(group),
                               small_sample=s['n'] < 30 or s['tokens'] < 20, **s))
        lower = upper
    return result


def analyze(rows, now):
    clean, duplicates = _deduplicate_signals(rows)
    # Select first-ever BEFORE validity, quality and outcome filtering: no replacement by later signals.
    first = {}
    for r in rows:
        first.setdefault(r.token_address, r)
    valid = [r for r in clean if valid_entry(r)]
    first_valid = [r for r in first.values() if valid_entry(r)]
    ch = lambda r: r.entry_quality == 'CLEAN' and r.data_confidence == 'HIGH'
    cohorts = {'A_all': valid, 'B_clean_high': [r for r in valid if ch(r)],
               'C_first': first_valid, 'D_first_clean_high': [r for r in first_valid if ch(r)]}
    audit = {}
    for h, hours in HOURS.items():
        audit[h] = dict(statuses=dict(Counter(getattr(r, 'status_' + h) for r in rows)),
            unknown_status=sum(getattr(r, 'status_' + h) not in STATUSES for r in rows),
            status_return_disagreement=sum((getattr(r, 'status_' + h) == 'COMPLETED') != finite(getattr(r, 'return_' + h + '_percent')) for r in rows),
            bad_completed_price_or_return=sum(getattr(r, 'status_' + h) == 'COMPLETED' and
                (not valid_entry(r) or not finite(getattr(r, 'price_' + h)) or getattr(r, 'price_' + h) <= 0 or
                 not finite(getattr(r, 'return_' + h + '_percent')) or abs(getattr(r, 'return_' + h + '_percent') -
                 (getattr(r, 'price_' + h) / r.entry_price_usd - 1) * 100) > .011) for r in rows),
            overdue_active=sum(getattr(r, 'status_' + h) in {'PENDING', 'STALE', 'NO_PAIR'} and now > r.detected_at + timedelta(hours=hours, minutes=15) for r in rows))
    return dict(snapshot_utc=now.isoformat(), raw=len(rows), deduplicated=len(clean), duplicates=duplicates,
                invalid_entries=len(clean)-len(valid), unique_tokens=len(first),
                range=[rows[0].detected_at.isoformat(), rows[-1].detected_at.isoformat()] if rows else [], audit=audit,
                formula_disagreements=sum(all(finite(getattr(r, c)) for c in COMPONENTS[-3:]) and abs(r.opportunity_score - max(0, r.base_opportunity_score-r.opportunity_penalty)) > .011 for r in rows),
                cohorts={name: dict(eligible=len(group), statuses=dict(Counter(r.status_1h for r in group)),
                    overall=stats([r for r in group if completed(r)]),
                    missing_scores={c: sum(not finite(getattr(r, c)) for r in group) for c in COMPONENTS},
                    components={c: bands(group, c) for c in COMPONENTS}) for name, group in cohorts.items()})


def markdown(report):
    out = ['# Score component diagnostics', '', f"Snapshot UTC: {report['snapshot_utc']}", '',
           'Read-only repeatable-read snapshot. Returns are percentages, completed 1h outcomes only. '
           'Valid entry requires original pair and finite positive price; completed returns must agree with prices. '
           'Deduplicate chronologically by last retained signal, 30 minutes. First means first recorded token signal before any filtering. '
           'Quintile boundaries use all eligible cohort scores, including missing outcomes; ties merge. Boundaries differ by cohort. '
           'Win > 0; catastrophic loss <= -50; large winner >= 50. Small = fewer than 30 completed observations or 20 distinct tokens. '
           'Repeated observations are correlated; these are descriptive associations, not independent trials or causal effects.', '',
           f"Raw {report['raw']}; retained {report['deduplicated']}; duplicates {report['duplicates']}; invalid entries {report['invalid_entries']}."]
    for name, cohort in report['cohorts'].items():
        out += ['', '## ' + name, '', f"Eligible: {cohort['eligible']}; 1h statuses: {cohort['statuses']}", '',
                '| Component / score range | Eligible | Completed | Tokens | Median | Average | Win % | Loss ≤−50 % | Gain ≥50 % | Small |',
                '|---|---:|---:|---:|---:|---:|---:|---:|---:|---|']
        def line(label, s, eligible, small=''):
            return f"| {label} | {eligible} | {s['n']} | {s['tokens']} | {s['median']} | {s['average']} | {s['win']} | {s['loss50']} | {s['gain50']} | {small} |"
        out.append(line('Overall', cohort['overall'], cohort['eligible']))
        for c, groups in cohort['components'].items():
            for g in groups:
                out.append(line(f"{c}: {g['low']}–{g['high']}", g, g['eligible'], 'yes' if g['small_sample'] else ''))
    out += ['', '## Integrity audit', '', '```json', json.dumps(report['audit'], indent=2), '```']
    return '\n'.join(out) + '\n'


def main():
    with SessionLocal() as db:
        db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
        now = db.scalar(text("SELECT timezone('UTC', transaction_timestamp())"))
        rows = list(db.scalars(select(CandidateSignal).order_by(CandidateSignal.detected_at, CandidateSignal.id)))
        report = analyze(rows, now)
        columns = {c['name']: c for c in inspect(db.connection()).get_columns('candidate_signals')}
        report['schema_differences'] = {c.name: {'model': str(c.type), 'database': str(columns[c.name]['type']),
            'model_nullable': c.nullable, 'database_nullable': columns[c.name]['nullable']}
            for c in CandidateSignal.__table__.columns if c.nullable != columns[c.name]['nullable'] or
            (getattr(c.type, 'length', None) != getattr(columns[c.name]['type'], 'length', None))}
        report['existing_summary'] = build_backtest_summary(db)
        report['snapshot_rows'] = [{c.name: getattr(r, c.name) for c in CandidateSignal.__table__.columns} for r in rows]
    destination = Path('reports') / ('score_components_' + now.strftime('%Y%m%dT%H%M%SZ'))
    destination.with_suffix('.json').write_text(json.dumps(report, indent=2, default=str, allow_nan=False))
    destination.with_suffix('.md').write_text(markdown(report))
    print(destination)
    print(json.dumps({k: v for k, v in report.items() if k not in {'snapshot_rows', 'existing_summary', 'cohorts'}}, indent=2))
    for name, cohort in report['cohorts'].items():
        print(name, cohort['eligible'], cohort['overall'])


if __name__ == '__main__':
    main()
