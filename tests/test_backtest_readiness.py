import copy
from datetime import datetime, timedelta
import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from backend.app.analysis import backtest_readiness as monitor

NOW = datetime(2026, 1, 10)
DETECTED = datetime(2026, 1, 1)


def signal(identifier=1, token=None, detected=DETECTED, value=10, verified=True, status='COMPLETED', **changes):
    fields = dict(id=identifier, token_address=token or f'token{identifier}', pair_address='pair',
                  detected_at=detected, entry_price_usd=1, entry_quality='CLEAN', data_confidence='HIGH')
    fields.update({name: 50 for name in monitor.COMPONENTS})
    for h in monitor.HORIZONS:
        fields[h['status_field']] = status
        fields[h['price_field']] = 1+value/100 if status == 'COMPLETED' else None
        fields[h['return_field']] = value if status == 'COMPLETED' else None
        fields[h['captured_field']] = detected+h['delay']+timedelta(seconds=60) if verified and status == 'COMPLETED' else None
    fields.update(changes)
    return SimpleNamespace(**fields)


def group(report, cohort='ALL', horizon='1h', category=monitor.VERIFIED):
    return report['cohorts'][cohort]['horizons'][horizon]['categories'][category]


class ReadinessTests(unittest.TestCase):
    def report(self, rows, now=NOW):
        return monitor.build_report(rows, now=now)

    def test_verified_classification(self):
        result = self.report([signal()])
        self.assertEqual(group(result)['completed'], 1)
        self.assertEqual(group(result, category=monitor.LEGACY)['completed'], 0)

    def test_legacy_classification(self):
        result = self.report([signal(verified=False)])
        self.assertEqual(group(result)['completed'], 0)
        self.assertEqual(group(result, category=monitor.LEGACY)['completed'], 1)

    def test_discovery_reentry_and_duplicate_exclusion_before_filters(self):
        rows = [signal(1, token='same', verified=False, entry_quality='POOR'),
                signal(2, token='same', detected=DETECTED+timedelta(minutes=10)),
                signal(3, token='same', detected=DETECTED+timedelta(minutes=30))]
        result = self.report(list(reversed(rows)))
        self.assertEqual(result['dataset']['duplicates_excluded'], 1)
        self.assertEqual(result['cohorts']['DISCOVERY']['signals'], 1)
        self.assertEqual(group(result, 'DISCOVERY', category=monitor.LEGACY)['completed'], 1)
        self.assertEqual(group(result, 'REENTRY')['completed'], 1)
        self.assertEqual(group(result, 'CLEAN_HIGH_DISCOVERY')['completed'], 0)
        self.assertEqual(group(result, 'CLEAN_HIGH_REENTRY')['completed'], 1)

    def test_first_missing_outcome_not_replaced_by_later_verified(self):
        rows = [signal(1, token='same', status='MISSED'),
                signal(2, token='same', detected=DETECTED+timedelta(minutes=31))]
        result = self.report(rows)
        self.assertEqual(group(result, 'DISCOVERY')['completed'], 0)
        self.assertEqual(group(result, 'DISCOVERY')['missed'], 1)
        self.assertEqual(group(result, 'REENTRY')['completed'], 1)

    def test_clean_high_requires_both_exact_values(self):
        rows = [signal(), signal(2, data_confidence='MEDIUM'), signal(3, entry_quality='ACCEPTABLE')]
        self.assertEqual(group(self.report(rows), 'CLEAN_HIGH_ALL')['completed'], 1)

    def test_threshold_boundaries_and_gaps(self):
        cases = [(29, 100, 'NOT_READY'), (30, 19, 'NOT_READY'), (30, 20, 'EARLY'),
                 (74, 40, 'EARLY'), (75, 39, 'EARLY'), (75, 40, 'DEVELOPING'),
                 (149, 75, 'DEVELOPING'), (150, 74, 'DEVELOPING'), (150, 75, 'READY_FOR_DIAGNOSTICS'),
                 (500, 19, 'NOT_READY'), (500, 20, 'EARLY'), (500, 40, 'DEVELOPING')]
        for n, tokens, expected in cases:
            with self.subTest(n=n, tokens=tokens):
                self.assertEqual(monitor.readiness_state(n, tokens), expected)

    def test_repeated_observations_do_not_create_token_readiness(self):
        rows = [signal(i, token='same', detected=DETECTED+timedelta(minutes=30*i)) for i in range(151)]
        g = group(self.report(rows))
        self.assertEqual(g['completed'], 151)
        self.assertEqual(g['completed_unique_tokens'], 1)
        self.assertEqual(g['readiness']['state'], 'NOT_READY')

    def test_legacy_tokens_cannot_satisfy_verified_token_threshold(self):
        rows = [signal(i, verified=False) for i in range(100)] + [signal(101)]
        self.assertEqual(group(self.report(rows))['readiness']['unique_tokens'], 1)

    def test_capture_delay_and_p90(self):
        rows = [signal(i, captured_at_1h=DETECTED+timedelta(hours=1, seconds=i*10)) for i in range(1, 11)]
        metrics = group(self.report(rows))['capture_timing']
        self.assertEqual([metrics[k] for k in ('minimum_capture_delay', 'median_capture_delay',
            'p90_capture_delay', 'maximum_capture_delay')], [10, 55, 90, 100])
        self.assertIsNone(monitor.percentile90([]))
        self.assertEqual(monitor.percentile90([8]), 8)

    def test_outside_window_quarantined_not_hidden_or_reclassified_legacy(self):
        for seconds in (-1, 901):
            result = self.report([signal(captured_at_1h=DETECTED+timedelta(hours=1, seconds=seconds))])
            self.assertEqual(group(result)['completed'], 0)
            self.assertEqual(group(result, category=monitor.LEGACY)['completed'], 0)
            self.assertEqual(group(result)['capture_timing']['captures_outside_allowed_window'], 1)
            self.assertIn('ALERT:', monitor.human_report(result))
            self.assertTrue(result['timing_integrity_alerts'])

    def test_target_and_end_are_inclusive(self):
        for seconds in (0, 900):
            result = self.report([signal(captured_at_1h=DETECTED+timedelta(hours=1, seconds=seconds))])
            self.assertEqual(group(result)['completed'], 1)

    def test_future_timestamp_flagged(self):
        row = signal(captured_at_1h=DETECTED+timedelta(hours=1, minutes=10))
        result = self.report([row], now=DETECTED+timedelta(hours=1, minutes=5))
        self.assertEqual(group(result)['completed'], 0)
        self.assertEqual(group(result)['capture_timing']['future_captures'], 1)

    def test_malformed_capture_not_treated_as_legacy(self):
        result = self.report([signal(captured_at_1h='bad')])
        self.assertEqual(group(result)['completed'], 0)
        self.assertEqual(group(result)['capture_timing']['malformed_capture_timestamps'], 1)

    def test_excluded_duplicate_still_audited_for_bad_timestamp(self):
        result = self.report([signal(token='same'), signal(2, token='same',
            detected=DETECTED+timedelta(minutes=1), captured_at_1h=DETECTED)])
        self.assertEqual(result['dataset']['duplicates_excluded'], 1)
        self.assertEqual(result['raw_timing_integrity']['1h']['captures_outside_allowed_window'], 1)

    def test_stats_never_mix(self):
        result = self.report([signal(value=50), signal(2, value=-80, verified=False)])
        self.assertEqual(group(result)['returns']['average_return_percent'], 50)
        self.assertEqual(group(result, category=monitor.LEGACY)['returns']['average_return_percent'], -80)
        self.assertEqual(group(result)['completion_rate_percent'], 50)
        self.assertEqual(group(result)['eligible_due'], 2)

    def test_pending_missed_and_stale_returns_never_count(self):
        rows = [signal(i, status=status, return_1h_percent=50, price_1h=1.5)
                for i, status in enumerate(('PENDING', 'MISSED', 'STALE', 'NO_PAIR', 'INVALID_ENTRY'))]
        self.assertEqual(group(self.report(rows))['returns']['observations'], 0)
        self.assertEqual(group(self.report(rows), category=monitor.LEGACY)['returns']['observations'], 0)

    def test_due_and_retryable_states_use_time(self):
        target = DETECTED+timedelta(hours=1)
        rows = [signal(status='PENDING'), signal(2, status='STALE'), signal(3, status='NO_PAIR')]
        self.assertEqual(group(self.report(rows, now=target-timedelta(seconds=1)))['eligible_due'], 0)
        active = group(self.report(rows, now=target))
        self.assertEqual((active['pending'], active['stale'], active['no_pair']), (1, 1, 1))
        expired = group(self.report(rows, now=target+timedelta(minutes=16)))
        self.assertEqual((expired['pending'], expired['stale'], expired['no_pair'], expired['missed']), (0, 0, 0, 3))

    def test_verified_component_minimum_and_ties(self):
        for n in (29, 30):
            g = group(self.report([signal(i) for i in range(n)]))
            diagnostics = g['component_diagnostics']
            self.assertEqual(diagnostics['status'], 'INSUFFICIENT_SAMPLE' if n == 29 else 'DESCRIPTIVE_ONLY')
            self.assertIsNone(diagnostics['conclusions'])
            bands = diagnostics['components']['safety_score']['quintiles']
            self.assertEqual(len(bands), 0 if n == 29 else 1)
            if bands:
                self.assertEqual(bands[0]['N'], 30)

    def test_component_missing_score_cannot_satisfy_minimum(self):
        rows = [signal(i, safety_score=None if i == 0 else 50) for i in range(30)]
        item = group(self.report(rows))['component_diagnostics']['components']['safety_score']
        self.assertEqual(item['status'], 'INSUFFICIENT_SAMPLE')
        self.assertEqual(item['missing_scores'], 1)

    def test_component_categories_are_separate(self):
        result = self.report([signal(i, value=50) for i in range(30)] +
                             [signal(i+30, value=-80, verified=False) for i in range(30)])
        for category, expected in ((monitor.VERIFIED, 50), (monitor.LEGACY, -80)):
            bands = group(result, category=category)['component_diagnostics']['components']['safety_score']['quintiles']
            self.assertEqual(bands[0]['median_return_percent'], expected)

    def test_return_rate_boundaries(self):
        result = group(self.report([signal(i, value=v) for i, v in enumerate([-80, -50, 0, 25, 50, 100])]))['returns']
        for key, expected in [('win_rate_percent', 50), ('loss_50_rate_percent', 33.33),
                ('loss_80_rate_percent', 16.67), ('gain_25_rate_percent', 50),
                ('gain_50_rate_percent', 33.33), ('gain_100_rate_percent', 16.67)]:
            self.assertEqual(result[key], expected)

    def test_read_only_and_json_serializable(self):
        rows = [signal(), signal(2, verified=False)]
        before = copy.deepcopy([vars(r) for r in rows])
        report = self.report(rows)
        json.dumps(report, allow_nan=False)
        self.assertEqual(before, [vars(r) for r in rows])

    def test_cli_json_and_compact_output(self):
        report = self.report([signal()])
        for args in ([], ['--json']):
            with patch.object(monitor, 'load_report', return_value=report), patch('sys.stdout', new_callable=io.StringIO) as output:
                monitor.main(args)
            if args:
                self.assertEqual(json.loads(output.getvalue())['dataset']['analyzed'], 1)
            else:
                self.assertLess(len(output.getvalue().splitlines()), 40)
                self.assertIn('VERIFIED 1H READINESS', output.getvalue())
                self.assertIn('NOT_READY FOR SCORE RECALIBRATION', output.getvalue())

    def test_empty_dataset(self):
        report = self.report([])
        self.assertEqual(report['diagnostic_readiness'], 'NOT_READY')
        self.assertIsNone(group(report)['completion_rate_percent'])
        self.assertIn('INSUFFICIENT_SAMPLE', monitor.human_report(report))


if __name__ == '__main__':
    unittest.main()
