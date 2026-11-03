from dataclasses import asdict
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from backend.app.analysis import offline_score_experiments as v1
from backend.app.analysis import offline_score_experiments_v2 as v2

START = datetime(2026, 11, 2)
END = datetime(2026, 11, 5)
PROTOCOL = v2.Protocol(window_start='2026-11-02T00:00:00', window_end='2026-11-05T00:00:00')
T = datetime(2026, 11, 2, 10)
OLD = datetime(2026, 10, 20, 10)
OPEN_NOW = datetime(2026, 11, 3, 12)
OPEN_LATE = datetime(2026, 11, 4, 22)  # still open, every test row is mature
NOW = datetime(2026, 11, 6)  # window closed and settled
NO_ALERTS = ({'frozen_at_utc': '2026-10-30T00:00:00Z'}, [])
REENTRY_VIEWS = ('observation_weighted', 'token_weighted', 'first_reentry_per_token')


def row(i=1, token=None, when=T, value=10, verified=True, status='COMPLETED', **kw):
    fields = {c.name: None for c in v1.CandidateSignal.__table__.columns}
    fields.update(id=i, token_address=token or f't{i}', pair_address='original', detected_at=when,
                  entry_price_usd=1, opportunity_score=58, base_opportunity_score=60,
                  opportunity_penalty=2, momentum_score=80, organic_attention_score=40,
                  popularity_score=30, safety_score=90, entry_quality='CLEAN', data_confidence='HIGH',
                  price_change_1h=60, price_change_5m=10, status_1h=status,
                  return_1h_percent=value if status == 'COMPLETED' else None,
                  price_1h=1 + value / 100 if status == 'COMPLETED' else None,
                  captured_at_1h=when + timedelta(minutes=61) if verified and status == 'COMPLETED' else None)
    fields.update(kw)
    return SimpleNamespace(**fields)


def report(rows, now=NOW, freeze=NO_ALERTS):
    with patch.object(v2, 'freeze_check', return_value=freeze):
        return v2.build_report(rows, now=now, protocol=PROTOCOL)


def view(n=100, tokens=50, median=-2.0, win=40.0, loss50=4.66, loss80=1.5, g25=7.0, g50=3.0, g100=1.0):
    return {'N': n, 'unique_tokens': tokens, 'median_return_percent': median, 'average_return_percent': median,
            'win_rate_percent': win, 'loss_50_rate_percent': loss50, 'loss_80_rate_percent': loss80,
            'gain_25_rate_percent': g25, 'gain_50_rate_percent': g50, 'gain_100_rate_percent': g100}


def result(views, retention=100.0, completion=90.0):
    return {'views': views, 'retention_percent': retention, 'verified_completion_percent': completion}


def reentry_baseline():
    return result({'observation_weighted': view(loss50=4.66), 'token_weighted': view(loss50=31.0),
                   'first_reentry_per_token': view(loss50=35.0)})


def reentry_candidate(obs_loss50=3.3, other_drop=6.0, **kw):
    return result({'observation_weighted': view(loss50=obs_loss50, **kw),
                   'token_weighted': view(loss50=31.0 - other_drop, **kw),
                   'first_reentry_per_token': view(loss50=35.0 - other_drop, **kw)})


