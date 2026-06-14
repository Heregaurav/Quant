"use client";

import {
  ComposedChart,
  Line,
  XAxis,
  YAxis,
  Tooltip,
  ResponsiveContainer,
  CartesianGrid,
  ReferenceLine,
  ReferenceArea,
} from "recharts";

interface ZScoreChartProps {
  data: { timestamp: string; value: number | null }[];
  threshold?: number;
}

function formatTime(ts: string) {
  const d = new Date(ts);
  if (isNaN(d.getTime())) return ts;
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

export function ZScoreChart({ data, threshold = 2 }: ZScoreChartProps) {
  return (
    <ResponsiveContainer width="100%" height={220}>
      <ComposedChart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="var(--border-soft)" vertical={false} />

        <ReferenceArea y1={threshold} y2={4} fill="var(--danger)" fillOpacity={0.06} />
        <ReferenceArea y1={-4} y2={-threshold} fill="var(--danger)" fillOpacity={0.06} />

        <XAxis
          dataKey="timestamp"
          tickFormatter={formatTime}
          tick={{ fill: "var(--text-muted)", fontSize: 11, fontFamily: "var(--font-mono)" }}
          axisLine={{ stroke: "var(--border)" }}
          tickLine={false}
          minTickGap={40}
        />
        <YAxis
          domain={[-4, 4]}
          ticks={[-4, -threshold, 0, threshold, 4]}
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
          formatter={(value) => [typeof value === "number" ? value.toFixed(3) : "—", "z-score"]}
        />

        <ReferenceLine y={0} stroke="var(--gray-blue)" strokeDasharray="2 4" />
        <ReferenceLine y={threshold} stroke="var(--danger)" strokeOpacity={0.4} strokeDasharray="4 4" />
        <ReferenceLine y={-threshold} stroke="var(--danger)" strokeOpacity={0.4} strokeDasharray="4 4" />

        <Line
          type="monotone"
          dataKey="value"
          stroke="var(--orange)"
          strokeWidth={2}
          dot={false}
          isAnimationActive={false}
          activeDot={{ r: 3, fill: "var(--orange-bright)", stroke: "var(--bg)", strokeWidth: 2 }}
          connectNulls
        />
      </ComposedChart>
    </ResponsiveContainer>
  );
}
