import pyotp
import logging
import pandas as pd
import numpy as np
import os
import time
import random
from datetime import datetime, timedelta
try:
    from SmartApi import SmartConnect
except ImportError:
    SmartConnect = None

logger = logging.getLogger(__name__)

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
os.makedirs(DATA_DIR, exist_ok=True)

NIFTY_TOKEN = "99926000"
ANGEL_BACKOFF = [2, 4, 8, 16, 30]
CHUNK_SLEEP = 2.0


class AngelClient:
    def __init__(self, config):
        self.config = config
        self.obj = None
        self.feed_token = None
        self.logged_in = False

    def login(self):
        try:
            totp = pyotp.TOTP(self.config.ANGEL_TOTP_SECRET).now()
            self.obj = SmartConnect(api_key=self.config.ANGEL_API_KEY)
            data = self.obj.generateSession(
                clientCode=self.config.ANGEL_CLIENT_ID,
                password=self.config.ANGEL_PASSWORD,
                totp=totp
            )
            if data.get("status"):
                self.feed_token = self.obj.getfeedToken()
                self.logged_in = True
                logger.info("Angel One login successful")
                return True
            else:
                logger.error(f"Angel One login failed: {data}")
                return False
        except Exception as e:
            logger.error(f"Angel One login error: {e}")
            return False

    def get_historical_data(self, symboltoken, interval, from_date, to_date):
        if not self.logged_in:
            logger.warning("Not logged in to Angel One")
            return None
        try:
            params = {
                "exchange": self.config.EXCHANGE,
                "symboltoken": symboltoken,
                "interval": interval,
                "fromdate": from_date.strftime("%Y-%m-%d %H:%M"),
                "todate": to_date.strftime("%Y-%m-%d %H:%M")
            }
            response = self.obj.getCandleData(params)
            if not response or not response.get("status"):
                msg = str(response) if response else "empty response"
                if "exceeding access rate" in msg.lower() or "rate" in msg.lower():
                    logger.error(f"RATE LIMITED: {msg[:120]}")
                else:
                    logger.error(f"API error: {msg[:200]}")
                return None
            candles = response.get("data", [])
            if not candles or len(candles) == 0:
                return None

            df = pd.DataFrame(candles, columns=["timestamp", "open", "high", "low", "close", "volume"])
            df["timestamp"] = pd.to_datetime(df["timestamp"]).dt.tz_localize(None)
            df[["open", "high", "low", "close", "volume"]] = df[["open", "high", "low", "close", "volume"]].astype(float)
            df = df.sort_values("timestamp").reset_index(drop=True)
            return df
        except Exception as e:
            estr = str(e)
            if "exceeding access rate" in estr.lower() or "rate" in estr.lower():
                logger.error(f"RATE LIMITED: {estr[:120]}")
            else:
                logger.error(f"Failed to get historical data: {estr[:200]}")
            return None

    def _fetch_chunk_with_retry(self, start, end, max_retries=5):
        for attempt in range(max_retries):
            if attempt > 0:
                wait = ANGEL_BACKOFF[min(attempt - 1, len(ANGEL_BACKOFF) - 1)]
                jitter = random.uniform(0.5, 1.5)
                actual = wait * jitter
                logger.info(f"  ~ Retry {attempt}/{max_retries-1} after {actual:.1f}s wait (backoff {wait}s)")
                time.sleep(actual)
            chunk = self.get_historical_data(
                symboltoken=NIFTY_TOKEN,
                interval=self.config.INTERVAL,
                from_date=start,
                to_date=end
            )
            if chunk is not None and len(chunk) > 0:
                if attempt > 0:
                    logger.info(f"  ~ Retry {attempt} SUCCEEDED: got {len(chunk)} candles")
                return chunk
            if attempt == 0:
                logger.warning(f"  ~ Initial attempt failed for {start.date()} to {end.date()}")
        logger.error(f"  ~ All {max_retries} attempts failed for {start.date()} to {end.date()}")
        return None

    def _fetch_yfinance_chunk(self, start, end):
        try:
            import yfinance as yf
            days = (end - start).days
            if days > 60:
                logger.warning(f"  ~ yfinance fallback max 60d, requesting {min(days, 60)}d")
                days = min(days, 60)
            logger.info(f"  ~ yfinance fallback: {days}d starting {start.date()}")
            df = yf.download("^NSEI", period=f"{days}d", interval="15m", progress=False)
            if df is None or df.empty:
                return None
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = ["_".join(col).strip() if isinstance(col, tuple) else col for col in df.columns]
            df = df.reset_index().rename(columns={
                "Datetime": "timestamp", "Open": "open", "High": "high",
                "Low": "low", "Close": "close", "Volume": "volume",
                "Open_^NSEI": "open", "High_^NSEI": "high", "Low_^NSEI": "low",
                "Close_^NSEI": "close", "Volume_^NSEI": "volume"
            })
            df["timestamp"] = pd.to_datetime(df["timestamp"]).dt.tz_localize(None)
            df = df.dropna(subset=["open", "high", "low", "close"]).reset_index(drop=True)
            required = {"timestamp", "open", "high", "low", "close", "volume"}
            if not required.issubset(df.columns):
                logger.warning(f"  ~ yfinance columns wrong: {df.columns.tolist()}")
                return None
            df = df.sort_values("timestamp").reset_index(drop=True)
            logger.info(f"  ~ yfinance returned {len(df)} candles")
            return df
        except Exception as e:
            logger.warning(f"  ~ yfinance fallback failed: {e}")
            return None

    def fetch_nifty_data(self, days=720, chunk_days=30):
        cache_path = os.path.join(DATA_DIR, f"nifty_15m.parquet")
        cached = self._load_cache(cache_path)
        if cached is not None:
            needed_from = datetime.now() - timedelta(days=days)
            if cached["timestamp"].iloc[0] <= pd.Timestamp(needed_from):
                logger.info(f"  Using cached data ({len(cached)} candles, {cached['timestamp'].iloc[0].date()} to {cached['timestamp'].iloc[-1].date()})")
                fresh = self._fetch_recent_and_merge(cached)
                if fresh is not None:
                    return fresh
                return cached

        logger.info(f"  No valid cache, fetching {days} days in {chunk_days}-day chunks...")
        return self._fetch_full(days, chunk_days)

    def _cache_path(self):
        return os.path.join(DATA_DIR, "nifty_15m.parquet")

    def _load_cache(self, path):
        if not os.path.exists(path):
            return None
        try:
            df = pd.read_parquet(path)
            if df.empty or len(df) < 100:
                return None
            required_cols = {"timestamp", "open", "high", "low", "close", "volume"}
            if not required_cols.issubset(df.columns):
                return None
            return df
        except Exception as e:
            logger.warning(f"  Cache load failed: {e}")
            return None

    def _fetch_recent_and_merge(self, cached):
        last_cached = cached["timestamp"].iloc[-1]
        now = datetime.now()
        if (now - last_cached).days < 1:
            return cached
        new_start = last_cached - timedelta(days=1)
        logger.info(f"  Fetching fresh data from {new_start.date()}...")
        new_data = self._fetch_chunk_with_retry(new_start, now)
        if new_data is None:
            logger.info(f"  Angel failed for recent data, trying yfinance...")
            new_data = self._fetch_yfinance_chunk(new_start, now)
        if new_data is None or len(new_data) < 5:
            return cached
        merged = pd.concat([cached, new_data], ignore_index=True)
        merged = merged.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)
        self._save_cache(merged)
        return merged

    def _fetch_full(self, days, chunk_days):
        all_dfs = []
        sources_log = {"angel": 0, "yfinance": 0, "failed": []}
        now = datetime.now()
        end = now
        start = now - timedelta(days=days)
        current = end
        consecutive_failures = 0
        max_consecutive_failures = 5
        total_chunks = 0

        while current > start:
            chunk_start = max(current - timedelta(days=chunk_days), start)
            if (current - chunk_start).days < 1:
                break

            total_chunks += 1
            logger.info(f"\n  --- Chunk {total_chunks}: {chunk_start.strftime('%Y-%m-%d')} to {current.strftime('%Y-%m-%d')} ---")

            chunk = self._fetch_chunk_with_retry(chunk_start, current)

            source = "angel"
            if chunk is None:
                logger.info(f"  Angel failed, trying yfinance fallback...")
                chunk = self._fetch_yfinance_chunk(chunk_start, current)
                source = "yfinance" if chunk is not None else "failed"

            if chunk is not None and len(chunk) > 0:
                all_dfs.append(chunk)
                sources_log[source if source != "failed" else "angel"] += 1
                consecutive_failures = 0
                est_daily = len(chunk) / max((current - chunk_start).days, 1)
                logger.info(f"    => {len(chunk)} candles from {source} (~{est_daily:.0f}/day)")
            else:
                consecutive_failures += 1
                sources_log["failed"].append(f"{chunk_start.date()}-{current.date()}")
                logger.warning(f"    => FAILED both Angel and yfinance ({consecutive_failures}/{max_consecutive_failures})")
                if consecutive_failures >= max_consecutive_failures:
                    logger.error(f"    => {max_consecutive_failures} consecutive failures, stopping")
                    break

            current = chunk_start - timedelta(minutes=15)

            sleep_time = CHUNK_SLEEP + random.uniform(0.0, 0.5)
            logger.info(f"  ~ Rate-limit pause: {sleep_time:.1f}s")
            time.sleep(sleep_time)

        logger.info(f"\n  === Fetch complete: {len(all_dfs)} chunks, {sources_log['angel']} Angel + {sources_log['yfinance']} yfinance, {len(sources_log['failed'])} failed")
        if sources_log["failed"]:
            logger.warning(f"  Failed ranges: {sources_log['failed']}")

        if not all_dfs:
            logger.error("No data fetched at all")
            return None

        df = pd.concat(all_dfs, ignore_index=True)
        df = df.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)
        self._save_cache(df)
        return df

    def _save_cache(self, df):
        path = self._cache_path()
        try:
            df.to_parquet(path, index=False)
            size_kb = os.path.getsize(path) / 1024
            logger.info(f"  Cached {len(df)} candles to {path} ({size_kb:.0f} KB)")
        except Exception as e:
            logger.warning(f"  Cache save failed: {e}")

    def get_nifty_candles(self, count=100, days=100):
        now = datetime.now()
        return self.get_historical_data(
            symboltoken=NIFTY_TOKEN,
            interval=self.config.INTERVAL,
            from_date=now - timedelta(days=days),
            to_date=now
        )

    def get_nifty_candles_extended(self, days=180, chunk_days=45):
        return self.fetch_nifty_data(days=days, chunk_days=chunk_days)

    def get_ltp(self):
        if not self.logged_in:
            return None
        try:
            data = self.obj.ltpData("NSE", "NIFTY", NIFTY_TOKEN)
            if data and data.get("data"):
                return data["data"].get("ltp")
            return None
        except Exception as e:
            logger.error(f"Failed to get LTP: {e}")
            return None

    def get_today_range(self):
        now = datetime.now()
        today_start = now.replace(hour=9, minute=0, second=0, microsecond=0)
        if now < today_start:
            return None, None
        df = self.get_historical_data(
            symboltoken=NIFTY_TOKEN,
            interval="ONE_MINUTE",
            from_date=today_start,
            to_date=now
        )
        if df is not None and not df.empty:
            return float(df["high"].max()), float(df["low"].min())
        return None, None
