"""Explicit, transactional, idempotent migration. Never backfill historical timing.

Run: docker compose exec -T scanner python -m backend.app.db.migrations.outcome_capture_timing
"""
from sqlalchemy import text
from backend.app.db.database import engine


def migrate(connection):
    connection.execute(text("SET LOCAL lock_timeout = '5s'"))
    connection.execute(text("SET LOCAL statement_timeout = '30s'"))
    # Lock and recheck before NOT NULL. Abort everything if legacy NULLs appear.
    connection.execute(text('LOCK TABLE candidate_signals IN ACCESS EXCLUSIVE MODE'))
    nulls = connection.scalar(text('SELECT count(*) FROM candidate_signals '
                                   'WHERE entry_price_usd IS NULL OR opportunity_score IS NULL'))
    if nulls:
        raise RuntimeError(f'{nulls} rows contain NULL required values; migration aborted without modifying data')
    for horizon in ('15m', '1h', '6h', '24h'):
        connection.execute(text(f'ALTER TABLE candidate_signals ADD COLUMN IF NOT EXISTS '
                                f'captured_at_{horizon} TIMESTAMP WITHOUT TIME ZONE'))
    connection.execute(text('ALTER TABLE candidate_signals '
                            'ALTER COLUMN entry_price_usd SET NOT NULL, '
                            'ALTER COLUMN opportunity_score SET NOT NULL'))
    # Model string widths are widened to match the existing DB; no DB narrowing.
    connection.execute(text('ALTER TABLE pairs '
                            'ADD COLUMN IF NOT EXISTS price_request_started_at TIMESTAMP WITHOUT TIME ZONE, '
                            'ADD COLUMN IF NOT EXISTS price_observed_at TIMESTAMP WITHOUT TIME ZONE'))


def main():
    with engine.begin() as connection:
        migrate(connection)
    print('Outcome timing migration committed. No historical values or timestamps were backfilled.')


if __name__ == '__main__':
    main()
