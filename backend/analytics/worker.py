"""
backend/analytics/worker.py
============================
WHAT: Background analytics worker that runs on a timer.
WHY:  The analytics engine (engine.py) contains pure math functions.
      This worker is the "scheduler" that:
      1. Fetches the latest bars from DB/StateStore
      2. Calls compute_full_analytics() for each active pair
      3. Stores results back to DB (pair_analytics table)
      4. Pushes live results to StateStore (for WebSocket streaming)
      5. Checks alert conditions and fires alerts if triggered

ARCHITECTURE NOTE: Decoupled Timer vs Event-Driven
---------------------------------------------------
WHY TIMER (polling every N seconds) INSTEAD OF EVENT-DRIVEN?
In event-driven mode, analytics would run every time a new bar is
written by the resampler. This sounds better but causes issues:
- What if 3 bars arrive in 100ms? We'd compute analytics 3 times.
- What if the resampler and analytics worker lock the same DB rows?
- How do we coordinate bar-ready events across async coroutines?

Timer-based polling is simpler and sufficient for our latency target.
Every 5s for 1m bars and every 15s for 5m bars is well within the
"key stats updated in near-real-time" requirement.

EVENT-DRIVEN OPTIMIZATION (future work):
When scaling to production, replace the timer with a Redis pub/sub
channel. The resampler publishes "bar:BTCUSDT:1m:ready" events,
the analytics worker subscribes and runs immediately. This removes
the polling overhead without the coordination problems above.
"""

import asyncio
import sys
import os
from datetime import datetime
from itertools import permutations
from typing import Optional

import numpy as np
from loguru import logger

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import settings
from db.session import db_session
from db.models import PairAnalytics
from db.state_store import StateStore, LiveAnalytics
from analytics.engine import compute_full_analytics
from ingestion.resampler import get_bars_dataframe