class RuleTests(unittest.TestCase):
    def test_original_eight_rules_inherited_unchanged_plus_three_new(self):
        for life, rules in v1.HYPOTHESES.items():
            for name, text in rules.items():
                self.assertEqual(v2.HYPOTHESES[life][name], text)
        self.assertEqual(set(v2.NEW_HYPOTHESES['DISCOVERY']), {'D_LOW_ATTENTION', 'D_LOW_SCORE'})
        self.assertEqual(set(v2.NEW_HYPOTHESES['REENTRY']), {'R_LOW_ATTENTION'})
        self.assertEqual(sum(len(rules) - 1 for rules in v2.HYPOTHESES.values()), 11)

    def test_v1_frozen_manifest_still_matches_v1_rules(self):
        manifest = json.loads(Path(v1.__file__).with_name('offline_score_experiments_v1.json').read_text())
        self.assertEqual(manifest['hypotheses_sha256'], v1.digest(v1.HYPOTHESES))
        self.assertEqual(manifest['protocol_sha256'], v1.digest(asdict(v1.PROTOCOL)))

    def test_original_rules_select_exactly_like_v1(self):
        rows = [row(i, opportunity_score=50 + i, momentum_score=20 + 3 * i, organic_attention_score=2 * i,
                    opportunity_penalty=i % 5, price_change_1h=10 * i, price_change_5m=i,
                    entry_quality='CLEAN' if i % 2 else 'CAUTION') for i in range(1, 25)]
        for life in v2.LIFECYCLES:
            for name in v1.HYPOTHESES[life]:
                for r in rows:
                    self.assertEqual(v2.candidate_score(r, life, name), v1.candidate_score(r, life, name))

    def test_new_rule_boundaries(self):
        for value, expected in ((24.99, True), (25, False), (0, True), (60, False)):
            got = v2.candidate_score(row(organic_attention_score=value), 'DISCOVERY', 'D_LOW_ATTENTION')[1]
            self.assertEqual(got, expected, value)
        for value, expected in ((9.99, True), (10, False), (0, True), (40, False)):
            got = v2.candidate_score(row(organic_attention_score=value), 'REENTRY', 'R_LOW_ATTENTION')[1]
            self.assertEqual(got, expected, value)
        for score, expected in ((49.99, False), (50, True), (53.99, True), (54, False), (70, False)):
            got = v2.candidate_score(row(opportunity_score=score), 'DISCOVERY', 'D_LOW_SCORE')[1]
            self.assertEqual(got, expected, score)
        # the production score floor still applies to the attention rules
        self.assertFalse(v2.candidate_score(row(opportunity_score=49, organic_attention_score=1),
                                            'DISCOVERY', 'D_LOW_ATTENTION')[1])
        # the new rules never alter the stored score
        self.assertEqual(v2.candidate_score(row(opportunity_score=57.123, organic_attention_score=1),
                                            'DISCOVERY', 'D_LOW_ATTENTION')[0], 57.123)

    def test_missing_attention_is_visible_not_treated_as_zero(self):
        for life, name in (('DISCOVERY', 'D_LOW_ATTENTION'), ('REENTRY', 'R_LOW_ATTENTION')):
            self.assertEqual(v2.candidate_score(row(organic_attention_score=None), life, name),
                             (None, False, False))
        variant = report([row(1, when=T, organic_attention_score=None)])['cohorts']['DISCOVERY'][
            'variants']['D_LOW_ATTENTION']
        self.assertEqual(variant['missing_feature_ids'], [1])
        self.assertIn('MISSING_ENTRY_FEATURES', variant['comparison']['reasons'])

    def test_rules_cannot_cross_lifecycles(self):
        with self.assertRaises(ValueError):
            v2.candidate_score(row(), 'REENTRY', 'D_LOW_SCORE')
        with self.assertRaises(ValueError):
            v2.candidate_score(row(), 'DISCOVERY', 'R_LOW_ATTENTION')

    def test_selection_never_reads_outcomes(self):
        class EntryOnly:
            opportunity_score = 52
            organic_attention_score = 5
            opportunity_penalty = 3
            momentum_score = 80
            price_change_1h = 10
            price_change_5m = 5
            entry_quality = 'CLEAN'

            def __getattr__(self, key):
                raise AssertionError('Unexpected input access: ' + key)
        for life in v2.LIFECYCLES:
            for name in v2.HYPOTHESES[life]:
                v2.candidate_score(EntryOnly(), life, name)

    def test_new_rule_retention_counts(self):
        rows = [row(1, token='t1', when=T + timedelta(hours=1), opportunity_score=51, organic_attention_score=5),
                row(2, token='t2', when=T + timedelta(hours=2), opportunity_score=53.9, organic_attention_score=30),
                row(3, token='t3', when=T + timedelta(hours=3), opportunity_score=56, organic_attention_score=10),
                row(4, token='t4', when=T + timedelta(hours=4), opportunity_score=60, organic_attention_score=40),
                row(5, token='t1', when=T + timedelta(hours=26), organic_attention_score=9),
                row(6, token='t1', when=T + timedelta(hours=27), organic_attention_score=10),
                row(7, token='t1', when=T + timedelta(hours=28), organic_attention_score=3)]
        r = report(rows)
        discovery, reentry = r['cohorts']['DISCOVERY']['variants'], r['cohorts']['REENTRY']['variants']
        self.assertEqual(discovery['D_LOW_ATTENTION']['results']['retained_signals'], 2)
        self.assertEqual(discovery['D_LOW_ATTENTION']['results']['retention_percent'], 50)
        self.assertEqual(discovery['D_LOW_SCORE']['results']['retained_signals'], 2)
        self.assertEqual(reentry['R_LOW_ATTENTION']['results']['retained_signals'], 2)
        self.assertEqual(discovery['BASELINE']['results']['retained_signals'], 4)


