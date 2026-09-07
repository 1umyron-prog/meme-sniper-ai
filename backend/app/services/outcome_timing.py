"""UTC observation-time rules shared by capture and reporting.

Naive datetimes in PostgreSQL represent UTC. Captures measure local HTTP
response receipt, not an exchange timestamp supplied by DexScreener.
"""
from datetime import UTC, datetime, timedelta
from math import isfinite

CAPTURE_GRACE_MINUTES = 15
CAPTURE_GRACE = timedelta(minutes=CAPTURE_GRACE_MINUTES)
ACTIVE_STATUSES = ('PENDING', 'STALE', 'NO_PAIR')
KNOWN_STATUSES = ('COMPLETED', 'PENDING', 'MISSED', 'STALE', 'NO_PAIR', 'INVALID_ENTRY', 'UNKNOWN')
HORIZONS = tuple(
    dict(name=name, delay=delay, price_field=f'price_{name}',
         return_field=f'return_{name}_percent', status_field=f'status_{name}',
         captured_field=f'captured_at_{name}')
    for name, delay in [('15m', timedelta(minutes=15)), ('1h', timedelta(hours=1)),
                        ('6h', timedelta(hours=6)), ('24h', timedelta(hours=24))]
)


def utcnow():
    return datetime.now(UTC).replace(tzinfo=None)


def utc_naive(value):
    return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value


def finite_float(value):
    try:
        result = float(value)
        return result if isfinite(result) else None
    except (TypeError, ValueError, OverflowError):
        return None


def positive_float(value):
    result = finite_float(value)
    return result if result is not None and result > 0 else None


def window(signal, horizon):
    target = utc_naive(signal.detected_at) + horizon['delay']
    return target, target + CAPTURE_GRACE


def timing_category(signal, horizon, now):
    captured = getattr(signal, horizon['captured_field'], None)
    if captured is None:
        return 'LEGACY_UNVERIFIED_TIMING'
    target, end = window(signal, horizon)
    captured = utc_naive(captured)
    return 'VERIFIED_TIMING' if target <= captured <= min(end, utc_naive(now)) else 'INVALID_TIMING'
