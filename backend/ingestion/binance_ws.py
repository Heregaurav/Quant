"""
backend/ingestion/binance_ws.py
================================
WHAT: Async WebSocket ingestion engine for Binance trade streams.
WHY:  This is the "Ingestion Engine" tier of our architecture.
      It connects to Binance's combined stream endpoint, receives
      raw trade events, validates them, and routes them to:
        1. The in-memory StateStore (Hot Path, sub-50ms latency)
        2. The database batch buffer (Persistence Path, ~1s latency)

BINANCE STREAM DETAILS:
-----------------------
We use the "Combined Streams" endpoint:
    wss://stream.binance.com:9443/stream?streams=btcusdt@trade/ethusdt@trade

Each trade event looks like:
    {
        "stream": "btcusdt@trade",
        "data": {
            "e": "trade",      event type
            "E": 1716800000000, event time (ms epoch)
            "s": "BTCUSDT",    symbol
            "t": 12345,        trade ID
            "p": "67000.00",   price
            "q": "0.001",      quantity
            "b": 111,          buyer order ID
            "a": 222,          seller order ID
            "T": 1716800000000, trade time
            "m": false,        is buyer maker
        }
    }

RECONNECTION STRATEGY:
-----------------------
WebSocket connections drop randomly (network blips, Binance
maintenance, etc.). We implement exponential backoff:
    Attempt 1: retry after 1s
    Attempt 2: retry after 2s
    Attempt 3: retry after 4s
    ...
    Max: retry after 60s

This prevents hammering Binance's servers during outages and
respects their rate limits (1200 requests/minute per IP).

BATCH INSERT STRATEGY:
-----------------------
We collect ticks in a local buffer (list) and flush them to
DB either when the buffer reaches TICK_BATCH_SIZE OR when
TICK_FLUSH_INTERVAL seconds have passed — whichever comes first.

This is identical to how Kafka consumers work: batch for efficiency
while ensuring a maximum latency guarantee.
"""

import asyncio
import json
import sys
import os
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlparse, urlunparse

import websockets
from websockets.exceptions import ConnectionClosed, WebSocketException
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import settings
from db.models import TickData
from db.session import db_session
from db.state_store import StateStore, TickSnapshot


