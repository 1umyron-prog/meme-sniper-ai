import asyncio
import logging

from backend.app.db.database import SessionLocal
from backend.app.services.candidate_outcome_service import (
    update_candidate_outcomes,
)


OUTCOME_SCAN_INTERVAL_SECONDS = 300


async def run_outcome_scan():
    """
    Run one candidate outcome update cycle.
    """

    db = SessionLocal()

    try:
        result = update_candidate_outcomes(
            db
        )

        print(
            "OUTCOME SCAN COMPLETE"
            f" | checked={result['checked']}"
            f" | updated={result['updated_signals']}"
            f" | outcomes={result['outcomes_written']}"
            f" | stale={result['stale_skipped']}"
            f" | no_pair={result['no_pair']}"
            f" | invalid_entry={result['invalid_entry_price']}"
            f" | missed={result['missed']}"
            f" | local={result['local_prices_used']}"
            f" | external={result['external_prices_used']}"
            f" | deferred={result['external_deferred']}"
        )

    finally:
        db.close()


async def main():
    print(
        "MemeSniper candidate outcome worker started"
    )

    while True:
        try:
            await run_outcome_scan()

        except Exception as error:
            print(
                "OUTCOME WORKER ERROR:",
                repr(error),
            )

        print(
            "Outcome worker sleeping"
            f" {OUTCOME_SCAN_INTERVAL_SECONDS}"
            " seconds..."
        )

        await asyncio.sleep(
            OUTCOME_SCAN_INTERVAL_SECONDS
        )


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    asyncio.run(
        main()
    )
