# Quant Dashboard — Real-Time Pairs Analytics

A full-stack quantitative analytics platform for pairs trading, built for
statistical arbitrage workflows at MFT firms. Streams live tick data from
Binance, resamples into OHLCV bars, and computes spread/z-score/correlation
analytics with sub-500ms live updates.

---

## Quick Start

```bash
# 1. Clone and enter project
cd quant_dashboard

# 2. Create virtual environment
python -m venv venv
source venv/bin/activate          # Linux/Mac
# venv\Scripts\activate           # Windows

# 3. Install dependencies
pip install -r requirements.txt

# 4. Run (connects to Binance live stream)
python app.py

# OR: Run with synthetic data (no internet needed)
USE_MOCK_DATA=true python app.py
```

- **API server:** http://localhost:8000
- **Interactive API docs:** http://localhost:8000/docs
- **WebSocket endpoint:** ws://localhost:8000/ws/live

---

## Project Structure

```
quant_dashboard/
├── app.py                          ← Single-command entry point
├── requirements.txt
├── README.md
├── .env                            ← Optional config overrides
│
├── backend/
│   ├── config.py                   ← Pydantic settings (all config here)
│   │
│   ├── db/
│   │   ├── models.py               ← SQLAlchemy ORM table definitions
│   │   ├── session.py              ← Async engine + session factory
│   │   └── state_store.py         ← In-memory real-time state (hot path)
│   │
│   ├── ingestion/
│   │   ├── binance_ws.py           ← WebSocket ingestion engine
│   │   └── resampler.py            ← Tick → OHLCV bar aggregation
│   │
│   ├── analytics/
│   │   ├── engine.py               ← All math: OLS, ADF, z-score, Kalman
│   │   └── worker.py               ← Scheduled analytics computation
│   │
│   └── api/
│       └── app.py                  ← FastAPI routes + WebSocket endpoint
│
├── data/
│   └── quant.db                    ← SQLite database (auto-created)
└── logs/
    └── quant_dashboard.log         ← Rotating log file
```

---

## Architecture

```
Binance WebSocket Stream
        │
        ▼
┌─────────────────────┐
│  Ingestion Engine   │  (binance_ws.py)
│  • Connects to WS   │
│  • Parses events    │
│  • Batch DB writes  │
└──────┬──────────────┘
       │ Writes to
       ├──────────────────────────────────┐
       ▼                                  ▼
┌─────────────────┐              ┌────────────────────┐
│  SQLite / PG    │              │   StateStore        │
│  (tick_data)    │              │   (in-memory)       │
│  (resamp_bars)  │              │   • Latest prices   │
│  (pair_analyt.) │              │   • Recent ticks    │
└──────┬──────────┘              │   • Live analytics  │
       │                         └──────────┬──────────┘
       ▼                                    │
┌─────────────────┐                         │ Pushes to
│  Resampler      │  ──writes──▶ resamp_bars │
│  (5s polling)   │                         ▼
└─────────────────┘            ┌─────────────────────┐
                               │  Analytics Worker   │
┌─────────────────┐            │  • OLS regression   │
│  FastAPI Server │◀───reads───│  • Spread + Z-score │
│  REST + WS API  │            │  • Correlation      │
└────────┬────────┘            │  • Alert checks     │
         │                     └─────────────────────┘
         ▼
    Next.js Frontend
    (React + Plotly)
```

**Two data flows:**

| Flow | Path | Latency | Purpose |
|------|------|---------|---------|
| Hot Path | Binance WS → StateStore → WS endpoint → Frontend | < 200ms | Live price updates, real-time z-score |
| Cold Path | Binance WS → DB → Resampler → Analytics Worker → StateStore → Frontend | 5–15s | OHLCV bars, rolling statistics, pair analytics |

---

## API Reference



## Quantitative Methodology

### Hedge Ratio (OLS Regression)
Regresses the price of asset Y on asset X:

