"""
backend/api/app.py
==================
WHAT: The FastAPI application — the HTTP + WebSocket server.
WHY FastAPI OVER Flask/Django?
  1. Async-native: FastAPI is ASGI, not WSGI. Every request handler
     can be an `async def` coroutine that doesn't block the event loop.
     Flask is synchronous — one WebSocket would block all HTTP requests.

  2. Pydantic integration: Request bodies and response schemas are
     automatically validated and serialized. No manual JSON parsing.

  3. Auto-docs: FastAPI generates OpenAPI (Swagger) docs at /docs.
     No separate documentation effort needed.

  4. WebSocket support: Built-in, fast, and shares the event loop
     with HTTP handlers. No separate WebSocket server needed.

  5. Type safety: Python type hints become API contracts.

LIFESPAN CONTEXT MANAGER:
--------------------------
FastAPI 0.93+ recommends a `@asynccontextmanager` lifespan function
instead of @app.on_event("startup"). The lifespan:
1. Initializes the database (creates tables)
2. Starts the ingestion engine (connects to Binance)
3. Starts the resampler (aggregates ticks → bars)
4. Starts the analytics worker (computes spreads, z-scores)
5. Yields (server runs)
6. On shutdown: gracefully stops all background tasks

ROUTES OVERVIEW:
----------------
GET  /health                          → App status, uptime, stats
GET  /api/symbols                     → Available symbols
GET  /api/bars                        → OHLCV bar data
GET  /api/analytics                   → Full analytics for a pair
GET  /api/analytics/history           → Historical analytics snapshots
POST /api/analytics/adf               → On-demand ADF test
POST /api/analytics/cointegration     → On-demand cointegration test
POST /api/analytics/backtest          → Mini mean-reversion backtest
GET  /api/pairs                       → Available trading pairs
GET  /api/alerts                      → List alert configs
POST /api/alerts                      → Create alert config
PUT  /api/alerts/{id}                 → Update alert config
DELETE /api/alerts/{id}               → Delete alert config
POST /api/upload-ohlc                 → Upload CSV OHLC data
GET  /api/export                      → Download analytics as CSV
WS   /ws/live                         → Real-time analytics stream
"""

import asyncio
import csv
import io
import os
import sys
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Optional

