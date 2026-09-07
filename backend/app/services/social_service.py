from datetime import datetime

from sqlalchemy.orm import Session

from backend.app.models.social_snapshot import SocialSnapshot


def save_social_snapshot(
    db: Session,
    *,
    token_address: str,
    web_mentions: int | None = None,
    x_mentions: int | None = None,
    reddit_mentions: int | None = None,
    telegram_mentions: int | None = None,
    engagement_count: int | None = None,
    web_available: bool = False,
    x_available: bool = False,
    reddit_available: bool = False,
    telegram_available: bool = False,
) -> SocialSnapshot:
    """
    Save one social-attention measurement for a token.

    Important:
    None means the source was unavailable or not measured.

    Zero means the source was successfully checked and
    genuinely returned zero mentions.
    """

    source_values = [
        (
            web_mentions,
            web_available,
        ),
        (
            x_mentions,
            x_available,
        ),
        (
            reddit_mentions,
            reddit_available,
        ),
        (
            telegram_mentions,
            telegram_available,
        ),
    ]

    # ==================================================
    # TOTAL MENTIONS
    # ==================================================

    measured_mentions = [
        value
        for value, available
        in source_values
        if (
            available
            and value is not None
        )
    ]

    if measured_mentions:
        total_mentions = sum(
            measured_mentions
        )
    else:
        total_mentions = None

    # ==================================================
    # SOURCE COUNT
    # ==================================================
    #
    # This counts sources that were successfully measured
    # AND actually contained at least one mention.
    # ==================================================

    source_count = sum(
        1
        for value, available
        in source_values
        if (
            available
            and value is not None
            and value > 0
        )
    )

    # ==================================================
    # BASIC ACTIVITY SCORE
    # ==================================================
    #
    # This is intentionally simple.
    #
    # The real SOCIAL VELOCITY score will later compare
    # snapshots over time.
    # ==================================================

    social_activity_score = (
        _calculate_activity_score(
            total_mentions=
                total_mentions,

            source_count=
                source_count,

            engagement_count=
                engagement_count,
        )
    )

    # ==================================================
    # SNAPSHOT
    # ==================================================

    snapshot = SocialSnapshot(
        token_address=
            token_address,

        captured_at=
            datetime.utcnow(),

        web_mentions=
            _safe_int(
                web_mentions
            ),

        x_mentions=
            _safe_int(
                x_mentions
            ),

        reddit_mentions=
            _safe_int(
                reddit_mentions
            ),

        telegram_mentions=
            _safe_int(
                telegram_mentions
            ),

        total_mentions=
            total_mentions,

        source_count=
            source_count,

        engagement_count=
            _safe_int(
                engagement_count
            ),

        web_available=
            web_available,

        x_available=
            x_available,

        reddit_available=
            reddit_available,

        telegram_available=
            telegram_available,

        social_activity_score=
            social_activity_score,
    )

    db.add(
        snapshot
    )

    db.commit()

    db.refresh(
        snapshot
    )

    return snapshot


def _calculate_activity_score(
    *,
    total_mentions: int | None,
    source_count: int,
    engagement_count: int | None,
) -> float | None:
    """
    Basic 0-100 snapshot activity score.

    This measures CURRENT activity only.

    It does NOT measure acceleration yet.
    """

    if total_mentions is None:
        return None

    score = 0.0

    # ==================================================
    # MENTION VOLUME
    # ==================================================

    if total_mentions >= 500:
        score += 50

    elif total_mentions >= 250:
        score += 42

    elif total_mentions >= 100:
        score += 34

    elif total_mentions >= 50:
        score += 26

    elif total_mentions >= 20:
        score += 18

    elif total_mentions >= 5:
        score += 10

    elif total_mentions > 0:
        score += 5

    # ==================================================
    # SOURCE DIVERSITY
    # ==================================================

    if source_count >= 4:
        score += 25

    elif source_count == 3:
        score += 20

    elif source_count == 2:
        score += 12

    elif source_count == 1:
        score += 5

    # ==================================================
    # ENGAGEMENT
    # ==================================================

    engagement = (
        engagement_count
        or 0
    )

    if engagement >= 5000:
        score += 25

    elif engagement >= 2000:
        score += 20

    elif engagement >= 500:
        score += 15

    elif engagement >= 100:
        score += 10

    elif engagement > 0:
        score += 5

    return round(
        min(
            100.0,
            score,
        ),
        2,
    )


def _safe_int(
    value,
) -> int | None:
    if value is None:
        return None

    try:
        return max(
            0,
            int(value),
        )

    except (
        TypeError,
        ValueError,
    ):
        return None
