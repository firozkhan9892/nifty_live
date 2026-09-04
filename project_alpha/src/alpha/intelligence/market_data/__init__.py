"""Market data foundation: models, providers, cache, session utils, and orchestration service."""

from alpha.intelligence.market_data.alignment import (
    AlignedCandlePair,
    VixAligner,
    VixAlignmentError,
    align_vix_to_instrument,
)
from alpha.intelligence.market_data.cache import MarketDataCache
from alpha.intelligence.market_data.candle_engine import CandleEngine, bucket_end, bucket_start
from alpha.intelligence.market_data.csv_provider import CsvMarketDataProvider
from alpha.intelligence.market_data.exceptions import (
    InstrumentNotFoundError,
    InvalidMarketDataError,
    MarketDataError,
    ProviderConnectionError,
)
from alpha.intelligence.market_data.models import (
    Candle,
    CandleInterval,
    Instrument,
    InstrumentType,
    MarketDataSnapshot,
    Quote,
    Tick,
    TimeFrame,
)
from alpha.intelligence.market_data.provider import (
    HistoricalCandleRequest,
    MarketDataProvider,
)
from alpha.intelligence.market_data.quality import (
    DataQualityStatus,
    FeedLatency,
    LatencyTracker,
    QualityFlag,
    TickQualityGate,
    TickQualityReport,
)
from alpha.intelligence.market_data.realtime_feed import MarketFeedState, RealtimeFeed
from alpha.intelligence.market_data.service import MarketDataService
from alpha.intelligence.market_data.session import MarketSession

__all__ = [
    "Candle",
    "Tick",
    "Quote",
    "MarketDataSnapshot",
    "Instrument",
    "InstrumentType",
    "TimeFrame",
    "CandleInterval",
    "MarketDataError",
    "ProviderConnectionError",
    "InvalidMarketDataError",
    "InstrumentNotFoundError",
    "MarketDataProvider",
    "HistoricalCandleRequest",
    "CsvMarketDataProvider",
    "MarketDataCache",
    "MarketSession",
    "MarketDataService",
    "CandleEngine",
    "bucket_start",
    "bucket_end",
    "DataQualityStatus",
    "FeedLatency",
    "LatencyTracker",
    "QualityFlag",
    "TickQualityGate",
    "TickQualityReport",
    "MarketFeedState",
    "RealtimeFeed",
    "AlignedCandlePair",
    "VixAligner",
    "VixAlignmentError",
    "align_vix_to_instrument",
]
