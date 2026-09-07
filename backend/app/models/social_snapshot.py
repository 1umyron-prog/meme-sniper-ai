from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.database import Base


class SocialSnapshot(Base):
    __tablename__ = "social_snapshots"

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        index=True,
    )

    token_address: Mapped[str] = mapped_column(
        String(128),
        index=True,
    )

    captured_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=datetime.utcnow,
        index=True,
    )

    # ==========================================
    # MENTION COUNTS
    # ==========================================

    web_mentions: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    x_mentions: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    reddit_mentions: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    telegram_mentions: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    total_mentions: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    # ==========================================
    # SOURCE DIVERSITY
    # ==========================================

    source_count: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    # ==========================================
    # ENGAGEMENT
    # ==========================================

    engagement_count: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    # ==========================================
    # SOURCE AVAILABILITY
    # ==========================================

    web_available: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
    )

    x_available: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
    )

    reddit_available: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
    )

    telegram_available: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
    )

    # ==========================================
    # OPTIONAL RAW SCORE
    # ==========================================

    social_activity_score: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )