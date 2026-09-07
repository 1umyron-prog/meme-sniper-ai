"""Exercise actual PostgreSQL capture transactions without touching public rows."""
import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
import httpx
from sqlalchemy import text
from sqlalchemy.orm import Session
from backend.app.db.database import engine
from backend.app.models.candidate_signal import CandidateSignal
from backend.app.models.pair import Pair
from backend.app.services import candidate_outcome_service as outcomes


@unittest.skipUnless(os.getenv('MEMESNIPER_TEST_POSTGRES') == '1', 'opt-in PostgreSQL temporary-table test')
class PostgreSQLCaptureTests(unittest.TestCase):
    def test_capture_persists_and_second_run_does_not_overwrite(self):
        with engine.connect() as connection:
            outer = connection.begin()
            try:
                # LIKE without defaults: no production sequences are invoked.
                connection.execute(text('CREATE TEMP TABLE candidate_signals (LIKE public.candidate_signals)'))
                connection.execute(text('CREATE TEMP TABLE pairs (LIKE public.pairs)'))
                for table in ('candidate_signals', 'pairs'):
                    self.assertTrue(connection.scalar(text(f"SELECT relnamespace = pg_my_temp_schema() "
                        f"FROM pg_class WHERE oid = '{table}'::regclass")))
                target = datetime(2026, 1, 1, 1)
                with Session(bind=connection, join_transaction_mode='create_savepoint') as db:
                    signal = CandidateSignal(id=1, token_address='test-token', pair_address='test-pair',
                        entry_price_usd=1, opportunity_score=55, detected_at=target-timedelta(hours=1),
                        status_15m='COMPLETED', price_15m=1.1, return_15m_percent=10)
                    db.add(signal)
                    db.add(Pair(id=1, pair_address='test-pair', token_address='test-token', price_usd=1.5,
                        last_refreshed_at=target, price_observed_at=target, price_request_started_at=target))
                    db.commit()
                    for expected in (1, 0):
                        client = httpx.Client(transport=httpx.MockTransport(lambda req: self.fail('unexpected network')))
                        with patch.object(outcomes.httpx, 'Client', return_value=client):
                            result = outcomes.update_candidate_outcomes(db, clock=lambda: target+timedelta(seconds=1))
                        self.assertEqual(result['outcomes_written'], expected)
                    saved = connection.execute(text('SELECT * FROM candidate_signals WHERE id=1')).mappings().one()
                    self.assertEqual((saved['price_1h'], saved['return_1h_percent'], saved['status_1h'],
                        saved['captured_at_1h']), (1.5, 50, 'COMPLETED', target))
                    self.assertEqual(saved['return_15m_percent'], 10)
                    self.assertIsNone(saved['captured_at_15m'])
            finally:
                outer.rollback()
