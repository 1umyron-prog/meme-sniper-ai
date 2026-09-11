import copy
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch, MagicMock

from backend.app.analysis import offline_score_experiments as ex

T = datetime(2026, 9, 5, 10)
NOW = datetime(2026, 9, 16)


def row(i=1, token=None, when=T, value=10, verified=True, status='COMPLETED', **kw):
    fields = {c.name: None for c in ex.CandidateSignal.__table__.columns}
    fields.update(id=i, token_address=token or f't{i}', pair_address='original', detected_at=when,
                  entry_price_usd=1, opportunity_score=58, base_opportunity_score=60,
                  opportunity_penalty=2, momentum_score=80, organic_attention_score=40,
                  popularity_score=30, safety_score=90, entry_quality='CLEAN', data_confidence='HIGH',
                  price_change_1h=60, price_change_5m=10, status_1h=status,
                  return_1h_percent=value if status == 'COMPLETED' else None,
                  price_1h=1+value/100 if status == 'COMPLETED' else None,
                  captured_at_1h=when+timedelta(minutes=61) if verified and status == 'COMPLETED' else None)
    fields.update(kw)
    return SimpleNamespace(**fields)


def obs(r, first=False):
    return ex.Observation(r, 'REENTRY', first)


class OfflineExperimentTests(unittest.TestCase):
    def report(self, rows, now=NOW):
        return ex.build_report(rows, now=now)

    def variant(self, report, life='DISCOVERY', name='BASELINE', period='TRAIN'):
        return report['periods'][period]['cohorts'][life]['variants'][name]

    def test_separation_before_outcome_or_quality_filters(self):
        rows = [row(1, token='a', status='MISSED', entry_quality='POOR'),
                row(2, token='a', when=T+timedelta(minutes=31))]
        report = self.report(rows)
        self.assertEqual(self.variant(report)['results']['views']['observation_weighted']['N'], 0)
        self.assertEqual(self.variant(report, 'REENTRY')['results']['views']['observation_weighted']['N'], 1)
        self.assertNotIn('ALL', report['periods']['TRAIN']['cohorts'])
        with self.assertRaises(ValueError):
            ex.candidate_score(rows[0], 'REENTRY', 'D_CHASE_RISK')

    def test_cooldown_and_chronological_sort(self):
        rows = [row(1, token='a'), row(2, token='a', when=T+timedelta(minutes=10)),
                row(3, token='a', when=T+timedelta(minutes=30))]
        report = self.report(list(reversed(rows)))
        self.assertEqual(report['audit']['duplicates_excluded'], 1)
        self.assertEqual([a['id'] for a in report['audit']['assignments']], [1, 3])
        self.assertEqual(report['periods']['TRAIN']['cohorts']['REENTRY']['eligible_ids_chronological'], [3])

    def test_global_token_disjoint_boundaries(self):
        rows = [row(1, token='a'), row(2, token='a', when=datetime(2026,9,6,4)),
                row(3, token='a', when=datetime(2026,9,8,4)),
                row(4, token='b', when=datetime(2026,9,6,4)),
                row(5, token='b', when=datetime(2026,9,8,4)),
                row(6, token='c', when=datetime(2026,9,8,4)),
                row(7, token='c', when=datetime(2026,9,8,5))]
        report = self.report(rows)
        self.assertEqual(report['audit']['leakage_count'], 0)
        self.assertEqual(report['audit']['exclusions']['CROSS_BOUNDARY_TOKEN'], 3)
        sets = []
        for period in ex.PERIODS:
            sets.append({r['token'] for life in ex.LIFECYCLES for r in
                         self.variant(report, life, period=period)['rankings']})
        self.assertEqual(sets, [{'a'}, {'b'}, {'c'}])
        self.assertFalse(sets[0]&sets[1] or sets[0]&sets[2] or sets[1]&sets[2])

    def test_legacy_or_missing_first_row_still_owns_token(self):
        rows = [row(1, token='a', when=datetime(2026,9,1), verified=False),
                row(2, token='a', when=datetime(2026,9,8,4)),
                row(3, token='b', when=datetime(2026,9,6), status='MISSED'),
                row(4, token='b', when=datetime(2026,9,8,5))]
        report = self.report(rows)
        self.assertEqual(report['audit']['exclusions']['CROSS_BOUNDARY_TOKEN'], 2)
        self.assertEqual(self.variant(report, 'REENTRY', period='VALIDATION')['results']['eligible_signals'], 0)

    def test_purge_full_outcome_window_at_boundary(self):
        boundary=datetime(2026,9,6)
        rows = [row(1, when=boundary-timedelta(minutes=75)),
                row(2, when=boundary-timedelta(minutes=75, seconds=1)), row(3, when=boundary)]
        report = self.report(rows)
        self.assertEqual(report['audit']['exclusions']['BOUNDARY_OUTCOME_PURGE'], 1)
        self.assertEqual(report['periods']['TRAIN']['cohorts']['DISCOVERY']['eligible_ids_chronological'], [2])
        self.assertEqual(report['periods']['DEVELOPMENT']['cohorts']['DISCOVERY']['eligible_ids_chronological'], [3])

    def test_maturity_does_not_condition_on_early_completion(self):
        report=self.report([row()], now=T+timedelta(minutes=65))
        self.assertEqual(report['audit']['exclusions']['NOT_FULLY_MATURE'], 1)
        self.assertEqual(self.variant(report)['results']['eligible_signals'], 0)

    def test_baseline_is_saved_production_score_not_recomputed(self):
        r=row(opportunity_score=57.123, base_opportunity_score=99, opportunity_penalty=40)
        before=copy.deepcopy(vars(r))
        score, keep, complete=ex.candidate_score(r,'DISCOVERY','BASELINE')
        self.assertEqual(score,57.123)
        self.assertTrue(keep and complete)
        report=self.report([r])
        self.assertEqual(self.variant(report)['rankings'][0]['production_score'],57.123)
        self.assertEqual(before,vars(r))
        for v in report['periods']['TRAIN']['cohorts']['DISCOVERY']['variants'].values():
            self.assertEqual(v['baseline'],self.variant(report)['results'])

    def test_baseline_rank_descending_and_stable_ties(self):
        rows=[obs(row(3,opportunity_score=60)),obs(row(2,opportunity_score=70)),obs(row(1,opportunity_score=60))]
        self.assertEqual([r['id'] for r in ex.ranking(rows,'REENTRY','BASELINE')],[2,1,3])

    def test_entry_selection_never_reads_outcome(self):
        class EntryOnly:
            opportunity_score=58; opportunity_penalty=4; momentum_score=90
            organic_attention_score=30; price_change_1h=70; price_change_5m=30; entry_quality='CLEAN'
            def __getattr__(self, key):
                raise AssertionError('Unexpected input access: '+key)
        for life in ex.LIFECYCLES:
            for variant in ex.HYPOTHESES[life]:
                ex.candidate_score(EntryOnly(),life,variant)

    def test_retention_uses_all_eligible_before_verified_filter(self):
        rows=[row(1,opportunity_score=51,momentum_score=90),
              row(2,opportunity_score=60,momentum_score=90,status='MISSED')]
        result=self.variant(self.report(rows),name='D_CAP_MOMENTUM')['results']
        self.assertEqual(result['retention_percent'],50)
        self.assertEqual(result['retained_signals'],1)
        self.assertEqual(result['views']['observation_weighted']['N'],0)

    def test_verified_only_legacy_excluded(self):
        report=self.report([row(1,value=50),row(2,value=-80,verified=False)])
        result=self.variant(report)['results']
        self.assertEqual(result['views']['observation_weighted']['average_return_percent'],50)
        self.assertEqual(result['views']['observation_weighted']['N'],1)
        legacy=report['periods']['TRAIN']['cohorts']['DISCOVERY']['legacy_context_only']
        self.assertEqual(legacy['N'],1)
        self.assertEqual(legacy['average_return_percent'],-80)

    def test_bad_timestamp_not_legacy(self):
        report=self.report([row(captured_at_1h=T)])
        self.assertEqual(self.variant(report)['results']['views']['observation_weighted']['N'],0)
        self.assertEqual(report['periods']['TRAIN']['cohorts']['DISCOVERY']['legacy_context_only']['N'],0)
        self.assertTrue(report['integrity_alerts'])

    def test_duplicate_bad_timestamp_still_alerts(self):
        report=self.report([row(1,token='a'),row(2,token='a',when=T+timedelta(minutes=1),captured_at_1h=T)])
        self.assertTrue(report['integrity_alerts'])
        self.assertEqual(report['validation_decisions']['DISCOVERY']['D_CAP_MOMENTUM']['status'],'BLOCKED_BY_INTEGRITY')

    def test_token_weighted_metrics(self):
        observations=[obs(row(1,token='a',value=100)),obs(row(2,token='a',value=100)),obs(row(3,token='b',value=-80))]
        weighted=ex.stats(observations,True);normal=ex.stats(observations)
        self.assertEqual(weighted['average_return_percent'],10)
        self.assertEqual(weighted['median_return_percent'],10)
        self.assertEqual(weighted['win_rate_percent'],50)
        self.assertEqual(weighted['loss_80_rate_percent'],50)
        self.assertEqual(normal['average_return_percent'],40)
        self.assertEqual(weighted['N'],3); self.assertEqual(weighted['unique_tokens'],2)

    def test_first_reentry_is_not_first_verified_or_first_retained_by_variant(self):
        rows=[row(1,token='a'),row(2,token='a',when=T+timedelta(hours=1),status='MISSED'),
              row(3,token='a',when=T+timedelta(hours=2))]
        result=self.variant(self.report(rows),'REENTRY')['results']['views']
        self.assertEqual(result['observation_weighted']['N'],1)
        self.assertEqual(result['first_reentry_per_token']['N'],0)
        rows[1]=row(2,token='a',when=T+timedelta(hours=1),entry_quality='CAUTION')
        result=self.variant(self.report(rows),'REENTRY','R_CLEAN')['results']['views']
        self.assertEqual(result['first_reentry_per_token']['N'],0)

    def test_first_reentry_one_per_token(self):
        rows=[row(i,token='a',when=T+timedelta(hours=i),value=i*10) for i in range(3)]
        first=self.variant(self.report(rows),'REENTRY')['results']['views']['first_reentry_per_token']
        self.assertEqual(first['N'],1); self.assertEqual(first['average_return_percent'],10)

    def test_sample_floor_uses_tokens_and_observations(self):
        self.assertFalse(ex.sufficient({'N':500,'unique_tokens':19}))
        self.assertFalse(ex.sufficient({'N':29,'unique_tokens':29}))
        self.assertTrue(ex.sufficient({'N':30,'unique_tokens':20}))
        report=self.report([row(when=datetime(2026,9,8,4))])
        self.assertEqual(report['validation_decisions']['DISCOVERY']['D_CAP_ATTENTION']['status'],ex.INSUFFICIENT)

    def test_future_validation_not_backfilled_with_reviewed_data(self):
        report=self.report([row()],now=datetime(2026,9,7,5))
        self.assertEqual(report['periods']['VALIDATION']['status'],'NOT_STARTED')
        self.assertEqual(self.variant(report,period='VALIDATION')['results']['views']['observation_weighted']['N'],0)
        self.assertFalse(any(v['production_approved'] for d in report['validation_decisions'].values() for v in d.values()))

    def test_deterministic_report_and_nonmutation(self):
        rows=[row(2),row(1)]
        before=copy.deepcopy([vars(r) for r in rows])
        a=self.report(rows);b=self.report(list(reversed(rows)))
        self.assertEqual(ex.canonical(a),ex.canonical(b))
        self.assertEqual(before,[vars(r) for r in rows])
        json.dumps(a,allow_nan=False)

    def test_snapshot_roundtrip_and_tamper_detection(self):
        payload={'schema_version':1,'snapshot_utc':ex.utc_text(NOW),'rows':ex.pack_rows([row()])}
        snapshot={**payload,'sha256':ex.digest(payload)}
        with TemporaryDirectory() as temp:
            path=Path(temp)/'snapshot.json';path.write_text(json.dumps(snapshot))
            loaded=ex.read_snapshot(path)
            self.assertEqual(self.report(ex.unpack_rows(loaded['rows'])),self.report([row()]))
            snapshot['rows'][0]['opportunity_score']=90;path.write_text(json.dumps(snapshot))
            with self.assertRaises(ValueError):ex.read_snapshot(path)

    def test_cli_replay_never_loads_database(self):
        payload={'schema_version':1,'snapshot_utc':ex.utc_text(NOW),'rows':ex.pack_rows([row()])}
        snapshot={**payload,'sha256':ex.digest(payload)}
        with TemporaryDirectory() as temp:
            path=Path(temp)/'s.json';path.write_text(json.dumps(snapshot))
            with patch.object(ex,'load_snapshot',side_effect=AssertionError('DB forbidden')):
                with patch('sys.stdout',new_callable=io.StringIO) as output:
                    ex.main(['--snapshot-in',str(path),'--json'])
                self.assertEqual(json.loads(output.getvalue())['snapshot_sha256'],snapshot['sha256'])

    def test_missing_feature_exclusion_is_visible(self):
        variant=self.variant(self.report([row(momentum_score=None)]),name='D_CAP_MOMENTUM')
        self.assertEqual(variant['missing_feature_ids'],[1])
        self.assertIn('MISSING_ENTRY_FEATURES',variant['comparison']['reasons'])
        self.assertEqual(variant['baseline']['retained_signals'],1)

    def test_exact_midband_and_chase_boundaries(self):
        for score,expected in ((54.99,False),(55,True),(59.99,True),(60,False)):
            self.assertEqual(ex.candidate_score(row(opportunity_score=score),'REENTRY','R_CLEAN_MIDBAND')[1],expected)
        r=row(opportunity_score=59,organic_attention_score=25,price_change_1h=50,price_change_5m=0)
        self.assertEqual(ex.candidate_score(r,'DISCOVERY','D_CHASE_RISK')[:2],(49,False))

    def test_multi_objective_rejects_mean_only_improvement(self):
        baseline=ex.evaluation([obs(row(i,value=-60 if i<15 else 10),True) for i in range(30)],[],NOW)
        candidate=copy.deepcopy(baseline)
        for v in candidate['views'].values():v['average_return_percent']=10000
        baseline['retention_percent']=candidate['retention_percent']=100
        self.assertNotEqual(ex.compare(candidate,baseline,'REENTRY')['status'],'DIRECTIONALLY_SUPPORTED')

    def test_read_only_transaction(self):
        db=MagicMock();db.scalar.return_value=NOW;db.scalars.return_value=[]
        with patch.object(ex,'SessionLocal') as sessions:
            sessions.return_value.__enter__.return_value=db
            ex.load_snapshot()
        self.assertEqual(str(db.execute.call_args_list[0].args[0]),
                         'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        db.commit.assert_not_called();db.add.assert_not_called()

    def test_no_production_imports(self):
        root=Path(__file__).resolve().parents[1]/'backend/app'
        for path in root.rglob('*.py'):
            if 'analysis' not in path.relative_to(root).parts:
                self.assertNotIn('offline_score_experiments',path.read_text(),str(path))

    def test_freeze_change_blocks_validation(self):
        with patch.object(ex, 'source_hashes', return_value={'changed': 'hash'}):
            report=self.report([])
        self.assertIn('FROZEN_PROTOCOL_OR_SOURCE_DRIFT',report['freeze_alerts'])
        self.assertEqual(report['validation_decisions']['DISCOVERY']['D_CAP_ATTENTION']['status'],
                         'BLOCKED_BY_PROTOCOL_DRIFT')

    def test_invalid_protocol_order_rejected(self):
        with self.assertRaises(ValueError):
            ex.Protocol(development_start='2026-09-04').bounds()

    def test_outcome_changes_cannot_change_selection_or_rankings(self):
        a=[obs(row(1,value=-80)),obs(row(2,value=100,opportunity_score=51))]
        b=copy.deepcopy(a)
        b[0].row.return_1h_percent=1000
        b[1].row.captured_at_1h=None
        for life in ex.LIFECYCLES:
            for name in ex.HYPOTHESES[life]:
                self.assertEqual(ex.ranking(a,life,name),ex.ranking(b,life,name))

    def test_rate_boundaries(self):
        m=ex.stats([obs(row(i,value=v)) for i,v in enumerate((-80,-50,0,25,50,100))])
        self.assertEqual(m['win_rate_percent'],50)
        self.assertAlmostEqual(m['loss_50_rate_percent'],100/3,places=5)
        self.assertAlmostEqual(m['loss_80_rate_percent'],100/6,places=5)
        self.assertEqual(m['gain_25_rate_percent'],50)
        self.assertAlmostEqual(m['gain_100_rate_percent'],100/6,places=5)

    def test_good_direction_requires_sensitivity_and_coverage(self):
        baseline=ex.evaluation([obs(row(i,value=-60 if i<15 else 30),True) for i in range(40)],[],NOW)
        baseline['retention_percent']=100
        candidate=copy.deepcopy(baseline)
        for view in candidate['views'].values():
            view['loss_50_rate_percent']-=10
            view['median_return_percent']+=1
        self.assertEqual(ex.compare(candidate,baseline,'REENTRY')['status'],'DIRECTIONALLY_SUPPORTED')
        candidate['views']['token_weighted']['loss_50_rate_percent']+=20
        self.assertNotEqual(ex.compare(candidate,baseline,'REENTRY')['status'],'DIRECTIONALLY_SUPPORTED')
        candidate=copy.deepcopy(baseline)
        candidate['views']['first_reentry_per_token']['unique_tokens']=19
        self.assertEqual(ex.compare(candidate,baseline,'REENTRY')['status'],ex.INSUFFICIENT)

    def test_empty_data_and_human_output(self):
        report=self.report([])
        self.assertIn(ex.INSUFFICIENT,ex.human_report(report))
        self.assertEqual(report['audit']['leakage_count'],0)


if __name__=='__main__':unittest.main()
