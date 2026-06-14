"use client";

export function StatusPill({ connected }: { connected: boolean }) {
  return (
    <div
      className="flex items-center gap-2 rounded-full px-3 py-1.5 text-xs tnum"
      style={{
        background: connected ? "var(--orange-wash)" : "var(--bg-elevated)",
        border: `1px solid ${connected ? "var(--orange-dim)" : "var(--border)"}`,
        color: connected ? "var(--orange-bright)" : "var(--text-muted)",
      }}
    >
      <span className={`pulse-dot ${connected ? "" : "offline"}`} />
      {connected ? "LIVE" : "RECONNECTING"}
    </div>
  );
}