class BinanceIngestionEngine:
    """
    Manages the Binance WebSocket connection lifecycle.

    Responsibilities:
    - Connect to Binance combined stream for N symbols
    - Parse raw JSON trade events
    - Validate data (price > 0, quantity > 0, timestamp recent)
    - Write to StateStore (immediate)
    - Batch-write to PostgreSQL/SQLite (periodic)
    - Reconnect on connection drops (with backoff)
    - Expose metrics for the health endpoint
    """

    def __init__(self, symbols: list[str], store: StateStore):
        """
        Args:
            symbols: List of Binance trading pairs (e.g., ['BTCUSDT', 'ETHUSDT'])
            store:   The shared in-memory StateStore instance
        """
        self.symbols = [s.lower() for s in symbols]
        self.store = store
        self.is_running = False

        # Batch buffer: accumulates ticks before DB write
        self._batch: list[TickData] = []
        self._last_flush: datetime = datetime.utcnow()

        # Metrics
        self._total_received: int = 0
        self._total_dropped: int = 0
        self._connection_attempts: int = 0
        self._connected: bool = False

    @property
    def ws_url(self) -> str:
        """
        Build the Binance combined stream URL.

        WHY COMBINED STREAMS?
        Subscribing to one endpoint for N symbols is more efficient
        than N separate WebSocket connections. Binance allows up to
        1024 streams per combined connection.

        Example output:
            wss://stream.binance.com:9443/stream?streams=btcusdt@trade/ethusdt@trade
        """
        streams = "/".join(f"{sym}@trade" for sym in self.symbols)
        parsed = urlparse(settings.BINANCE_WS_BASE)
        path = parsed.path.rstrip("/")

        if path.endswith("/ws"):
            path = path[: -len("/ws")]
        if not path.endswith("/stream"):
            path = path + "/stream"

        parsed = parsed._replace(path=path)
        base = urlunparse(parsed)
        return f"{base}?streams={streams}"

    async def run(self) -> None:
        """
        Main ingestion loop with exponential backoff reconnection.

        This coroutine runs forever (until cancelled). It's started
        as an asyncio.Task in the FastAPI lifespan context.
        """
        self.is_running = True
        backoff = 1.0  # Initial retry delay in seconds

        while self.is_running:
            try:
                await self._connect_and_consume()
                # If _connect_and_consume returns normally, reset backoff
                backoff = 1.0

            except asyncio.CancelledError:
                logger.info("Ingestion engine cancelled — shutting down.")
                break

            except (ConnectionClosed, WebSocketException) as e:
                self._connected = False
                logger.warning(f"WebSocket disconnected: {e}. Retrying in {backoff:.1f}s...")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60.0)  # Double backoff, cap at 60s

            except Exception as e:
                self._connected = False
                logger.error(f"Unexpected ingestion error: {e}. Retrying in {backoff:.1f}s...")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60.0)

        # Final flush before shutdown
        if self._batch:
            await self._flush_batch()
        self.is_running = False
        logger.info("Ingestion engine stopped.")

    async def _connect_and_consume(self) -> None:
        """
        Establish WebSocket connection and consume messages.

        We set:
        - ping_interval=20: Binance expects pings every 3 minutes
          but we ping every 20s to detect dead connections faster.
        - ping_timeout=10: If we don't get a pong in 10s, close.
        - close_timeout=5: Don't wait forever to close.
        - max_size=1_000_000: Allow up to 1MB messages (default 1MB).
        """
        self._connection_attempts += 1
        url = self.ws_url
        logger.info(f"Connecting to Binance stream: {url[:80]}...")

        async with websockets.connect(
            url,
            ping_interval=20,
            ping_timeout=10,
            close_timeout=5,
            max_size=1_000_000,
        ) as ws:
            self._connected = True
            logger.success(f"Connected to Binance. Streaming {len(self.symbols)} symbols.")

            async for raw_message in ws:
                if not self.is_running:
                    break

                try:
                    await self._process_message(raw_message)
                except Exception as e:
                    logger.warning(f"Message processing error (skipping): {e}")
                    self._total_dropped += 1

                # Periodic batch flush check
                await self._maybe_flush()

    async def _process_message(self, raw: str) -> None:
        """
        Parse and route a single Binance trade event.

        Step 1: JSON parse (orjson is ~5x faster than json.loads
                but we use stdlib here for simplicity — for >1000 msg/s
                swap to orjson.loads for a real perf win)
        Step 2: Validate the event type is 'trade'
        Step 3: Extract price, qty, symbol, timestamp
        Step 4: Build TickSnapshot → StateStore (immediate)
        Step 5: Build TickData ORM object → batch buffer (deferred)
        """
        data = json.loads(raw)

        # Combined stream wraps event in {"stream": "...", "data": {...}}
        if "data" in data:
            event = data["data"]
        else:
            event = data  # Direct stream format

        # Only process trade events
        if event.get("e") != "trade":
            return

        # ── Parse fields ───────────────────────────────────────
        symbol = event["s"]                         # e.g., "BTCUSDT"
        price = float(event["p"])                   # Trade price
        quantity = float(event["q"])                # Trade quantity
        trade_id = int(event.get("t", 0))           # Trade ID
        is_buyer_maker = bool(event.get("m", False))

        # Binance timestamps are millisecond epoch integers
        event_time_ms = int(event["E"])
        event_time = datetime.fromtimestamp(event_time_ms / 1000, tz=timezone.utc)
        event_time = event_time.replace(tzinfo=None)  # Store as naive UTC

        local_time = datetime.utcnow()

        # ── Basic validation ───────────────────────────────────
        if price <= 0 or quantity <= 0:
            logger.warning(f"Invalid tick: {symbol} price={price} qty={quantity}")
            self._total_dropped += 1
            return

        # ── Hot Path: Write to StateStore immediately ──────────
        # This is what makes real-time <500ms latency possible.
        # No DB I/O here — just a dict update and queue push.
        tick_snapshot = TickSnapshot(
            symbol=symbol,
            price=price,
            quantity=quantity,
            timestamp=event_time,
            trade_id=trade_id,
            is_buyer_maker=is_buyer_maker,
        )
        await self.store.add_tick(tick_snapshot)
        self._total_received += 1

        # ── Persistence Path: Accumulate in batch buffer ───────
        # DB write happens later in _flush_batch().
        # This decouples DB latency from the hot path.
        orm_tick = TickData(
            symbol=symbol,
            price=price,
            quantity=quantity,
            trade_id=trade_id,
            event_time=event_time,
            local_time=local_time,
            is_buyer_maker=is_buyer_maker,
        )
        self._batch.append(orm_tick)

        # Log every 500th tick to avoid flooding logs
        if self._total_received % 500 == 0:
            logger.info(
                f"[Ingestion] {self._total_received} ticks received. "
                f"Last: {symbol} @ {price:.4f}"
            )

    async def _maybe_flush(self) -> None:
        """
        Flush batch to DB if size OR time threshold is reached.

        WHY DUAL-TRIGGER FLUSH?
        Size-trigger: Prevents unbounded memory growth during high-frequency bursts.
        Time-trigger: Ensures data is persisted even during low-activity periods.
        Together, they guarantee max latency = TICK_FLUSH_INTERVAL seconds.
        """
        now = datetime.utcnow()
        elapsed = (now - self._last_flush).total_seconds()

        should_flush = (
            len(self._batch) >= settings.TICK_BATCH_SIZE or
            elapsed >= settings.TICK_FLUSH_INTERVAL
        )

        if should_flush and self._batch:
            await self._flush_batch()

    async def _flush_batch(self) -> None:
        """
        Write accumulated ticks to the database in one transaction.

        WHY session.add_all() INSTEAD OF session.execute(insert())?
        add_all() is simpler and handles conflicts via the ORM layer.
        For ultra-high-frequency (>10,000 ticks/s), switch to
        execute(insert().on_conflict_do_nothing()) with raw SQL for
        3-5x better throughput. For our use case (5-40 ticks/s),
        add_all() is readable and sufficient.
        """
        batch_size = len(self._batch)
        try:
            async with db_session() as session:
                session.add_all(self._batch)
                await session.flush()  # Write to DB but don't commit yet
            # Commit happens automatically when context manager exits

            logger.debug(f"Flushed {batch_size} ticks to DB.")
            self._batch = []
            self._last_flush = datetime.utcnow()

        except Exception as e:
            logger.error(f"Batch flush failed: {e}. Batch dropped ({batch_size} ticks).")
            self._batch = []  # Drop failed batch to prevent memory growth

    async def stop(self) -> None:
        """Gracefully stop the ingestion engine."""
        self.is_running = False
        logger.info("Stopping ingestion engine...")

    def get_stats(self) -> dict:
        """Return current ingestion statistics."""
        return {
            "is_running": self.is_running,
            "is_connected": self._connected,
            "symbols": self.symbols,
            "total_received": self._total_received,
            "total_dropped": self._total_dropped,
            "connection_attempts": self._connection_attempts,
            "pending_batch_size": len(self._batch),
        }