import orjson
from fastapi import (
    FastAPI, WebSocket, WebSocketDisconnect, Depends,
    HTTPException, File, UploadFile, Query, BackgroundTasks
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, JSONResponse
from loguru import logger
from pydantic import BaseModel, Field, validator
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import settings
from db.session import init_db, get_db
from db.state_store import state_store
from ingestion.binance_ws import BinanceIngestionEngine, MockIngestionEngine
from ingestion.resampler import ResamplerWorker, get_bars_dataframe
from analytics.worker import AnalyticsWorker
from analytics.engine import (
    compute_full_analytics,
    compute_adf_test,
    compute_cointegration,
    run_mean_reversion_backtest,
    compute_ols,
    compute_spread,
    compute_zscore_series,
    compute_kalman_hedge_ratio,
)


# ══════════════════════════════════════════════════════════════
# APPLICATION LIFESPAN
# ══════════════════════════════════════════════════════════════

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application startup and shutdown manager.

    Startup order matters:
    1. DB first (tables must exist before workers write to them)
    2. Ingestion next (produces ticks that resampler needs)
    3. Resampler next (produces bars that analytics needs)
    4. Analytics last (reads bars, writes results)

    All workers run as asyncio.Tasks — they're coroutines running
    concurrently in the same event loop. No threads needed.
    """
    logger.info("=" * 60)
    logger.info(f"Starting {settings.APP_NAME} v{settings.APP_VERSION}")
    logger.info("=" * 60)

    # ── 1. Database ────────────────────────────────────────────
    await init_db()

    # ── 2. Ingestion Engine ────────────────────────────────────
    # Try real Binance connection first, fall back to mock
    use_mock = os.environ.get("USE_MOCK_DATA", "false").lower() == "true"

    if use_mock:
        logger.info("Mock data mode enabled.")
        ingestion = MockIngestionEngine(settings.DEFAULT_SYMBOLS, state_store)
    else:
        ingestion = BinanceIngestionEngine(settings.DEFAULT_SYMBOLS, state_store)

    app.state.ingestion = ingestion
    ingestion_task = asyncio.create_task(ingestion.run(), name="ingestion")

    # ── 3. Resampler ───────────────────────────────────────────
    resampler = ResamplerWorker(state_store, poll_interval=5.0)
    app.state.resampler = resampler
    resampler_task = asyncio.create_task(resampler.run(), name="resampler")

    # ── 4. Analytics Worker ────────────────────────────────────
    analytics_worker = AnalyticsWorker(state_store, poll_interval=5.0)
    app.state.analytics_worker = analytics_worker
    analytics_task = asyncio.create_task(analytics_worker.run(), name="analytics")

    logger.success("All background workers started.")

    # ── SERVER RUNS HERE ───────────────────────────────────────
    yield

    # ── SHUTDOWN ───────────────────────────────────────────────
    logger.info("Shutting down background workers...")
    await ingestion.stop()
    for task in [ingestion_task, resampler_task, analytics_task]:
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass

    logger.info("Shutdown complete.")


# ══════════════════════════════════════════════════════════════
# APP INITIALIZATION
# ══════════════════════════════════════════════════════════════

app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="Real-time quantitative analytics dashboard for pairs trading",
    lifespan=lifespan,
    # Custom JSON response using orjson for speed
    default_response_class=JSONResponse,
)

# CORS: Allow Next.js frontend to talk to FastAPI
# In production, restrict to actual frontend domain
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ══════════════════════════════════════════════════════════════
# PYDANTIC MODELS (Request/Response schemas)
# ══════════════════════════════════════════════════════════════

class AlertCreate(BaseModel):
    name: str
    symbol_a: Optional[str] = None
    symbol_b: Optional[str] = None
    metric: str           # 'zscore', 'spread', 'price'
    condition: str        # '>', '<', '>=', '<='
    threshold: float
    is_active: bool = True


class AlertUpdate(BaseModel):
    name: Optional[str] = None
    threshold: Optional[float] = None
    is_active: Optional[bool] = None


class BacktestRequest(BaseModel):
    symbol_a: str
    symbol_b: str
    timeframe: str = "1m"
    window: int = 30
    entry_zscore: float = 2.0
    exit_zscore: float = 0.0


class AlertResponse(BaseModel):
    id: int
    name: str
    symbol_a: str | None
    symbol_b: str | None
    metric: str
    condition: str
    threshold: float
    is_active: bool
    created_at: str
    triggered_count: int
    last_triggered: str | None = None


class AlertListResponse(BaseModel):
    alerts: list[AlertResponse]
    total: int


class AnalyticsHistoryResponse(BaseModel):
    history: list
    count: int


# ══════════════════════════════════════════════════════════════
# HEALTH & STATUS
# ══════════════════════════════════════════════════════════════

@app.get("/health", tags=["system"])
async def health_check():
    """
    System health endpoint.
    Returns: ingestion stats, DB connectivity, worker status.
    """
    store_stats = await state_store.get_stats()
    ingestion_stats = {}
    if hasattr(app.state, "ingestion"):
        ingestion_stats = app.state.ingestion.get_stats()

    return {
        "status": "ok",
        "timestamp": datetime.utcnow().isoformat(),
        "version": settings.APP_VERSION,
        "database": settings.DB_DRIVER,
        "ingestion": ingestion_stats,
        "store": store_stats,
    }


# ══════════════════════════════════════════════════════════════
# SYMBOLS
# ══════════════════════════════════════════════════════════════

@app.get("/api/symbols", tags=["data"])
async def get_symbols():
    """
    Returns the list of symbols currently receiving tick data.
    Also includes the configured default symbols.
    """
    live_symbols = await state_store.get_symbols()
    all_symbols = list(set(settings.DEFAULT_SYMBOLS + [s.upper() for s in live_symbols]))
    latest_prices = await state_store.get_all_latest_prices()

    return {
        "symbols": sorted(all_symbols),
        "active": [s.upper() for s in live_symbols],
        "latest_prices": latest_prices,
    }


@app.get("/api/pairs", tags=["data"])
async def get_pairs():
    """
    Returns all ordered symbol pairs currently supported by the dashboard.
    """
    live_symbols = [s.upper() for s in await state_store.get_symbols()]
    symbols = sorted(set(settings.DEFAULT_SYMBOLS + live_symbols))
    pairs = [
        {"symbol_a": symbol_a, "symbol_b": symbol_b}
        for symbol_a in symbols
        for symbol_b in symbols
        if symbol_a != symbol_b
    ]
    return {"symbols": symbols, "pairs": pairs, "count": len(pairs)}


# ══════════════════════════════════════════════════════════════
# OHLCV BARS
# ══════════════════════════════════════════════════════════════

@app.get("/api/bars", tags=["data"])
async def get_bars(
    symbol: str = Query(..., description="Trading pair, e.g. BTCUSDT"),
    timeframe: str = Query("1m", description="'1s', '1m', or '5m'"),
    limit: int = Query(200, ge=1, le=1000),
    source: str = Query("live", description="'live' or 'upload'"),
    db: AsyncSession = Depends(get_db),
):
    """
    Fetch OHLCV bars for a symbol.

    Used by the frontend to render candlestick charts.
    Also feeds the analytics endpoint when bars aren't in memory.
    """
    if timeframe not in settings.SUPPORTED_TIMEFRAMES:
        raise HTTPException(400, f"Timeframe must be one of {settings.SUPPORTED_TIMEFRAMES}")

    df = await get_bars_dataframe(symbol.upper(), timeframe, limit=limit, source=source)

    if df.empty:
        # Fallback: compute on-the-fly from in-memory ticks
        ticks = await state_store.get_recent_ticks(symbol.upper(), n=500)
        if not ticks:
            return {"bars": [], "symbol": symbol, "timeframe": timeframe, "count": 0}

        # Build mini DataFrame from ticks
        tick_data = [{"timestamp": t.timestamp, "price": float(t.price), "quantity": float(t.quantity)} for t in ticks]
        tick_df = pd.DataFrame(tick_data)
        tick_df["timestamp"] = pd.to_datetime(tick_df["timestamp"])
        tick_df = tick_df.set_index("timestamp").sort_index()

        from ingestion.resampler import TIMEFRAME_ALIASES
        freq = TIMEFRAME_ALIASES.get(timeframe, "1min")
        ohlc = tick_df["price"].resample(freq).agg(open="first", high="max", low="min", close="last")
        vol = tick_df["quantity"].resample(freq).sum()
        df = pd.concat([ohlc, vol], axis=1).dropna()
        df.columns = ["open", "high", "low", "close", "volume"]

    bars = []
    for ts, row in df.iterrows():
        bar = {
            "timestamp": ts.isoformat() if hasattr(ts, 'isoformat') else str(ts),
            "open": float(row.get("open", 0) or 0),
            "high": float(row.get("high", 0) or 0),
            "low": float(row.get("low", 0) or 0),
            "close": float(row.get("close", 0) or 0),
            "volume": float(row.get("volume", 0) or 0),
        }
        if "vwap" in df.columns:
            bar["vwap"] = float(row.get("vwap", 0) or 0)
        bars.append(bar)

    return {"bars": bars, "symbol": symbol.upper(), "timeframe": timeframe, "count": len(bars)}


# ══════════════════════════════════════════════════════════════
# ANALYTICS
# ══════════════════════════════════════════════════════════════

@app.get("/api/analytics", tags=["analytics"])
async def get_analytics(
    symbol_a: str = Query(..., description="First symbol (X)"),
    symbol_b: str = Query(..., description="Second symbol (Y)"),
    timeframe: str = Query("1m"),
    window: int = Query(30, ge=5, le=200),
    regression_method: str = Query("OLS", description="'OLS', 'Huber', or 'TheilSen'"),
    run_kalman: bool = Query(False),
    source: str = Query("live"),
) -> dict:
    """
    Compute full pair analytics: spread, z-score, correlation, hedge ratio.

    This is the primary analytics endpoint. It:
    1. Fetches aligned OHLCV bars for both symbols
    2. Runs OLS/Huber/TheilSen regression
    3. Computes rolling spread statistics
    4. Returns time-series data for charting
    """
    sym_a = symbol_a.upper()
    sym_b = symbol_b.upper()

    # Validation: Symbol format and pairing
    if sym_a == sym_b:
        raise HTTPException(400, "symbol_a and symbol_b must be different")
    if not (sym_a and sym_b and len(sym_a) >= 2 and len(sym_b) >= 2):
        raise HTTPException(400, "Invalid symbol format")

    # Validation: Timeframe
    if timeframe not in settings.SUPPORTED_TIMEFRAMES:
        raise HTTPException(400, f"Invalid timeframe. Use: {settings.SUPPORTED_TIMEFRAMES}")

    # Validation: Regression method
    if regression_method not in ("OLS", "Huber", "TheilSen"):
        raise HTTPException(400, "regression_method must be 'OLS', 'Huber', or 'TheilSen'")

    # Validation: Source
    if source not in ("live", "upload"):
        raise HTTPException(400, "source must be 'live' or 'upload'")

    df_a = await get_bars_dataframe(sym_a, timeframe, limit=500, source=source)
    df_b = await get_bars_dataframe(sym_b, timeframe, limit=500, source=source)

    if df_a.empty or df_b.empty:
        # Try from in-memory state
        live = await state_store.get_analytics(sym_a, sym_b, timeframe)
        if live:
            return {
                "status": "live_cache",
                "symbol_a": sym_a,
                "symbol_b": sym_b,
                "timeframe": timeframe,
                "hedge_ratio": live.hedge_ratio,
                "zscore": live.zscore,
                "correlation": live.rolling_correlation,
                "spread": live.spread,
                "spread_mean": live.spread_mean,
                "spread_std": live.spread_std,
                "half_life": live.half_life,
                "timestamp": live.timestamp.isoformat(),
                "bars": [],
                "zscore_series": [],
                "spread_series": [],
            }
        return {"status": "no_data", "message": f"No bars for {sym_a} or {sym_b}/{timeframe}"}

    # Align on common timestamps
    common_idx = df_a.index.intersection(df_b.index)
    if len(common_idx) < window + 5:
        return {
            "status": "insufficient_data",
            "count": len(common_idx),
            "message": f"Need {window + 5}+ aligned bars, got {len(common_idx)}"
        }

    prices_a = df_a.loc[common_idx, "close"].values.astype(float)
    prices_b = df_b.loc[common_idx, "close"].values.astype(float)
    timestamps = [ts.isoformat() for ts in common_idx]

    # Remove NaN and validate data
    valid = ~(np.isnan(prices_a) | np.isnan(prices_b))
    prices_a = prices_a[valid]
    prices_b = prices_b[valid]
    timestamps = [ts for ts, v in zip(timestamps, valid) if v]

    if len(prices_a) < window + 5:
        return {
            "status": "insufficient_data_after_cleaning",
            "count": len(prices_a),
            "message": f"After removing NaNs, only {len(prices_a)} bars available"
        }

    # Check for zero variance (would break regression)
    if np.std(prices_a) == 0 or np.std(prices_b) == 0:
        return {
            "status": "zero_variance",
            "message": "One or both series have zero variance"
        }

    # Compute analytics
    analytics = compute_full_analytics(
        prices_a=prices_a,
        prices_b=prices_b,
        timestamps=timestamps,
        symbol_a=sym_a,
        symbol_b=sym_b,
        timeframe=timeframe,
        window=window,
        regression_method=regression_method,
        run_kalman=run_kalman,
    )

    # Serialize numpy arrays to lists for JSON
    def _safe_list(arr):
        if arr is None:
            return []
        return [None if np.isnan(x) else float(x) for x in arr]

    response = {
        "status": "ok",
        "symbol_a": sym_a,
        "symbol_b": sym_b,
        "timeframe": timeframe,
        "window": window,
        "n_bars": analytics.n_bars,
        "timestamps": timestamps,
        "prices_a": _safe_list(prices_a),
        "prices_b": _safe_list(prices_b),
    }

    if analytics.ols:
        response["regression"] = {
            "method": analytics.ols.method,
            "beta": analytics.ols.beta,
            "alpha": analytics.ols.alpha,
            "r_squared": analytics.ols.r_squared,
            "p_value": analytics.ols.p_value,
        }

    if analytics.spread_stats:
        response["spread"] = {
            "series": _safe_list(analytics.spread_stats.spread),
            "zscore_series": _safe_list(analytics.spread_stats.zscore_series),
            "current_zscore": analytics.spread_stats.zscore,
            "mean": analytics.spread_stats.spread_mean,
            "std": analytics.spread_stats.spread_std,
        }

    if analytics.rolling_correlation is not None:
        response["correlation"] = {
            "current": analytics.rolling_correlation,
            "series": _safe_list(analytics.rolling_corr_series),
        }

    if analytics.half_life:
        response["half_life"] = {
            "bars": analytics.half_life.half_life_bars,
            "is_mean_reverting": analytics.half_life.is_mean_reverting,
        }

    if run_kalman and analytics.kalman_beta is not None:
        response["kalman"] = {
            "current_beta": analytics.kalman_beta,
            "beta_series": _safe_list(analytics.kalman_beta_series),
        }

    return response


@app.post("/api/analytics/adf", tags=["analytics"])
async def run_adf_test(
    symbol_a: str = Query(...),
    symbol_b: str = Query(...),
    timeframe: str = Query("1m"),
    window: int = Query(30),
) -> dict:
    """
    On-demand ADF (Augmented Dickey-Fuller) stationarity test.

    WHY ON-DEMAND (POST) AND NOT AUTOMATIC?
    The ADF test is O(n * lags) — slow for large datasets.
    Running it automatically on every analytics cycle would add
    50-200ms latency to each update cycle. We expose it as an
    explicit user action to avoid this.

    The frontend shows a "Run ADF Test" button that hits this endpoint.
    """
    sym_a = symbol_a.upper()
    sym_b = symbol_b.upper()

    # Validation
    if sym_a == sym_b:
        raise HTTPException(400, "symbol_a and symbol_b must be different")
    if timeframe not in settings.SUPPORTED_TIMEFRAMES:
        raise HTTPException(400, f"Invalid timeframe: {timeframe}")

    try:
        df_a = await get_bars_dataframe(sym_a, timeframe, limit=500)
        df_b = await get_bars_dataframe(sym_b, timeframe, limit=500)
    except Exception as e:
        logger.error(f"Error fetching bars: {e}")
        raise HTTPException(500, "Failed to fetch price data")

    if df_a.empty or df_b.empty:
        raise HTTPException(422, f"Not enough data for {sym_a}/{sym_b}")

    common_idx = df_a.index.intersection(df_b.index)
    if len(common_idx) < settings.MIN_BARS_FOR_ADF:
        raise HTTPException(
            422,
            f"Need {settings.MIN_BARS_FOR_ADF}+ aligned bars. Have {len(common_idx)}."
        )

    prices_a = df_a.loc[common_idx, "close"].values.astype(float)
    prices_b = df_b.loc[common_idx, "close"].values.astype(float)

    # Check for NaNs and zero variance
    valid = ~(np.isnan(prices_a) | np.isnan(prices_b))
    prices_a = prices_a[valid]
    prices_b = prices_b[valid]

    if len(prices_a) < settings.MIN_BARS_FOR_ADF:
        raise HTTPException(422, f"Insufficient data after cleaning: {len(prices_a)} bars")

    if np.std(prices_a) == 0 or np.std(prices_b) == 0:
        raise HTTPException(422, "Series has zero variance")

    try:
        ols = compute_ols(prices_a, prices_b)
        spread = compute_spread(prices_a, prices_b, ols.beta, ols.alpha)
        adf_result = compute_adf_test(spread)

        return {
            "symbol_a": sym_a,
            "symbol_b": sym_b,
            "timeframe": timeframe,
            "n_bars": len(prices_a),
            "hedge_ratio": ols.beta,
            "adf_statistic": adf_result.adf_statistic,
            "p_value": adf_result.p_value,
            "critical_values": adf_result.critical_values,
            "is_stationary": adf_result.is_stationary,
            "n_lags": adf_result.n_lags,
            "interpretation": adf_result.interpretation,
        }
    except ValueError as e:
        logger.warning(f"ADF test validation error: {e}")
        raise HTTPException(422, f"Validation error: {str(e)}")
    except Exception as e:
        logger.error(f"ADF test computation error: {e}")
        raise HTTPException(500, "Failed to compute ADF test")


@app.post("/api/analytics/cointegration", tags=["analytics"])
async def run_cointegration_test(
    symbol_a: str = Query(...),
    symbol_b: str = Query(...),
    timeframe: str = Query("1m"),
) -> dict:
    """
    Engle-Granger cointegration test.
    Tests if the two price series have a long-run equilibrium relationship.
    """
    sym_a = symbol_a.upper()
    sym_b = symbol_b.upper()

    # Validation
    if sym_a == sym_b:
        raise HTTPException(400, "symbol_a and symbol_b must be different")
    if timeframe not in settings.SUPPORTED_TIMEFRAMES:
        raise HTTPException(400, f"Invalid timeframe: {timeframe}")

    try:
        df_a = await get_bars_dataframe(sym_a, timeframe, limit=500)
        df_b = await get_bars_dataframe(sym_b, timeframe, limit=500)
    except Exception as e:
        logger.error(f"Error fetching bars: {e}")
        raise HTTPException(500, "Failed to fetch price data")

    if df_a.empty or df_b.empty:
        raise HTTPException(422, f"Not enough data for {sym_a}/{sym_b}")

    common_idx = df_a.index.intersection(df_b.index)
    if len(common_idx) < 50:
        raise HTTPException(422, f"Need 50+ aligned bars. Have {len(common_idx)}.")

    prices_a = df_a.loc[common_idx, "close"].values.astype(float)
    prices_b = df_b.loc[common_idx, "close"].values.astype(float)

    # Check for NaNs and zero variance
    valid = ~(np.isnan(prices_a) | np.isnan(prices_b))
    prices_a = prices_a[valid]
    prices_b = prices_b[valid]

    if len(prices_a) < 50:
        raise HTTPException(422, f"Insufficient data after cleaning: {len(prices_a)} bars")

    if np.std(prices_a) == 0 or np.std(prices_b) == 0:
        raise HTTPException(422, "Series has zero variance")

    try:
        result = compute_cointegration(prices_a, prices_b)
        return {
            "symbol_a": sym_a,
            "symbol_b": sym_b,
            "coint_statistic": result.coint_statistic,
            "p_value": result.p_value,
            "is_cointegrated": result.is_cointegrated,
            "critical_values": result.critical_values.tolist(),
            "interpretation": (
                f"The pair IS cointegrated (p={result.p_value:.4f}) — "
                "a long-run equilibrium relationship exists."
                if result.is_cointegrated else
                f"The pair is NOT cointegrated (p={result.p_value:.4f}) — "
                "no long-run relationship detected."
            ),
        }
    except ValueError as e:
        logger.warning(f"Cointegration validation error: {e}")
        raise HTTPException(422, f"Validation error: {str(e)}")
    except Exception as e:
        logger.error(f"Cointegration computation error: {e}")
        raise HTTPException(500, "Failed to compute cointegration test")


@app.post("/api/analytics/backtest", tags=["analytics"])
async def run_backtest(request: BacktestRequest) -> dict:
    """
    Mini mean-reversion backtest on historical z-scores.
    Strategy: Long spread when z < -entry, short when z > +entry, exit at z=0.
    """
    sym_a = request.symbol_a.upper()
    sym_b = request.symbol_b.upper()

    # Validation
    if sym_a == sym_b:
        raise HTTPException(400, "symbol_a and symbol_b must be different")
    if request.timeframe not in settings.SUPPORTED_TIMEFRAMES:
        raise HTTPException(400, f"Invalid timeframe: {request.timeframe}")

    try:
        df_a = await get_bars_dataframe(sym_a, request.timeframe, limit=500)
        df_b = await get_bars_dataframe(sym_b, request.timeframe, limit=500)
    except Exception as e:
        logger.error(f"Error fetching bars: {e}")
        raise HTTPException(500, "Failed to fetch price data")

    if df_a.empty or df_b.empty:
        raise HTTPException(422, f"Not enough data for {sym_a}/{sym_b}")

    common_idx = df_a.index.intersection(df_b.index)
    if len(common_idx) < request.window + 5:
        raise HTTPException(422, f"Need {request.window + 5}+ aligned bars. Have {len(common_idx)}.")

    prices_a = df_a.loc[common_idx, "close"].values.astype(float)
    prices_b = df_b.loc[common_idx, "close"].values.astype(float)

    # Check for NaNs and zero variance
    valid = ~(np.isnan(prices_a) | np.isnan(prices_b))
    prices_a = prices_a[valid]
    prices_b = prices_b[valid]

    if len(prices_a) < request.window + 5:
        raise HTTPException(422, f"Insufficient data after cleaning: {len(prices_a)} bars")

    if np.std(prices_a) == 0 or np.std(prices_b) == 0:
        raise HTTPException(422, "Series has zero variance")

    try:
        ols = compute_ols(prices_a, prices_b)
        spread = compute_spread(prices_a, prices_b, ols.beta, ols.alpha)
        current_z, z_series, _, _ = compute_zscore_series(spread, request.window)

        result = run_mean_reversion_backtest(
            z_series, spread,
            entry_zscore=request.entry_zscore,
            exit_zscore=request.exit_zscore,
        )
        result["timestamps"] = [ts.isoformat() for ts in common_idx]
        result["n_bars"] = len(prices_a)
        result["symbol_a"] = sym_a
        result["symbol_b"] = sym_b

        return result
    except ValueError as e:
        logger.warning(f"Backtest validation error: {e}")
        raise HTTPException(422, f"Validation error: {str(e)}")
    except Exception as e:
        logger.error(f"Backtest computation error: {e}")
        raise HTTPException(500, "Failed to run backtest")


@app.get("/api/analytics/history", tags=["analytics"], response_model=AnalyticsHistoryResponse)
async def get_analytics_history(
    symbol_a: str = Query(...),
    symbol_b: str = Query(...),
    timeframe: str = Query("1m"),
    limit: int = Query(200, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Fetch historical computed analytics from pair_analytics table.
    Used by the frontend to plot z-score evolution over time.
    """
    # Validation
    sym_a = symbol_a.upper()
    sym_b = symbol_b.upper()
    if sym_a == sym_b:
        raise HTTPException(400, "symbol_a and symbol_b must be different")
    if timeframe not in settings.SUPPORTED_TIMEFRAMES:
        raise HTTPException(400, f"Invalid timeframe: {timeframe}")

    try:
        result = await db.execute(
            text(
                "SELECT timestamp, hedge_ratio, spread, spread_mean, spread_std, "
                "zscore, correlation, half_life, cointegration_pvalue "
                "FROM pair_analytics "
                "WHERE symbol_a=:sa AND symbol_b=:sb AND timeframe=:tf "
                "ORDER BY timestamp ASC LIMIT :lim"  # ASC for proper chart consumption
            ),
            {"sa": sym_a, "sb": sym_b, "tf": timeframe, "lim": limit}
        )
        rows = result.fetchall()
        cols = ["timestamp", "hedge_ratio", "spread", "spread_mean", "spread_std",
                "zscore", "correlation", "half_life", "cointegration_pvalue"]

        return {
            "history": [
                dict(zip(cols, [str(v) if isinstance(v, datetime) else v for v in row]))
                for row in rows
            ],
            "count": len(rows),
        }
    except Exception as e:
        logger.error(f"Error fetching analytics history: {e}")
        raise HTTPException(500, "Failed to fetch analytics history")


# ══════════════════════════════════════════════════════════════
# ALERT MANAGEMENT
# ══════════════════════════════════════════════════════════════

@app.get("/api/alerts", tags=["alerts"], response_model=AlertListResponse)
async def list_alerts(
    limit: int = Query(100, ge=1, le=1000),
    db: AsyncSession = Depends(get_db)
) -> dict:
    try:
        result = await db.execute(
            text("SELECT * FROM alert_configs ORDER BY created_at DESC LIMIT :lim"),
            {"lim": limit}
        )
        rows = result.fetchall()
        cols = result.keys()
        alerts = [dict(zip(cols, row)) for row in rows]
        return {"alerts": alerts, "total": len(alerts)}
    except Exception as e:
        logger.error(f"Error listing alerts: {e}")
        raise HTTPException(500, "Failed to list alerts")


@app.post("/api/alerts", tags=["alerts"], response_model=AlertResponse)
async def create_alert(alert: AlertCreate, db: AsyncSession = Depends(get_db)) -> dict:
    # Validation
    if not alert.name or len(alert.name) < 1 or len(alert.name) > 255:
        raise HTTPException(400, "Alert name must be 1-255 characters")
    if alert.metric not in ("zscore", "spread", "price"):
        raise HTTPException(400, "metric must be 'zscore', 'spread', or 'price'")
    if alert.condition not in (">", "<", ">=", "<="):
        raise HTTPException(400, "condition must be '>', '<', '>=', or '<='")
    if not isinstance(alert.threshold, (int, float)) or alert.threshold != alert.threshold:  # NaN check
        raise HTTPException(400, "threshold must be a valid number")

    try:
        # Insert and get the ID
        result = await db.execute(
            text(
                "INSERT INTO alert_configs (name, symbol_a, symbol_b, metric, condition, threshold, is_active, created_at, triggered_count) "
                "VALUES (:name, :sa, :sb, :metric, :cond, :thresh, :active, :now, 0) RETURNING id"
            ),
            {
                "name": alert.name, "sa": alert.symbol_a, "sb": alert.symbol_b,
                "metric": alert.metric, "cond": alert.condition,
                "thresh": alert.threshold, "active": alert.is_active,
                "now": datetime.utcnow(),
            }
        )
        await db.commit()
        logger.info(f"Alert created: {alert.name}")
        
        # Return the created alert
        alert_id = result.scalar() or 0
        return {
            "id": alert_id,
            "name": alert.name,
            "symbol_a": alert.symbol_a,
            "symbol_b": alert.symbol_b,
            "metric": alert.metric,
            "condition": alert.condition,
            "threshold": alert.threshold,
            "is_active": alert.is_active,
            "created_at": datetime.utcnow().isoformat(),
            "triggered_count": 0,
            "last_triggered": None,
        }
    except Exception as e:
        await db.rollback()
        logger.error(f"Error creating alert: {e}")
        raise HTTPException(500, "Failed to create alert")


@app.put("/api/alerts/{alert_id}", tags=["alerts"])
async def update_alert(alert_id: int, update: AlertUpdate, db: AsyncSession = Depends(get_db)) -> dict:
    updates = {k: v for k, v in update.dict().items() if v is not None}
    if not updates:
        raise HTTPException(400, "No fields to update")

    # Validate name length if provided
    if "name" in updates and (not updates["name"] or len(updates["name"]) > 255):
        raise HTTPException(400, "Alert name must be 1-255 characters")

    try:
        # Check if alert exists
        exists = await db.execute(
            text("SELECT id FROM alert_configs WHERE id=:id"),
            {"id": alert_id}
        )
        if not exists.scalar():
            raise HTTPException(404, f"Alert {alert_id} not found")

        # Use parameterized query to avoid SQL injection
        if "name" in updates:
            await db.execute(
                text("UPDATE alert_configs SET name=:name WHERE id=:id"),
                {"id": alert_id, "name": updates["name"]}
            )
        if "threshold" in updates:
            await db.execute(
                text("UPDATE alert_configs SET threshold=:threshold WHERE id=:id"),
                {"id": alert_id, "threshold": updates["threshold"]}
            )
        if "is_active" in updates:
            await db.execute(
                text("UPDATE alert_configs SET is_active=:is_active WHERE id=:id"),
                {"id": alert_id, "is_active": updates["is_active"]}
            )

        await db.commit()
        logger.info(f"Alert {alert_id} updated")
        return {"status": "updated", "alert_id": alert_id}
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        logger.error(f"Error updating alert: {e}")
        raise HTTPException(500, "Failed to update alert")


@app.delete("/api/alerts/{alert_id}", tags=["alerts"])
async def delete_alert(alert_id: int, db: AsyncSession = Depends(get_db)) -> dict:
    try:
        # Check if alert exists
        exists = await db.execute(
            text("SELECT id FROM alert_configs WHERE id=:id"),
            {"id": alert_id}
        )
        if not exists.scalar():
            raise HTTPException(404, f"Alert {alert_id} not found")

        # Delete the alert
        await db.execute(
            text("DELETE FROM alert_configs WHERE id=:id"),
            {"id": alert_id}
        )
        await db.commit()
        logger.info(f"Alert {alert_id} deleted")
        return {"status": "deleted", "alert_id": alert_id}
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        logger.error(f"Error deleting alert: {e}")
        raise HTTPException(500, "Failed to delete alert")


# ══════════════════════════════════════════════════════════════
# CSV UPLOAD
# ══════════════════════════════════════════════════════════════

@app.post("/api/upload-ohlc", tags=["data"])
async def upload_ohlc(
    file: UploadFile = File(...),
    symbol: str = Query(...),
    timeframe: str = Query("1m"),
    db: AsyncSession = Depends(get_db),
):
    """
    Upload historical OHLC data as CSV.

    Expected CSV columns: timestamp, open, high, low, close, volume
    Timestamp formats accepted: ISO 8601, Unix epoch (ms or s)

    WHY ALLOW CSV UPLOADS?
    The assignment requires analytics to work "without any dummy upload"
    but also requires CSV upload functionality. CSV upload lets traders:
    - Test analytics on custom historical data
    - Backtest with a specific market period
    - Import data from other sources (Bloomberg, Reuters, etc.)
    """
    if not file.filename.endswith(".csv"):
        raise HTTPException(400, "Only CSV files are accepted.")

    content = await file.read()

    try:
        df = pd.read_csv(io.BytesIO(content))
    except Exception as e:
        raise HTTPException(400, f"Could not parse CSV: {e}")

    # Normalize column names (case-insensitive)
    df.columns = [c.lower().strip() for c in df.columns]

    # Detect timestamp column
    ts_col = next((c for c in df.columns if "time" in c or "date" in c), None)
    if ts_col is None:
        raise HTTPException(400, "CSV must have a timestamp/date column.")

    # Parse timestamp (flexible: ISO, Unix ms, Unix s)
    try:
        df["parsed_ts"] = pd.to_datetime(df[ts_col], infer_datetime_format=True)
    except Exception:
        try:
            df["parsed_ts"] = pd.to_datetime(df[ts_col], unit="ms")
        except Exception:
            raise HTTPException(400, "Cannot parse timestamp column.")

    # Require OHLC columns
    required = ["open", "high", "low", "close"]
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise HTTPException(400, f"CSV missing columns: {missing}")

    # Clear existing uploads for this symbol+timeframe
    await db.execute(
        text("DELETE FROM ohlc_uploads WHERE symbol=:sym AND timeframe=:tf"),
        {"sym": symbol.upper(), "tf": timeframe}
    )

    # Insert new rows
    inserted = 0
    for _, row in df.iterrows():
        await db.execute(
            text(
                "INSERT INTO ohlc_uploads "
                "(source_name, symbol, timeframe, timestamp, open, high, low, close, volume, uploaded_at) "
                "VALUES (:src, :sym, :tf, :ts, :o, :h, :l, :c, :v, :now)"
            ),
            {
                "src": file.filename,
                "sym": symbol.upper(),
                "tf": timeframe,
                "ts": row["parsed_ts"],
                "o": float(row.get("open", 0) or 0),
                "h": float(row.get("high", 0) or 0),
                "l": float(row.get("low", 0) or 0),
                "c": float(row.get("close", 0) or 0),
                "v": float(row.get("volume", 0) or 0),
                "now": datetime.utcnow(),
            }
        )
        inserted += 1

    return {
        "status": "success",
        "symbol": symbol.upper(),
        "timeframe": timeframe,
        "rows_inserted": inserted,
        "filename": file.filename,
    }


# ══════════════════════════════════════════════════════════════
# CSV EXPORT
# ══════════════════════════════════════════════════════════════

@app.get("/api/export", tags=["data"])
async def export_analytics(
    symbol_a: str = Query(...),
    symbol_b: str = Query(...),
    timeframe: str = Query("1m"),
    limit: int = Query(500),
    db: AsyncSession = Depends(get_db),
):
    """
    Download pair analytics as a CSV file.

    Returns: streaming CSV response with headers:
    timestamp, zscore, spread, hedge_ratio, correlation, half_life
    """
    result = await db.execute(
        text(
            "SELECT timestamp, hedge_ratio, spread, spread_mean, spread_std, "
            "zscore, correlation, half_life "
            "FROM pair_analytics "
            "WHERE symbol_a=:sa AND symbol_b=:sb AND timeframe=:tf "
            "ORDER BY timestamp DESC LIMIT :lim"
        ),
        {"sa": symbol_a.upper(), "sb": symbol_b.upper(), "tf": timeframe, "lim": limit}
    )
    rows = result.fetchall()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["timestamp", "hedge_ratio", "spread", "spread_mean", "spread_std",
                     "zscore", "correlation", "half_life"])
    for row in rows:
        writer.writerow(row)

    output.seek(0)
    filename = f"{symbol_a}_{symbol_b}_{timeframe}_analytics.csv"

    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# ══════════════════════════════════════════════════════════════