class ScreenTests(unittest.TestCase):
    def test_reentry_requirement_scales_with_a_low_starting_rate(self):
        base = reentry_baseline()
        good = reentry_candidate(obs_loss50=3.3, median=-1.5, loss80=1.2)  # 1.36-point drop; needs 1.165
        self.assertEqual(v2.compare(good, base, 'REENTRY', PROTOCOL)['status'], 'DIRECTIONALLY_SUPPORTED')
        # v1's flat five points could not be met from a 4.66% starting rate
        self.assertNotEqual(v1.compare(good, base, 'REENTRY', PROTOCOL)['status'], 'DIRECTIONALLY_SUPPORTED')
        small = reentry_candidate(obs_loss50=3.6, median=-1.5, loss80=1.2)  # 1.06-point drop; not enough
        self.assertNotEqual(v2.compare(small, base, 'REENTRY', PROTOCOL)['status'], 'DIRECTIONALLY_SUPPORTED')
        weak_other = reentry_candidate(obs_loss50=3.3, other_drop=4.0, median=-1.5, loss80=1.2)
        self.assertNotEqual(v2.compare(weak_other, base, 'REENTRY', PROTOCOL)['status'],
                            'DIRECTIONALLY_SUPPORTED')  # the other views still need the full 5 points

    def test_required_drop_is_the_smaller_of_five_points_and_a_quarter(self):
        self.assertAlmostEqual(v2.required_loss50_drop(view(loss50=4.66), 'REENTRY', PROTOCOL), 1.165)
        self.assertEqual(v2.required_loss50_drop(view(loss50=31.0), 'REENTRY', PROTOCOL), 5.0)
        self.assertEqual(v2.required_loss50_drop(view(loss50=4.66), 'DISCOVERY', PROTOCOL), 5.0)

    def test_zero_starting_rate_cannot_be_improved(self):
        base = result({v: view(loss50=0.0) for v in REENTRY_VIEWS})
        cand = result({v: view(loss50=0.0) for v in REENTRY_VIEWS})
        self.assertNotEqual(v2.compare(cand, base, 'REENTRY', PROTOCOL)['status'], 'DIRECTIONALLY_SUPPORTED')

    def test_first_time_coins_keep_the_five_point_bar(self):
        base = result({'observation_weighted': view(loss50=53.0, median=-60.0, loss80=40.0)})
        near = result({'observation_weighted': view(loss50=49.0, median=-55.0, loss80=38.0)})
        enough = result({'observation_weighted': view(loss50=47.5, median=-55.0, loss80=38.0)})
        self.assertNotEqual(v2.compare(near, base, 'DISCOVERY', PROTOCOL)['status'], 'DIRECTIONALLY_SUPPORTED')
        self.assertEqual(v2.compare(enough, base, 'DISCOVERY', PROTOCOL)['status'], 'DIRECTIONALLY_SUPPORTED')

    def test_other_conditions_are_unchanged_from_v1(self):
        base = reentry_baseline()
        cases = {'median worse': reentry_candidate(median=-3.0, loss80=1.2),
                 'tail worse': reentry_candidate(median=-1.5, loss80=1.8),
                 'upside lost': reentry_candidate(median=-1.5, loss80=1.2, win=30.0)}
        for label, cand in cases.items():
            self.assertNotEqual(v2.compare(cand, base, 'REENTRY', PROTOCOL)['status'],
                                'DIRECTIONALLY_SUPPORTED', label)
        thin = reentry_candidate(median=-1.5, loss80=1.2)
        thin['retention_percent'] = 20.0
        self.assertIn('LOW_RETENTION', v2.compare(thin, base, 'REENTRY', PROTOCOL)['reasons'])
        gap = reentry_candidate(median=-1.5, loss80=1.2)
        gap['verified_completion_percent'] = 80.0
        self.assertIn('COMPLETION_SELECTION_IMBALANCE', v2.compare(gap, base, 'REENTRY', PROTOCOL)['reasons'])
        few = reentry_candidate(median=-1.5, loss80=1.2)
        few['views']['token_weighted']['unique_tokens'] = 19
        self.assertEqual(v2.compare(few, base, 'REENTRY', PROTOCOL)['status'], v2.INSUFFICIENT)

    def test_mean_only_improvement_is_not_support(self):
        base = reentry_baseline()
        cand = reentry_candidate(obs_loss50=4.66, other_drop=0.0, median=-2.0)
        for v in cand['views'].values():
            v['average_return_percent'] = 10000
        self.assertNotEqual(v2.compare(cand, base, 'REENTRY', PROTOCOL)['status'], 'DIRECTIONALLY_SUPPORTED')


