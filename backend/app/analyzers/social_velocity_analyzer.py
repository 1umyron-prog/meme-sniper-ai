from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models.social_snapshot import SocialSnapshot


@dataclass
class SocialVelocityAnalysis:
    score: float
    level: str
    history_status: str
    signals: list[str]
    warnings: list[str]
    metrics: dict


def analyze_social_velocity(
    db: Session,
    token_address: str,
) -> SocialVelocityAnalysis:
    """
    Analyze social-attention acceleration for a token.

    Compares the latest social snapshot against historical
    snapshots approximately:

    - 15 minutes ago
    - 1 hour ago
    - 6 hours ago

    This measures change/acceleration, not just raw popularity.
    """

    snapshots = db.scalars(
        select(SocialSnapshot)
        .where(
            SocialSnapshot.token_address
            == token_address
        )
        .order_by(
            SocialSnapshot.captured_at.desc()
        )
        .limit(500)
    ).all()

    if not snapshots:
        return SocialVelocityAnalysis(
            score=0,
            level="UNKNOWN",
            history_status="NO_DATA",
            signals=[],
            warnings=[
                "No social history available"
            ],
            metrics={
                "snapshot_count": 0,
            },
        )

    latest = snapshots[0]

    signals = []
    warnings = []

    score = 0.0

    # ==================================================
    # CURRENT ACTIVITY
    # ==================================================

    current_mentions = latest.total_mentions
    current_sources = latest.source_count or 0
    current_engagement = latest.engagement_count
    current_activity_score = (
        latest.social_activity_score
    )

    if current_mentions is not None:

        if current_mentions >= 250:
            score += 20
            signals.append(
                "Very high current social mention volume"
            )

        elif current_mentions >= 100:
            score += 15
            signals.append(
                "High current social mention volume"
            )

        elif current_mentions >= 50:
            score += 10
            signals.append(
                "Healthy current social mention volume"
            )

        elif current_mentions >= 10:
            score += 5
            signals.append(
                "Developing current social activity"
            )

    if current_sources >= 4:
        score += 12
        signals.append(
            "Attention spread across many sources"
        )

    elif current_sources >= 3:
        score += 9
        signals.append(
            "Good source diversity"
        )

    elif current_sources >= 2:
        score += 5
        signals.append(
            "Multiple social sources active"
        )

    elif current_sources == 1:
        warnings.append(
            "Social activity concentrated in one source"
        )

    # ==================================================
    # FIND HISTORICAL COMPARISON SNAPSHOTS
    # ==================================================

    comparison_15m = _find_snapshot_near(
        snapshots,
        latest.captured_at
        - timedelta(minutes=15),
        tolerance_minutes=7,
    )

    comparison_1h = _find_snapshot_near(
        snapshots,
        latest.captured_at
        - timedelta(hours=1),
        tolerance_minutes=20,
    )

    comparison_6h = _find_snapshot_near(
        snapshots,
        latest.captured_at
        - timedelta(hours=6),
        tolerance_minutes=60,
    )

    comparison_windows = {
        "15m": None,
        "1h": None,
        "6h": None,
    }

    # ==================================================
    # 15 MINUTE VELOCITY
    # ==================================================

    if comparison_15m is not None:
        metrics_15m = _compare_snapshots(
            latest,
            comparison_15m,
        )

        comparison_windows["15m"] = (
            metrics_15m
        )

        mention_change = (
            metrics_15m[
                "mention_change_percent"
            ]
        )

        engagement_change = (
            metrics_15m[
                "engagement_change_percent"
            ]
        )

        if mention_change is not None:

            if mention_change >= 200:
                score += 18
                signals.append(
                    "Explosive social mention growth vs 15m"
                )

            elif mention_change >= 100:
                score += 14
                signals.append(
                    "Very strong social mention growth vs 15m"
                )

            elif mention_change >= 50:
                score += 10
                signals.append(
                    "Strong social mention growth vs 15m"
                )

            elif mention_change >= 20:
                score += 6
                signals.append(
                    "Social mentions rising vs 15m"
                )

            elif mention_change <= -60:
                score -= 10
                warnings.append(
                    "Social mentions collapsing vs 15m"
                )

            elif mention_change <= -30:
                score -= 6
                warnings.append(
                    "Social mentions falling sharply vs 15m"
                )

        if engagement_change is not None:

            if engagement_change >= 100:
                score += 6
                signals.append(
                    "Engagement accelerating strongly vs 15m"
                )

            elif engagement_change >= 40:
                score += 3
                signals.append(
                    "Engagement increasing vs 15m"
                )

    # ==================================================
    # 1 HOUR VELOCITY
    # ==================================================

    if comparison_1h is not None:
        metrics_1h = _compare_snapshots(
            latest,
            comparison_1h,
        )

        comparison_windows["1h"] = (
            metrics_1h
        )

        mention_change = (
            metrics_1h[
                "mention_change_percent"
            ]
        )

        if mention_change is not None:

            if mention_change >= 300:
                score += 16
                signals.append(
                    "Exceptional social growth vs 1h"
                )

            elif mention_change >= 150:
                score += 12
                signals.append(
                    "Very strong social growth vs 1h"
                )

            elif mention_change >= 75:
                score += 8
                signals.append(
                    "Strong social growth vs 1h"
                )

            elif mention_change >= 30:
                score += 5
                signals.append(
                    "Social activity expanding vs 1h"
                )

            elif mention_change <= -70:
                score -= 9
                warnings.append(
                    "Social activity collapsed vs 1h"
                )

            elif mention_change <= -40:
                score -= 5
                warnings.append(
                    "Social activity weakening vs 1h"
                )

    # ==================================================
    # 6 HOUR VELOCITY
    # ==================================================

    if comparison_6h is not None:
        metrics_6h = _compare_snapshots(
            latest,
            comparison_6h,
        )

        comparison_windows["6h"] = (
            metrics_6h
        )

        mention_change = (
            metrics_6h[
                "mention_change_percent"
            ]
        )

        if mention_change is not None:

            if mention_change >= 500:
                score += 10
                signals.append(
                    "Massive social expansion vs 6h"
                )

            elif mention_change >= 200:
                score += 7
                signals.append(
                    "Strong sustained social growth vs 6h"
                )

            elif mention_change >= 75:
                score += 4
                signals.append(
                    "Social reach expanding vs 6h"
                )

    # ==================================================
    # SOURCE DIVERSITY GROWTH
    # ==================================================

    reference_snapshot = (
        comparison_1h
        or comparison_15m
        or comparison_6h
    )

    if reference_snapshot is not None:
        old_sources = (
            reference_snapshot.source_count
            or 0
        )

        source_growth = (
            current_sources
            - old_sources
        )

        if source_growth >= 2:
            score += 6
            signals.append(
                "Attention spreading to new sources"
            )

        elif source_growth == 1:
            score += 3
            signals.append(
                "New social source becoming active"
            )

    # ==================================================
    # SOURCE AVAILABILITY
    # ==================================================

    available_sources = sum([
        1 if latest.web_available else 0,
        1 if latest.x_available else 0,
        1 if latest.reddit_available else 0,
        1 if latest.telegram_available else 0,
    ])

    if available_sources == 0:
        warnings.append(
            "No social data sources currently available"
        )

    elif available_sources == 1:
        warnings.append(
            "Social analysis has limited source coverage"
        )

    # ==================================================
    # HISTORY STATUS
    # ==================================================

    available_windows = sum([
        comparison_15m is not None,
        comparison_1h is not None,
        comparison_6h is not None,
    ])

    if available_windows == 3:
        history_status = "FULL"

    elif available_windows == 2:
        history_status = "PARTIAL"

    elif available_windows == 1:
        history_status = "EARLY"

    else:
        history_status = "BUILDING"

    # ==================================================
    # FINAL SCORE
    # ==================================================

    score = round(
        max(
            0,
            min(
                100,
                score,
            ),
        ),
        2,
    )

    if score >= 75:
        level = "SURGING"

    elif score >= 55:
        level = "STRONG"

    elif score >= 35:
        level = "BUILDING"

    elif score >= 20:
        level = "EARLY"

    else:
        level = "QUIET"

    return SocialVelocityAnalysis(
        score=score,
        level=level,
        history_status=history_status,
        signals=_dedupe(
            signals
        ),
        warnings=_dedupe(
            warnings
        ),
        metrics={
            "snapshot_count":
                len(snapshots),

            "latest_snapshot":
                latest.captured_at,

            "total_mentions":
                current_mentions,

            "source_count":
                current_sources,

            "engagement_count":
                current_engagement,

            "social_activity_score":
                current_activity_score,

            "available_sources":
                available_sources,

            "comparison_windows":
                comparison_windows,
        },
    )


