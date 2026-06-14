"use client";

interface ZScoreGaugeProps {
  value: number;
  threshold?: number;
}

export function ZScoreGauge({ value, threshold = 2 }: ZScoreGaugeProps) {
  const clamped = Math.max(-4, Math.min(4, value));
  const pct = (clamped + 4) / 8;
  const angle = pct * 180;

  const cx = 100;
  const cy = 100;
  const r = 78;

  const rad = ((180 - angle) * Math.PI) / 180;
  const needleX = cx + r * 0.82 * Math.cos(rad);
  const needleY = cy - r * 0.82 * Math.sin(rad);

  const isHot = Math.abs(value) >= threshold;

  function arcPath(startDeg: number, endDeg: number) {
    const sr = ((180 - startDeg) * Math.PI) / 180;
    const er = ((180 - endDeg) * Math.PI) / 180;
    const x1 = cx + r * Math.cos(sr);
    const y1 = cy - r * Math.sin(sr);
    const x2 = cx + r * Math.cos(er);
    const y2 = cy - r * Math.sin(er);
    return `M ${x1} ${y1} A ${r} ${r} 0 0 1 ${x2} ${y2}`;
  }

  const toDeg = (v: number) => ((v + 4) / 8) * 180;

  return (
    <div className="flex flex-col items-center">
      <svg viewBox="0 0 200 118" width="100%" height="auto" style={{ maxWidth: 280 }}>
        <path d={arcPath(0, 180)} fill="none" stroke="var(--border)" strokeWidth="10" strokeLinecap="round" />

        <path
          d={arcPath(0, toDeg(-threshold))}
          fill="none"
          stroke="var(--danger)"
          strokeOpacity={0.35}
          strokeWidth="10"
          strokeLinecap="round"
        />
        <path
          d={arcPath(toDeg(threshold), 180)}
          fill="none"
          stroke="var(--danger)"
          strokeOpacity={0.35}
          strokeWidth="10"
          strokeLinecap="round"
        />

        <path
          d={arcPath(toDeg(-threshold), toDeg(threshold))}
          fill="none"
          stroke="var(--orange-dim)"
          strokeOpacity={0.5}
          strokeWidth="10"
          strokeLinecap="round"
        />

        <line
          x1={cx}
          y1={cy - r - 6}
          x2={cx}
          y2={cy - r + 6}
          stroke="var(--text-muted)"
          strokeWidth="2"
        />

        <line
          x1={cx}
          y1={cy}
          x2={needleX}
          y2={needleY}
          stroke={isHot ? "var(--danger)" : "var(--orange-bright)"}
          strokeWidth="3"
          strokeLinecap="round"
          style={{ transition: "all 0.4s ease" }}
        />
        <circle cx={cx} cy={cy} r="5" fill={isHot ? "var(--danger)" : "var(--orange-bright)"} />

        <text x={cx - r - 4} y={cy + 14} fill="var(--text-muted)" fontSize="10" fontFamily="var(--font-mono)" textAnchor="middle">-4</text>
        <text x={cx} y={cy - r - 12} fill="var(--text-muted)" fontSize="10" fontFamily="var(--font-mono)" textAnchor="middle">0</text>
        <text x={cx + r + 4} y={cy + 14} fill="var(--text-muted)" fontSize="10" fontFamily="var(--font-mono)" textAnchor="middle">+4</text>
      </svg>

      <div className="flex items-baseline gap-1 -mt-2">
        <span
          className="text-3xl font-bold tnum"
          style={{ color: isHot ? "var(--danger)" : "var(--orange-bright)" }}
        >
          {value.toFixed(2)}
        </span>
        <span className="text-sm" style={{ color: "var(--text-muted)" }}>
          z
        </span>
      </div>
      <span className="text-[11px] uppercase tracking-[0.12em]" style={{ color: "var(--text-muted)" }}>
        {isHot ? "outside band" : "within band"}
      </span>
    </div>
  );
}