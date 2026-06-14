export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000";

export const WS_BASE =
  process.env.NEXT_PUBLIC_WS_BASE_URL || "ws://localhost:8000";

// ── Shared types ───────────────────────────────────────────────

export interface OHLCBar {
  timestamp: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  vwap?: number;
}

export interface BarsResponse {
  bars: OHLCBar[];
  symbol: string;
  timeframe: string;
  count: number;
}

export interface SymbolsResponse {
  symbols: string[];
  active: string[];
  latest_prices: Record<string, number>;
}

export interface PairOption {
  symbol_a: string;
  symbol_b: string;
}

export interface PairsResponse {
  symbols: string[];
  pairs: PairOption[];
  count: number;
}

export interface RegressionResult {
  method: string;
  beta: number;
  alpha: number;
  r_squared: number;
  p_value: number;
}

export interface SpreadResult {
  series: (number | null)[];
  zscore_series: (number | null)[];
  current_zscore: number;
  mean: number;
  std: number;
}

export interface CorrelationResult {
  current: number;
  series: (number | null)[];
}

export interface HalfLifeResult {
  bars: number;
  is_mean_reverting: boolean;
}

export interface KalmanResult {
  current_beta: number;
  beta_series: (number | null)[];
}

export interface AnalyticsResponse {
  status: string;
  symbol_a: string;
  symbol_b: string;
  timeframe: string;
  window?: number;
  n_bars?: number;
  timestamps?: string[];
  prices_a?: (number | null)[];
  prices_b?: (number | null)[];
  regression?: RegressionResult;
  spread?: SpreadResult;
  correlation?: CorrelationResult;
  half_life?: HalfLifeResult;
  kalman?: KalmanResult;
  message?: string;
}

export interface ADFResponse {
  symbol_a: string;
  symbol_b: string;
  timeframe: string;
  n_bars: number;
  hedge_ratio: number;
  adf_statistic: number;
  p_value: number;
  critical_values: Record<string, number>;
  is_stationary: boolean;
  n_lags: number;
  interpretation: string;
}

export interface CointegrationResponse {
  symbol_a: string;
  symbol_b: string;
  coint_statistic: number;
  p_value: number;
  is_cointegrated: boolean;
  critical_values: number[];
  interpretation: string;
}

export interface BacktestResponse {
  cumulative_pnl: number[];
  positions: number[];
  trades: { entry: number; exit: number; pnl: number; side: string }[];
  total_return: number;
  trade_count: number;
  win_rate: number;
  sharpe_like: number;
  entry_zscore: number;
  exit_zscore: number;
  timestamps: string[];
  n_bars: number;
  symbol_a: string;
  symbol_b: string;
}

export interface AnalyticsHistoryPoint {
  timestamp: string;
  hedge_ratio: number | null;
  spread: number | null;
  spread_mean: number | null;
  spread_std: number | null;
  zscore: number | null;
  correlation: number | null;
  half_life: number | null;
  cointegration_pvalue: number | null;
}

export interface AnalyticsHistoryResponse {
  history: AnalyticsHistoryPoint[];
  count: number;
}

export interface AlertConfig {
  id: number;
  name: string;
  symbol_a: string | null;
  symbol_b: string | null;
  metric: "zscore" | "spread" | "price";
  condition: ">" | "<" | ">=" | "<=";
  threshold: number;
  is_active: boolean;
  created_at: string;
  triggered_count: number;
  last_triggered: string | null;
}

export interface HealthResponse {
  status: string;
  timestamp: string;
  version: string;
  database: string;
  ingestion: {
    is_running?: boolean;
    is_connected?: boolean;
    mode?: string;
    symbols?: string[];
    total_received?: number;
    total_sent?: number;
    total_dropped?: number;
    connection_attempts?: number;
    pending_batch_size?: number;
  };
  store: {
    uptime_seconds: number;
    symbols_active: string[];
    tick_counts: Record<string, number>;
    ws_clients_connected: number;
    pairs_tracked: number;
    latest_prices: Record<string, number>;
  };
}

export interface LiveSnapshotResponse {
  analytics: Array<{
    symbol_a: string;
    symbol_b: string;
    timeframe: string;
    hedge_ratio: number | null;
    zscore: number | null;
    correlation: number | null;
    spread: number | null;
    half_life: number | null;
    timestamp: string | null;
  }>;
  prices: Record<string, number>;
  timestamp: string;
}

export interface TickerResponse {
  symbol: string;
  price: number;
  timestamp: string;
}

export interface UploadOHLCResponse {
  status: string;
  symbol: string;
  timeframe: string;
  rows_inserted: number;
  filename: string;
}

// ── WebSocket message types ──────────────────────────────────

export interface WSSnapshot {
  type: "snapshot";
  prices: Record<string, number>;
  timestamp: string;
}

