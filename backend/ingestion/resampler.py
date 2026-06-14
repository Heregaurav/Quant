"""
backend/ingestion/resampler.py
===============================
WHAT: Background worker that converts raw ticks → OHLCV bars.
WHY:  Raw tick data is too granular for most analytics.
      OLS regression on 10,000 ticks is slow and statistically wrong
      (autocorrelated noise dominates). Resampled bars give us:
      - Properly spaced time series (needed for ADF test assumptions)
      - Manageable dataset sizes (60 bars vs 36,000 ticks/hour)
      - Comparable data across different-volume assets (VWAP normalizes)

RESAMPLING STRATEGY:
--------------------
We use pandas df.resample() because it:
- Handles timestamp alignment (bar starts on clean minute/second boundaries)
- Manages partial bars (the current incomplete bar)
- Handles gaps (missing time periods get NaN, not skipped)
- Is battle-tested in production trading systems

We run this worker every RESAMPLE_INTERVAL seconds in a background task.
It queries the last N ticks from the StateStore (in-memory, not DB),
builds OHLCV bars, then writes them to the resample_bars DB table.

WHY NOT TRIGGER-BASED?
Database triggers fire synchronously on every insert, which would
slow down our batch writes. A polling worker decouples resampling
latency from ingestion latency. The tradeoff is a small polling delay
(configurable, default 5s) before bars appear.
"""

import asyncio
import sys
import os
from datetime import datetime, timedelta
from typing import Optional

import pandas as pd
import numpy as np
from loguru import logger
from sqlalchemy import text

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import settings
from db.session import db_session
from db.state_store import StateStore


# ── pandas resample frequency aliases ─────────────────────────
# These are pandas offset strings.
TIMEFRAME_ALIASES = {
    "1s": "1s",
    "1m": "1min",
    "5m": "5min",
}


class ResamplerWorker:
    """
    Periodically aggregates raw ticks into OHLCV bars.

    For each registered symbol and each supported timeframe,
    this worker:
    1. Fetches recent ticks from in-memory StateStore
    2. Builds a pandas DataFrame indexed by timestamp
    3. Resamples using the appropriate frequency alias
    4. Computes VWAP for each bar (price-weighted average)
    5. Upserts completed bars into resample_bars table
    6. Keeps the current (incomplete) bar in memory for live display
    """

    def __init__(self, store: StateStore, poll_interval: float = 5.0):
        """
        Args:
            store:         Shared StateStore for reading tick data
            poll_interval: Seconds between resampling runs
        """
        self.store = store
        self.poll_interval = poll_interval
        self.is_running = False
        self._resample_counts: dict[str, int] = {}

    async def run(self) -> None:
        """
        Main resampling loop. Runs forever until cancelled.
        Starts immediately, then waits poll_interval between runs.
        """
        self.is_running = True
        logger.info(f"Resampler started (poll every {self.poll_interval}s)")

        while self.is_running:
            try:
                symbols = await self.store.get_symbols()
                if symbols:
                    for sym in symbols:
                        for tf in settings.SUPPORTED_TIMEFRAMES:
                            await self._resample_symbol(sym, tf)
                else:
                    logger.debug("Resampler: no symbols yet, waiting...")

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Resampler error: {e}")

            await asyncio.sleep(self.poll_interval)

        self.is_running = False
        logger.info("Resampler stopped.")

    async def _resample_symbol(self, symbol: str, timeframe: str) -> None:
        """
        Resample ticks for one (symbol, timeframe) pair.

        We fetch the last 2000 ticks to give enough data for
        5-minute bars (2000 ticks @ ~5/s = ~400s = ~6.6 minutes).
        """
        ticks = await self.store.get_recent_ticks(symbol, n=2000)

        if len(ticks) < 2:
            return  # Not enough data to form a bar

        # ── Build DataFrame ────────────────────────────────────
        df = pd.DataFrame([
            {
                "timestamp": t.timestamp,
                "price": float(t.price),
                "quantity": float(t.quantity),
                "notional": float(t.price) * float(t.quantity),
            }
            for t in ticks
        ])

        # Set timestamp as index (required for pandas resample)
        df["timestamp"] = pd.to_datetime(df["timestamp"])
        df = df.set_index("timestamp").sort_index()

        # ── Resample with pandas ───────────────────────────────
        # agg() applies different functions to different columns simultaneously:
        # - price: first (open), max (high), min (low), last (close)
        # - quantity: sum (total volume)
        # - notional: sum (for VWAP calculation)
        freq = TIMEFRAME_ALIASES[timeframe]

        try:
            ohlcv = df["price"].resample(freq).agg(
                open="first",
                high="max",
                low="min",
                close="last",
            )
            vol = df["quantity"].resample(freq).sum().rename("volume")
            notional = df["notional"].resample(freq).sum().rename("notional")
            count = df["price"].resample(freq).count().rename("trade_count")

            bars = pd.concat([ohlcv, vol, notional, count], axis=1)
            bars = bars.dropna(subset=["open"])  # Drop empty bars

        except Exception as e:
            logger.warning(f"Resample failed for {symbol}/{timeframe}: {e}")
            return

        if bars.empty:
            return

        # ── Compute VWAP ───────────────────────────────────────
        # VWAP = Σ(notional) / Σ(volume) per bar
        # This is the single-bar VWAP, not the session VWAP.
        bars["vwap"] = np.where(
            bars["volume"] > 0,
            bars["notional"] / bars["volume"],
            bars["close"]
        )

        # ── Mark complete vs incomplete bars ───────────────────
        # The LAST bar is still accumulating ticks — mark is_complete=False
        now = pd.Timestamp.utcnow().tz_localize(None)
        freq_td = pd.Timedelta(pd.tseries.frequencies.to_offset(freq))
        cutoff = (now - freq_td).to_datetime64()
        bars["is_complete"] = bars.index.to_numpy() < cutoff

        # ── Upsert to database ─────────────────────────────────
        completed_bars = bars[bars["is_complete"]]
        if completed_bars.empty:
            return

        await self._upsert_bars(symbol, timeframe, completed_bars)

    async def _upsert_bars(
        self,
        symbol: str,
        timeframe: str,
        bars: pd.DataFrame
    ) -> None:
        """
        Write OHLCV bars to DB, updating existing rows on conflict.

        WHY UPSERT (INSERT OR REPLACE) INSTEAD OF INSERT?
        The resampler runs every 5 seconds. A 1-minute bar is
        "complete" 60 seconds after it opens. Between those 60s,
        the resampler may run 12 times and try to insert the same bar.
        Upsert = idempotent writes. Running twice gives the same result.

        SQLite uses INSERT OR REPLACE.
        PostgreSQL uses INSERT ... ON CONFLICT DO UPDATE.
        Our ORM uses merge() which handles both.
        """
        try:
            async with db_session() as session:
                for ts, row in bars.iterrows():
                    await session.execute(
                        text(
                            "INSERT INTO resampled_bars "
                            "(timeframe, symbol, timestamp, open, high, low, close, volume, vwap, trade_count, is_complete) "
                            "VALUES (:tf, :sym, :ts, :open, :high, :low, :close, :volume, :vwap, :tc, :ic) "
                            "ON CONFLICT(timeframe, symbol, timestamp) DO UPDATE SET "
                            "open=excluded.open, high=excluded.high, low=excluded.low, close=excluded.close, "
                            "volume=excluded.volume, vwap=excluded.vwap, trade_count=excluded.trade_count, "
                            "is_complete=excluded.is_complete"
                        ),
                        {
                            "tf": timeframe,
                            "sym": symbol,
                            "ts": ts.to_pydatetime(),
                            "open": float(row["open"]) if pd.notna(row["open"]) else None,
                            "high": float(row["high"]) if pd.notna(row["high"]) else None,
                            "low": float(row["low"]) if pd.notna(row["low"]) else None,
                            "close": float(row["close"]) if pd.notna(row["close"]) else None,
                            "volume": float(row["volume"]) if pd.notna(row["volume"]) else None,
                            "vwap": float(row["vwap"]) if pd.notna(row["vwap"]) else None,
                            "tc": int(row["trade_count"]) if pd.notna(row["trade_count"]) else 0,
                            "ic": bool(row["is_complete"]),
                        },
                    )

            count = len(bars)
            self._resample_counts[f"{symbol}/{timeframe}"] = count
            logger.debug(f"Resampled {symbol}/{timeframe}: {count} bars written")

        except Exception as e:
            logger.error(f"Upsert error for {symbol}/{timeframe}: {e}")

    def get_stats(self) -> dict:
        return {
            "is_running": self.is_running,
            "poll_interval": self.poll_interval,
            "bars_per_symbol_tf": self._resample_counts,
        }