```
Y = α + β·X + ε
```

β is the **hedge ratio** — how many units of X to hold per unit of Y in a
market-neutral spread position. Computed via `scipy.stats.linregress`
(closed-form normal equations, O(n)).

**Robust alternatives:** Huber (downweights outliers) and Theil-Sen
(median of all pairwise slopes, fully robust to 29% outlier contamination).
Selected by the `regression_method` query parameter.

### Spread
```
Spread_t = Y_t − β·X_t − α
```
The residual from the regression line. A stationary spread is the
mathematical foundation of pairs trading — it mean-reverts to zero.

### Z-Score
```
Z_t = (Spread_t − μ_{rolling}) / σ_{rolling}
```
Rolling mean and std use the last `window` bars. Standard signals:
- |Z| > 2: Spread is statistically wide — expect mean reversion
- |Z| < 0.5: Spread has reverted — close position

### ADF Test (Augmented Dickey-Fuller)
Tests H₀: Spread has a unit root (random walk, non-stationary).
Rejecting H₀ (p < 0.05) confirms the spread is stationary — mean-reverting.
Lag selection via AIC. Computationally heavy (O(n·lags)) — on-demand only.

### Cointegration (Engle-Granger)
Tests if the linear combination of two price series is stationary.
Cointegration is stronger than correlation: two trending assets can be
cointegrated even if short-term correlation varies.

### Half-Life (Ornstein-Uhlenbeck)
Fits AR(1) to the spread: ΔS_t = λ·S_{t-1} + ε

```
Half-life = −log(2) / log(1 + λ)
```
Practical range: 5–30 bars makes a pair tradeable on that timeframe.

### Kalman Filter (Dynamic Hedge Ratio)
Time-varying β that adapts as market regimes change. Uses a state-space
model where β evolves as a random walk. The `delta` parameter controls
adaptation speed (default 1e-4 = slow adaptation, stable β).

### Mean-Reversion Backtest
Simple rule-based simulation:
- **Entry:** Short spread when Z > +entry_z; Long spread when Z < −entry_z
- **Exit:** Close position when Z crosses zero (or exit_z)
- Reports: cumulative P&L, trade count, win rate, Sharpe-like ratio

⚠️ No transaction costs, slippage, or risk management. Prototype only.

---

## Configuration

Override defaults via `.env` file or environment variables:

```env
# Switch to PostgreSQL
DB_DRIVER=postgresql+asyncpg
DB_HOST=localhost
DB_PORT=5432
DB_NAME=quant_dashboard
DB_USER=postgres
DB_PASSWORD=yourpassword

# Use mock data (no Binance connection)
USE_MOCK_DATA=true

# Symbols to track
DEFAULT_SYMBOLS=["BTCUSDT","ETHUSDT","SOLUSDT","BNBUSDT"]

# Analytics defaults
DEFAULT_ROLLING_WINDOW=30
ZSCORE_ALERT_THRESHOLD=2.0
```



## Extending the System

**Adding a new data source** (e.g., CME futures, REST API):
→ Create `backend/ingestion/new_source.py` with the same interface as
  `BinanceIngestionEngine` (implements `run()`, `stop()`, `get_stats()`).
→ Swap it in `api/app.py` lifespan — no other changes needed.

**Adding a new analytic** (e.g., RSI, Bollinger Bands):
→ Add the function to `backend/analytics/engine.py`.
→ Call it from `compute_full_analytics()` and add the field to `FullPairAnalytics`.
→ Expose via a new GET endpoint in `api/app.py`.

**Scaling to production:**
→ Replace SQLite with PostgreSQL + TimescaleDB (just change `DB_DRIVER` env var).
→ Replace in-process StateStore with Redis pub/sub for multi-process deployment.
→ Add an Nginx reverse proxy in front of uvicorn for TLS termination.
→ Deploy ingestion, resampler, and analytics as separate Docker containers.
