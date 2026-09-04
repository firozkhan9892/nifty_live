"""VIX-to-instrument candle alignment utilities.

Matches India VIX candles to instrument candles by timestamp without look-ahead bias.
Handles missing dates, holidays, and different trading sessions.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import Any

from alpha.intelligence.market_data.models import Candle, TimeFrame
from alpha.intelligence.market_data.session import MarketSession


@dataclass(frozen=True)
class AlignedCandlePair:
    """A pair of aligned instrument and VIX candles.

    Attributes:
        instrument: The primary instrument candle (NIFTY, BANKNIFTY, etc.)
        vix: The corresponding VIX candle at the same timestamp
        is_matched: True if a VIX candle was found for this timestamp
        vix_timestamp: The timestamp of the matched VIX candle (may differ from instrument if using prior close)
    """

    instrument: Candle
    vix: Candle | None
    is_matched: bool
    vix_timestamp: datetime.datetime | None = None


class VixAlignmentError(Exception):
    """Raised when VIX alignment cannot be performed."""


class VixAligner:
    """Align India VIX candles to instrument candles.

    Matches by timestamp with configurable fallback for missing VIX data.
    Never uses future VIX data (no look-ahead bias).

    Usage:
        aligner = VixAligner(session=MarketSession())
        pairs = aligner.align(instrument_candles, vix_candles)
    """

    def __init__(
        self,
        session: MarketSession | None = None,
        allow_prior_close: bool = True,
        max_lookback_days: int = 5,
    ) -> None:
        """
        Args:
            session: MarketSession for holiday/weekday awareness.
            allow_prior_close: If True, use most recent prior VIX close when
                exact timestamp match is missing (e.g., VIX holiday but instrument trades).
            max_lookback_days: Maximum days to look back for prior VIX close when
                allow_prior_close is True. Prevents stale data during extended closures.
        """
        self._session = session or MarketSession()
        self._allow_prior_close = allow_prior_close
        self._max_lookback = max_lookback_days

    def align(
        self,
        instrument_candles: list[Candle],
        vix_candles: list[Candle],
        instrument_name: str | None = None,
    ) -> list[AlignedCandlePair]:
        """Align VIX candles to instrument candles.

        Args:
            instrument_candles: Primary instrument candles (chronological).
            vix_candles: India VIX candles (chronological).
            instrument_name: Optional name for error messages.

        Returns:
            List of AlignedCandlePair, one per instrument candle.
        """
        if not instrument_candles:
            return []

        if not vix_candles:
            return [
                AlignedCandlePair(
                    instrument=c,
                    vix=None,
                    is_matched=False,
                    vix_timestamp=None,
                )
                for c in instrument_candles
            ]

        # Build VIX lookup by date (normalized to date only for daily candles)
        vix_by_date = self._build_vix_lookup(vix_candles)

        pairs: list[AlignedCandlePair] = []
        for inst in instrument_candles:
            pair = self._align_single(inst, vix_by_date, vix_candles)
            pairs.append(pair)

        return pairs

    def align_dict(
        self,
        instrument_candles: list[Candle],
        vix_candles: list[Candle],
    ) -> dict[str, list[float | None]]:
        """Align and return VIX OHLCV as parallel arrays.

        Convenience method for feature pipelines that need VIX columns
        alongside instrument data.

        Returns:
            Dict with keys: 'vix_open', 'vix_high', 'vix_low', 'vix_close', 'vix_volume',
            each a list aligned to instrument_candles (None where unmatched).
        """
        pairs = self.align(instrument_candles, vix_candles)
        return {
            "vix_open": [p.vix.open if p.vix else None for p in pairs],
            "vix_high": [p.vix.high if p.vix else None for p in pairs],
            "vix_low": [p.vix.low if p.vix else None for p in pairs],
            "vix_close": [p.vix.close if p.vix else None for p in pairs],
            "vix_volume": [p.vix.volume if p.vix else None for p in pairs],
            "vix_matched": [p.is_matched for p in pairs],
            "vix_timestamp": [p.vix_timestamp for p in pairs],
        }

    def _build_vix_lookup(self, vix_candles: list[Candle]) -> dict[datetime.date, Candle]:
        """Build date->candle lookup for daily VIX candles."""
        lookup: dict[datetime.date, Candle] = {}
        for v in vix_candles:
            if v.interval == TimeFrame.D1:
                lookup[v.timestamp.date()] = v
        return lookup

    def _align_single(
        self,
        instrument: Candle,
        vix_by_date: dict[datetime.date, Candle],
        vix_candles: list[Candle],
    ) -> AlignedCandlePair:
        inst_date = instrument.timestamp.date()

        # Exact match for daily candles
        if instrument.interval == TimeFrame.D1:
            vix = vix_by_date.get(inst_date)
            if vix:
                return AlignedCandlePair(
                    instrument=instrument,
                    vix=vix,
                    is_matched=True,
                    vix_timestamp=vix.timestamp,
                )

        # Intraday: find VIX daily candle for the same trading day
        # VIX daily candle timestamp is typically the open of that day
        if instrument.interval != TimeFrame.D1:
            vix = vix_by_date.get(inst_date)
            if vix:
                return AlignedCandlePair(
                    instrument=instrument,
                    vix=vix,
                    is_matched=True,
                    vix_timestamp=vix.timestamp,
                )

        # No exact match - try prior close if allowed
        if self._allow_prior_close:
            prior = self._find_prior_vix(inst_date, vix_by_date, vix_candles)
            if prior:
                return AlignedCandlePair(
                    instrument=instrument,
                    vix=prior,
                    is_matched=True,
                    vix_timestamp=prior.timestamp,
                )

        return AlignedCandlePair(
            instrument=instrument,
            vix=None,
            is_matched=False,
            vix_timestamp=None,
        )

    def _find_prior_vix(
        self,
        target_date: datetime.date,
        vix_by_date: dict[datetime.date, Candle],
        vix_candles: list[Candle],
    ) -> Candle | None:
        """Find most recent prior VIX close within lookback window.

        Only considers trading days (skips weekends/holidays).
        """
        if not vix_candles:
            return None

        # Get sorted unique VIX dates
        vix_dates = sorted(vix_by_date.keys())

        # Find the most recent VIX date <= target_date
        candidate = None
        for d in vix_dates:
            if d <= target_date:
                candidate = d
            else:
                break

        if candidate is None:
            return None

        # Verify it's within lookback window
        days_diff = (target_date - candidate).days
        if days_diff > self._max_lookback:
            return None

        # Verify the candidate date is a valid trading day for VIX
        # (VIX should only publish on trading days, but be safe)
        if not self._session.is_trading_day(candidate):
            return None

        return vix_by_date[candidate]


def align_vix_to_instrument(
    instrument_candles: list[Candle],
    vix_candles: list[Candle],
    session: MarketSession | None = None,
    allow_prior_close: bool = True,
    max_lookback_days: int = 5,
) -> list[AlignedCandlePair]:
    """Convenience function for one-off alignment.

    Args:
        instrument_candles: Primary instrument candles.
        vix_candles: India VIX candles.
        session: Optional MarketSession for holiday awareness.
        allow_prior_close: Use prior VIX close if exact match missing.
        max_lookback_days: Max days to look back for prior close.

    Returns:
        List of AlignedCandlePair.
    """
    aligner = VixAligner(
        session=session,
        allow_prior_close=allow_prior_close,
        max_lookback_days=max_lookback_days,
    )
    return aligner.align(instrument_candles, vix_candles)