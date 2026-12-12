import { useState } from "react";
import { OpenButtons } from "../components/AlertActions";
import { AccountButton, Chevron, Disclaimer, MonitorGlyph, StatusMark } from "../components/bits";
import type { MonitorState } from "../lib/api";
import { LIST_DAYS } from "../lib/api";
import { ago, clock, clockFace, dayLabel } from "../lib/format";
import type { ListItem, Me, Member } from "../lib/model";
import {
  DEVICE_LABEL,
  healthIsFresh,
  isExperimental,
  signalLabel,
  STATUS_LABEL,
  temperatureWord,
} from "../lib/model";
import { href } from "../lib/route";
import { lasted, whoDidIt } from "../lib/words";

export interface HouseholdData {
  me: Me;
  members: Member[];
  monitor: MonitorState;
  list: ListItem[];
  now: Date;
  refresh: () => void;
}

// ---------------------------------------------------------------------------- list

type Filter = "all" | "open" | "false";

export function AlertList(
  { data, exclude, selectedId, heading }: {
    data: HouseholdData;
    exclude?: string;
    selectedId?: string;
    heading: string;
  },
) {
  const [filter, setFilter] = useState<Filter>("all");
  const { me, members, now } = data;
  const items = data.list.filter((x) => x.incident.id !== exclude);
  const anyOpen = items.some((x) => x.incident.status === "open");
  const shown = items.filter((x) =>
    filter === "all" ||
    (filter === "open" && x.incident.status === "open") ||
    (filter === "false" && x.incident.status === "false_positive")
  );
  const filters: [Filter, string][] = [["all", "All"], ...(anyOpen ? [["open", "Open"]] as [Filter, string][] : []),
    ["false", "False alarms"]];

  return (
    <section aria-label="Alerts" className="stack" style={{ gap: 0 }}>
      <div className="list-head">
        <h2 className="eyebrow">{heading}</h2>
        <div role="group" aria-label="Filter alerts" className="filters">
          {filters.map(([k, label]) => (
            <button key={k} aria-pressed={filter === k} onClick={() => setFilter(k)}>{label}</button>
          ))}
        </div>
      </div>
      {shown.length === 0 && (
        <p className="empty-list">
          {items.length === 0
            ? `No other alerts in the last ${LIST_DAYS} days.`
            : "Nothing matches this filter."}
        </p>
      )}
      {shown.map(({ incident: i, lastStatusAction, hasClip }) => {
        const face = clockFace(i.startedAt, me.timezone);
        const length = lasted(i);
        const who = whoDidIt(lastStatusAction, members);
        const quiet = isExperimental(i.signalType);
        return (
          <a key={i.id} href={href({ name: "alert", id: i.id })}
            className={`row${quiet ? " quiet" : ""}${selectedId === i.id ? " selected" : ""}`}
            aria-current={selectedId === i.id ? "true" : undefined}>
            <span className="when">
              <b>{face.time}</b>
              <span>{face.suffix} · {dayLabel(i.startedAt, me.timezone, now)}</span>
            </span>
            <span className="what">
              <span>
                {signalLabel(i.signalType)}
                {length ? `, ${length}` : ""}
                {quiet ? " (experimental)" : ""}
              </span>
              {i.status === "open"
                ? (
                  <span className="flag hot" style={{ fontSize: 14, letterSpacing: "0.1em" }}>
                    <StatusMark status="open" />Open
                  </span>
                )
                : (
                  <span className="sub">
                    <strong>{STATUS_LABEL[i.status]}</strong>
                    {who ? ` · ${who}` : ""}
                    {hasClip ? "" : " · no clip"}
                  </span>
                )}
            </span>
          </a>
        );
      })}
    </section>
  );
}

// ---------------------------------------------------------------------------- monitor summaries

function okWord(fresh: boolean, ok: boolean | undefined): string {
  if (!fresh || ok === undefined) return "unknown";
  return ok ? "ok" : "not ok";
}

