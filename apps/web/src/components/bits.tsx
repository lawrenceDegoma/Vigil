import { type ReactNode, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { DeviceStatus, IncidentStatus, Me } from "../lib/model";
import { supabase } from "../lib/supabase";

/** Monitor state by shape, not only colour. */
export function MonitorGlyph({ status, size = 22 }: { status: DeviceStatus; size?: number }) {
  const common = {
    width: size,
    height: size,
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 2,
    strokeLinecap: "round",
    strokeLinejoin: "round",
    "aria-hidden": true,
  } as const;
  switch (status) {
    case "online":
      return (
        <svg {...common}>
          <circle cx="12" cy="12" r="9" />
          <circle cx="12" cy="12" r="2.5" fill="currentColor" />
        </svg>
      );
    case "degraded":
      return (
        <svg {...common}>
          <path d="M12 4l9 16H3z" />
          <path d="M12 10v4M12 17v.01" />
        </svg>
      );
    case "offline":
      return (
        <svg {...common}>
          <circle cx="12" cy="12" r="9" />
          <path d="M5.6 18.4L18.4 5.6" />
        </svg>
      );
    case "maintenance":
      return (
        <svg {...common}>
          <circle cx="12" cy="12" r="9" strokeDasharray="3 3" />
          <path d="M10 9v6M14 9v6" />
        </svg>
      );
    case "unknown":
      return (
        <svg {...common}>
          <circle cx="12" cy="12" r="9" strokeDasharray="1 3" />
          <path d="M10 10a2 2 0 1 1 3 1.7c-.7.4-1 .8-1 1.6M12 16v.01" />
        </svg>
      );
  }
}

/** Incident state by shape: solid = open, half = someone is on it, outline = handled. */
export function StatusMark({ status }: { status: IncidentStatus }) {
  const kind = status === "open"
    ? "open"
    : status === "acknowledged" || status === "responding"
    ? "busy"
    : "done";
  return <span className={`mark ${kind}`} aria-hidden="true" />;
}

export function Chevron({ dir }: { dir: "left" | "right" }) {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={dir === "left" ? "M15 18l-6-6 6-6" : "M9 18l6-6-6-6"} />
    </svg>
  );
}

export function PlayIcon({ size = 20 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
      strokeLinejoin="round" aria-hidden="true">
      <path d="M8 5.5v13l11-6.5z" />
    </svg>
  );
}

export function Disclaimer() {
  return <p className="disclaimer">Vigil is an experimental monitoring aid, not a medical device.</p>;
}

/** Name, email and sign-out, above the disclaimer. */
export function Foot({ me, className = "foot" }: { me?: Me; className?: string }) {
  return (
    <footer className={className}>
      {me && (
        <div className="who">
          <span>{me.displayName} <span className="dim">{me.email}</span></span>
          <button className="text-btn under" onClick={() => void supabase.auth.signOut()}>Sign out</button>
        </div>
      )}
      <Disclaimer />
    </footer>
  );
}

/**
 * The bar fixed to the bottom of a phone screen. Its height goes into --dock-h so the page
 * can leave room for it. On wide screens the same element is a column of its own (CSS).
 */
export function Dock({ children, label }: { children: ReactNode; label?: string }) {
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const root = document.documentElement;
    const set = () => root.style.setProperty("--dock-h", `${el.offsetHeight}px`);
    set();
    const ro = new ResizeObserver(set);
    ro.observe(el);
    return () => {
      ro.disconnect();
      root.style.removeProperty("--dock-h");
    };
  }, []);
  return <div ref={ref} className="dock" role={label ? "region" : undefined} aria-label={label}>{children}</div>;
}

/** A skeleton bar. Never on a card: bars sit straight on the page. */
export function Sk({ w, h = 14, mt = 0, block = false }: { w: number | string; h?: number; mt?: number; block?: boolean }) {
  return <span className={`sk${block ? " block" : ""}`} style={{ width: w, height: h, marginTop: mt }} />;
}

/** Re-render every `ms` so "3 min ago" stays true. */
export function useNow(ms = 20_000): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), ms);
    return () => clearInterval(t);
  }, [ms]);
  return now;
}

export function useMedia(query: string): boolean {
  const [match, setMatch] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const m = window.matchMedia(query);
    const on = () => setMatch(m.matches);
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, [query]);
  return match;
}

/** Must match the wide-layout media query in styles.css. */
export const WIDE = "(min-width: 1100px)";
