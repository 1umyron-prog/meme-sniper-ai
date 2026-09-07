import asyncio

from backend.app.db.database import SessionLocal
from backend.app.main import watchlist
from backend.app.services.candidate_signal_service import (
    record_candidate_signal,
)


# ==========================================================
# SETTINGS
# ==========================================================

SIGNAL_SCAN_INTERVAL_SECONDS = 300

# Backtesting threshold.
# We intentionally use 50 while gathering historical data.
MIN_OPPORTUNITY_SCORE = 50.0

MIN_LIQUIDITY = 5000
MIN_MOMENTUM = 20
MAX_RUG_RISK = 25

MAX_CANDIDATES = 25


# ==========================================================
# ONE SIGNAL SCAN
# ==========================================================


async def run_signal_scan():
    """
    Run one MemeSniper candidate-signal collection cycle.

    This does NOT execute trades.

    It records qualifying candidates so we can later
    measure their 15m, 1h, 6h and 24h outcomes.
    """

    db = SessionLocal()

    checked = 0
    recorded = 0
    suppressed = 0
    errors = 0

    try:
        result = watchlist(
            max_risk=
                MAX_RUG_RISK,

            min_liquidity=
                MIN_LIQUIDITY,

            min_momentum=
                MIN_MOMENTUM,

            min_popularity=
                0,

            min_attention=
                0,

            min_opportunity=
                MIN_OPPORTUNITY_SCORE,

            max_data_age_minutes=
                5,

            include_stale=
                False,

            limit=
                MAX_CANDIDATES,

            db=
                db,
        )

        candidates = (
            result.get(
                "watchlist"
            )
            or []
        )

        for candidate in candidates:
            checked += 1

            try:
                signal = (
                    record_candidate_signal(
                        db,
                        candidate,
                        min_opportunity_score=
                            MIN_OPPORTUNITY_SCORE,
                        cooldown_minutes=
                            30,
                        min_score_change=
                            5.0,
                    )
                )

                if signal is None:
                    suppressed += 1
                    continue

                recorded += 1

                print(
                    "SIGNAL RECORDED"
                    f" | id={signal.id}"
                    f" | symbol={signal.symbol}"
                    f" | score={signal.opportunity_score}"
                    f" | price={signal.entry_price_usd}"
                    f" | quality={signal.entry_quality}"
                    f" | confidence={signal.data_confidence}"
                )

            except Exception as error:
                errors += 1

                print(
                    "SIGNAL ERROR"
                    f" | symbol={candidate.get('symbol')}"
                    f" | address={candidate.get('token_address')}"
                    f" | error={repr(error)}"
                )

        print(
            "SIGNAL SCAN COMPLETE"
            f" | checked={checked}"
            f" | recorded={recorded}"
            f" | suppressed={suppressed}"
            f" | errors={errors}"
        )

    finally:
        db.close()


# ==========================================================
# CONTINUOUS WORKER
# ==========================================================


async def main():
    print(
        "MemeSniper candidate signal worker started"
    )

    while True:
        try:
            await run_signal_scan()

        except Exception as error:
            print(
                "SIGNAL WORKER ERROR:",
                repr(error),
            )

        print(
            "Signal worker sleeping"
            f" {SIGNAL_SCAN_INTERVAL_SECONDS}"
            " seconds..."
        )

        await asyncio.sleep(
            SIGNAL_SCAN_INTERVAL_SECONDS
        )


if __name__ == "__main__":
    asyncio.run(
        main()
    )