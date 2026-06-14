"use client";
import { motion , useScroll, useTransform} from "framer-motion";

import { useCallback, useEffect, useMemo, useState ,useRef} from "react";
import { TopBar } from "@/components/TopBar";
import { Select } from "@/components/Select";
import { StatCard } from "@/components/StatCard";
import { PriceChart } from "@/components/PriceChart";
import { ZScoreChart } from "@/components/ZScoreChart";
import { ZScoreGauge } from "@/components/ZScoreGauge";
import { CorrelationChart } from "@/components/CorrelationChart";
import { Sidebar } from "@/components/Sidebar";
import { useLiveFeed } from "@/hooks/useLiveFeed";
import {
  api,
  ADFResponse,
  AlertConfig,
  AnalyticsHistoryPoint,
  AnalyticsResponse,
  BacktestResponse,
  CointegrationResponse,
  HealthResponse,
  LiveSnapshotResponse,
  OHLCBar,
} from "@/lib/api";
import {
  ArrowRightLeft,
  Bell,
  Database,
  Download,
  FlaskConical,
  GitCompareArrows,
  RefreshCw,
  Server,
  ShieldAlert,
  TrendingUp,
  Upload,
} from "lucide-react";

const TIMEFRAMES = ["1s", "1m", "5m"];
const WINDOWS = [20, 30, 60, 100];
const DATA_SOURCES = ["live", "upload"];
const ALERT_METRICS = ["zscore", "spread", "price"];
const ALERT_CONDITIONS = [">", "<", ">=", "<="];
const CHART_TYPES = ["price", "zscore", "correlation"] as const;

type ChartType = (typeof CHART_TYPES)[number];
type SectionId = "overview" | "charts" | "tests" | "alerts" | "data";

const SECTION_ITEMS: { id: SectionId; label: string; description: string }[] = [
  {
    id: "overview",
    label: "Pair overview",
    description: "Track spread, z-score and live price signals for the selected pair.",
  },
  {
    id: "charts",
    label: "Charts",
    description: "Compare the series visually and inspect momentum across different metrics.",
  },
  {
    id: "tests",
    label: "Quant tests",
    description: "Run stationarity, cointegration and mean-reversion diagnostics on demand.",
  },
  {
    id: "alerts",
    label: "Alerts",
    description: "Create rules and monitor live threshold triggers without distraction.",
  },
  {
    id: "data",
    label: "Data tools",
    description: "Upload historical datasets and export analytics history for reporting.",
  },
];

const cards = [
  {
    title: "Purpose",
    text: "Help traders and analysts identify mean-reversion opportunities and monitor live pair behavior."
  
  },
  {
    title: "Backtesting Engine",
    text: "Develop and backtest custom trading algorithms with historical data."
    ,
   
  },
  {
     title: "Experience",
    text: "Side navigation and a clean landing page let users choose what to inspect next.",
  },
];

function formatNumber(value: number | null | undefined, digits = 3) {
  return value != null && Number.isFinite(value) ? value.toFixed(digits) : "—";
}

function formatPercent(value: number | null | undefined) {
  return value != null && Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : "—";
}

function formatLarge(value: number | null | undefined) {
  return value != null && Number.isFinite(value)
    ? value.toLocaleString(undefined, { maximumFractionDigits: 2 })
    : "—";
}

function formatTimestamp(value: string | null | undefined) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