def _find_snapshot_near(
    snapshots: list[SocialSnapshot],
    target_time: datetime,
    *,
    tolerance_minutes: int,
) -> SocialSnapshot | None:
    """
    Find the historical snapshot closest to target_time,
    as long as it falls inside the allowed tolerance.
    """

    if len(snapshots) < 2:
        return None

    best_snapshot = None
    best_difference = None

    tolerance_seconds = (
        tolerance_minutes
        * 60
    )

    for snapshot in snapshots[1:]:
        difference = abs(
            (
                snapshot.captured_at
                - target_time
            ).total_seconds()
        )

        if difference > tolerance_seconds:
            continue

        if (
            best_difference is None
            or difference < best_difference
        ):
            best_snapshot = snapshot
            best_difference = difference

    return best_snapshot


def _compare_snapshots(
    current: SocialSnapshot,
    previous: SocialSnapshot,
) -> dict:
    """
    Compare two social snapshots.
    """

    return {
        "previous_snapshot":
            previous.captured_at,

        "mention_change_percent":
            _percent_change(
                previous.total_mentions,
                current.total_mentions,
            ),

        "engagement_change_percent":
            _percent_change(
                previous.engagement_count,
                current.engagement_count,
            ),

        "source_count_change":
            (
                (current.source_count or 0)
                - (previous.source_count or 0)
            ),
    }


def _percent_change(
    previous,
    current,
) -> float | None:
    """
    Calculate percentage change safely.

    Avoid pretending a transition from 0 to a positive
    value has a mathematically meaningful percentage.
    """

    if (
        previous is None
        or current is None
    ):
        return None

    try:
        previous = float(previous)
        current = float(current)

    except (
        TypeError,
        ValueError,
    ):
        return None

    if previous == 0:
        if current == 0:
            return 0.0

        return None

    return round(
        (
            (current - previous)
            / abs(previous)
        )
        * 100,
        2,
    )


def _dedupe(
    values: list[str],
) -> list[str]:
    return list(
        dict.fromkeys(values)
    )