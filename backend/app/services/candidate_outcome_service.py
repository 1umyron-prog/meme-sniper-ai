"""Capture exact-pair outcomes only from observations inside each horizon window."""
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging

import httpx
from sqlalchemy import and_, case, or_, select
from sqlalchemy.orm import Session

from backend.app.models.candidate_signal import CandidateSignal
from backend.app.models.pair import Pair
from backend.app.services.outcome_timing import (
    ACTIVE_STATUSES, CAPTURE_GRACE, CAPTURE_GRACE_MINUTES, HORIZONS,
    finite_float, positive_float, utc_naive, utcnow, window,
)

MAX_MARKET_DATA_AGE_MINUTES = 10
DEXSCREENER_TIMEOUT_SECONDS = 8.0
MAX_EXTERNAL_LOOKUPS_PER_RUN = 100
DEXSCREENER_PAIR_URL = 'https://api.dexscreener.com/latest/dex/pairs/solana/{pair_address}'
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Observation:
    price: float
    captured_at: datetime
    request_started_at: datetime
    source: str


def _time_qualified(observation, target, end, now):
    # Conservatively reject a request begun before the target, even if received later.
    return (observation is not None and positive_float(observation.price) is not None
            and target <= observation.request_started_at <= observation.captured_at
            <= min(end, now))


def _get_fresh_local_price(db, signal, now):
    if not signal.pair_address:
        return None
    pair = db.scalar(select(Pair).where(Pair.pair_address == signal.pair_address).limit(1))
    if pair is None or pair.token_address != signal.token_address:
        return None
    # Old cached rows have no receipt provenance and must be refreshed first.
    observed = pair.price_observed_at
    started = pair.price_request_started_at
    refreshed = pair.last_refreshed_at
    price = positive_float(pair.price_usd)
    if observed is None or started is None or refreshed is None or price is None:
        return None
    observed, started, refreshed = map(utc_naive, (observed, started, refreshed))
    if refreshed != observed or not started <= observed <= now:
        return None
    if now - observed > timedelta(minutes=MAX_MARKET_DATA_AGE_MINUTES):
        return None
    return Observation(price, observed, started, 'LOCAL')


def _fetch_exact_pair_price(client, signal, *, clock=utcnow):
    """Log start/receipt of every attempted lookup, including failures.

    HTTP response receipt is the usable observation time; upstream quote age is
    unknown. Never label a request-start timestamp as the captured price time.
    """
    if not signal.pair_address:
        return None, 'NO_PAIR'
    started = clock()
    finished = started
    status = 'STALE'
    try:
        response = client.get(DEXSCREENER_PAIR_URL.format(pair_address=signal.pair_address))
        finished = clock()
        if response.status_code == 404:
            status = 'NO_PAIR'
            return None, status
        if response.status_code != 200:
            return None, status
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get('pairs'), (list, type(None))):
            return None, status
        for pair in payload.get('pairs') or []:
            if not isinstance(pair, dict):
                continue
            if pair.get('chainId') != 'solana' or pair.get('pairAddress') != signal.pair_address:
                continue
            base = pair.get('baseToken')
            if not isinstance(base, dict) or base.get('address') != signal.token_address:
                status = 'NO_PAIR'
                return None, status
            price = positive_float(pair.get('priceUsd'))
            if price is None:
                return None, status
            status = 'LIVE'
            return Observation(price, finished, started, 'EXTERNAL'), status
        status = 'NO_PAIR'
        return None, status
    except (httpx.RequestError, ValueError):
        finished = clock()
        return None, status
    finally:
        logger.info('OUTCOME REQUEST signal=%s pair=%s started_at=%s received_at=%s status=%s',
                    signal.id, signal.pair_address, started.isoformat(), finished.isoformat(), status)