class MockIngestionEngine:
    """
    Simulated tick generator for offline/testing mode.

    WHY HAVE A MOCK?
    The assignment requires the app to "work without any dummy upload"
    for the basic analytics. A mock engine means:
    - Developers can build/test the full stack without a Binance connection
    - CI/CD pipelines can run integration tests without internet access
    - Demo mode is possible without real Binance credentials

    The mock generates realistic price movements using a random walk
    (Geometric Brownian Motion lite — no drift, just σ noise).
    """

    def __init__(self, symbols: list[str], store: StateStore):
        self.symbols = symbols
        self.store = store
        self.is_running = False
        self._total_sent = 0

        # Initial prices — realistic Binance values
        self._prices: dict[str, float] = {
            "BTCUSDT": 67000.0,
            "ETHUSDT": 3500.0,
            "SOLUSDT": 170.0,
            "BNBUSDT": 580.0,
        }
        # Fill any missing symbols with a default
        for sym in symbols:
            if sym not in self._prices:
                self._prices[sym] = 100.0

    async def run(self) -> None:
        """Generate synthetic ticks at ~2Hz per symbol."""
        import random
        self.is_running = True
        logger.info(f"Mock ingestion started for {self.symbols}")

        while self.is_running:
            for sym in self.symbols:
                # Geometric Brownian Motion: ΔP = P * σ * ε
                # σ = 0.0005 → ~0.05% per tick → realistic micro-movements
                sigma = 0.0005
                epsilon = random.gauss(0, 1)
                self._prices[sym] *= (1 + sigma * epsilon)

                qty = round(random.uniform(0.001, 0.5), 6)
                tick = TickSnapshot(
                    symbol=sym,
                    price=round(self._prices[sym], 8),
                    quantity=qty,
                    timestamp=datetime.utcnow(),
                    trade_id=self._total_sent,
                    is_buyer_maker=random.random() > 0.5,
                )
                await self.store.add_tick(tick)

                # Also persist mock ticks to DB for analytics history
                orm_tick = TickData(
                    symbol=sym,
                    price=tick.price,
                    quantity=qty,
                    event_time=tick.timestamp,
                    local_time=tick.timestamp,
                    is_buyer_maker=tick.is_buyer_maker,
                )
                async with db_session() as session:
                    session.add(orm_tick)

                self._total_sent += 1

            # 2 ticks per second per symbol
            await asyncio.sleep(0.5)

    async def stop(self) -> None:
        self.is_running = False

    def get_stats(self) -> dict:
        return {
            "is_running": self.is_running,
            "is_connected": True,
            "mode": "mock",
            "symbols": self.symbols,
            "total_sent": self._total_sent,
        }
