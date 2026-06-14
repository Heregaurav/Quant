"use client";

import { StatusPill } from "./StatusPill";
//@ts-ignore
import { Activity } from "lucide-react";

type NavItem = {
  id: string;
  label: string;
};

export function TopBar({
  connected,
  nav,
}: {
  connected: boolean;
  nav: NavItem[];
}) {
  return (
    <header
      className="w-full flex flex-col gap-3 px-6 py-4 sticky top-0 z-20"
      style={{
        background: "rgba(21, 21, 23, 0.85)",
        backdropFilter: "blur(10px)",
        borderBottom: "1px solid var(--border-soft)",
      }}
    >
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div
            className="flex items-center justify-center w-9 h-9 rounded-lg"
            style={{ background: "var(--orange-wash)", border: "1px solid var(--orange-dim)" }}
          >
            <Activity size={18} color="var(--orange)" strokeWidth={2.5} />
          </div>
          <div>
            <h1 className="text-base font-semibold leading-tight tracking-tight">
              TRADE-YOUR-WAY
            </h1>
            <p className="text-[11px] leading-tight" style={{ color: "var(--text-muted)" }}>
              Backtesting and Real-time analytics 
            </p>
          </div>
        </div>

        <StatusPill connected={connected} />
      </div>

      <div className="flex flex-wrap gap-2 pt-2">
        {nav.map((item) => (
          <a
            key={item.id}
            href={`#${item.id}`}
            className="rounded-full m-1 px-5 py-5 text-xs font-medium transition-colors"
            style={{
              background: "var(--bg-elevated)",
              border: "1px solid var(--border-soft)",
              color: "var(--text-primary)",
            }}
          >
            {item.label}
          </a>
        ))}
      </div>
    </header>
  );
}