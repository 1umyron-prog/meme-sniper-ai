"""Read-only rollout snapshots and preservation checks; never changes database rows."""
import argparse
import json
from pathlib import Path
from sqlalchemy import inspect, text
from backend.app.db.database import SessionLocal


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--baseline', action='store_true')
    parser.add_argument('--compare', type=Path)
    args = parser.parse_args()
    with SessionLocal() as db:
        db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
        now = db.scalar(text("SELECT timezone('UTC', transaction_timestamp())"))
        rows = list(db.scalars(text('SELECT to_jsonb(c) FROM candidate_signals c ORDER BY id')))
        report = {'generated_at_utc': now.isoformat(), 'rows': rows}
        if not args.baseline:
            from backend.app.models.candidate_signal import CandidateSignal
            from backend.app.services.backtest_summary_service import build_backtest_summary
            report['summary'] = build_backtest_summary(db, now=now)
            columns = {c['name']: c for c in inspect(db.connection()).get_columns('candidate_signals')}
            report['schema_mismatches'] = [c.name for c in CandidateSignal.__table__.columns
                if c.name not in columns or c.nullable != columns[c.name]['nullable'] or
                getattr(c.type, 'length', None) != getattr(columns[c.name]['type'], 'length', None)]
            report['pair_receipt_coverage'] = dict(db.execute(text('SELECT count(*) AS total, '
                'count(price_observed_at) AS with_receipt FROM pairs')).mappings().one())
        if args.compare:
            baseline = json.loads(args.compare.read_text())
            current = {r['id']: r for r in rows}
            changes = []
            old_outcomes = 0
            outcome_fields = {'outcome_updated_at'} | {
                field for h in ('15m', '1h', '6h', '24h')
                for field in ('price_' + h, 'return_' + h + '_percent', 'status_' + h, 'captured_at_' + h)
            }
            for before in baseline['rows']:
                after = current.get(before['id'])
                if after is None:
                    changes.append([before['id'], 'ROW_MISSING'])
                    continue
                for field, value in before.items():
                    if field in outcome_fields:
                        continue
                    if value != after.get(field):
                        changes.append([before['id'], field])
                for h in ('15m', '1h', '6h', '24h'):
                    if before.get('status_' + h) == 'COMPLETED' or before.get('price_' + h) is not None or before.get('return_' + h + '_percent') is not None:
                        old_outcomes += 1
                        for field in ('price_' + h, 'return_' + h + '_percent', 'status_' + h, 'captured_at_' + h):
                            if before.get(field) != after.get(field):
                                changes.append([before['id'], field])
            report['preservation'] = {'baseline': str(args.compare), 'baseline_rows': len(baseline['rows']),
                'baseline_existing_outcomes': old_outcomes, 'unexpected_changes': changes,
                'new_rows': len(rows) - len(baseline['rows'])}
    path = Path('reports') / ('outcome_timing_' + ('baseline_' if args.baseline else 'audit_') + now.strftime('%Y%m%dT%H%M%SZ') + '.json')
    path.write_text(json.dumps(report, indent=2, default=str, allow_nan=False))
    print(path)
    if not args.baseline:
        print(json.dumps({k: v for k, v in report.items() if k not in {'rows', 'summary'}}, indent=2))
        for h, s in report['summary']['overall']['horizons'].items():
            print(h, json.dumps({k: s[k] for k in ['total_signals', 'due_signals', 'completed_due_signals',
                  'not_yet_due_signals', 'missed_signals', 'timing_verification', 'capture_quality', 'integrity']}))
        if report['schema_mismatches'] or report.get('preservation', {}).get('unexpected_changes'):
            raise SystemExit('Integrity audit failed')


if __name__ == '__main__':
    main()