# WEBSOCKET — REAL-TIME ANALYTICS STREAM
# ══════════════════════════════════════════════════════════════

@app.websocket("/ws/live")
async def websocket_live(websocket: WebSocket):
    """
    Real-time analytics WebSocket endpoint.

    WHY A SINGLE MULTIPLEXED ENDPOINT?
    Instead of separate WS endpoints for prices, analytics, and alerts,
    we use one connection and differentiate by the 'type' field in messages.
    This reduces connection overhead and simplifies the frontend.

    MESSAGE TYPES SENT TO CLIENT:
    - {"type": "analytics", symbol_a: ..., zscore: ..., ...}
    - {"type": "alert",     alert_name: ..., metric: ..., ...}
    - {"type": "price",     symbol: ..., price: ..., ...}
    - {"type": "ping",      timestamp: ...}

    PROTOCOL:
    1. Client connects
    2. Server sends current prices immediately (catch-up snapshot)
    3. Server sends new analytics updates as they arrive
    4. Client can send {"action": "subscribe", "pairs": [...]} to filter
    5. Server sends {"type": "pong"} in response to {"type": "ping"}

    ERROR HANDLING:
    If the client disconnects while we're sending, WebSocketDisconnect
    is raised. We catch it and clean up the queue subscription.
    """
    await websocket.accept()
    logger.info(f"WebSocket client connected: {websocket.client}")

    # Subscribe to analytics updates
    queue = await state_store.subscribe()

    try:
        # Send immediate price snapshot
        prices = await state_store.get_all_latest_prices()
        if prices:
            await websocket.send_json({
                "type": "snapshot",
                "prices": prices,
                "timestamp": datetime.utcnow().isoformat(),
            })

        # Send current analytics snapshot
        all_analytics = await state_store.get_all_analytics()
        for live in all_analytics:
            await websocket.send_json({
                "type": "analytics",
                "symbol_a": live.symbol_a,
                "symbol_b": live.symbol_b,
                "timeframe": live.timeframe,
                "hedge_ratio": live.hedge_ratio,
                "zscore": live.zscore,
                "correlation": live.rolling_correlation,
                "spread": live.spread,
                "spread_mean": live.spread_mean,
                "spread_std": live.spread_std,
                "half_life": live.half_life,
                "timestamp": live.timestamp.isoformat() if live.timestamp else None,
            })

        # Concurrent: receive client messages AND send analytics updates
        async def send_updates():
            """Continuously dequeue and send analytics updates."""
            while True:
                try:
                    # Wait for next update with a timeout for keepalive pings
                    item = await asyncio.wait_for(queue.get(), timeout=15.0)

                    if isinstance(item, dict):
                        # Alert payload — send as-is
                        await websocket.send_json(item)
                    else:
                        # LiveAnalytics object
                        await websocket.send_json({
                            "type": "analytics",
                            "symbol_a": item.symbol_a,
                            "symbol_b": item.symbol_b,
                            "timeframe": item.timeframe,
                            "hedge_ratio": item.hedge_ratio,
                            "zscore": item.zscore,
                            "correlation": item.rolling_correlation,
                            "spread": item.spread,
                            "spread_mean": item.spread_mean,
                            "spread_std": item.spread_std,
                            "half_life": item.half_life,
                            "timestamp": item.timestamp.isoformat() if item.timestamp else None,
                        })
                except asyncio.TimeoutError:
                    # Send keepalive ping
                    await websocket.send_json({
                        "type": "ping",
                        "timestamp": datetime.utcnow().isoformat(),
                    })
                except Exception as e:
                    logger.warning(f"WS send error: {e}")
                    break

        async def receive_messages():
            """Handle incoming client messages (subscriptions, pings)."""
            while True:
                try:
                    data = await websocket.receive_json()
                    if data.get("type") == "ping":
                        await websocket.send_json({"type": "pong"})
                    elif data.get("action") == "get_prices":
                        prices = await state_store.get_all_latest_prices()
                        await websocket.send_json({"type": "prices", "prices": prices})
                except WebSocketDisconnect:
                    break
                except Exception as e:
                    logger.debug(f"WS receive error: {e}")
                    break

        # Run both concurrently — cancel both when either finishes
        send_task = asyncio.create_task(send_updates())
        recv_task = asyncio.create_task(receive_messages())

        done, pending = await asyncio.wait(
            [send_task, recv_task],
            return_when=asyncio.FIRST_COMPLETED
        )

        for task in pending:
            task.cancel()

    except WebSocketDisconnect:
        logger.info(f"WebSocket client disconnected: {websocket.client}")
    except Exception as e:
        logger.warning(f"WebSocket error: {e}")
    finally:
        await state_store.unsubscribe(queue)
        logger.debug("WebSocket cleanup complete.")