export default function Home() {
  const live = useLiveFeed();
  
 const timelineRef = useRef(null);

  const { scrollYProgress } = useScroll({
    target: timelineRef,
    offset: ["start 50%", "end 50%"],
  });

  const lineScale = useTransform(scrollYProgress, [0, 1], [0, 1]);


  const [symbols, setSymbols] = useState<string[]>(["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT"]);
  const [pairCount, setPairCount] = useState(0);
  const [symbolA, setSymbolA] = useState("BTCUSDT");
  const [symbolB, setSymbolB] = useState("ETHUSDT");
  const [timeframe, setTimeframe] = useState("1m");
  const [windowSize, setWindowSize] = useState(30);
  const [dataSource, setDataSource] = useState("live");

  const [analytics, setAnalytics] = useState<AnalyticsResponse | null>(null);
  const [barsA, setBarsA] = useState<OHLCBar[]>([]);
  const [barsB, setBarsB] = useState<OHLCBar[]>([]);
  const [history, setHistory] = useState<AnalyticsHistoryPoint[]>([]);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [liveSnapshot, setLiveSnapshot] = useState<LiveSnapshotResponse | null>(null);
  const [alerts, setAlerts] = useState<AlertConfig[]>([]);

  const [loading, setLoading] = useState(false);
  const [alertsLoading, setAlertsLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [dashboardError, setDashboardError] = useState<string | null>(null);
  const [testError, setTestError] = useState<string | null>(null);
  const [opsMessage, setOpsMessage] = useState<string | null>(null);

  const [adf, setAdf] = useState<ADFResponse | null>(null);
  const [coint, setCoint] = useState<CointegrationResponse | null>(null);
  const [backtest, setBacktest] = useState<BacktestResponse | null>(null);
  const [testLoading, setTestLoading] = useState<"adf" | "coint" | "backtest" | null>(null);
  const [entryZ, setEntryZ] = useState("2");
  const [exitZ, setExitZ] = useState("0");
  const [uploadFile, setUploadFile] = useState<File | null>(null);

  const [alertName, setAlertName] = useState("Z > 2");
  const [alertMetric, setAlertMetric] = useState("zscore");
  const [alertCondition, setAlertCondition] = useState(">");
  const [alertThreshold, setAlertThreshold] = useState("2");

  const [viewMode, setViewMode] = useState<"landing" | "dashboard">("landing");
  const [selectedSection, setSelectedSection] = useState<SectionId>("overview");
  const [chartType, setChartType] = useState<ChartType>("price");

  const latestBarA = barsA[barsA.length - 1] ?? null;
  const latestBarB = barsB[barsB.length - 1] ?? null;
  const liveAnalytics = live.getPairAnalytics(symbolA, symbolB, timeframe);

  const liveZ = liveAnalytics?.zscore ?? analytics?.spread?.current_zscore ?? null;
  const liveHedge = liveAnalytics?.hedge_ratio ?? analytics?.regression?.beta ?? null;
  const liveCorr = liveAnalytics?.correlation ?? analytics?.correlation?.current ?? null;
  const liveHalfLife = liveAnalytics?.half_life ?? analytics?.half_life?.bars ?? null;
  const livePriceA = live.prices[symbolA] ?? liveSnapshot?.prices?.[symbolA] ?? null;
  const livePriceB = live.prices[symbolB] ?? liveSnapshot?.prices?.[symbolB] ?? null;

  

  const priceDataA =
    analytics?.timestamps?.map((ts, i) => ({
      timestamp: ts,
      value: analytics.prices_a?.[i] ?? 0,
    })) ?? [];

  const priceDataB =
    analytics?.timestamps?.map((ts, i) => ({
      timestamp: ts,
      value: analytics.prices_b?.[i] ?? 0,
    })) ?? [];

  const zScoreData =
    analytics?.timestamps?.map((ts, i) => ({
      timestamp: ts,
      value: analytics.spread?.zscore_series?.[i] ?? null,
    })) ?? [];

  const corrData =
    analytics?.timestamps?.map((ts, i) => ({
      timestamp: ts,
      value: analytics.correlation?.series?.[i] ?? null,
    })) ?? [];

  const historyZData = history.map((point) => ({ timestamp: point.timestamp, value: point.zscore }));
  const historyCorrData = history.map((point) => ({ timestamp: point.timestamp, value: point.correlation }));

  const topLivePairs = useMemo(() => {
    return [...(liveSnapshot?.analytics ?? [])]
      .filter((item) => item.timeframe === timeframe)
      .sort((a, b) => Math.abs(b.zscore ?? 0) - Math.abs(a.zscore ?? 0))
      .slice(0, 4);
  }, [liveSnapshot, timeframe]);

  const loadAlerts = useCallback(async () => {
    setAlertsLoading(true);
    try {
      const res = await api.alerts();
      setAlerts(res.alerts);
    } catch (error) {
      setOpsMessage(error instanceof Error ? error.message : "Could not load alerts.");
    } finally {
      setAlertsLoading(false);
    }
  }, []);

  const loadMetadata = useCallback(async () => {
    const [symbolsRes, pairsRes] = await Promise.allSettled([api.symbols(), api.pairs()]);
    if (symbolsRes.status === "fulfilled" && symbolsRes.value.symbols?.length) {
      setSymbols(symbolsRes.value.symbols);
    }
    if (pairsRes.status === "fulfilled") {
      setPairCount(pairsRes.value.count);
    }
  }, []);

  const loadDashboard = useCallback(async () => {
    setLoading(true);
    setDashboardError(null);

    const [analyticsRes, barsARes, barsBRes, historyRes, healthRes, liveRes] =
      await Promise.allSettled([
        api.analytics({
          symbol_a: symbolA,
          symbol_b: symbolB,
          timeframe,
          window: windowSize,
          source: dataSource,
        }),
        api.bars(symbolA, timeframe, 180, dataSource),
        api.bars(symbolB, timeframe, 180, dataSource),
        api.analyticsHistory(symbolA, symbolB, timeframe, 120),
        api.health(),
        api.live(),
      ]);

    if (analyticsRes.status === "fulfilled") {
      setAnalytics(analyticsRes.value);
    } else {
      setAnalytics(null);
      setDashboardError(
        analyticsRes.reason instanceof Error
          ? analyticsRes.reason.message
          : "Could not load analytics."
      );
    }

    if (barsARes.status === "fulfilled") {
      setBarsA(barsARes.value.bars);
    }
    if (barsBRes.status === "fulfilled") {
      setBarsB(barsBRes.value.bars);
    }
    if (historyRes.status === "fulfilled") {
      setHistory([...historyRes.value.history].reverse());
    }
    if (healthRes.status === "fulfilled") {
      setHealth(healthRes.value);
    }
    if (liveRes.status === "fulfilled") {
      setLiveSnapshot(liveRes.value);
    }

    setLoading(false);
  }, [dataSource, symbolA, symbolB, timeframe, windowSize]);

  useEffect(() => {
    void loadMetadata();
    void loadAlerts();
  }, [loadAlerts, loadMetadata]);

  useEffect(() => {
    if (viewMode !== "dashboard") {
      return;
    }

    void loadDashboard();
    const interval = setInterval(() => {
      void loadDashboard();
    }, 15000);

    return () => clearInterval(interval);
  }, [loadDashboard, viewMode]);

  function swapPair() {
    setSymbolA(symbolB);
    setSymbolB(symbolA);
  }

  async function runAdf() {
    setTestLoading("adf");
    setTestError(null);
    try {
      const result = await api.adfTest(symbolA, symbolB, timeframe, windowSize);
      setAdf(result);
    } catch (error) {
      setTestError(error instanceof Error ? error.message : "ADF test failed.");
    } finally {
      setTestLoading(null);
    }
  }

  async function runCointegration() {
    setTestLoading("coint");
    setTestError(null);
    try {
      const result = await api.cointegrationTest(symbolA, symbolB, timeframe);
      setCoint(result);
    } catch (error) {
      setTestError(error instanceof Error ? error.message : "Cointegration test failed.");
    } finally {
      setTestLoading(null);
    }
  }

  async function runBacktest() {
    setTestLoading("backtest");
    setTestError(null);
    try {
      const result = await api.backtest({
        symbol_a: symbolA,
        symbol_b: symbolB,
        timeframe,
        window: windowSize,
        entry_zscore: Number(entryZ),
        exit_zscore: Number(exitZ),
      });
      setBacktest(result);
    } catch (error) {
      setTestError(error instanceof Error ? error.message : "Backtest failed.");
    } finally {
      setTestLoading(null);
    }
  }

  async function createAlert() {
    setOpsMessage(null);
    try {
      await api.createAlert({
        name: alertName,
        symbol_a: symbolA,
        symbol_b: alertMetric === "price" ? null : symbolB,
        metric: alertMetric as AlertConfig["metric"],
        condition: alertCondition as AlertConfig["condition"],
        threshold: Number(alertThreshold),
        is_active: true,
      });
      setOpsMessage("Alert created.");
      await loadAlerts();
    } catch (error) {
      setOpsMessage(error instanceof Error ? error.message : "Alert creation failed.");
    }
  }

  async function toggleAlert(alert: AlertConfig) {
    setOpsMessage(null);
    try {
      await api.updateAlert(alert.id, { is_active: !alert.is_active });
      await loadAlerts();
    } catch (error) {
      setOpsMessage(error instanceof Error ? error.message : "Alert update failed.");
    }
  }

  async function removeAlert(id: number) {
    setOpsMessage(null);
    try {
      await api.deleteAlert(id);
      await loadAlerts();
    } catch (error) {
      setOpsMessage(error instanceof Error ? error.message : "Alert delete failed.");
    }
  }

  async function uploadOHLC() {
    if (!uploadFile) return;
    setUploading(true);
    setOpsMessage(null);
    try {
      const result = await api.uploadOHLC(uploadFile, symbolA, timeframe);
      setOpsMessage(`Uploaded ${result.rows_inserted} rows from ${result.filename}.`);
      setDataSource("upload");
      await loadDashboard();
    } catch (error) {
      setOpsMessage(error instanceof Error ? error.message : "Upload failed.");
    } finally {
      setUploading(false);
    }
  }

  const noData = analytics?.status && analytics.status !== "ok" && analytics.status !== "live_cache";
  const exportUrl = api.exportAnalyticsUrl(symbolA, symbolB, timeframe, 500);

  const selectedNav = SECTION_ITEMS.map((item) => ({ id: item.id, label: item.label }));

  const openDashboard = useCallback((section: SectionId) => {
    setSelectedSection(section);
    setViewMode("dashboard");
  }, []);

  const defaultContent = (
    <section className="rounded-3xl border border-[var(--border-soft)] bg-[var(--bg-card)] p-6">
      <div className="flex flex-col gap-4">
        <div className="space-y-3">
          <p className="text-sm uppercase tracking-[0.18em]" style={{ color: "var(--text-muted)" }}>
            Dashboard overview
          </p>
          <h2 className="text-3xl font-semibold">Start exploring your selected pair.</h2>
          <p className="text-sm leading-7" style={{ color: "var(--text-secondary)" }}>
            Select a section from the left menu to focus on one set of insights at a time. This layout keeps the experience clean while still preserving the same backend analytics and live signals.
          </p>
        </div>

        <div className="grid gap-4 sm:grid-cols-2">
          <div className="rounded-3xl border border-[var(--border-soft)] bg-[var(--bg-elevated)] p-5">
            <p className="text-xs uppercase tracking-[0.16em]" style={{ color: "var(--text-muted)" }}>
              Current pair
            </p>
            <p className="mt-2 text-lg font-semibold">{symbolA}/{symbolB}</p>
            <p className="mt-1 text-sm" style={{ color: "var(--text-secondary)" }}>
              {timeframe} · {dataSource === "live" ? "Live stream" : "Uploaded dataset"}
            </p>
          </div>
          <div className="rounded-3xl border border-[var(--border-soft)] bg-[var(--bg-elevated)] p-5">
            <p className="text-xs uppercase tracking-[0.16em]" style={{ color: "var(--text-muted)" }}>
              Live signal
            </p>
            <p className="mt-2 text-lg font-semibold">Z-score {formatNumber(liveZ, 3)}</p>
            <p className="mt-1 text-sm" style={{ color: "var(--text-secondary)" }}>
              {liveZ != null ? "Signal updated from live pair feed" : "Waiting for live analytics"}
            </p>
          </div>
        </div>
      </div>
    </section>
  );

  return (
    <div className="w-full flex flex-col min-h-screen">
      <TopBar connected={live.connected} nav={viewMode === "dashboard" ? selectedNav : []} />

      {viewMode === "landing" ? (
        <main className="flex-1 px-6 pt-6 flex flex-col gap-10 pb-6">
        
            <div className="display-flex  justify-center align-items-center m-10">
              <div className="space-y-6 mt-10">
                <span className="inline-flex items-center gap-2 rounded-full px-4 py-2 text-xs font-semibold tracking-[0.18em]" style={{ background: "rgba(255, 122, 48, 0.12)", color: "var(--orange)" }}>
                  QUANT DASHBOARD
                </span>
                <div className="space-y-4">
                  <h1 className="text-4xl font-semibold leading-tight">Quant Analytics, Backtesting & Live Signals — Simplified.</h1>
                  <p className="max-w-2xl mt-5 text-sm leading-7" style={{ color: "var(--text-secondary)" }}>
                  Explore market relationships beyond price charts. Analyze spreads, correlations, cointegration, and mean-reversion signals, create real-time alerts, and export historical datasets. 
                  Test ideas with custom algorithms, run strategy backtests, and move from research to execution without switching tools.
                  </p>
                </div>
                <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3 m-20  mt-30 mb-50 ">
                      {cards.map((card, index) => (
                        <motion.div
                          key={card.title}
                          ref={timelineRef}
                          initial={{ opacity: 0, y: 30 }}
                          animate={{ opacity: 1, y: 0 }}
                          transition={{
                            duration: 0.6,
                            delay: index * 0.3,
                          }}
                          className="rounded-3xl border border-[var(--border-soft)] bg-[var(--bg-elevated)] p-20"
                        >
                          <p
                            className="text-xs uppercase tracking-[0.18em]"
                            style={{ color: "var(--text-muted)" }}
                          >
                            {card.title}
                          </p>
                          <p
                            className="mt-3 text-sm"
                            style={{ color: "var(--text-primary)" }}
                          >
                            {card.text}
                          </p>
                        </motion.div>
                      ))}
                </div>
             </div>
               <motion.div
                ref={timelineRef}
                initial={{ opacity: 0, y: 30 }}
                whileInView={{ opacity: 1, y: 0 }}
                viewport={{ once: false }}
                transition={{ duration: 0.6 }}
                className="relative mx-auto max-w-4xl rounded-[28px] border border-[var(--border-soft)] bg-[var(--bg-elevated)] p-6 sm:p-10"
              >
                <p className="mb-10 text-center text-xl font-semibold">
                  Quick Start
                </p>

                {/* Timeline Line */}
                <div className="absolute left-[42px] top-[110px] bottom-[60px] w-[2px] bg-orange-500/20">
                  <motion.div
                    style={{
                      scaleY: lineScale,
                      transformOrigin: "top",
                    }}
                    className="h-full w-full bg-orange-500"
                  />
                </div>

                <div className="relative flex flex-col gap-8">
                  {SECTION_ITEMS.map((item) => (
                    <motion.div
                      key={item.id}
                      initial={{
                        opacity: 0,
                        x: 50,
                      }}
                      whileInView={{
                        opacity: 1,
                        x: 0,
                      }}
                      viewport={{
                        once: false,
                        amount: 0.4,
                      }}
                      transition={{
                        duration: 0.6,
                      }}
                      
                      className="grid grid-cols-[50px_1fr] gap-4"
                    >
                      {/* Dot */}
                      <div className="flex justify-center">
                        <motion.div
                          initial={{
                            scale: 0,
                            opacity: 0,
                          }}
                          whileInView={{
                            scale: 1,
                            opacity: 1,
                          }}
                          viewport={{
                            once: false,
                            amount: 0.6,
                          }}
                          transition={{
                            type: "spring",
                            stiffness: 300,
                            damping: 20,
                          }}
                          className="relative z-10 h-4 w-4 rounded-full bg-orange-500 shadow-[0_0_15px_rgba(255,122,48,0.8)]"
                        />
                      </div>

                      {/* Card */}
                      <motion.button
                        type="button"
                        onClick={() => openDashboard(item.id)}
                        initial={{
                          opacity: 0,
                          y: 30,
                        }}
                        whileInView={{
                          opacity: 1,
                          y: 0,
                        }}
                        viewport={{
                          once: false,
                          amount: 0.5,
                        }}
                        transition={{
                          duration: 0.5,
                        }}
                        className="group relative w-full m-3 rounded-3xl border border-[var(--border-soft)] bg-[var(--bg-card)] px-5 py-4 text-left transition-all duration-300 hover:translate-x-1 hover:border-orange-500/40"
                      >
                        <div className="font-medium text-[var(--text-primary)]">
                          {item.label}
                        </div>

                        <p className="mt-1 text-sm text-[var(--text-secondary)]">
                          {item.description}
                        </p>
                      </motion.button>
                    </motion.div>
                  ))}
                </div>
              </motion.div>
                    
            </div>

        <section className="flex flex-col items-center gap-6">
            {/* Sample Controls */}
            <div className="w-full max-w-2xl mt-20 rounded-3xl border border-[var(--border-soft)] bg-[var(--bg-card)] p-6">
              <p
                className="text-center text-xs uppercase tracking-[0.18em]"
                style={{ color: "var(--text-muted)" }}
              >
                Sample Controls
              </p>

              <div className="mt-6 space-y-4">
                <Select
                  label="Symbol A"
                  value={symbolA}
                  options={symbols}
                  onChange={setSymbolA}
                />

                <Select
                  label="Symbol B"
                  value={symbolB}
                  options={symbols}
                  onChange={setSymbolB}
                />

                <div className="flex justify-center">
                  <button
                    onClick={swapPair}
                    className="inline-flex items-center gap-2 rounded-2xl px-4 py-3 text-sm font-medium"
                    style={{
                      background: "var(--orange)",
                      color: "#1a1208",
                    }}
                  >
                    Swap Pair
                  </button>
                </div>
                <div>

                </div>
              </div>
            </div>


            {/* Features */}
            <div className="w-full max-w-2xl p-22  mt-30 mb-20 rounded-3xl border border-[var(--border-soft)] bg-[var(--bg-card)] p-6">
              <p
                className="text-center text-xs uppercase tracking-[0.18em]"
                style={{ color: "var(--text-muted)" }}
              >
                Features 
              </p>

              <ul
                className="mt-6 space-y-3 text-sm text-center"
                style={{ color: "var(--text-secondary)" }}
              >
                <li>Live pair prices, spread behavior, and z-score signals.</li>
                <li>Correlation and mean reversion readiness over a chosen timeframe.</li>
                <li>Diagnostic tests for cointegration, stationarity, and strategy performance.</li>
                <li>Alerts and export tools for operational monitoring.</li>
              </ul>
            </div>
          </section>
        </main>
      ) : (
        <main className="flex-1 px-6 pt-6 grid gap-6 lg:grid-cols-[260px_minmax(0,1fr)]">
          <Sidebar items={SECTION_ITEMS} selectedId={selectedSection} onSelect={setSelectedSection} />

          <div className="space-y-6">
            <section className="rounded-[32px] border border-[var(--border-soft)] bg-[var(--bg-card)] p-6">
              <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
                <div className="space-y-3">
                  <p className="text-xs uppercase tracking-[0.18em]" style={{ color: "var(--text-muted)" }}>
                    {SECTION_ITEMS.find((item) => item.id === selectedSection)?.label ?? "Dashboard"}
                  </p>
                  <h2 className="text-3xl font-semibold">Selected view</h2>
                  <p className="max-w-2xl text-sm leading-7" style={{ color: "var(--text-secondary)" }}>
                    Only the chosen section is visible here. Use the sidebar and top nav to explore one metric set at a time.
                  </p>
                </div>

                <div className="grid gap-3 sm:grid-cols-2 xl:auto-cols-fr">
                  <button
                    type="button"
                    onClick={() => openDashboard("overview")}
                    className="rounded-2xl px-4 py-3 text-sm font-medium"
                    style={{ background: "var(--bg-elevated)", color: "var(--text-primary)", border: "1px solid var(--border-soft)" }}
                  >
                    Overview
                  </button>
                  <button
                    type="button"
                    onClick={() => setViewMode("landing")}
                    className="rounded-2xl px-4 py-3 text-sm font-medium"
                    style={{ background: "var(--bg-elevated)", color: "var(--text-secondary)", border: "1px solid var(--border-soft)" }}
                  >
                    Back to landing
                  </button>
                </div>
              </div>

              <div className="mt-6 grid gap-4 md:grid-cols-2 xl:grid-cols-4">
                <StatCard label="Live price A" value={formatLarge(livePriceA)} accent />
                <StatCard label="Live price B" value={formatLarge(livePriceB)} accent />
                <StatCard label="Z-score" value={formatNumber(liveZ, 3)} tone={liveZ != null && Math.abs(liveZ) >= 2 ? "warning" : "default"} />
                <StatCard label="Correlation" value={formatNumber(liveCorr, 3)} tone={liveCorr != null && Math.abs(liveCorr) > 0.7 ? "positive" : "muted"} />
              </div>
            </section>

            {selectedSection === "overview" && (
              <section className="space-y-6">
                <div className="rounded-[32px] border border-[var(--border-soft)] bg-[var(--bg-card)] p-6">
                  <div className="flex flex-col gap-4 xl:flex-row xl:items-end xl:justify-between">
                    <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-[minmax(0,1fr)_220px]">
                      <Select label="Symbol A" value={symbolA} options={symbols} onChange={setSymbolA} />
                      <Select label="Symbol B" value={symbolB} options={symbols} onChange={setSymbolB} />
                      <Select label="Timeframe" value={timeframe} options={TIMEFRAMES} onChange={setTimeframe} />
                      <Select label="Window" value={String(windowSize)} options={WINDOWS.map(String)} onChange={(value) => setWindowSize(Number(value))} />
                      <Select label="Data source" value={dataSource} options={DATA_SOURCES} onChange={setDataSource} />
                    </div>
                    <div className="flex flex-col gap-2">
                      <button
                        onClick={() => void loadDashboard()}
                        className="inline-flex items-center gap-2 rounded-2xl px-4 py-3 text-sm font-semibold"
                        style={{ background: "var(--orange)", color: "#1a1208" }}
                      >
                        <RefreshCw size={16} className={loading ? "animate-spin" : ""} />
                        Refresh data
                      </button>
                      <p className="text-xs" style={{ color: "var(--text-secondary)" }}>
                        {pairCount} total pairs tracked · {symbols.length} symbols available
                      </p>
                    </div>
                  </div>
                </div>

                {dashboardError && (
                  <div className="rounded-3xl border border-[var(--danger)] bg-[rgba(232,93,74,0.12)] p-5 text-sm" style={{ color: "var(--danger)" }}>
                    {dashboardError}
                  </div>
                )}

                <div className="grid gap-4 xl:grid-cols-[420px_minmax(0,1fr)]">
                  <div className="rounded-[32px] border border-[var(--border-soft)] bg-[var(--bg-card)] p-6">
                    <div className="flex items-center justify-between gap-4 mb-4">
                      <div>
                        <p className="text-xs uppercase tracking-[0.18em]" style={{ color: "var(--text-muted)" }}>
                          Signal card
                        </p>
                        <h3 className="mt-2 text-lg font-semibold">Z-score gauge</h3>
                      </div>
                      <span className="text-xs tnum" style={{ color: "var(--text-secondary)" }}>
                        {timeframe}
                      </span>
                    </div>
                    <ZScoreGauge value={liveZ ?? 0} threshold={2} />
                    <div className="mt-5 grid gap-3 text-sm">
                      <div className="rounded-2xl bg-[var(--bg-elevated)] p-4" style={{ border: "1px solid var(--border-soft)" }}>
                        <p className="text-[11px] uppercase tracking-[0.14em]" style={{ color: "var(--text-muted)" }}>
                          Hedge ratio
                        </p>
                        <p className="mt-2 font-medium tnum">{formatNumber(liveHedge, 4)}</p>
                      </div>
                      <div className="rounded-2xl bg-[var(--bg-elevated)] p-4" style={{ border: "1px solid var(--border-soft)" }}>
                        <p className="text-[11px] uppercase tracking-[0.14em]" style={{ color: "var(--text-muted)" }}>
                          Recent half-life
                        </p>
                        <p className="mt-2 font-medium tnum">{liveHalfLife != null ? liveHalfLife.toFixed(1) : "—"} bars</p>
                      </div>
                    </div>
                  </div>

                  <div className="rounded-[32px] border border-[var(--border-soft)] bg-[var(--bg-card)] p-6">
                    <div className="flex items-center justify-between gap-4 mb-4">
                      <div>
                        <p className="text-xs uppercase tracking-[0.18em]" style={{ color: "var(--text-muted)" }}>
                          Market pulse
                        </p>
                        <h3 className="mt-2 text-lg font-semibold">Price series</h3>
                      </div>
                      <span className="text-xs tnum" style={{ color: "var(--text-secondary)" }}>
                        {symbolA}
                      </span>
                    </div>
                    <PriceChart data={priceDataA} label={symbolA} color="var(--orange)" />
                  </div>
                </div>

                <section className="rounded-[32px] border border-[var(--border-soft)] bg-[var(--bg-card)] p-6">
                  <div className="flex items-center justify-between gap-4 mb-4">
                    <div>
                      <p className="text-xs uppercase tracking-[0.18em]" style={{ color: "var(--text-muted)" }}>
                        Live opportunities
                      </p>
                      <h3 className="mt-2 text-lg font-semibold">Top pair snapshots</h3>
                    </div>
                    <span className="text-xs tnum" style={{ color: "var(--text-secondary)" }}>
                      {timeframe}
                    </span>
                  </div>
                  <div className="grid gap-3">
                    {topLivePairs.length > 0 ? (
                      topLivePairs.map((item) => (
                        <button
                          key={`${item.symbol_a}-${item.symbol_b}-${item.timeframe}`}
                          onClick={() => {
                            setSymbolA(item.symbol_a);
                            setSymbolB(item.symbol_b);
                          }}
                          className="w-full rounded-3xl p-4 text-left transition-colors"
                          style={{ background: "var(--bg-elevated)", border: "1px solid var(--border-soft)" }}
                        >
                          <div className="flex items-center justify-between gap-4">
                            <div className="font-medium">{item.symbol_a}/{item.symbol_b}</div>
                            <span className="tnum">{formatNumber(item.zscore, 3)}</span>
                          </div>
                          <div className="mt-2 flex flex-wrap gap-3 text-sm" style={{ color: "var(--text-secondary)" }}>
                            <span>corr {formatNumber(item.correlation, 3)}</span>
                            <span>half-life {formatNumber(item.half_life, 1)}</span>
                          </div>
                        </button>
                      ))
                    ) : (
                      <p className="text-sm" style={{ color: "var(--text-muted)" }}>
                        Live analytics will arrive here once the backend computes pair snapshots.
                      </p>
                    )}
                  </div>
                </section>
              </section>
            )}

            {selectedSection === "charts" && (
              <section className="space-y-6">
                <div className="rounded-[32px] border border-[var(--border-soft)] bg-[var(--bg-card)] p-6">
                  <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
                    <div>
                      <p className="text-xs uppercase tracking-[0.18em]" style={{ color: "var(--text-muted)" }}>
                        Chart explorer
                      </p>
                      <h3 className="mt-2 text-lg font-semibold">Choose the view</h3>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {CHART_TYPES.map((type) => (
                        <button
                          key={type}
                          type="button"
                          onClick={() => setChartType(type)}
                          className="rounded-2xl px-4 py-2 text-sm font-medium transition-colors"
                          style={{
                            background: chartType === type ? "var(--orange)" : "var(--bg-elevated)",
                            border: "1px solid var(--border-soft)",
                            color: chartType === type ? "#1a1208" : "var(--text-primary)",
                          }}
                        >
                          {type === "price" ? "Price" : type === "zscore" ? "Z-score" : "Correlation"}
                        </button>
                      ))}
                    </div>
                  </div>
                </div>

                <div className="rounded-[32px] border border-[var(--border-soft)] bg-[var(--bg-card)] p-6">
                  {chartType === "price" ? (
                    <PriceChart data={priceDataA} label={symbolA} color="var(--orange)" />
                  ) : chartType === "zscore" ? (
                    <ZScoreChart data={zScoreData} threshold={2} />
                  ) : (
                    <CorrelationChart data={corrData} />
                  )}
                </div>

                <div className="rounded-[32px] border border-[var(--border-soft)] bg-[var(--bg-card)] p-6 text-sm" style={{ color: "var(--text-secondary)" }}>
                  <p className="font-semibold">Why this matters</p>
                  <p className="mt-3">
                    The price chart shows the raw asset behavior. The z-score chart surfaces relative divergence from the modeled spread, and the correlation chart helps confirm whether the pair is moving together.
                  </p>
                </div>
              </section>
            )}

            {selectedSection === "tests" && (
              <section className="space-y-6">
                <div className="rounded-[32px] border border-[var(--border-soft)] bg-[var(--bg-card)] p-6 text-sm" style={{ color: "var(--text-secondary)" }}>
                  <p className="font-semibold">Diagnostics mode</p>
                  <p className="mt-3">
                    Run individual analytics checks only when you want them. These tools help verify whether the current pair is stationary and suitable for mean reversion strategies.
                  </p>
                </div>

                <div className="grid gap-4 xl:grid-cols-3">
                  <div className="rounded-[28px] border border-[var(--border-soft)] bg-[var(--bg-elevated)] p-5">
                    <div className="flex items-center justify-between mb-3">
                      <p className="font-medium">ADF stationarity</p>
                      <button
                        onClick={runAdf}
                        disabled={testLoading === "adf"}
                        className="rounded-xl px-3 py-1.5 text-xs font-semibold"
                        style={{
                          background: "var(--orange-wash)",
                          color: "var(--orange-bright)",
                          border: "1px solid var(--orange-dim)",
                        }}
                      >
                        {testLoading === "adf" ? "Running…" : "Run"}
                      </button>
                    </div>
                    {adf ? (
                      <div className="space-y-3 text-sm">
                        <div className="flex justify-between"><span style={{ color: "var(--text-secondary)" }}>Statistic</span><span className="tnum">{adf.adf_statistic.toFixed(4)}</span></div>
                        <div className="flex justify-between"><span style={{ color: "var(--text-secondary)" }}>p-value</span><span className="tnum">{adf.p_value.toFixed(4)}</span></div>
                        <div className="rounded-2xl border px-3 py-2 text-xs" style={{ background: adf.is_stationary ? "var(--orange-wash)" : "rgba(232,93,74,0.1)", color: adf.is_stationary ? "var(--orange-bright)" : "var(--danger)", borderColor: adf.is_stationary ? "var(--orange-dim)" : "var(--danger)" }}>
                          {adf.interpretation}
                        </div>
                      </div>
                    ) : (
                      <p className="text-sm" style={{ color: "var(--text-muted)" }}>
                        Tests whether the spread is stationary and tradeable as a mean-reverting residual.
                      </p>
                    )}
                  </div>

                  <div className="rounded-[28px] border border-[var(--border-soft)] bg-[var(--bg-elevated)] p-5">
                    <div className="flex items-center justify-between mb-3">
                      <p className="font-medium">Cointegration</p>
                      <button
                        onClick={runCointegration}
                        disabled={testLoading === "coint"}
                        className="rounded-xl px-3 py-1.5 text-xs font-semibold"
                        style={{
                          background: "var(--orange-wash)",
                          color: "var(--orange-bright)",
                          border: "1px solid var(--orange-dim)",
                        }}
                      >
                        {testLoading === "coint" ? "Running…" : "Run"}
                      </button>
                    </div>
                    {coint ? (
                      <div className="space-y-3 text-sm">
                        <div className="flex justify-between"><span style={{ color: "var(--text-secondary)" }}>Statistic</span><span className="tnum">{coint.coint_statistic.toFixed(4)}</span></div>
                        <div className="flex justify-between"><span style={{ color: "var(--text-secondary)" }}>p-value</span><span className="tnum">{coint.p_value.toFixed(4)}</span></div>
                        <div className="rounded-2xl border px-3 py-2 text-xs" style={{ background: coint.is_cointegrated ? "var(--orange-wash)" : "rgba(232,93,74,0.1)", color: coint.is_cointegrated ? "var(--orange-bright)" : "var(--danger)", borderColor: coint.is_cointegrated ? "var(--orange-dim)" : "var(--danger)" }}>
                          {coint.interpretation}
                        </div>
                      </div>
                    ) : (
                      <p className="text-sm" style={{ color: "var(--text-muted)" }}>
                        Engle-Granger test for a stable long-run equilibrium relationship.
                      </p>
                    )}
                  </div>

                  <div className="rounded-[28px] border border-[var(--border-soft)] bg-[var(--bg-elevated)] p-5">
                    <div className="flex items-center justify-between mb-3">
                      <p className="font-medium">Mean-reversion backtest</p>
                      <button
                        onClick={runBacktest}
                        disabled={testLoading === "backtest"}
                        className="rounded-xl px-3 py-1.5 text-xs font-semibold"
                        style={{
                          background: "var(--orange-wash)",
                          color: "var(--orange-bright)",
                          border: "1px solid var(--orange-dim)",
                        }}
                      >
                        {testLoading === "backtest" ? "Running…" : "Run"}
                      </button>
                    </div>
                    <div className="grid gap-3 text-sm">
                      <label className="flex flex-col gap-2 text-xs" style={{ color: "var(--text-muted)" }}>
                        Entry Z
                        <input
                          value={entryZ}
                          onChange={(event) => setEntryZ(event.target.value)}
                          className="rounded-2xl border px-3 py-2 bg-[var(--bg-card)] text-sm tnum"
                          style={{ borderColor: "var(--border)", color: "var(--text-primary)" }}
                        />
                      </label>
                      <label className="flex flex-col gap-2 text-xs" style={{ color: "var(--text-muted)" }}>
                        Exit Z
                        <input
                          value={exitZ}
                          onChange={(event) => setExitZ(event.target.value)}
                          className="rounded-2xl border px-3 py-2 bg-[var(--bg-card)] text-sm tnum"
                          style={{ borderColor: "var(--border)", color: "var(--text-primary)" }}
                        />
                      </label>
                      {backtest ? (
                        <div className="space-y-2 text-sm">
                          <div className="flex justify-between"><span style={{ color: "var(--text-secondary)" }}>Trades</span><span className="tnum">{backtest.trade_count}</span></div>
                          <div className="flex justify-between"><span style={{ color: "var(--text-secondary)" }}>Win rate</span><span className="tnum">{formatPercent(backtest.win_rate)}</span></div>
                          <div className="flex justify-between"><span style={{ color: "var(--text-secondary)" }}>Return</span><span className="tnum">{formatNumber(backtest.total_return, 4)}</span></div>
                        </div>
                      ) : (
                        <p className="text-sm" style={{ color: "var(--text-muted)" }}>
                          Runs a lightweight rule-based z-score entry/exit strategy for the chosen pair.
                        </p>
                      )}
                    </div>
                  </div>
                </div>
                {testError && (
                  <div className="rounded-3xl border border-[var(--danger)] bg-[rgba(232,93,74,0.12)] p-5 text-sm" style={{ color: "var(--danger)" }}>
                    {testError}
                  </div>
                )}
              </section>
            )}

            {selectedSection === "alerts" && (
              <section className="space-y-6">
                <div className="rounded-[32px] border border-[var(--border-soft)] bg-[var(--bg-card)] p-6">
                  <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
                    <div>
                      <p className="text-xs uppercase tracking-[0.18em]" style={{ color: "var(--text-muted)" }}>
                        Alert center
                      </p>
                      <h3 className="mt-2 text-lg font-semibold">Create and manage rules</h3>
                    </div>
                    <span className="text-xs tnum" style={{ color: "var(--text-secondary)" }}>
                      {alerts.length} saved rules
                    </span>
                  </div>

                  <div className="grid gap-4 xl:grid-cols-2 mt-4">
                    <label className="flex flex-col gap-2 text-xs" style={{ color: "var(--text-muted)" }}>
                      Alert name
                      <input
                        value={alertName}
                        onChange={(event) => setAlertName(event.target.value)}
                        className="rounded-2xl border px-3 py-2 bg-[var(--bg-elevated)] text-sm"
                        style={{ borderColor: "var(--border)", color: "var(--text-primary)" }}
                      />
                    </label>
                    <Select label="Metric" value={alertMetric} options={ALERT_METRICS} onChange={setAlertMetric} />
                    <Select label="Condition" value={alertCondition} options={ALERT_CONDITIONS} onChange={setAlertCondition} />
                    <label className="flex flex-col gap-2 text-xs" style={{ color: "var(--text-muted)" }}>
                      Threshold
                      <input
                        value={alertThreshold}
                        onChange={(event) => setAlertThreshold(event.target.value)}
                        className="rounded-2xl border px-3 py-2 bg-[var(--bg-elevated)] text-sm tnum"
                        style={{ borderColor: "var(--border)", color: "var(--text-primary)" }}
                      />
                    </label>
                  </div>

                  <button
                    onClick={createAlert}
                    className="mt-4 rounded-2xl px-4 py-3 text-sm font-semibold"
                    style={{ background: "var(--orange)", color: "#1a1208" }}
                  >
                    Create alert for {symbolA}/{alertMetric === "price" ? "spot" : symbolB}
                  </button>
                </div>

                <div className="rounded-[32px] border border-[var(--border-soft)] bg-[var(--bg-card)] p-6">
                  <div className="flex items-center justify-between gap-4 mb-4">
                    <div>
                      <p className="text-xs uppercase tracking-[0.18em]" style={{ color: "var(--text-muted)" }}>
                        Live alerts
                      </p>
                      <h3 className="mt-2 text-lg font-semibold">Triggered events</h3>
                    </div>
                    <span className="text-xs tnum" style={{ color: "var(--text-secondary)" }}>
                      Live stream
                    </span>
                  </div>

                  <div className="grid gap-3">
                    {live.alerts.length > 0 ? (
                      live.alerts.map((item, index) => (
                        <div
                          key={`${item.alert_id}-${item.timestamp}-${index}`}
                          className="rounded-3xl border border-[var(--border-soft)] bg-[var(--bg-elevated)] p-4"
                        >
                          <div className="flex items-center justify-between gap-3 text-sm">
                            <div className="flex items-center gap-2">
                              <span className="pulse-dot" />
                              <span className="font-medium">{item.alert_name}</span>
                            </div>
                            <span className="tnum" style={{ color: "var(--orange-bright)" }}>
                              {item.current_value.toFixed(3)}
                            </span>
                          </div>
                          <p className="mt-2 text-xs" style={{ color: "var(--text-secondary)" }}>
                            {item.symbol_a}/{item.symbol_b} · {item.metric} {item.condition} {item.threshold}
                          </p>
                        </div>
                      ))
                    ) : (
                      <p className="text-sm" style={{ color: "var(--text-muted)" }}>
                        Triggered alerts will appear here as the backend evaluates your rules.
                      </p>
                    )}
                  </div>
                </div>
              </section>
            )}

            {selectedSection === "data" && (
              <section className="space-y-6">
                <div className="rounded-[32px] border border-[var(--border-soft)] bg-[var(--bg-card)] p-6 text-sm" style={{ color: "var(--text-secondary)" }}>
                  <p className="font-semibold">Data operations</p>
                  <p className="mt-3">
                    Upload historical OHLC data to evaluate the pair offline, or export analytics history for external analysis and reporting.
                  </p>
                </div>

                <div className="grid gap-4 xl:grid-cols-2">
                  <div className="rounded-[32px] border border-[var(--border-soft)] bg-[var(--bg-elevated)] p-6">
                    <div className="flex items-center justify-between gap-4 mb-4">
                      <div>
                        <p className="text-xs uppercase tracking-[0.18em]" style={{ color: "var(--text-muted)" }}>
                          Upload OHLC
                        </p>
                        <h3 className="mt-2 text-lg font-semibold">Offline dataset</h3>
                      </div>
                      <Upload size={20} color="var(--orange)" />
                    </div>
                    <p className="text-sm" style={{ color: "var(--text-secondary)" }}>
                      Use a CSV file to override the live source and compare the same analytics on your own history.
                    </p>
                    <input
                      type="file"
                      accept=".csv"
                      onChange={(event) => setUploadFile(event.target.files?.[0] ?? null)}
                      className="mt-5 w-full rounded-2xl border px-4 py-3 bg-[var(--bg-card)] text-sm"
                      style={{ borderColor: "var(--border)", color: "var(--text-primary)" }}
                    />
                    <button
                      onClick={uploadOHLC}
                      disabled={!uploadFile || uploading}
                      className="mt-4 rounded-2xl px-4 py-3 text-sm font-semibold"
                      style={{ background: "var(--orange)", color: "#1a1208" }}
                    >
                      {uploading ? "Uploading…" : "Upload OHLC"}
                    </button>
                  </div>

                  <div className="rounded-[32px] border border-[var(--border-soft)] bg-[var(--bg-elevated)] p-6">
                    <div className="flex items-center justify-between gap-4 mb-4">
                      <div>
                        <p className="text-xs uppercase tracking-[0.18em]" style={{ color: "var(--text-muted)" }}>
                          Export
                        </p>
                        <h3 className="mt-2 text-lg font-semibold">Analytics CSV</h3>
                      </div>
                      <Download size={20} color="var(--orange)" />
                    </div>
                    <p className="text-sm" style={{ color: "var(--text-secondary)" }}>
                      Download the selected pair history and bring the backend analytics into notebooks or presentations.
                    </p>
                    <a
                      href={exportUrl}
                      className="mt-5 inline-flex items-center justify-center rounded-2xl px-4 py-3 text-sm font-semibold"
                      style={{ background: "var(--bg-card)", border: "1px solid var(--border)", color: "var(--text-primary)" }}
                    >
                      Download {symbolA}/{symbolB}
                    </a>
                    <p className="mt-4 text-xs" style={{ color: "var(--text-secondary)" }}>
                      History rows loaded in UI: {history.length}
                    </p>
                  </div>
                </div>
              </section>
            )}

            {opsMessage && (
              <div className="rounded-3xl border border-[var(--orange)] bg-[rgba(255,122,48,0.12)] p-5 text-sm" style={{ color: "var(--orange)" }}>
                {opsMessage}
              </div>
            )}

          </div>
        </main>
      )}

      <footer className="mt-auto w-full border-t border-[var(--border-soft)] bg-[var(--bg-elevated)] text-xs" style={{ color: "var(--text-muted)" }}>
        <div className="px-6 py-8 max-w-full">
          <div className="grid gap-8 md:grid-cols-3 lg:grid-cols-4">
            <div>
              <p className="font-semibold" style={{ color: "var(--text-primary)" }}>Quant Dashboard</p>
              <p className="mt-2 text-xs leading-relaxed">Real-time pairs trading analytics and diagnostic tools for mean reversion strategies.</p>
            </div>
            <div>
              <p className="font-semibold" style={{ color: "var(--text-primary)" }}>Product</p>
              <ul className="mt-3 space-y-2">
                <li><a href="#" className="hover:underline transition-colors" onClick={() => openDashboard("overview")}>Pairs Analytics</a></li>
                <li><a href="#" className="hover:underline transition-colors" onClick={() => openDashboard("tests")}>Diagnostics</a></li>
                <li><a href="#" className="hover:underline transition-colors" onClick={() => openDashboard("alerts")}>Alerts</a></li>
                <li><a href="#" className="hover:underline transition-colors" onClick={() => openDashboard("data")}>Data Tools</a></li>
              </ul>
            </div>
            <div>
              <p className="font-semibold" style={{ color: "var(--text-primary)" }}>Resources</p>
              <ul className="mt-3 space-y-2">
                <li><a href="#" className="hover:underline transition-colors">Documentation</a></li>
                <li><a href="#" className="hover:underline transition-colors">API Reference</a></li>
                <li><a href="#" className="hover:underline transition-colors">FAQ</a></li>
                <li><a href="#" className="hover:underline transition-colors">Support</a></li>
              </ul>
            </div>
            <div>
              <p className="font-semibold" style={{ color: "var(--text-primary)" }}>Status</p>
              <ul className="mt-3 space-y-2">
                <li className="flex items-center gap-2">
                  <span className="w-2 h-2 rounded-full animate-pulse" style={{ background: "var(--orange)" }}></span>
                  Backend {live.connected ? "Online" : "Offline"}
                </li>
                <li>Version 1.0.0</li>
                <li>{symbols.length} symbols tracked</li>
              </ul>
            </div>
          </div>
          <div className="mt-6 border-t border-[var(--border-soft)] pt-6 flex flex-col md:flex-row md:items-center md:justify-between gap-4 text-xs">
            <p>&copy; 2026 Quant Dashboard. All rights reserved.</p>
            <div className="flex gap-6">
              <a href="#" className="hover:underline transition-colors">Terms</a>
              <a href="#" className="hover:underline transition-colors">Privacy</a>
              <a href="#" className="hover:underline transition-colors">Contact</a>
            </div>
          </div>
        </div>
      </footer>
    </div>
  );
}