/** One-line monitor summary for headers and the foot of the open-alert screen. */
export function monitorSentence(m: MonitorState, now: Date): string {
  const d = m.device;
  if (!d) return "No monitor set up yet.";
  const fresh = healthIsFresh(m.health, now);
  const seen = d.lastHeartbeatAt ? `checked in ${ago(d.lastHeartbeatAt, now)}` : "never checked in";
  const parts = [`${DEVICE_LABEL[d.status]}, ${seen}`];
  if (fresh && m.health) {
    parts.push(`Camera ${okWord(true, m.health.cameraOk)}, detector ${okWord(true, m.health.detectorOk)}`);
    if (m.health.temperatureC != null) {
      parts.push(`${Math.round(m.health.temperatureC)} °C, ${temperatureWord(m.health.temperatureC)}`);
    }
  }
  return parts.join(". ") + ".";
}

/** Top of the home screen when no alert is open: how the monitor is doing. */
function MonitorHero({ data }: { data: HouseholdData }) {
  const { monitor, now, me } = data;
  const d = monitor.device;
  const h = monitor.health;
  const fresh = healthIsFresh(h, now);

  if (!d) {
    return (
      <section className="stack" style={{ marginTop: 36, gap: 14 }}>
        <h1 className="big">No monitor yet</h1>
        <p className="small">When a monitor is connected, its status shows here.</p>
      </section>
    );
  }

  if (d.status === "offline" || d.status === "degraded") {
    const since = d.lastHeartbeatAt
      ? `${clock(d.lastHeartbeatAt, me.timezone)}${
        dayLabel(d.lastHeartbeatAt, me.timezone, now) === "today"
          ? ""
          : `, ${dayLabel(d.lastHeartbeatAt, me.timezone, now)}`
      }`
      : null;
    return (
      <section role="alert" className="stack" style={{ marginTop: 36 }}>
        <span className="flag hot"><MonitorGlyph status={d.status} size={16} />{DEVICE_LABEL[d.status]}</span>
        <h1 style={{ margin: 0, fontSize: 40, fontWeight: 300, lineHeight: 1.1, letterSpacing: "-0.02em" }}>
          {d.status === "offline"
            ? since ? `Monitor offline since ${since}` : "Monitor offline"
            : `${!h?.cameraOk ? "Camera" : "Detector"} not ok`}
        </h1>
        <p className="strong-line amber" style={{ margin: 0 }}>
          {d.status === "offline" ? "Alerts may not be working." : "Alerts may be missed."}
        </p>
        <p className="small" style={{ fontSize: 16 }}>
          {d.status === "offline"
            ? `No check-in since ${since ?? "it was set up"}. Camera and detector: unknown.${
              me.role === "admin" ? " You get a text when it goes offline." : ""
            }`
            : "The Pi is checking in, but part of it isn’t working."}
        </p>
        <a href={href({ name: "monitor" })} className="tile-btn" style={{ justifyContent: "space-between" }}>
          <span>Monitor details</span>
          <Chevron dir="right" />
        </a>
      </section>
    );
  }

  return (
    <a href={href({ name: "monitor" })} className="stack"
      style={{ marginTop: 36, gap: 14, textDecoration: "none" }}
      aria-label={`Monitor ${DEVICE_LABEL[d.status]}. Open monitor status`}>
      <span className="monitor-line">
        <MonitorGlyph status={d.status} />
        <span style={{ fontWeight: 600 }}>
          {d.status === "maintenance" ? "Paused for maintenance" : DEVICE_LABEL[d.status]}
        </span>
        <span className="dim">
          · {d.lastHeartbeatAt ? `checked in ${ago(d.lastHeartbeatAt, now)}` : "no check-in yet"}
        </span>
      </span>
      <h1 className="big">No open alerts</h1>
      {d.status === "maintenance"
        ? (
          <span className="paused">
            <span className="strong-line">Monitoring paused</span>
            <span className="small">It isn’t watching and won’t send alerts until it’s resumed.</span>
          </span>
        )
        : (
          <span className="trio">
            <span><span className="k">Camera</span><span className="v">{okWord(fresh, h?.cameraOk)}</span></span>
            <span><span className="k">Detector</span><span className="v">{okWord(fresh, h?.detectorOk)}</span></span>
            <span>
              <span className="k">Temperature</span>
              {fresh && h?.temperatureC != null
                ? (
                  <span style={{ display: "flex", alignItems: "baseline", gap: 6 }}>
                    <span className="v">{Math.round(h.temperatureC)}°</span>
                    <span className="dim" style={{ fontSize: 14 }}>{temperatureWord(h.temperatureC)}</span>
                  </span>
                )
                : <span className="v">–</span>}
            </span>
          </span>
        )}
    </a>
  );
}

