"""
backend/db/models.py
====================
WHAT: SQLAlchemy ORM models (schema-as-code).
WHY:  Defining tables in Python means:
      - Schema is version-controlled alongside code
      - Alembic can auto-generate migration scripts
      - IDE autocomplete works on column names
      - No string-based SQL for table creation

DATABASE DESIGN DECISIONS:
--------------------------
We use TWO separate table families:

1. tick_data  — high-frequency write table
   * Append-only. Every trade event lands here first.
   * Indexed on (symbol, timestamp DESC) for windowing queries.
   * NOT used for heavy analytics — too granular.

2. resampled_bars — aggregated OHLCV table
   * Written by the background resampler, read by analytics.
   * Composite PK (timeframe, symbol, timestamp) prevents dupes.
   * Has extra analytics columns (vwap, trade_count) pre-computed.

WHY NOT ONE TABLE?
  If we stored raw ticks and computed OHLC on-demand every API call,
  a 30-bar chart request would scan thousands of rows on every load.
  Pre-computing bars shifts the CPU cost to write-time (once) rather
  than read-time (every request). This is the "materialized view"
  pattern without needing PostgreSQL materialized views.

WHY SQLite FOR DEV?
  The ORM abstraction means the same models.py works for both.
  TimestampTz becomes a naive UTC datetime in SQLite — that's fine
  for development. In prod (PostgreSQL), it becomes a proper
  TIMESTAMPTZ with timezone metadata.
"""

from datetime import datetime
from sqlalchemy import (
    Column, String, Numeric, DateTime, Integer,
    BigInteger, Index, UniqueConstraint, Text, Float, Boolean
)
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """
    Base class for all ORM models.
    All tables inherit from this, giving them the SQLAlchemy metadata
    registry needed for create_all() and Alembic migrations.
    """
    pass


class TickData(Base):
    """
    Raw trade-level tick data from Binance WebSocket stream.

    SCHEMA RATIONALE:
    -----------------
    - id: INTEGER auto-increment. SQLite requires INTEGER PRIMARY KEY
      for rowid-backed autoincrement behavior.

    - event_time: Binance server-side timestamp (ms epoch).
      More reliable than our Python time.time() because it's from
      the exchange clock, not our machine clock.

    - local_time: Our machine's receive time. The difference
      (event_time - local_time) gives us a rough latency measure.

    - price / quantity: NUMERIC(18,8) matches Binance's precision.
      DO NOT use FLOAT — floating-point errors compound in financial
      calculations. NUMERIC is exact decimal arithmetic.

    - is_buyer_maker: True means the buyer was the market-maker
      (passive side). Useful for order-flow analysis later.
    """
    __tablename__ = "tick_data"

    id = Column(Integer, primary_key=True, autoincrement=True)
    symbol = Column(String(20), nullable=False, index=True)
    price = Column(Numeric(18, 8), nullable=False)
    quantity = Column(Numeric(18, 8), nullable=False)
    trade_id = Column(BigInteger, nullable=True)   # Binance trade ID
    event_time = Column(DateTime, nullable=False)   # Exchange timestamp
    local_time = Column(DateTime, nullable=False)   # Our receipt time
    is_buyer_maker = Column(Boolean, default=False)

    # Composite index: all windowing queries filter by symbol THEN
    # order by timestamp DESC. This index makes those O(log N) instead of O(N).
    __table_args__ = (
        Index("idx_tick_symbol_time", "symbol", "event_time"),
    )

    def __repr__(self):
        return f"<TickData {self.symbol} @ {self.price} [{self.event_time}]>"


class ResampledBar(Base):
    """
    Pre-computed OHLCV bars at selectable timeframes.

    SCHEMA RATIONALE:
    -----------------
    - timeframe: '1s', '1m', '5m'. Stored as VARCHAR because
      we might add '15m', '1h' later without a schema migration.

    - open/high/low/close: Classic OHLC candle data. NUMERIC(18,8)
      for exact decimal precision.

    - volume: Sum of quantity * price over the bar window.
      This is 'dollar volume' — more meaningful than raw qty
      because it's comparable across assets of different prices.

    - vwap: Volume-Weighted Average Price = Σ(price*qty) / Σqty.
      A single-bar VWAP is the fair-value estimate for that bar.
      Used in spread calculations and micro-alpha signals.

    - trade_count: Number of ticks that fell in this bar. Useful
      as a proxy for market activity / liquidity in that window.

    - is_complete: False while the bar is still accumulating ticks.
      The frontend should render incomplete bars with a different
      visual style (e.g., dashed candlestick right edge).
    """
    __tablename__ = "resampled_bars"

    id = Column(Integer, primary_key=True, autoincrement=True)
    timeframe = Column(String(5), nullable=False)
    symbol = Column(String(20), nullable=False)
    timestamp = Column(DateTime, nullable=False)   # Bar open time

    # OHLCV
    open = Column(Numeric(18, 8), nullable=True)
    high = Column(Numeric(18, 8), nullable=True)
    low = Column(Numeric(18, 8), nullable=True)
    close = Column(Numeric(18, 8), nullable=True)
    volume = Column(Numeric(18, 8), nullable=True)

    # Extended analytics
    vwap = Column(Numeric(18, 8), nullable=True)
    trade_count = Column(Integer, default=0)
    is_complete = Column(Boolean, default=False)

    # Composite unique constraint: we can only have ONE bar per
    # (timeframe, symbol, timestamp) combination. This prevents
    # duplicate bars if the resampler runs twice.
    __table_args__ = (
        UniqueConstraint("timeframe", "symbol", "timestamp",
                         name="uq_bar_timeframe_symbol_ts"),
        Index("idx_bar_symbol_tf_ts", "symbol", "timeframe", "timestamp"),
    )

    def __repr__(self):
        return f"<ResampledBar {self.symbol}/{self.timeframe} O={self.open} C={self.close}>"


