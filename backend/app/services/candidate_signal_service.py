from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models.candidate_signal import CandidateSignal


DEFAULT_MIN_OPPORTUNITY_SCORE = 50.0
DEFAULT_COOLDOWN_MINUTES = 30


def record_candidate_signal(
    db: Session,
    candidate: dict,
    *,
    min_opportunity_score: float = DEFAULT_MIN_OPPORTUNITY_SCORE,
    cooldown_minutes: int = DEFAULT_COOLDOWN_MINUTES,
    min_score_change: float = 5.0,
) -> CandidateSignal | None:
    """
    Record a MemeSniper candidate for later outcome analysis.

    IMPORTANT BACKTEST RULE:

    A token may only generate ONE backtest signal during
    the cooldown period.

    Score changes, opportunity-level changes, and
    entry-quality changes do NOT bypass the cooldown.

    This prevents one volatile token from being counted
    as several independent statistical samples.

    The min_score_change argument remains in the function
    signature for compatibility with the existing worker,
    but it is intentionally no longer used to bypass the
    cooldown.
    """

    # Kept only for backward compatibility.
    _ = min_score_change

    # ==================================================
    # REQUIRED IDENTITY
    # ==================================================

    token_address = candidate.get(
        "token_address"
    )

    if not token_address:
        return None

    # ==================================================
    # LIVE DATA ONLY
    # ==================================================

    market_data_status = (
        candidate.get(
            "market_data_status"
        )
        or ""
    ).upper()

    if market_data_status != "LIVE":
        return None

    # ==================================================
    # OPPORTUNITY THRESHOLD
    # ==================================================

    opportunity_score = _float(
        candidate.get(
            "opportunity_score"
        )
    )

    if opportunity_score is None:
        return None

    if (
        opportunity_score
        < min_opportunity_score
    ):
        return None

    # ==================================================
    # ENTRY PRICE
    # ==================================================

    entry_price = _float(
        candidate.get(
            "price_usd"
        )
    )

    if entry_price is None:
        entry_price = _float(
            candidate.get(
                "entry_price_usd"
            )
        )

    if (
        entry_price is None
        or entry_price <= 0
    ):
        return None

    # ==================================================
    # HARD BACKTEST COOLDOWN
    # ==================================================

    now = _utcnow_naive()

    effective_cooldown = max(
        1,
        cooldown_minutes,
    )

    cooldown_cutoff = (
        now
        - timedelta(
            minutes=effective_cooldown
        )
    )

    latest_signal = db.scalar(
        select(CandidateSignal)
        .where(
            CandidateSignal.token_address
            == token_address
        )
        .order_by(
            CandidateSignal.detected_at.desc()
        )
        .limit(1)
    )

    if (
        latest_signal is not None
        and latest_signal.detected_at
        >= cooldown_cutoff
    ):
        # HARD SUPPRESSION.
        #
        # Even if the opportunity score changes sharply,
        # this remains the same statistical observation
        # window.
        return None

    # ==================================================
    # CREATE NEW SIGNAL
    # ==================================================

    signal = CandidateSignal(
        # ----------------------------------------------
        # IDENTITY
        # ----------------------------------------------

        token_address=
            token_address,

        pair_address=
            candidate.get(
                "pair_address"
            ),

        symbol=
            candidate.get(
                "symbol"
            ),

        name=
            candidate.get(
                "name"
            ),

        dex_id=
            candidate.get(
                "dex"
            ),

        detected_at=
            now,

        # ----------------------------------------------
        # ENTRY
        # ----------------------------------------------

        entry_price_usd=
            entry_price,

        # ----------------------------------------------
        # SAFETY
        # ----------------------------------------------

        rug_risk_score=
            _float(
                candidate.get(
                    "rug_risk_score"
                )
            ),

        safety_score=
            _float(
                candidate.get(
                    "safety_score"
                )
            ),

        # ----------------------------------------------
        # MOMENTUM / ATTENTION
        # ----------------------------------------------

        momentum_score=
            _float(
                candidate.get(
                    "momentum_score"
                )
            ),

        organic_attention_score=
            _float(
                candidate.get(
                    "organic_attention_score"
                )
            ),

        popularity_score=
            _float(
                candidate.get(
                    "popularity_score"
                )
            ),

        # ----------------------------------------------
        # OPPORTUNITY
        # ----------------------------------------------

        base_opportunity_score=
            _float(
                candidate.get(
                    "base_opportunity_score"
                )
            ),

        opportunity_penalty=
            _float(
                candidate.get(
                    "opportunity_penalty"
                )
            ),

        opportunity_score=
            opportunity_score,

        opportunity_level=
            candidate.get(
                "opportunity_level"
            ),

        entry_quality=
            candidate.get(
                "entry_quality"
            ),

        data_confidence=
            candidate.get(
                "data_confidence"
            ),

        attention_history=
            candidate.get(
                "attention_history"
            ),

        promotion_level=
            candidate.get(
                "promotion_level"
            ),

        # ----------------------------------------------
        # MARKET CONDITIONS
        # ----------------------------------------------

        liquidity_usd=
            _float(
                candidate.get(
                    "liquidity_usd"
                )
            ),

        volume_24h=
            _float(
                candidate.get(
                    "volume_24h"
                )
            ),

        buy_ratio_percent=
            _float(
                candidate.get(
                    "buy_ratio_percent"
                )
            ),

        price_change_5m=
            _float(
                candidate.get(
                    "price_change_5m"
                )
            ),

        price_change_1h=
            _float(
                candidate.get(
                    "price_change_1h"
                )
            ),

        price_change_24h=
            _float(
                candidate.get(
                    "price_change_24h"
                )
            ),
    )

    db.add(
        signal
    )

    db.commit()

    db.refresh(
        signal
    )

    return signal


def _utcnow_naive() -> datetime:
    """
    Project timestamps currently use PostgreSQL
    TIMESTAMP WITHOUT TIME ZONE.

    Generate UTC correctly and remove tzinfo for
    compatibility with the existing schema.
    """

    return (
        datetime.now(UTC)
        .replace(
            tzinfo=None
        )
    )


def _float(
    value,
) -> float | None:
    if value is None:
        return None

    try:
        return float(
            value
        )

    except (
        TypeError,
        ValueError,
    ):
        return None