class WindowTests(unittest.TestCase):
    def test_only_coins_first_seen_inside_the_window_count(self):
        rows = [row(1, token='old', when=OLD), row(2, token='old', when=T),
                row(3, token='new', when=T + timedelta(hours=1)),
                row(4, token='new', when=T + timedelta(days=1, hours=1))]
        r = report(rows)
        self.assertEqual(r['audit']['exclusions'].get('CROSS_BOUNDARY_TOKEN'), 1)
        discovery = r['cohorts']['DISCOVERY']['variants']['BASELINE']['results']
        reentry = r['cohorts']['REENTRY']['variants']['BASELINE']['results']
        self.assertEqual((discovery['eligible_signals'], reentry['eligible_signals']), (1, 1))
        self.assertEqual(r['audit']['leakage_count'], 0)

    def test_final_75_minutes_are_purged_and_entries_must_be_mature(self):
        rows = [row(1, when=END - timedelta(minutes=75)), row(2, when=END - timedelta(minutes=75, seconds=1))]
        r = report(rows)
        self.assertEqual(r['audit']['exclusions']['BOUNDARY_OUTCOME_PURGE'], 1)
        self.assertEqual(r['cohorts']['DISCOVERY']['variants']['BASELINE']['results']['eligible_signals'], 1)
        early = report([row(1, when=T)], now=T + timedelta(minutes=65))
        self.assertEqual(early['audit']['exclusions']['NOT_FULLY_MATURE'], 1)

    def test_window_state(self):
        self.assertEqual(v2.window_state(datetime(2026, 11, 1, 23), PROTOCOL), 'NOT_STARTED')
        self.assertEqual(v2.window_state(START, PROTOCOL), 'OPEN')
        self.assertEqual(v2.window_state(END - timedelta(seconds=1), PROTOCOL), 'OPEN')
        self.assertEqual(v2.window_state(END, PROTOCOL), 'SETTLING')
        self.assertEqual(v2.window_state(END + timedelta(hours=2), PROTOCOL), 'CLOSED')

    def test_nothing_is_decided_until_closed_and_nothing_is_ever_approved(self):
        rows = [row(1, when=T)]
        for life, decisions in report(rows, now=OPEN_NOW)['validation_decisions'].items():
            for name, d in decisions.items():
                self.assertIn(d['status'], ('AWAITING_CLOSED_WINDOW', v2.INSUFFICIENT))
                self.assertFalse(d['production_approved'] or d['eligible_for_shadow_design_review'])
        closed = report(rows)
        self.assertEqual(closed['window']['state'], 'CLOSED')
        for decisions in closed['validation_decisions'].values():
            self.assertFalse(any(d['production_approved'] for d in decisions.values()))

    def test_drift_and_integrity_block_the_verdict(self):
        rows = [row(1, when=T)]
        drift = report(rows, freeze=({}, ['FROZEN_PROTOCOL_OR_SOURCE_DRIFT']))
        self.assertEqual(drift['validation_decisions']['DISCOVERY']['D_LOW_SCORE']['status'],
                         'BLOCKED_BY_PROTOCOL_DRIFT')
        bad = report([row(1, when=T, captured_at_1h=T)])
        self.assertTrue(bad['integrity_alerts'])
        self.assertEqual(bad['validation_decisions']['DISCOVERY']['D_LOW_SCORE']['status'], 'BLOCKED_BY_INTEGRITY')
        unlocked = v2.build_report(rows, now=NOW, protocol=PROTOCOL)  # real freeze check: not this protocol
        self.assertTrue(unlocked['freeze_alerts'])
        self.assertEqual(unlocked['validation_decisions']['DISCOVERY']['D_LOW_SCORE']['status'],
                         'BLOCKED_BY_PROTOCOL_DRIFT')

    def test_completed_without_capture_time_in_the_window_is_flagged(self):
        flagged = report([row(1, when=T, verified=False)])
        self.assertIn('completed_1h_without_capture_time=1', flagged['integrity_alerts'])
        self.assertEqual(report([row(1, when=OLD, verified=False)])['integrity_alerts'], [])


