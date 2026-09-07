import asyncio

from sqlalchemy import select

from backend.app.db.database import SessionLocal
from backend.app.models.pair import Pair
from backend.app.models.token import Token
from backend.app.services.social_collector import (
    collect_social_activity,
)
from backend.app.services.social_service import (
    save_social_snapshot,
)


SOCIAL_SCAN_INTERVAL_SECONDS = 300

MAX_SOCIAL_TOKENS = 40

MAX_RUG_RISK = 25

MIN_LIQUIDITY = 5000


async def run_social_scan():
    """
    Collect social activity for promising low-risk tokens.

    The worker intentionally scans fewer tokens than the
    market scanner because external social APIs generally
    have tighter rate limits and/or usage costs.
    """

    db = SessionLocal()

    snapshots_saved = 0
    unavailable = 0
    errors = 0

    try:
        tokens = db.scalars(
            select(Token)
            .join(
                Pair,
                Pair.token_address
                == Token.address,
            )
            .where(
                Token.rug_score.is_not(None)
            )
            .where(
                Token.rug_score
                <= MAX_RUG_RISK
            )
            .where(
                Pair.liquidity_usd
                >= MIN_LIQUIDITY
            )
            .where(
                Pair.last_refreshed_at.is_not(
                    None
                )
            )
            .order_by(
                Pair.volume_24h.desc()
            )
            .limit(
                MAX_SOCIAL_TOKENS
            )
        ).all()

        # Prevent duplicate Token rows caused by
        # multiple qualifying pairs.
        unique_tokens = {}

        for token in tokens:
            unique_tokens[
                token.address
            ] = token

        for token in unique_tokens.values():
            try:
                collection = (
                    await collect_social_activity(
                        token_address=
                            token.address,

                        symbol=
                            token.symbol,

                        name=
                            token.name,
                    )
                )

                any_source_available = any([
                    collection.web_available,
                    collection.x_available,
                    collection.reddit_available,
                    collection.telegram_available,
                ])

                # Do not create meaningless snapshots
                # until at least one real source has
                # actually been measured.
                if not any_source_available:
                    unavailable += 1
                    continue

                save_social_snapshot(
                    db,

                    token_address=
                        token.address,

                    web_mentions=
                        collection.web_mentions,

                    x_mentions=
                        collection.x_mentions,

                    reddit_mentions=
                        collection.reddit_mentions,

                    telegram_mentions=
                        collection.telegram_mentions,

                    engagement_count=
                        collection.engagement_count,

                    web_available=
                        collection.web_available,

                    x_available=
                        collection.x_available,

                    reddit_available=
                        collection.reddit_available,

                    telegram_available=
                        collection.telegram_available,
                )

                snapshots_saved += 1

            except Exception as error:
                errors += 1

                print(
                    "SOCIAL ERROR:",
                    token.symbol,
                    token.address,
                    str(error),
                )

        print(
            "SOCIAL SCAN COMPLETE"
            f" | candidates={len(unique_tokens)}"
            f" | snapshots={snapshots_saved}"
            f" | unavailable={unavailable}"
            f" | errors={errors}"
        )

    finally:
        db.close()


async def main():
    print(
        "MemeSniper social worker started"
    )

    while True:
        try:
            await run_social_scan()

        except Exception as error:
            print(
                "SOCIAL WORKER ERROR:",
                str(error),
            )

        print(
            "Social worker sleeping"
            f" {SOCIAL_SCAN_INTERVAL_SECONDS}"
            " seconds..."
        )

        await asyncio.sleep(
            SOCIAL_SCAN_INTERVAL_SECONDS
        )

if __name__ == "__main__":
    asyncio.run(
        main()
    )