class AnalyticsWorker:
    """
    Scheduled analytics computation for all registered symbol pairs.

    For each (symbol_a, symbol_b, timeframe) combination, this worker:
    - Fetches recent OHLCV bars
    - Computes spread, z-score, correlation, hedge ratio
    - Persists results to pair_analytics table
    - Pushes live analytics to StateStore for WebSocket streaming
    - Evaluates alert conditions

    PAIR SELECTION:
    We compute analytics for ALL ORDERED PAIRS of active symbols.
    For 4 symbols, this is P(4,2) = 12 pairs.
    The user can then select which pair to view in the UI.

    In production, we'd let users configure which pairs to monitor
    to avoid unnecessary computation. For the prototype, all pairs
    is fine for 4-6 symbols.
    """

    def __init__(
        self,
        store: StateStore,
        poll_interval: float = 5.0,
    ):
        """
        Args:
            store:         Shared StateStore for live data and WS broadcast
            poll_interval: Seconds between analytics runs
        """
        self.store = store
        self.poll_interval = poll_interval
        self.is_running = False

        # Track which pairs have enough data for each timeframe
        self._ready_pairs: dict[str, bool] = {}

        # Cache of user-configured alerts (refreshed from DB periodically)
        self._alert_configs: list = []
        self._alert_refresh_counter: int = 0

    async def run(self) -> None:
        """
        Main analytics loop. Runs forever until cancelled.
        """
        self.is_running = True
        logger.info(f"Analytics worker started (poll every {self.poll_interval}s)")

        while self.is_running:
            try:
                await self._run_analytics_cycle()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Analytics worker error: {e}", exc_info=True)

            await asyncio.sleep(self.poll_interval)

        self.is_running = False
        logger.info("Analytics worker stopped.")

    async def _run_analytics_cycle(self) -> None:
        """
        One full analytics cycle: compute all pairs at all timeframes.
        """
        symbols = await self.store.get_symbols()

        if len(symbols) < 2:
            logger.debug("Analytics: need at least 2 symbols. Waiting...")
            return

        # Refresh alert configs every 10 cycles (~50s)
        self._alert_refresh_counter += 1
        if self._alert_refresh_counter % 10 == 0:
            await self._refresh_alert_configs()

        # Compute analytics for each pair and timeframe
        for sym_a, sym_b in permutations(symbols, 2):
            for timeframe in settings.SUPPORTED_TIMEFRAMES:
                try:
                    await self._compute_pair(sym_a, sym_b, timeframe)
                except Exception as e:
                    logger.debug(f"Pair {sym_a}/{sym_b}/{timeframe}: {e}")

    async def _compute_pair(
        self,
        sym_a: str,
        sym_b: str,
        timeframe: str,
    ) -> None:
        """
        Compute and store analytics for one (pair, timeframe) combination.
        """
        # Fetch bars from DB
        df_a = await get_bars_dataframe(sym_a, timeframe, limit=200)
        df_b = await get_bars_dataframe(sym_b, timeframe, limit=200)

        if df_a.empty or df_b.empty:
            return

        # Align on timestamps (inner join: only bars present in both)
        common_idx = df_a.index.intersection(df_b.index)
        if len(common_idx) < settings.MIN_BARS_FOR_ZSCORE:
            return  # Not enough aligned bars

        prices_a = df_a.loc[common_idx, "close"].values.astype(float)
        prices_b = df_b.loc[common_idx, "close"].values.astype(float)
        timestamps = list(common_idx)

        # Remove any NaN prices
        valid = ~(np.isnan(prices_a) | np.isnan(prices_b))
        if valid.sum() < settings.MIN_BARS_FOR_ZSCORE:
            return

        prices_a = prices_a[valid]
        prices_b = prices_b[valid]
        timestamps = [ts for ts, v in zip(timestamps, valid) if v]

        # ── Compute full analytics ─────────────────────────────
        analytics = compute_full_analytics(
            prices_a=prices_a,
            prices_b=prices_b,
            timestamps=timestamps,
            symbol_a=sym_a,
            symbol_b=sym_b,
            timeframe=timeframe,
            window=settings.DEFAULT_ROLLING_WINDOW,
            regression_method="OLS",
            run_adf=False,    # ADF is on-demand only
            run_coint=False,  # Cointegration is on-demand only
            run_kalman=False, # Kalman is on-demand only
            run_backtest=False,
        )

        if analytics.ols is None:
            return

        # ── Build LiveAnalytics object for StateStore ──────────
        live = LiveAnalytics(
            symbol_a=sym_a,
            symbol_b=sym_b,
            timeframe=timeframe,
            timestamp=analytics.timestamp,
            hedge_ratio=analytics.ols.beta,
            spread=float(analytics.spread_stats.spread[-1]) if analytics.spread_stats else None,
            zscore=analytics.spread_stats.zscore if analytics.spread_stats else None,
            correlation=analytics.rolling_correlation,
            spread_mean=analytics.spread_stats.spread_mean if analytics.spread_stats else None,
            spread_std=analytics.spread_stats.spread_std if analytics.spread_stats else None,
            half_life=analytics.half_life.half_life_bars if analytics.half_life else None,
            is_cointegrated=analytics.cointegration.is_cointegrated if analytics.cointegration else None,
        )

        # Push to StateStore → broadcasts to all WS clients
        await self.store.update_analytics(live)

        # ── Persist to DB ──────────────────────────────────────
        await self._persist_analytics(analytics)

        # ── Check alerts ───────────────────────────────────────
        if analytics.spread_stats and analytics.spread_stats.zscore is not None:
            await self._check_alerts(
                sym_a, sym_b, timeframe,
                analytics.spread_stats.zscore,
                analytics.spread_stats.spread[-1],
            )

    async def _persist_analytics(self, analytics) -> None:
        """Save computed analytics to the pair_analytics DB table."""
        if analytics.ols is None or analytics.spread_stats is None:
            return

        try:
            async with db_session() as session:
                record = PairAnalytics(
                    symbol_a=analytics.symbol_a,
                    symbol_b=analytics.symbol_b,
                    timeframe=analytics.timeframe,
                    timestamp=analytics.timestamp,
                    window=settings.DEFAULT_ROLLING_WINDOW,
                    hedge_ratio=analytics.ols.beta,
                    intercept=analytics.ols.alpha,
                    spread=float(analytics.spread_stats.spread[-1]),
                    spread_mean=analytics.spread_stats.spread_mean,
                    spread_std=analytics.spread_stats.spread_std,
                    zscore=analytics.spread_stats.zscore,
                    correlation=analytics.rolling_correlation,
                    half_life=(
                        analytics.half_life.half_life_bars
                        if analytics.half_life and analytics.half_life.is_mean_reverting
                        else None
                    ),
                )
                session.add(record)
        except Exception as e:
            logger.debug(f"Persist analytics failed: {e}")

    async def _check_alerts(
        self,
        sym_a: str,
        sym_b: str,
        timeframe: str,
        zscore: float,
        spread: float,
    ) -> None:
        """
        Evaluate alert conditions and push notifications to WS clients.

        ALERT EVALUATION LOGIC:
        For each active alert config matching this pair:
        1. Evaluate: is the metric value on the correct side of the threshold?
        2. Check rising edge: only fire if state changed False → True
        3. If new trigger: push alert event to StateStore WS queues
        4. Update alert_triggered timestamp in DB

        WHY RISING-EDGE DETECTION?
        Without it, a z-score stuck at 3.0 would fire an alert every 5 seconds.
        Traders only want to be notified ONCE when the condition is first met,
        not on every subsequent analytics cycle while it stays triggered.
        """
        for alert in self._alert_configs:
            # Check if this alert applies to this pair
            if alert.symbol_a and alert.symbol_a != sym_a:
                continue
            if alert.symbol_b and alert.symbol_b != sym_b:
                continue
            if not alert.is_active:
                continue

            # Get the current metric value
            metric_value = None
            if alert.metric == "zscore":
                metric_value = zscore
            elif alert.metric == "spread":
                metric_value = spread

            if metric_value is None:
                continue

            # Evaluate condition
            ops = {">": metric_value > alert.threshold,
                   "<": metric_value < alert.threshold,
                   ">=": metric_value >= alert.threshold,
                   "<=": metric_value <= alert.threshold}
            is_triggered = ops.get(alert.condition, False)

            # Rising edge detection
            is_new_trigger = await self.store.check_and_set_alert(alert.id, is_triggered)

            if is_new_trigger:
                # Push alert to WebSocket queues
                alert_payload = {
                    "type": "alert",
                    "alert_id": alert.id,
                    "alert_name": alert.name,
                    "symbol_a": sym_a,
                    "symbol_b": sym_b,
                    "metric": alert.metric,
                    "condition": alert.condition,
                    "threshold": alert.threshold,
                    "current_value": metric_value,
                    "timestamp": datetime.utcnow().isoformat(),
                }

                # Broadcast to all WS clients
                async with self.store._lock:
                    for q in self.store._ws_queues:
                        try:
                            q.put_nowait(alert_payload)
                        except asyncio.QueueFull:
                            pass

                # Update DB
                try:
                    async with db_session() as session:
                        from sqlalchemy import text
                        await session.execute(
                            text(
                                "UPDATE alert_configs SET "
                                "triggered_count = triggered_count + 1, "
                                "last_triggered = :now "
                                "WHERE id = :id"
                            ),
                            {"now": datetime.utcnow(), "id": alert.id}
                        )
                except Exception as e:
                    logger.debug(f"Alert DB update failed: {e}")

                logger.info(
                    f"🚨 ALERT FIRED: [{alert.name}] {sym_a}/{sym_b} "
                    f"{alert.metric} {alert.condition} {alert.threshold} "
                    f"(current: {metric_value:.4f})"
                )

    async def _refresh_alert_configs(self) -> None:
        """Reload alert configurations from DB."""
        try:
            async with db_session() as session:
                from sqlalchemy import text
                result = await session.execute(
                    text("SELECT * FROM alert_configs WHERE is_active = 1")
                )
                rows = result.fetchall()
                # Convert to simple objects
                columns = result.keys()
                self._alert_configs = [
                    type("AlertRow", (), dict(zip(columns, row)))()
                    for row in rows
                ]
        except Exception as e:
            logger.debug(f"Alert refresh failed: {e}")