class NoPeekTests(unittest.TestCase):
    def rows(self):
        return [row(1, token='a', when=T, value=-12.3456), row(2, token='b', when=T + timedelta(hours=1), value=7.7777),
                row(3, token='a', when=T + timedelta(hours=2), value=-33.3333)]

    def test_progress_has_counts_only(self):
        info = v2.progress(report(self.rows(), now=OPEN_NOW))
        text = json.dumps(info) + v2.human_progress(info)
        for banned in ('12.3456', '7.7777', '33.3333', '2.28395', 'median', 'average', 'loss_', 'gain_',
                       'win_rate', 'DIRECTIONALLY'):
            self.assertNotIn(banned, text)
        self.assertEqual(info['state'], 'OPEN')
        self.assertEqual(info['cohorts']['DISCOVERY']['eligible_coins'], 2)
        self.assertEqual(info['cohorts']['REENTRY']['verified_results'], 1)

    def test_cli_shows_counts_only_while_open_and_everything_after_the_close(self):
        with TemporaryDirectory() as temp:
            for label, now in (('open', OPEN_NOW), ('closed', NOW)):
                payload = {'schema_version': 1, 'snapshot_utc': v1.utc_text(now), 'rows': v1.pack_rows(self.rows())}
                path = Path(temp) / (label + '.json')
                path.write_text(json.dumps({**payload, 'sha256': v1.digest(payload)}))
                with patch.object(v2, 'load_protocol', return_value=PROTOCOL), \
                        patch.object(v2, 'freeze_check', return_value=NO_ALERTS), \
                        patch('sys.stdout', new_callable=io.StringIO) as out:
                    v2.main(['--snapshot-in', str(path), '--json'])
                shown = json.loads(out.getvalue())
                if label == 'open':
                    self.assertNotIn('validation_decisions', shown)
                    self.assertNotIn('2.28395', out.getvalue())
                    self.assertEqual(shown['state'], 'OPEN')
                else:
                    self.assertIn('validation_decisions', shown)
                    self.assertIn('2.28395', out.getvalue())

    def test_not_locked_prints_a_notice_and_nothing_else(self):
        with patch.object(v2, 'load_protocol', return_value=None), \
                patch.object(v1, 'load_snapshot', side_effect=AssertionError('no database before the lock')), \
                patch('sys.stdout', new_callable=io.StringIO) as out:
            v2.main([])
        self.assertIn('NOT LOCKED', out.getvalue())


