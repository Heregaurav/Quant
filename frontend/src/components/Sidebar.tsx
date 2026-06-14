"use client";

type SidebarItem<T extends string> = {
  id: T;
  label: string;
  description: string;
};

export function Sidebar<T extends string>({
  items,
  selectedId,
  onSelect,
}: {
  items: SidebarItem<T>[];
  selectedId: T;
  onSelect: (id: T) => void;
}) {
  return (
    <aside className="hidden lg:flex flex-col gap-4">
      <div className="rounded-3xl p-5" style={{ background: "var(--bg-card)", border: "1px solid var(--border-soft)" }}>
        <p className="text-sm font-semibold mb-3">Explore sections</p>
        <div className="flex flex-col gap-2">
          {items.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => onSelect(item.id)}
              className="text-left rounded-2xl px-4 py-3 transition-colors"
              style={{
                background: item.id === selectedId ? "rgba(255, 122, 48, 0.14)" : "var(--bg-elevated)",
                border: item.id === selectedId ? "1px solid var(--orange)" : "1px solid var(--border-soft)",
                color: "var(--text-primary)",
              }}
            >
              <div className="font-medium">{item.label}</div>
              <p className="mt-1 text-xs" style={{ color: "var(--text-secondary)" }}>
                {item.description}
              </p>
            </button>
          ))}
        </div>
      </div>

      <div className="rounded-3xl p-5" style={{ background: "var(--bg-card)", border: "1px solid var(--border-soft)" }}>
        <p className="text-sm font-semibold mb-2">Why this dashboard?</p>
        <p className="text-sm" style={{ color: "var(--text-secondary)" }}>
          The goal is to help traders and researchers compare pairs, assess mean reversion, monitor live alerts and export analytics without distraction.
        </p>
      </div>
    </aside>
  );
}
