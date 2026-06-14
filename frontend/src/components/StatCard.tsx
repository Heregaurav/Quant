import { ReactNode } from "react";
//@ts-ignore
import clsx from "clsx";

interface StatCardProps {
  label: string;
  value: ReactNode;
  unit?: string;
  sublabel?: string;
  accent?: boolean;
  tone?: "default" | "positive" | "warning" | "muted";
}

const toneColors: Record<string, string> = {
  default: "var(--text-primary)",
  positive: "var(--orange-bright)",
  warning: "var(--danger)",
  muted: "var(--text-secondary)",
};

export function StatCard({ label, value, unit, sublabel, accent, tone = "default" }: StatCardProps) {
  return (
    <div className={clsx("card p-4 flex flex-col gap-1.5", accent && "card-accent")}>
      <span
        className="text-[11px] uppercase tracking-[0.12em]"
        style={{ color: "var(--text-muted)" }}
      >
        {label}
      </span>
      <div className="flex items-baseline gap-1.5">
        <span
          className="text-2xl font-semibold tnum leading-none"
          style={{ color: toneColors[tone] }}
        >
          {value}
        </span>
        {unit && (
          <span className="text-sm tnum" style={{ color: "var(--text-muted)" }}>
            {unit}
          </span>
        )}
      </div>
      {sublabel && (
        <span className="text-xs" style={{ color: "var(--text-secondary)" }}>
          {sublabel}
        </span>
      )}
    </div>
  );
}