// ---------------------------------------------------------------------------- open alert hero

export function OpenHero({ item, data }: { item: ListItem; data: HouseholdData }) {
  const { me, now, monitor } = data;
  const i = item.incident;
  const face = clockFace(i.startedAt, me.timezone);
  const length = lasted(i);
  return (
    <section aria-label="Open alert" className="stack" style={{ flex: 1, gap: 0 }}>
      <div className="stack" style={{ gap: 14, marginTop: 44 }}>
        <span className="flag hot"><StatusMark status="open" />Open · {i.severity}</span>
        <h1 className="title">
          {signalLabel(i.signalType)}
          {isExperimental(i.signalType) ? " (experimental)" : ""}
        </h1>
      </div>
      <a href={href({ name: "alert", id: i.id })} className="stack"
        style={{ gap: 6, marginTop: 28, textDecoration: "none" }}>
        <span style={{ display: "flex", alignItems: "baseline", gap: 10 }}>
          <span className="giant">{face.time}</span>
          <span className="dim" style={{ fontSize: 26 }}>{face.suffix}</span>
        </span>
        <span className="lede">
          {ago(i.startedAt, now)}
          {length ? ` · lasted ${length}` : ""}
        </span>
        <span className="lede amber" style={{ fontWeight: 600 }}>Nobody is checking yet</span>
      </a>
      <div className="push-down" style={{ paddingTop: 36 }}>
        <OpenButtons incidentId={i.id} onDone={data.refresh} extra={
          <a href={href({ name: "alert", id: i.id })} className="link-btn"
            style={{ display: "flex", alignItems: "center", justifyContent: "center" }}>
            {item.hasClip ? "Watch the clip first" : "Open the alert"}
          </a>
        } />
      </div>
      <a href={href({ name: "monitor" })} className="small"
        style={{ marginTop: 22, fontSize: 14, textUnderlineOffset: 4 }}>
        {monitorSentence(monitor, now)}
      </a>
    </section>
  );
}

// ---------------------------------------------------------------------------- home (phone)

export function TopBar({ data }: { data: HouseholdData }) {
  const { monitor } = data;
  return (
    <header className="topbar">
      <a href={href({ name: "home" })} className="brand">Vigil</a>
      <span style={{ display: "flex", alignItems: "center", gap: 14 }}>
        {monitor.device && (
          <a href={href({ name: "monitor" })} className="dim"
            style={{ display: "flex", alignItems: "center", gap: 8, minHeight: 44, fontSize: 14, textDecoration: "none" }}>
            <MonitorGlyph status={monitor.device.status} size={12} />
            {DEVICE_LABEL[monitor.device.status]}
          </a>
        )}
        <AccountButton me={data.me} />
      </span>
    </header>
  );
}

export function Home({ data }: { data: HouseholdData }) {
  const open = data.list.find((x) => x.incident.status === "open");
  return (
    <main className="page">
      <TopBar data={data} />
      {open
        ? (
          <>
            <div style={{ minHeight: "calc(100dvh - 88px)", display: "flex", flexDirection: "column" }}>
              <OpenHero item={open} data={data} />
            </div>
            <div style={{ borderTop: "1px solid var(--line)", marginTop: 26, paddingTop: 10 }}>
              <AlertList data={data} exclude={open.incident.id} heading="Earlier" />
            </div>
          </>
        )
        : (
          <>
            <MonitorHero data={data} />
            <div style={{ marginTop: 40 }}>
              <AlertList data={data} heading={`Last ${LIST_DAYS} days`} />
            </div>
          </>
        )}
      <Disclaimer />
    </main>
  );
}
