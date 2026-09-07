"""PostgreSQL migration checks use session-local temporary tables only."""
import os
import unittest
from sqlalchemy import text
from backend.app.db.database import engine
from backend.app.db.migrations.outcome_capture_timing import migrate


@unittest.skipUnless(os.getenv('MEMESNIPER_TEST_POSTGRES') == '1', 'opt-in PostgreSQL temporary-table tests')
class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.connection = engine.connect()
        self.transaction = self.connection.begin()
        self.connection.execute(text('CREATE TEMP TABLE candidate_signals '
            '(id integer, entry_price_usd double precision, opportunity_score double precision, '
            'return_1h_percent double precision, status_1h varchar(20))'))
        self.connection.execute(text('CREATE TEMP TABLE pairs (id integer)'))
        self.assertTrue(self.connection.scalar(text("SELECT relnamespace = pg_my_temp_schema() "
            "FROM pg_class WHERE oid = 'candidate_signals'::regclass")))

    def tearDown(self):
        # Transaction rollback removes only these uncommitted temporary objects.
        self.transaction.rollback()
        self.connection.close()

    def test_idempotent_additive_migration_preserves_values(self):
        self.connection.execute(text("INSERT INTO candidate_signals VALUES (1, 1, 55, -50, 'COMPLETED')"))
        migrate(self.connection)
        migrate(self.connection)
        row = self.connection.execute(text('SELECT * FROM candidate_signals')).mappings().one()
        self.assertEqual((row['id'], row['return_1h_percent'], row['status_1h']), (1, -50, 'COMPLETED'))
        for h in ('15m', '1h', '6h', '24h'):
            self.assertIsNone(row[f'captured_at_{h}'])
        count = self.connection.scalar(text("SELECT count(*) FROM pg_attribute WHERE attrelid = "
            "'candidate_signals'::regclass AND attname IN ('entry_price_usd','opportunity_score') AND attnotnull"))
        self.assertEqual(count, 2)
        self.connection.execute(text('SELECT price_request_started_at, price_observed_at FROM pairs'))

    def test_null_values_abort_without_backfill_or_added_columns(self):
        self.connection.execute(text("INSERT INTO candidate_signals VALUES (1, NULL, 55, -50, 'COMPLETED')"))
        with self.assertRaisesRegex(RuntimeError, 'migration aborted'):
            migrate(self.connection)
        self.assertIsNone(self.connection.scalar(text('SELECT entry_price_usd FROM candidate_signals')))
        count = self.connection.scalar(text("SELECT count(*) FROM pg_attribute WHERE attrelid = "
            "'candidate_signals'::regclass AND attname LIKE 'captured_at_%'"))
        self.assertEqual(count, 0)
