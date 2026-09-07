import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from backend.app.db.database import Base
from backend.app.models.candidate_signal import CandidateSignal
from backend.app.models.pair import Pair
from backend.app.services import candidate_outcome_service as outcomes
from backend.app.services.backtest_summary_service import HORIZONS, _horizon_summary, build_backtest_summary
from backend.app.services.token_service import save_pair
from backend.app.models.token import Token


class Clock:
    def __init__(self, now):
        self.now = now
    def __call__(self):
        return self.now


class OutcomeIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        Base.metadata.create_all(self.engine, tables=[CandidateSignal.__table__, Pair.__table__, Token.__table__])
        self.db = Session(self.engine)
        self.detected = datetime(2026, 1, 1)
        self.target = self.detected + timedelta(hours=1)
        self.end = self.target + timedelta(minutes=15)
        self.clock = Clock(self.target + timedelta(minutes=2))
        self.signal = CandidateSignal(token_address='token', pair_address='original', detected_at=self.detected,
                                      opportunity_score=55, entry_price_usd=1, status_15m='COMPLETED',
                                      price_15m=1, return_15m_percent=0)
        self.db.add(self.signal)
        self.db.commit()
        self.requests = []

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def pair(self, observed, started=None, address='original', token='token'):
        pair = Pair(pair_address=address, token_address=token, price_usd=1.5,
                    last_refreshed_at=observed, price_observed_at=observed,
                    price_request_started_at=started if started is not None else observed)
        self.db.add(pair)
        self.db.commit()
        return pair

    def run_worker(self, handler=None, **kwargs):
        def request(req):
            self.requests.append(str(req.url))
            return handler(req) if handler else httpx.Response(503)
        client = httpx.Client(transport=httpx.MockTransport(request))
        with patch.object(outcomes.httpx, 'Client', return_value=client):
            result = outcomes.update_candidate_outcomes(self.db, clock=self.clock, **kwargs)
        self.db.refresh(self.signal)
        return result

    def response(self, **overrides):
        pair = dict(chainId='solana', pairAddress='original', baseToken={'address': 'token'}, priceUsd='1.5')
        pair.update(overrides)
        return httpx.Response(200, json={'pairs': [pair]})

    def test_pre_target_cache_rejected(self):
        self.pair(self.target - timedelta(seconds=1))
        self.run_worker()
        self.assertEqual(self.signal.status_1h, 'STALE')
        self.assertIsNone(self.signal.price_1h)
        self.assertIsNone(self.signal.captured_at_1h)
        self.assertEqual(len(self.requests), 1)

    def test_local_inside_window_stores_atomic_capture(self):
        observed = self.target + timedelta(minutes=1)
        self.pair(observed)
        result = self.run_worker()
        self.assertEqual((self.signal.status_1h, self.signal.price_1h, self.signal.return_1h_percent,
                          self.signal.captured_at_1h), ('COMPLETED', 1.5, 50, observed))
        self.assertEqual(result['local_prices_used'], 1)
        self.assertFalse(self.requests)

    def test_local_after_window_rejected(self):
        self.clock.now = self.end + timedelta(seconds=2)
        self.pair(self.end + timedelta(seconds=1))
        self.run_worker()
        self.assertEqual(self.signal.status_1h, 'MISSED')
        self.assertIsNone(self.signal.price_1h)
        self.assertFalse(self.requests)

    def test_future_cache_rejected(self):
        self.pair(self.clock.now + timedelta(seconds=1))
        self.run_worker()
        self.assertEqual(self.signal.status_1h, 'STALE')

    def test_legacy_cache_without_provenance_rejected(self):
        pair = self.pair(self.target)
        pair.price_observed_at = pair.price_request_started_at = None
        self.db.commit()
        self.run_worker()
        self.assertEqual(self.signal.status_1h, 'STALE')

    def test_request_started_before_target_rejected(self):
        self.pair(self.target + timedelta(seconds=1), started=self.target - timedelta(seconds=1))
        self.run_worker()
        self.assertEqual(self.signal.status_1h, 'STALE')

    def test_not_due_stays_pending_without_request(self):
        self.clock.now = self.target - timedelta(microseconds=1)
        self.run_worker()
        self.assertEqual(self.signal.status_1h, 'PENDING')
        self.assertFalse(self.requests)

    def test_transient_failures_retry_then_complete(self):
        self.run_worker(lambda req: httpx.Response(429))
        self.assertEqual(self.signal.status_1h, 'STALE')
        self.run_worker(lambda req: self.response())
        self.assertEqual(self.signal.status_1h, 'COMPLETED')
        self.assertEqual(self.signal.captured_at_1h, self.clock.now)

    def test_network_failure_retryable(self):
        def handler(req):
            raise httpx.ReadTimeout('timeout', request=req)
        self.run_worker(handler)
        self.assertEqual(self.signal.status_1h, 'STALE')

    def test_expiration_becomes_missed(self):
        self.clock.now = self.end + timedelta(microseconds=1)
        self.run_worker()
        self.assertEqual(self.signal.status_1h, 'MISSED')
        self.assertIsNone(self.signal.captured_at_1h)

    def test_external_request_crosses_end(self):
        self.clock.now = self.end - timedelta(seconds=1)
        def handler(req):
            self.clock.now = self.end + timedelta(seconds=1)
            return self.response()
        with self.assertLogs(outcomes.logger, level='INFO') as logs:
            self.run_worker(handler)
        self.assertIn('started_at=', logs.output[0])
        self.assertIn('received_at=', logs.output[0])
        self.assertEqual(self.signal.status_1h, 'MISSED')
        self.assertIsNone(self.signal.price_1h)

    def test_failed_external_request_crosses_end(self):
        def handler(req):
            self.clock.now = self.end + timedelta(seconds=1)
            raise httpx.ReadTimeout('timeout', request=req)
        self.run_worker(handler)
        self.assertEqual(self.signal.status_1h, 'MISSED')

    def test_boundaries_inclusive(self):
        self.clock.now = self.target
        self.run_worker(lambda req: self.response())
        self.assertEqual(self.signal.captured_at_1h, self.target)
        self.signal.status_1h = 'PENDING'
        self.signal.price_1h = self.signal.return_1h_percent = self.signal.captured_at_1h = None
        self.db.commit()
        self.clock.now = self.end
        self.run_worker(lambda req: self.response())
        self.assertEqual(self.signal.captured_at_1h, self.end)

    def test_exact_original_pair_only(self):
        self.pair(self.target, address='different')
        self.run_worker(lambda req: self.response(pairAddress='different'))
        self.assertEqual(self.signal.status_1h, 'NO_PAIR')
        self.assertIsNone(self.signal.price_1h)
        self.assertEqual(self.signal.pair_address, 'original')
        self.assertTrue(self.requests[0].endswith('/solana/original'))

    def test_wrong_or_missing_base_token_rejected(self):
        self.pair(self.target, token='wrong')
        self.run_worker(lambda req: self.response(baseToken={}))
        self.assertEqual(self.signal.status_1h, 'NO_PAIR')

    def test_no_pair_is_retryable_until_expiration(self):
        self.run_worker(lambda req: httpx.Response(200, json={'pairs': []}))
        self.assertEqual(self.signal.status_1h, 'NO_PAIR')
        self.clock.now = self.end + timedelta(seconds=1)
        self.run_worker()
        self.assertEqual(self.signal.status_1h, 'MISSED')

    def test_nonfinite_price_rejected(self):
        for value in ('NaN', 'Infinity', '-1', '0'):
            self.run_worker(lambda req: self.response(priceUsd=value))
            self.assertEqual(self.signal.status_1h, 'STALE')

    def test_historical_completed_preserved(self):
        self.signal.status_1h = 'COMPLETED'
        self.signal.price_1h = 1.2
        self.signal.return_1h_percent = 20
        self.db.commit()
        self.clock.now = self.detected + timedelta(hours=6)
        self.run_worker()
        self.assertEqual((self.signal.status_1h, self.signal.price_1h, self.signal.return_1h_percent,
                          self.signal.captured_at_1h), ('COMPLETED', 1.2, 20, None))
        report = self.summary()
        self.assertEqual(report['timing_verification']['LEGACY_UNVERIFIED_TIMING'], 1)
        self.assertEqual(report['returns_by_timing']['LEGACY_UNVERIFIED_TIMING']['median_return_percent'], 20)

    def test_valid_cached_observation_can_be_saved_after_end(self):
        self.clock.now = self.end + timedelta(seconds=1)
        self.pair(self.end)
        self.run_worker()
        self.assertEqual(self.signal.captured_at_1h, self.end)
        self.assertEqual(self.signal.status_1h, 'COMPLETED')

    def test_invalid_entry_is_terminal_only_when_due(self):
        self.signal.entry_price_usd = 0
        self.db.commit()
        self.run_worker()
        self.assertEqual(self.signal.status_1h, 'INVALID_ENTRY')
        self.assertEqual(self.signal.status_6h, 'PENDING')

    def test_due_selection_not_starved_by_future_horizons(self):
        for minute in range(5):
            self.db.add(CandidateSignal(token_address=f'old{minute}', pair_address='other',
                detected_at=self.detected - timedelta(hours=2, minutes=minute),
                opportunity_score=55, entry_price_usd=1, status_15m='MISSED', status_1h='MISSED'))
        self.db.commit()
        self.run_worker(lambda req: self.response(), limit=1)
        self.assertEqual(self.signal.status_1h, 'COMPLETED')

    def summary(self):
        return _horizon_summary([self.signal], HORIZONS['1h'], now=self.clock.now)

    def test_summary_due_from_time_not_status(self):
        report = self.summary()
        self.assertEqual(report['due_signals'], 1)
        self.assertEqual(report['pending_due_signals'], 1)
        self.assertEqual(report['not_yet_due_signals'], 0)
        self.signal.status_1h = 'STALE'
        self.clock.now = self.target - timedelta(seconds=1)
        report = self.summary()
        self.assertEqual(report['due_signals'], 0)
        self.assertEqual(report['not_yet_due_signals'], 1)
        self.assertEqual(report['stale_retryable_signals'], 0)

    def test_summary_expired_pending_and_no_pair_are_not_retryable(self):
        self.clock.now = self.end + timedelta(seconds=1)
        for status in ('PENDING', 'STALE', 'NO_PAIR'):
            self.signal.status_1h = status
            report = self.summary()
            self.assertEqual(report['missed_signals'], 1)
            self.assertEqual(report['capture_quality']['retryable_now'], 0)
            self.assertEqual(report['capture_quality']['terminal_miss_rate_of_due_percent'], 100)
            self.assertEqual(self.signal.status_1h, status)  # report never writes

    def test_summary_timing_and_completion_denominator(self):
        self.pair(self.target)
        self.run_worker()
        report = self.summary()
        self.assertEqual(report['timing_verification']['VERIFIED_TIMING'], 1)
        self.assertEqual(report['capture_quality']['completion_rate_of_due_percent'], 100)
        self.signal.captured_at_1h = self.end + timedelta(seconds=1)
        report = self.summary()
        self.assertEqual(report['timing_verification']['INVALID_TIMING'], 1)
        self.assertEqual(report['completed_due_signals'], 0)
        self.assertEqual(report['returns']['observations'], 1)  # preserve visibility

    def test_summary_future_completed_does_not_inflate_due_rate(self):
        self.signal.status_1h = 'COMPLETED'
        self.signal.price_1h = 1
        self.signal.return_1h_percent = 0
        self.clock.now = self.target - timedelta(seconds=1)
        report = self.summary()
        self.assertEqual(report['due_signals'], 0)
        self.assertEqual(report['completed_due_signals'], 0)
        self.assertIsNone(report['capture_quality']['completion_rate_of_due_percent'])
        self.assertEqual(report['integrity']['completed_before_due'], 1)

    def test_report_uses_one_supplied_time_everywhere(self):
        result = build_backtest_summary(self.db, now=self.clock.now)
        self.assertEqual(result['generated_at_utc'], self.clock.now.isoformat())
        self.assertEqual(result['overall']['horizons']['1h']['due_signals'], 1)
        self.assertEqual(result['score_bands']['55_59_99']['horizons']['1h']['due_signals'], 1)

    def test_save_pair_preserves_receipt_instead_of_save_time(self):
        observed = self.target
        data = dict(pairAddress='saved', baseToken={'address': 'savedtoken'}, priceUsd='1',
                    _price_observed_at=observed, _price_request_started_at=observed-timedelta(seconds=1))
        with patch('backend.app.services.token_service.utcnow', return_value=observed+timedelta(minutes=20)):
            pair = save_pair(self.db, data)
        self.assertEqual(pair.last_refreshed_at, observed)
        self.assertEqual(pair.price_observed_at, observed)
        self.assertEqual(pair.price_request_started_at, observed-timedelta(seconds=1))
        data.pop('_price_observed_at')
        save_pair(self.db, data)
        self.assertIsNone(pair.price_observed_at)
        self.assertIsNone(pair.last_refreshed_at)


if __name__ == '__main__':
    unittest.main()
