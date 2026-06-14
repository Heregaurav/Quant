"""
backend/db/state_store.py
=========================
WHAT: Thread-safe in-memory state manager for real-time tick data.
WHY:  The Hot Path requires sub-500ms latency from Binance → frontend.
      Going DB → API → WebSocket for every tick is too slow
      (each DB read/write is 1-5ms, adding up to 10-20ms latency).

      Instead, the ingestion engine writes ticks to BOTH the DB
      (for persistence) AND this in-memory store (for real-time serving).
      The WebSocket streaming endpoint reads from here, bypassing the DB.

DESIGN PATTERN: Shared State with asyncio.Lock
-----------------------------------------------
asyncio.Lock (not threading.Lock) because we're in a single-threaded
async event loop. Multiple coroutines (ingestion, API websocket, alert
checker) all access this state. asyncio.Lock ensures only one can write
at a time, preventing race conditions.

DATA STRUCTURES CHOSEN:
-----------------------
- recent_ticks: deque(maxlen=500) per symbol.
  deque with maxlen automatically evicts old ticks — O(1) append,
  no manual cleanup needed. 500 ticks ≈ ~1 minute of recent data.

- latest_price: dict {symbol: float}
  Single latest price for instant Z-score and alert checking.

- live_analytics: dict {(sym_a, sym_b): dict}
  Precomputed analytics for each pair, updated every bar.
  The WebSocket endpoint just reads this — no computation on read.

- alert_states: dict {alert_id: bool}
  Tracks whether each alert is currently triggered, to avoid
  spamming the same alert repeatedly to the frontend.
"""

import asyncio
from collections import deque
from datetime import datetime
from typing import Optional
from dataclasses import dataclass, field
from loguru import logger


@dataclass
class TickSnapshot:
    """Lightweight tick record for in-memory storage."""
    symbol: str
    price: float
    quantity: float
    timestamp: datetime
    trade_id: Optional[int] = None
    is_buyer_maker: bool = False

    @property
    def notional(self) -> float:
        """Dollar volume of this tick: price × qty."""
        return self.price * self.quantity


@dataclass
class LiveAnalytics:
    """Current computed analytics for a symbol pair."""
    symbol_a: str
    symbol_b: str
    timeframe: str
    timestamp: datetime
    hedge_ratio: Optional[float] = None
    spread: Optional[float] = None
    zscore: Optional[float] = None
    correlation: Optional[float] = None
    spread_mean: Optional[float] = None
    spread_std: Optional[float] = None
    half_life: Optional[float] = None
    is_cointegrated: Optional[bool] = None
    coint_pvalue: Optional[float] = None


