"use client";

import { useEffect, useRef, useState, useCallback } from "react";
import { WS_BASE, WSMessage, WSAnalytics, WSAlert } from "@/lib/api";

interface LiveState {
  connected: boolean;
  prices: Record<string, number>;
  analytics: Record<string, WSAnalytics>; // keyed by `${a}_${b}_${tf}`
  alerts: WSAlert[];
}

function pairKey(a: string, b: string, tf: string) {
  return `${a}_${b}_${tf}`;
}

export function useLiveFeed() {
  const [state, setState] = useState<LiveState>({
    connected: false,
    prices: {},
    analytics: {},
    alerts: [],
  });

  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const backoff = useRef(1000);

  useEffect(() => {
    const connect = () => {
      const ws = new WebSocket(`${WS_BASE}/ws/live`);
      wsRef.current = ws;

      ws.onopen = () => {
        backoff.current = 1000;
        setState((s) => ({ ...s, connected: true }));
      };

      ws.onmessage = (ev) => {
        try {
          const msg: WSMessage = JSON.parse(ev.data);
          if (msg.type === "snapshot") {
            setState((s) => ({ ...s, prices: { ...s.prices, ...msg.prices } }));
          } else if (msg.type === "analytics") {
            setState((s) => ({
              ...s,
              analytics: {
                ...s.analytics,
                [pairKey(msg.symbol_a, msg.symbol_b, msg.timeframe)]: msg,
              },
            }));
          } else if (msg.type === "alert") {
            setState((s) => ({ ...s, alerts: [msg, ...s.alerts].slice(0, 20) }));
          }
        } catch {
          // ignore malformed
        }
      };

      ws.onclose = () => {
        setState((s) => ({ ...s, connected: false }));
        reconnectTimer.current = setTimeout(() => {
          backoff.current = Math.min(backoff.current * 1.6, 15000);
          connect();
        }, backoff.current);
      };

      ws.onerror = () => {
        ws.close();
      };
    };

    connect();
    return () => {
      if (reconnectTimer.current) clearTimeout(reconnectTimer.current);
      wsRef.current?.close();
    };
  }, []);

  const getPairAnalytics = useCallback(
    (a: string, b: string, tf: string) => state.analytics[pairKey(a, b, tf)],
    [state.analytics]
  );

  return { ...state, getPairAnalytics };
}