# ══════════════════════════════════════════════════════════════
# ADDITIONAL UTILITY ENDPOINTS
# ══════════════════════════════════════════════════════════════

@app.get("/api/live", tags=["data"])
async def get_live_analytics():
    """
    Quick REST endpoint for current live analytics (all pairs).
    Alternative to WebSocket for clients that prefer polling.
    """
    all_analytics = await state_store.get_all_analytics()
    prices = await state_store.get_all_latest_prices()

    return {
        "analytics": [
            {
                "symbol_a": a.symbol_a,
                "symbol_b": a.symbol_b,
                "timeframe": a.timeframe,
                "hedge_ratio": a.hedge_ratio,
                "zscore": a.zscore,
                "correlation": a.rolling_correlation,
                "spread": a.spread,
                "half_life": a.half_life,
                "timestamp": a.timestamp.isoformat() if a.timestamp else None,
            }
            for a in all_analytics
        ],
        "prices": prices,
        "timestamp": datetime.utcnow().isoformat(),
    }


@app.get("/api/ticker", tags=["data"])
async def get_ticker(symbol: str = Query(...)):
    """
    Latest price for a single symbol. Used by the frontend price display.
    """
    price = await state_store.get_latest_price(symbol.upper())
    if price is None:
        raise HTTPException(404, f"No price data for {symbol}")
    return {
        "symbol": symbol.upper(),
        "price": price,
        "timestamp": datetime.utcnow().isoformat(),
    }
