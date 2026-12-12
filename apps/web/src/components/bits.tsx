import { useEffect, useRef, useState } from "react";
import type { DeviceStatus, IncidentStatus, Me } from "../lib/model";
import { DEVICE_LABEL } from "../lib/model";
import { supabase } from "../lib/supabase";

/** Monitor state by shape, not only colour. */
export function MonitorGlyph({ status, size = 14 }: { status: DeviceStatus; size?: number }) {
  const ink = "currentColor";
  const common = { width: size, height: size, viewBox: "0 0 24 24", "aria-hidden": true } as const;
  switch (status) {
    case "online":
      return (
        <svg {...common}>
          <circle cx="12" cy="12" r="9" fill="none" stroke={ink} strokeWidth="2" />
          <circle cx="12" cy="12" r="3.5" fill={ink} />
        </svg>
      );
    case "degraded":
      return (
        <svg {...common}>
          <path d="M12 3.5l9.5 17h-19z" fill="var(--amber)" />
        </svg>
      );
    case "offline":
      return (
        <svg {...common} fill="none" stroke="var(--amber)" strokeWidth="2.2" strokeLinecap="round">
          <circle cx="12" cy="12" r="9" />
          <path d="M5.6 18.4L18.4 5.6" />
        </svg>
      );
    case "maintenance":
      return (
        <svg {...common} fill="none" stroke={ink} strokeWidth="1.8" strokeLinecap="round">
          <circle cx="12" cy="12" r="9" strokeDasharray="3 3" />
          <path d="M10 9v6M14 9v6" />
        </svg>
      );
    case "unknown":
      return (
        <svg {...common} fill="none" stroke={ink} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <circle cx="12" cy="12" r="9" strokeDasharray="1 3" />
          <path d="M10 10a2 2 0 1 1 3 1.7c-.7.4-1 .8-1 1.6M12 16v.01" />
        </svg>
      );
  }
}

export function deviceWord(s: DeviceStatus): string {
  return DEVICE_LABEL[s];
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

export function Disclaimer({ className = "disclaimer" }: { className?: string }) {
  return <p className={className}>Vigil is an experimental monitoring aid, not a medical device.</p>;
}

export function AccountButton({ me }: { me: Me }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !ref.current?.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", close);
    };
  }, [open]);
  return (
    <div ref={ref} style={{ position: "relative" }}>
      <button
        className="account"
        aria-label={`Account: ${me.displayName}, ${me.role}`}
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        {me.displayName.slice(0, 1).toUpperCase()}
      </button>
      {open && (
        <div className="menu" role="dialog" aria-label="Account">
          <span className="strong-line" style={{ fontSize: 19 }}>{me.displayName}</span>
          <span className="small">
            {me.role === "admin" ? "Admin" : "Family"} · {me.householdName}
          </span>
          <span className="small" style={{ overflowWrap: "anywhere" }}>{me.email}</span>
          <button className="btn btn-quiet" style={{ height: 52, fontSize: 17 }}
            onClick={() => void supabase.auth.signOut()}>
            Sign out
          </button>
        </div>
      )}
    </div>
  );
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