class StateStore:
    """
    Central in-memory state manager.

    All attributes are protected by a single asyncio.Lock.
    This is a deliberate simplification — a production system
    might use per-symbol locks for finer granularity, but for
    a prototype the single lock is correct and readable.
    """

    def __init__(self, tick_buffer_size: int = 1000):
        self._lock = asyncio.Lock()

        # ── Per-symbol tick history ───────────────────────────
        # deque with maxlen: oldest ticks auto-evicted
        self._ticks: dict[str, deque[TickSnapshot]] = {}
        self._tick_buffer_size = tick_buffer_size

        # ── Latest price per symbol ───────────────────────────
        self._latest_price: dict[str, float] = {}
        self._latest_tick_time: dict[str, datetime] = {}

        # ── Live analytics per pair ───────────────────────────
        # Key: (symbol_a, symbol_b, timeframe)
        self._live_analytics: dict[tuple, LiveAnalytics] = {}

        # ── Active WebSocket clients ──────────────────────────
        # Set of asyncio.Queue objects, one per connected client.
        # When new analytics arrive, we push to all queues.
        self._ws_queues: set[asyncio.Queue] = set()

        # ── Alert trigger state ───────────────────────────────
        # Tracks if each alert_id is currently in triggered state.
        # We only fire an alert when state changes False→True.
        self._alert_triggered: dict[int, bool] = {}

        # ── Ingestion statistics ──────────────────────────────
        self._tick_counts: dict[str, int] = {}
        self._start_time: datetime = datetime.utcnow()

    # ═══════════════════════════════════════════════════════════
    # TICK MANAGEMENT
    # ═══════════════════════════════════════════════════════════

    async def add_tick(self, tick: TickSnapshot) -> None:
        """
        Append a new tick to the in-memory buffer.
        Called by the ingestion engine for every received tick.
        """
        async with self._lock:
            sym = tick.symbol
            if sym not in self._ticks:
                self._ticks[sym] = deque(maxlen=self._tick_buffer_size)
                self._tick_counts[sym] = 0

            self._ticks[sym].append(tick)
            self._latest_price[sym] = tick.price
            self._latest_tick_time[sym] = tick.timestamp
            self._tick_counts[sym] = self._tick_counts.get(sym, 0) + 1

    async def get_recent_ticks(
        self,
        symbol: str,
        n: int = 100
    ) -> list[TickSnapshot]:
        """Return the N most recent ticks for a symbol."""
        async with self._lock:
            ticks = self._ticks.get(symbol, deque())
            # Convert to list and slice last N
            ticks_list = list(ticks)
            return ticks_list[-n:] if len(ticks_list) > n else ticks_list

    async def get_latest_price(self, symbol: str) -> Optional[float]:
        """Return the most recent price for a symbol. O(1)."""
        async with self._lock:
            return self._latest_price.get(symbol)

    async def get_all_latest_prices(self) -> dict[str, float]:
        """Return all current prices. Used by alert checker."""
        async with self._lock:
            return dict(self._latest_price)

    # ═══════════════════════════════════════════════════════════
    # LIVE ANALYTICS
    # ═══════════════════════════════════════════════════════════

    async def update_analytics(self, analytics: LiveAnalytics) -> None:
        """
        Store updated pair analytics and broadcast to all WS clients.
        Called by the analytics engine after each bar completes.
        """
        key = (analytics.symbol_a, analytics.symbol_b, analytics.timeframe)
        async with self._lock:
            self._live_analytics[key] = analytics
            # Broadcast to all connected WebSocket clients
            dead_queues = set()
            for q in self._ws_queues:
                try:
                    q.put_nowait(analytics)
                except asyncio.QueueFull:
                    # Client is too slow to consume — drop this update
                    # rather than blocking other clients
                    logger.warning("WebSocket client queue full — dropping update")
                except Exception:
                    dead_queues.add(q)
            # Clean up disconnected clients
            self._ws_queues -= dead_queues

    async def get_analytics(
        self,
        symbol_a: str,
        symbol_b: str,
        timeframe: str
    ) -> Optional[LiveAnalytics]:
        """Get the latest analytics for a pair."""
        async with self._lock:
            key = (symbol_a, symbol_b, timeframe)
            return self._live_analytics.get(key)

    async def get_all_analytics(self) -> list[LiveAnalytics]:
        """Get latest analytics for all pairs."""
        async with self._lock:
            return list(self._live_analytics.values())

    # ═══════════════════════════════════════════════════════════
    # WEBSOCKET CLIENT MANAGEMENT
    # ═══════════════════════════════════════════════════════════

    async def subscribe(self) -> asyncio.Queue:
        """
        Register a new WebSocket client.
        Returns a Queue that will receive analytics updates.

        WHY QUEUES PER CLIENT (not a single broadcast)?
        Each client has its own queue so a slow client can't
        block fast clients. If a client's queue fills up,
        we drop updates for that client only.
        """
        q: asyncio.Queue = asyncio.Queue(maxsize=50)
        async with self._lock:
            self._ws_queues.add(q)
        logger.debug(f"WS client subscribed. Total: {len(self._ws_queues)}")
        return q

    async def unsubscribe(self, q: asyncio.Queue) -> None:
        """Remove a disconnected WebSocket client's queue."""
        async with self._lock:
            self._ws_queues.discard(q)
        logger.debug(f"WS client unsubscribed. Total: {len(self._ws_queues)}")

    # ═══════════════════════════════════════════════════════════
    # ALERT STATE
    # ═══════════════════════════════════════════════════════════

    async def check_and_set_alert(
        self,
        alert_id: int,
        is_triggered: bool
    ) -> bool:
        """
        Update alert trigger state.
        Returns True if this is a NEW trigger (state changed False → True).
        Returns False if alert was already triggered (suppress duplicate).
        """
        async with self._lock:
            was_triggered = self._alert_triggered.get(alert_id, False)
            self._alert_triggered[alert_id] = is_triggered
            # Only notify on rising edge (False → True)
            return is_triggered and not was_triggered

    # ═══════════════════════════════════════════════════════════
    # STATISTICS
    # ═══════════════════════════════════════════════════════════

    async def get_stats(self) -> dict:
        """Return ingestion statistics for the health endpoint."""
        async with self._lock:
            uptime = (datetime.utcnow() - self._start_time).total_seconds()
            return {
                "uptime_seconds": uptime,
                "symbols_active": list(self._tick_counts.keys()),
                "tick_counts": dict(self._tick_counts),
                "ws_clients_connected": len(self._ws_queues),
                "pairs_tracked": len(self._live_analytics),
                "latest_prices": dict(self._latest_price),
            }

    async def get_symbols(self) -> list[str]:
        """Return list of symbols with received ticks."""
        async with self._lock:
            return list(self._ticks.keys())


# ── Module-level singleton ─────────────────────────────────
# All modules import this single instance.
# No global state conflicts possible since Python module loading
# is single-threaded and this runs before any async code starts.
state_store = StateStore(tick_buffer_size=1000)