export interface WSAnalytics {
  type: "analytics";
  symbol_a: string;
  symbol_b: string;
  timeframe: string;
  hedge_ratio: number | null;
  zscore: number | null;
  correlation: number | null;
  spread: number | null;
  spread_mean: number | null;
  spread_std: number | null;
  half_life: number | null;
  timestamp: string | null;
}

export interface WSAlert {
  type: "alert";
  alert_id: number;
  alert_name: string;
  symbol_a: string;
  symbol_b: string;
  metric: string;
  condition: string;
  threshold: number;
  current_value: number;
  timestamp: string;
}

export interface WSPing {
  type: "ping";
  timestamp: string;
}

export type WSMessage = WSSnapshot | WSAnalytics | WSAlert | WSPing;

// ── Fetch helpers ───────────────────────────────────────────────

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const isFormData = init?.body instanceof FormData;
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: isFormData
      ? init?.headers
      : { "Content-Type": "application/json", ...(init?.headers || {}) },
  });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`API ${path} failed (${res.status}): ${text}`);
  }
  return res.json();
}

export const api = {
  health: () => apiFetch<HealthResponse>("/health"),
  pairs: () => apiFetch<PairsResponse>("/api/pairs"),
  symbols: () => apiFetch<SymbolsResponse>("/api/symbols"),
  live: () => apiFetch<LiveSnapshotResponse>("/api/live"),
  ticker: (symbol: string) => apiFetch<TickerResponse>(`/api/ticker?symbol=${symbol}`),
  bars: (symbol: string, timeframe: string, limit = 200, source = "live") =>
    apiFetch<BarsResponse>(
      `/api/bars?symbol=${symbol}&timeframe=${timeframe}&limit=${limit}&source=${source}`
    ),
  analytics: (params: {
    symbol_a: string;
    symbol_b: string;
    timeframe?: string;
    window?: number;
    regression_method?: string;
    run_kalman?: boolean;
    source?: string;
  }) => {
    const q = new URLSearchParams({
      symbol_a: params.symbol_a,
      symbol_b: params.symbol_b,
      timeframe: params.timeframe || "1m",
      window: String(params.window || 30),
      regression_method: params.regression_method || "OLS",
      run_kalman: String(!!params.run_kalman),
      source: params.source || "live",
    });
    return apiFetch<AnalyticsResponse>(`/api/analytics?${q.toString()}`);
  },
  analyticsHistory: (symbol_a: string, symbol_b: string, timeframe = "1m", limit = 200) =>
    apiFetch<AnalyticsHistoryResponse>(
      `/api/analytics/history?symbol_a=${symbol_a}&symbol_b=${symbol_b}&timeframe=${timeframe}&limit=${limit}`
    ),
  adfTest: (symbol_a: string, symbol_b: string, timeframe = "1m", window = 30) =>
    apiFetch<ADFResponse>(
      `/api/analytics/adf?symbol_a=${symbol_a}&symbol_b=${symbol_b}&timeframe=${timeframe}&window=${window}`,
      { method: "POST" }
    ),
  cointegrationTest: (symbol_a: string, symbol_b: string, timeframe = "1m") =>
    apiFetch<CointegrationResponse>(
      `/api/analytics/cointegration?symbol_a=${symbol_a}&symbol_b=${symbol_b}&timeframe=${timeframe}`,
      { method: "POST" }
    ),
  backtest: (body: {
    symbol_a: string;
    symbol_b: string;
    timeframe?: string;
    window?: number;
    entry_zscore?: number;
    exit_zscore?: number;
  }) =>
    apiFetch<BacktestResponse>(`/api/analytics/backtest`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  alerts: () => apiFetch<{ alerts: AlertConfig[] }>("/api/alerts"),
  createAlert: (body: Omit<AlertConfig, "id" | "created_at" | "triggered_count" | "last_triggered">) =>
    apiFetch(`/api/alerts`, { method: "POST", body: JSON.stringify(body) }),
  updateAlert: (id: number, body: Partial<Pick<AlertConfig, "name" | "threshold" | "is_active">>) =>
    apiFetch(`/api/alerts/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  deleteAlert: (id: number) => apiFetch(`/api/alerts/${id}`, { method: "DELETE" }),
  uploadOHLC: (file: File, symbol: string, timeframe = "1m") => {
    const form = new FormData();
    form.append("file", file);
    return apiFetch<UploadOHLCResponse>(
      `/api/upload-ohlc?symbol=${symbol}&timeframe=${timeframe}`,
      { method: "POST", body: form }
    );
  },
  exportAnalyticsUrl: (symbol_a: string, symbol_b: string, timeframe = "1m", limit = 500) =>
    `${API_BASE}/api/export?symbol_a=${symbol_a}&symbol_b=${symbol_b}&timeframe=${timeframe}&limit=${limit}`,
};