async def get_bars_dataframe(
    symbol: str,
    timeframe: str,
    limit: int = 200,
    source: str = "live"
) -> pd.DataFrame:
    """
    Utility: fetch resampled bars from DB as a pandas DataFrame.

    Used by the analytics engine and API endpoints.

    Args:
        symbol:    Trading pair, e.g., 'BTCUSDT'
        timeframe: '1s', '1m', or '5m'
        limit:     Maximum number of bars to return (most recent first)
        source:    'live' (Binance data) or 'upload' (user CSV data)

    Returns:
        DataFrame with columns: [timestamp, open, high, low, close, volume, vwap]
        Indexed by timestamp, sorted ascending.
    """
    async with db_session() as session:
        if source == "upload":
            query = text(
                "SELECT timestamp, open, high, low, close, volume "
                "FROM ohlc_uploads "
                "WHERE symbol=:sym AND timeframe=:tf "
                "ORDER BY timestamp DESC LIMIT :lim"
            )
        else:
            query = text(
                "SELECT timestamp, open, high, low, close, volume, vwap, trade_count "
                "FROM resampled_bars "
                "WHERE symbol=:sym AND timeframe=:tf AND is_complete=1 "
                "ORDER BY timestamp DESC LIMIT :lim"
            )

        result = await session.execute(
            query, {"sym": symbol, "tf": timeframe, "lim": limit}
        )
        rows = result.fetchall()

    if not rows:
        return pd.DataFrame()

    columns = ["timestamp", "open", "high", "low", "close", "volume"]
    if source == "live":
        columns += ["vwap", "trade_count"]

    df = pd.DataFrame(rows, columns=columns)
    df["timestamp"] = pd.to_datetime(df["timestamp"], format="mixed", errors="coerce")
    df = df.dropna(subset=["timestamp"])
    df = df.set_index("timestamp").sort_index()

    # Convert all numeric columns to float
    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    return df