class LockTests(unittest.TestCase):
    def locked(self, now, weeks=3, dry_run=False, path=None):
        with patch.object(v2, 'source_hashes', return_value={'a.py': 'x'}):
            return v2.lock(weeks=weeks, dry_run=dry_run, now=now, path=path)

    def test_window_opens_at_the_first_midnight_at_least_a_day_after_the_lock(self):
        with TemporaryDirectory() as temp:
            m = self.locked(datetime(2026, 10, 28, 13, 20, 45), path=Path(temp) / 'm.json')
            self.assertEqual(m['protocol']['window_start'], '2026-10-30T00:00:00')
            self.assertEqual(m['protocol']['window_end'], '2026-11-20T00:00:00')
            self.assertEqual(m['frozen_at_utc'], '2026-10-28T13:20:45Z')
            m2 = self.locked(datetime(2026, 10, 28, 0, 0, 0), weeks=4, path=Path(temp) / 'n.json')
            self.assertEqual((m2['protocol']['window_start'], m2['protocol']['window_end']),
                             ('2026-10-29T00:00:00', '2026-11-26T00:00:00'))

    def test_lock_refuses_to_overwrite_and_dry_run_writes_nothing(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'm.json'
            self.locked(datetime(2026, 10, 28, 1), dry_run=True, path=path)
            self.assertFalse(path.exists())
            self.locked(datetime(2026, 10, 28, 1), path=path)
            self.assertTrue(path.exists())
            with self.assertRaises(FileExistsError):
                self.locked(datetime(2026, 10, 29, 1), path=path)

    def test_freeze_check(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'm.json'
            self.assertEqual(v2.freeze_check(PROTOCOL, path)[1], ['PROTOCOL_NOT_LOCKED'])
            with patch.object(v2, 'source_hashes', return_value={'a.py': 'x'}):
                v2.lock(weeks=3, now=datetime(2026, 10, 28, 1), path=path)
                protocol = v2.load_protocol(path)
                self.assertEqual(v2.freeze_check(protocol, path)[1], [])
            with patch.object(v2, 'source_hashes', return_value={'a.py': 'CHANGED'}):
                self.assertIn('FROZEN_PROTOCOL_OR_SOURCE_DRIFT', v2.freeze_check(protocol, path)[1])
            with patch.object(v2, 'source_hashes', return_value={'a.py': 'x'}):
                loosened = v2.Protocol(window_start=protocol.window_start, window_end=protocol.window_end,
                                       minimum_retention_percent=10.0)
                self.assertIn('FROZEN_PROTOCOL_OR_SOURCE_DRIFT', v2.freeze_check(loosened, path)[1])
                late = json.loads(path.read_text())
                late['frozen_at_utc'] = '2030-01-01T00:00:00Z'
                path.write_text(json.dumps(late))
                self.assertIn('FREEZE_NOT_BEFORE_WINDOW', v2.freeze_check(protocol, path)[1])

    def test_fingerprint_covers_what_scores_records_and_captures(self):
        names = set(v2.source_hashes())
        for must in ('backend/app/models/candidate_signal.py', 'backend/app/services/candidate_outcome_service.py',
                     'backend/app/services/candidate_signal_service.py', 'backend/app/services/outcome_timing.py',
                     'backend/app/analyzers/rug_analyzer.py', 'backend/app/analyzers/candidate_scorer.py',
                     'backend/app/scanners/dexscreener.py', 'backend/app/scanners/discovery.py',
                     'backend/app/workers/candidate_outcome_worker.py', 'backend/app/main.py',
                     'backend/app/analysis/offline_score_experiments.py',
                     'backend/app/analysis/offline_score_experiments_v2.py'):
            self.assertIn(must, names)
        self.assertFalse(any(n.startswith(('tests/', 'docs/', 'reports/')) for n in names))


def discovery_rows():
    """80 first-time coins: low-attention ones lose half or more 30% of the time, the rest 70%."""
    rows = []
    for i in range(80):
        low = i < 40
        loss = (i % 10 < 3) if low else (i % 10 < 7)
        rows.append(row(100 + i, token=f'd{i}', when=T + timedelta(minutes=20 * i), value=-60 if loss else -10,
                        organic_attention_score=10 if low else 40))
    return rows


def reentry_rows():
    """60 coins, each seen once and then four times more. Calm coins (attention 5) lose big in 7 of 120
    repeat results; risky coins (attention 30) in 17 of 120, most of them on the first repeat."""
    rows, i = [], 1000
    for j in range(60):
        base = T + timedelta(minutes=10 * j)
        rows.append(row(i, token=f'r{j}', when=base, value=-2))
        i += 1
        for k in range(1, 5):
            calm = j < 30
            lose = ((j < 7 and k == 2) if calm else
                    ((30 <= j < 45 and k == 1) or (45 <= j < 47 and k == 2)))
            rows.append(row(i, token=f'r{j}', when=base + timedelta(hours=k), value=-60 if lose else -2,
                            organic_attention_score=5 if calm else 30))
            i += 1
    return rows


class EndToEndTests(unittest.TestCase):
    def test_a_clearly_better_first_time_rule_is_supported_but_never_approved(self):
        decisions = report(discovery_rows())['validation_decisions']['DISCOVERY']
        self.assertEqual(decisions['D_LOW_ATTENTION']['status'], 'DIRECTIONALLY_SUPPORTED')
        self.assertTrue(decisions['D_LOW_ATTENTION']['eligible_for_shadow_design_review'])
        self.assertFalse(any(d['production_approved'] for d in decisions.values()))
        self.assertNotEqual(decisions['D_LOW_SCORE']['status'], 'DIRECTIONALLY_SUPPORTED')
        blocked = report(discovery_rows(), freeze=({}, ['FROZEN_PROTOCOL_OR_SOURCE_DRIFT']))
        self.assertEqual(blocked['validation_decisions']['DISCOVERY']['D_LOW_ATTENTION']['status'],
                         'BLOCKED_BY_PROTOCOL_DRIFT')
        waiting = report(discovery_rows(), now=OPEN_LATE)
        self.assertEqual(waiting['window']['state'], 'OPEN')
        self.assertEqual(waiting['validation_decisions']['DISCOVERY']['D_LOW_ATTENTION']['status'],
                         'AWAITING_CLOSED_WINDOW')

    def test_the_attainable_reentry_bar_changes_the_outcome_end_to_end(self):
        r = report(reentry_rows())
        variants = r['cohorts']['REENTRY']['variants']
        base, cand = variants['BASELINE']['results'], variants['R_LOW_ATTENTION']['results']
        self.assertAlmostEqual(base['views']['observation_weighted']['loss_50_rate_percent'], 10.0, places=4)
        self.assertAlmostEqual(cand['views']['observation_weighted']['loss_50_rate_percent'], 7 / 120 * 100, places=4)
        self.assertEqual(r['validation_decisions']['REENTRY']['R_LOW_ATTENTION']['status'], 'DIRECTIONALLY_SUPPORTED')
        # the same numbers under v1's flat five-point bar are not supported
        self.assertNotEqual(v1.compare(cand, base, 'REENTRY', PROTOCOL)['status'], 'DIRECTIONALLY_SUPPORTED')
        self.assertNotEqual(r['validation_decisions']['REENTRY']['R_CLEAN']['status'], 'DIRECTIONALLY_SUPPORTED')


class CommandTests(unittest.TestCase):
    def test_lock_dry_run_prints_the_dates_and_writes_nothing(self):
        with patch.object(v2, 'source_hashes', return_value={'a.py': 'x', 'b.py': 'y'}), \
                patch.object(v2, 'utcnow', return_value=datetime(2026, 10, 28, 13, 20)), \
                patch('sys.stdout', new_callable=io.StringIO) as out:
            v2.main(['--lock', '--dry-run'])
        text = out.getvalue()
        self.assertIn('DRY RUN', text)
        self.assertIn('2026-10-30T00:00:00', text)
        self.assertIn('2026-11-20T00:00:00', text)
        self.assertIn('Rules: 11', text)
        self.assertIn('files fingerprinted: 2', text)

    def test_the_real_lock_message_says_to_save_everything_first(self):
        manifest = {'protocol': {'window_start': 'A', 'window_end': 'B'}, 'weeks': 3,
                    'hypotheses': v2.HYPOTHESES, 'source_sha256': {'a.py': 'x'}}
        self.assertIn('BEFORE the window opens', v2.human_lock(manifest, dry_run=False))
        self.assertNotIn('BEFORE the window opens', v2.human_lock(manifest, dry_run=True))


class MiscTests(unittest.TestCase):
    def test_deterministic_and_does_not_mutate_rows(self):
        rows = [row(2, token='a', when=T + timedelta(hours=1)), row(1, token='b', when=T)]
        before = [dict(vars(r)) for r in rows]
        a, b = report(rows), report(list(reversed(rows)))
        self.assertEqual(v1.canonical(a), v1.canonical(b))
        self.assertEqual(before, [dict(vars(r)) for r in rows])
        json.dumps(a, allow_nan=False)

    def test_baseline_keeps_every_eligible_signal_with_its_stored_score(self):
        rows = [row(1, opportunity_score=57.123), row(2, token='z', when=T + timedelta(hours=1), opportunity_score=51)]
        baseline = report(rows)['cohorts']['DISCOVERY']['variants']['BASELINE']['results']
        self.assertEqual((baseline['eligible_signals'], baseline['retained_signals']), (2, 2))
        self.assertEqual(baseline['retention_percent'], 100)

    def test_human_report_states_the_limits(self):
        text = v2.human_report(report([row(1, when=T)]))
        self.assertIn('worth a closer look', text)
        self.assertIn('"production_approved": false', text)
        self.assertIn('D_LOW_ATTENTION', text)

    def test_nothing_in_production_imports_v2(self):
        root = Path(__file__).resolve().parents[1] / 'backend/app'
        for path in root.rglob('*.py'):
            if 'analysis' not in path.relative_to(root).parts:
                self.assertNotIn('offline_score_experiments_v2', path.read_text(), str(path))


if __name__ == '__main__':
    unittest.main()
