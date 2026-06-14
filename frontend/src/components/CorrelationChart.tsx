"use client";

import {
  AreaChart,
  Area,
  XAxis,
  YAxis,
  Tooltip,
  ResponsiveContainer,
  CartesianGrid,
  ReferenceLine,
} from "recharts";

interface CorrelationChartProps {
  data: { timestamp: string; value: number | null }[];
}

function formatTime(ts: string) {
  const d = new Date(ts);
  if (isNaN(d.getTime())) return ts;
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

export function CorrelationChart({ data }: CorrelationChartProps) {
  return (
    <ResponsiveContainer width="100%" height={160}>
      <AreaChart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
        <defs>
          <linearGradient id="corrGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--gray-blue-bright)" stopOpacity={0.3} />
            <stop offset="100%" stopColor="var(--gray-blue-bright)" stopOpacity={0} />
          </linearGradient>
        </defs>
        <CartesianGrid strokeDasharray="3 3" stroke="var(--border-soft)" vertical={false} />
        <XAxis
          dataKey="timestamp"
          tickFormatter={formatTime}
          tick={{ fill: "var(--text-muted)", fontSize: 11, fontFamily: "var(--font-mono)" }}
          axisLine={{ stroke: "var(--border)" }}
          tickLine={false}
          minTickGap={40}
        />
        <YAxis
          domain={[-1, 1]}
          ticks={[-1, -0.5, 0, 0.5, 1]}
          tick={{ fill: "var(--text-muted)", fontSize: 11, fontFamily: "var(--font-mono)" }}
          axisLine={false}
          tickLine={false}
          width={36}
        />
        <Tooltip
          contentStyle={{
            background: "var(--bg-elevated)",
            border: "1px solid var(--border)",
            borderRadius: 10,
            fontSize: 12,
            fontFamily: "var(--font-mono)",
          }}
          labelStyle={{ color: "var(--text-muted)" }}
          labelFormatter={(v) => formatTime(String(v))}
          formatter={(value) => [typeof value === "number" ? value.toFixed(3) : "—", "correlation"]}
        />
        <ReferenceLine y={0} stroke="var(--gray-blue)" strokeDasharray="2 4" />
        <Area
          type="monotone"
          dataKey="value"
          stroke="var(--gray-blue-bright)"
          strokeWidth={2}
          fill="url(#corrGrad)"
          dot={false}
          isAnimationActive={false}
          connectNulls
        />
      </AreaChart>
    </ResponsiveContainer>
  );
}
