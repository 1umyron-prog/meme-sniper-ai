from datetime import datetime

from sqlalchemy import DateTime, Float, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.database import Base


class CandidateSignal(Base):
    __tablename__ = "candidate_signals"

    # ==================================================
    # PRIMARY KEY
    # ==================================================

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        index=True,
    )

    # ==================================================
    # TOKEN / PAIR IDENTITY
    # ==================================================

    token_address: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        index=True,
    )

    pair_address: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        index=True,
    )

    symbol: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    name: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    dex_id: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    # ==================================================
    # SIGNAL TIME / ENTRY PRICE
    # ==================================================

    detected_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        index=True,
    )

    entry_price_usd: Mapped[float] = mapped_column(
        Float,
        nullable=False,
    )

    # ==================================================
    # SAFETY
    # ==================================================

    rug_risk_score: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    safety_score: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    # ==================================================
    # MOMENTUM / ATTENTION / POPULARITY
    # ==================================================

    momentum_score: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    organic_attention_score: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    popularity_score: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    # ==================================================
    # OPPORTUNITY
    # ==================================================

    base_opportunity_score: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    opportunity_penalty: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    opportunity_score: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        index=True,
    )

    opportunity_level: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )

    entry_quality: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )

    data_confidence: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )

    attention_history: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )

    promotion_level: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )

    # ==================================================
    # MARKET CONDITIONS AT SIGNAL TIME
    # ==================================================

    liquidity_usd: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    volume_24h: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    buy_ratio_percent: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    price_change_5m: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    price_change_1h: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    price_change_24h: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    # ==================================================
    # OUTCOME PRICES
    # ==================================================

    price_15m: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    price_1h: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    price_6h: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    price_24h: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    # ==================================================
    # OUTCOME RETURNS
    # ==================================================

    return_15m_percent: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    return_1h_percent: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    return_6h_percent: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    return_24h_percent: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    # ==================================================
    # OUTCOME STATUSES
    # ==================================================

    status_15m: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="PENDING",
        server_default="PENDING",
    )

    status_1h: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="PENDING",
        server_default="PENDING",
    )

    status_6h: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="PENDING",
        server_default="PENDING",
    )

    status_24h: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="PENDING",
        server_default="PENDING",
    )

    # ==================================================
    # CAPTURE TIMES: UTC response receipt; NULL preserves unknown legacy timing.
    # No defaults: creating a signal must never fabricate capture timestamps.
    # ==================================================

    captured_at_15m: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    captured_at_1h: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    captured_at_6h: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    captured_at_24h: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # ==================================================
    # LAST OUTCOME UPDATE
    # ==================================================

    outcome_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime,
        nullable=True,
    )