class PairAnalytics(Base):
    """
    Stores computed pair-level analytics snapshots.

    SCHEMA RATIONALE:
    -----------------
    This table persists computed analytics so:
    - The frontend can request historical analytics without
      re-computing them on every page load.
    - We can plot how the spread and z-score evolved over time.

    Every time the analytics engine updates (e.g., every new 1m bar),
    it writes a new row here. The frontend queries the last N rows.
    """
    __tablename__ = "pair_analytics"

    id = Column(Integer, primary_key=True, autoincrement=True)
    symbol_a = Column(String(20), nullable=False)
    symbol_b = Column(String(20), nullable=False)
    timeframe = Column(String(5), nullable=False)
    timestamp = Column(DateTime, nullable=False)
    window = Column(Integer, nullable=False)          # Rolling window used

    # Regression outputs
    hedge_ratio = Column(Float, nullable=True)         # OLS beta coefficient
    intercept = Column(Float, nullable=True)           # OLS alpha

    # Spread statistics
    spread = Column(Float, nullable=True)              # Y - beta*X
    spread_mean = Column(Float, nullable=True)         # Rolling mean of spread
    spread_std = Column(Float, nullable=True)          # Rolling std of spread
    zscore = Column(Float, nullable=True)              # (spread - mean) / std

    # Pair-level statistics
    correlation = Column(Float, nullable=True)         # Rolling Pearson corr
    cointegration_pvalue = Column(Float, nullable=True) # ADF p-value on spread
    half_life = Column(Float, nullable=True)           # Mean-reversion half-life

    __table_args__ = (
        Index("idx_pair_analytics_ts", "symbol_a", "symbol_b", "timeframe", "timestamp"),
    )


class AlertConfig(Base):
    """
    User-defined alert rules stored in the database.

    WHY PERSIST ALERTS?
    -----------------
    Storing alert configs in DB means they survive server restarts.
    The alternative (in-memory dict) loses all user configs if the
    process restarts. For a trading tool, this is unacceptable.
    """
    __tablename__ = "alert_configs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False)
    symbol_a = Column(String(20), nullable=True)
    symbol_b = Column(String(20), nullable=True)
    metric = Column(String(50), nullable=False)        # 'zscore', 'price', 'spread'
    condition = Column(String(10), nullable=False)     # '>', '<', '>=', '<='
    threshold = Column(Float, nullable=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    triggered_count = Column(Integer, default=0)
    last_triggered = Column(DateTime, nullable=True)


class OHLCUpload(Base):
    """
    Stores user-uploaded OHLC data (CSV import).

    WHY A SEPARATE TABLE?
    -----------------
    We keep uploaded data separate from Binance-sourced data so:
    - Analytics can be explicitly scoped to 'live' vs 'uploaded'
    - We don't accidentally mix user-uploaded test data with
      real-time production data in analytics calculations.
    - The upload can be easily deleted without affecting live data.
    """
    __tablename__ = "ohlc_uploads"

    id = Column(Integer, primary_key=True, autoincrement=True)
    source_name = Column(String(200), nullable=False)   # Original filename
    symbol = Column(String(20), nullable=False)
    timeframe = Column(String(5), nullable=False)
    timestamp = Column(DateTime, nullable=False)
    open = Column(Numeric(18, 8), nullable=True)
    high = Column(Numeric(18, 8), nullable=True)
    low = Column(Numeric(18, 8), nullable=True)
    close = Column(Numeric(18, 8), nullable=True)
    volume = Column(Numeric(18, 8), nullable=True)
    uploaded_at = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (
        Index("idx_ohlc_upload_symbol_ts", "symbol", "timestamp"),
    )