def _update_signal(db, signal, client, result, *, clock=utcnow):
    """Apply each horizon independently; preserve all existing outcome values."""
    changed = False
    entry = positive_float(signal.entry_price_usd)
    for horizon in HORIZONS:
        status_field = horizon['status_field']
        status = getattr(signal, status_field)
        # No normalization or backfill of historical prices, returns or timestamps.
        if (status not in ACTIVE_STATUSES
                or getattr(signal, horizon['return_field']) is not None
                or getattr(signal, horizon['price_field']) is not None):
            continue
        now = clock()
        target, end = window(signal, horizon)
        if now < target:
            new_status = 'PENDING'
        elif entry is None:
            new_status = 'INVALID_ENTRY'
        else:
            observation = _get_fresh_local_price(db, signal, now)
            market_status = 'STALE'
            if not _time_qualified(observation, target, end, now):
                observation = None
                # Refresh the clock before requesting; earlier horizons/SQL may take time.
                now = clock()
                if now <= end:
                    if result['external_lookups'] < MAX_EXTERNAL_LOOKUPS_PER_RUN:
                        result['external_lookups'] += 1
                        observation, market_status = _fetch_exact_pair_price(client, signal, clock=clock)
                    else:
                        result['external_deferred'] += 1
            now = clock()
            if _time_qualified(observation, target, end, now):
                return_value = finite_float((observation.price / entry - 1) * 100)
                if return_value is not None:
                    setattr(signal, horizon['price_field'], observation.price)
                    setattr(signal, horizon['return_field'], round(return_value, 2))
                    setattr(signal, horizon['captured_field'], observation.captured_at)
                    new_status = 'COMPLETED'
                    result['outcomes_written'] += 1
                    result[observation.source.lower() + '_prices_used'] += 1
                else:
                    new_status = 'INVALID_ENTRY'
            elif now > end:
                new_status = 'MISSED'
            else:
                new_status = 'NO_PAIR' if market_status == 'NO_PAIR' else 'STALE'
        if status != new_status:
            setattr(signal, status_field, new_status)
            changed = True
            counter = {'MISSED': 'missed', 'STALE': 'stale_skipped', 'NO_PAIR': 'no_pair',
                       'INVALID_ENTRY': 'invalid_entry_price'}.get(new_status)
            if counter:
                result[counter] += 1
    if changed:
        signal.outcome_updated_at = clock()
    return changed


def update_candidate_outcomes(db: Session, *, limit: int = 500, clock=utcnow) -> dict:
    result = dict.fromkeys(('checked', 'updated_signals', 'outcomes_written', 'stale_skipped',
                           'no_pair', 'invalid_entry_price', 'missed', 'local_prices_used',
                           'external_prices_used', 'external_lookups', 'external_deferred'), 0)
    now = clock()
    due_conditions, open_conditions = [], []
    for h in HORIZONS:
        due = and_(getattr(CandidateSignal, h['status_field']).in_(ACTIVE_STATUSES),
                   getattr(CandidateSignal, h['price_field']).is_(None),
                   getattr(CandidateSignal, h['return_field']).is_(None),
                   CandidateSignal.detected_at <= now - h['delay'])
        due_conditions.append(due)
        open_conditions.append(and_(due, CandidateSignal.detected_at >= now - h['delay'] - CAPTURE_GRACE))
    # Future checkpoints cannot starve currently due captures. Open windows go first.
    ids = list(db.scalars(select(CandidateSignal.id).where(or_(*due_conditions))
               .order_by(case((or_(*open_conditions), 0), else_=1),
                         CandidateSignal.detected_at, CandidateSignal.id).limit(limit)))
    db.rollback()  # End the selection transaction before taking per-signal locks.
    with httpx.Client(timeout=DEXSCREENER_TIMEOUT_SECONDS,
                      headers={'Accept': 'application/json', 'User-Agent': 'MemeSniperAI/0.1'}) as client:
        for signal_id in ids:
            # A concurrent worker cannot overwrite a capture. All horizon fields commit together.
            with db.begin():
                signal = db.scalar(select(CandidateSignal).where(CandidateSignal.id == signal_id)
                                   .with_for_update(skip_locked=True))
                if signal is None:
                    continue
                result['checked'] += 1
                if _update_signal(db, signal, client, result, clock=clock):
                    result['updated_signals'] += 1
    return result
